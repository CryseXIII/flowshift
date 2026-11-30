"""Serialized Phase 1.5 update discovery, download, and install orchestration."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import inspect
import json
import os
from pathlib import Path
import queue
import threading
import time

import install_lock
import update_client
import update_diagnosis
import update_history
from update_download import DownloadError, DownloadedAsset, asset_basename, download_installer
from update_model import (
    CHANNEL_DEVELOPMENT,
    CHANNEL_SOURCES,
    CHANNEL_STABLE,
    CHANNELS,
    ERROR_CREDENTIALS_MISSING,
    ERROR_CREDENTIALS_REJECTED,
    ERROR_INVALID_SOURCE,
    ERROR_SOURCE_UNREACHABLE,
    ReleaseDescriptor,
    STATUS_ERROR,
    STATUS_NO_STABLE_RELEASE,
    STATUS_UPDATE_AVAILABLE,
    STATUS_UP_TO_DATE,
    UpdateResult,
)
from update_state import (
    CHECKING,
    DOWNLOADED,
    DOWNLOADING,
    ERROR,
    INSTALL_HANDOFF,
    INSTALLING,
    IDLE,
    RESTARTING,
    UPDATE_AVAILABLE,
    UP_TO_DATE,
    WAITING_FOR_IDLE,
    InvalidStateTransition,
    UpdateStateMachine,
    UpdateStateStore,
    utc_now,
)
import version


RESULT_QUEUED = "queued"
RESULT_ALREADY_RUNNING = "already_running"
RESULT_NOT_AVAILABLE = "not_available"
RESULT_SHUTTING_DOWN = "shutting_down"
RESULT_BLOCKED = "blocked"
ERROR_INCOMPATIBLE_UPDATER = "incompatible_updater"
ERROR_OPERATION_INTERRUPTED = "operation_interrupted"
ERROR_DEVELOPMENT_MODE = "development_mode"
ERROR_INSTALL_BLOCKED = "install_blocked"
ERROR_CHANNEL_CHANGED = "channel_changed"
ERROR_INSTALL_BUSY = "install_busy"
# The development channel follows every merge in Forgejo, so it is re-checked
# every 15 minutes. Stable PCs run for days without a restart (autostart at
# sign-in), so they also look at GitHub releases/latest every few hours: a
# published version then reaches every PC with the download or install policy
# without a restart. Four unauthenticated GitHub requests a day stay far below
# its limit of 60 per hour.
DEVELOPMENT_CHECK_INTERVAL_SECONDS = 15 * 60
STABLE_CHECK_INTERVAL_SECONDS = 6 * 60 * 60
# Pauses before the automatic re-check after a network failure of a check
# (Viktor 30.11.: Pi-hole at home off for a while, laptop checked right after
# the start before its network was up): 2, 5, 15 and 30 minutes, then hourly.
NETWORK_RETRY_DELAYS = (120.0, 300.0, 900.0, 1800.0, 3600.0)
NETWORK_RETRY_CODES = frozenset({
    "timeout", "dns_error", "dns_blocked", "offline", "transport_error", "tls_error",
    "proxy_error", "rate_limit", "server_error", "source_unreachable",
})
# Entries of the update history in the status (Software Update shows them).
HISTORY_SHOWN = 40
_PERIODIC_CHECK_STATES = frozenset({IDLE, UP_TO_DATE, UPDATE_AVAILABLE, ERROR})
# Results of the other channel's last check that are shown as "not checked
# yet" after a channel switch (a downloaded package of the other channel too).
_SWITCHED_CHANNEL_STATES = _PERIODIC_CHECK_STATES | {DOWNLOADED}
# Errors only the development channel (Forgejo, source build with Node.js) can
# produce. A PC on stable never shows them, also not left over from a switch.
FORGEJO_ONLY_ERRORS = frozenset({
    ERROR_SOURCE_UNREACHABLE, ERROR_CREDENTIALS_MISSING, ERROR_CREDENTIALS_REJECTED,
    ERROR_INVALID_SOURCE, "node_missing",
})
EXTERNAL_RESULT_STATUSES = frozenset({
    "success", "failed", "rollback_success", "rollback_failed",
})
_INSTALL_OPERATIONS = frozenset({INSTALL_HANDOFF, INSTALLING, RESTARTING})
# After an install the updater writes its result only after its health check
# of the new version: read the file again while it may still come.
RESULT_WATCH_SECONDS = 300.0
RESULT_WATCH_INTERVAL = 2.0
INSTALL_CAUSE_FOLDER_IN_USE = "program_folder_in_use"
INSTALL_CAUSE_NOT_STOPPED = "runtime_did_not_stop"
INSTALL_CAUSE_INSTALLER = "installer_failed"
INSTALL_CAUSE_NOT_STARTED = "new_version_did_not_start"
INSTALL_CAUSE_ROLLBACK = "rollback_failed"
INSTALL_CAUSE_OTHER = "other"


def classify_install_failure(error):
    """Map the updater error text (English, or German from .NET) to a cause."""
    text = (error or "").lower()
    if "rollback:" in text:
        return INSTALL_CAUSE_ROLLBACK
    if any(marker in text for marker in (
            "program folder in use", "access to the path", "is denied",
            "zugriff auf den pfad", "verweigert", "being used by another process",
            "von einem anderen prozess verwendet")):
        return INSTALL_CAUSE_FOLDER_IN_USE
    if "did not exit before the timeout" in text:
        return INSTALL_CAUSE_NOT_STOPPED
    if "health validation" in text:
        return INSTALL_CAUSE_NOT_STARTED
    if "install_flowshift.ps1 exited" in text or "setup exited" in text:
        return INSTALL_CAUSE_INSTALLER
    return INSTALL_CAUSE_OTHER


@dataclass(frozen=True, slots=True)
class ManagerResult:
    status: str
    operation: str
    message: str = ""
    error_code: str | None = None
    blocker: dict | None = None

    def to_dict(self):
        return asdict(self)


def _same_path(left, right):
    try:
        left = os.path.normcase(os.path.abspath(os.fspath(left)))
        right = os.path.normcase(os.path.abspath(os.fspath(right)))
        return left == right
    except (OSError, TypeError, ValueError):
        return False


def is_development_mode(runtime_root, official_install_dir=None, program_files=None):
    """Pure installed-layout check; anything except an exact official root is dev."""
    candidates = []
    if official_install_dir is not None:
        candidates.append(Path(official_install_dir))
    if program_files is None:
        program_files = os.environ.get("ProgramFiles") or os.environ.get("PROGRAMFILES")
    if program_files:
        candidates.append(Path(program_files) / "FlowShift")
    return not any(_same_path(runtime_root, candidate) for candidate in candidates)


def _accepts_keyword(function, name):
    try:
        parameters = inspect.signature(function).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(item.name == name or item.kind is inspect.Parameter.VAR_KEYWORD
               for item in parameters)


def _emit(logger, code, message):
    if logger is not None:
        try:
            logger(code, message)
        except Exception:
            pass


def _safe_result(value, default_reason="runtime_state_unknown"):
    if isinstance(value, dict) and type(value.get("safe")) is bool:
        blockers = value.get("blockers", [])
        if not isinstance(blockers, list):
            blockers = []
        reason = value.get("reason")
        return {
            "safe": value["safe"],
            "reason": reason if isinstance(reason, str) and reason else (
                "safe" if value["safe"] else default_reason),
            "blockers": [str(item) for item in blockers if item],
        }
    if value is True:
        return {"safe": True, "reason": "safe", "blockers": []}
    return {"safe": False, "reason": default_reason, "blockers": [default_reason]}


class UpdateManager:
    """Two bounded workers: serialized commands and automatic policy scheduling."""

    def __init__(self, data_dir=None, state_path=None, current_version=version.APP_VERSION,
                 updater_version=None, discovery=None, download_transport=None,
                 logger=None, runtime_root=None, official_install_dir=None,
                 program_files=None, safety_query=None, reserve=None, release=None,
                 handoff=None, shutdown_callback=None, status_callback=None,
                 install_retry_interval=2.0, channel_getter=None, token_provider=None,
                 development_check_interval=DEVELOPMENT_CHECK_INTERVAL_SECONDS,
                 stable_check_interval=STABLE_CHECK_INTERVAL_SECONDS,
                 install_lock_check=None, manual_install_hold=None, elevation_check=None,
                 history=None, network_retry_delays=NETWORK_RETRY_DELAYS):
        if data_dir is None and state_path is None:
            program_data = os.environ.get("PROGRAMDATA") or str(Path.home())
            data_dir = Path(program_data) / "FlowShift"
        self.current_version = current_version
        self.updater_version = updater_version or current_version
        self._store = UpdateStateStore(data_dir=data_dir, path=state_path)
        self.data_dir = self._store.data_dir
        removed_plans = self._store.remove_stale_update_plans()
        self._machine = UpdateStateMachine(current_version, self._store)
        self._discovery = discovery or update_client.discover_release
        self._discovery_takes_channel = _accepts_keyword(self._discovery, "channel")
        self._discovery_takes_token = _accepts_keyword(self._discovery, "token_provider")
        self._channel_getter = channel_getter
        self._token_provider = token_provider
        self._development_check_interval = max(0.05, float(development_check_interval))
        self._stable_check_interval = max(0.05, float(stable_check_interval))
        self._last_check_admitted = None
        self._policy_started_at = None
        # After a check failed on the network (DNS, TLS, timeout, no
        # connection, GitHub limit) the policy checks again by itself after
        # these pauses (one more per failure, the last one repeats), not only
        # after the next regular interval (Stable: 6 h).
        self._network_retry_delays = tuple(max(0.05, float(value)) for value in network_retry_delays) \
            or NETWORK_RETRY_DELAYS
        self._network_failures = 0
        self._last_check_failed_at = None
        self._download_transport = download_transport
        self._logger = logger
        self._safety_query = safety_query or (
            lambda: {"safe": True, "reason": "safe", "blockers": []})
        self._reserve = reserve or (lambda automatic: True)
        self._release = release or (lambda: None)
        self._handoff = handoff
        self._shutdown_callback = shutdown_callback or (lambda: None)
        self._status_callback = status_callback
        self._install_retry_interval = max(0.05, float(install_retry_interval))
        self._shutdown = threading.Event()
        self._commands = queue.Queue(maxsize=1)
        self._admission_lock = threading.Lock()
        self._active_operation = None
        self._reservation_held = False
        self._install_pending = False
        self._policy_thread = None
        self._policy_wakeup = threading.Event()
        self._policy_settings_getter = None
        self._automatic_hold_until = None
        self._development_mode = is_development_mode(
            runtime_root or Path(__file__).resolve().parents[2],
            official_install_dir=official_install_dir,
            program_files=program_files,
        )
        # Why a PC outside Program Files cannot update itself: an unpacked USB
        # package started from its folder is told apart from a Git checkout.
        self._runtime_layout = update_diagnosis.runtime_layout(
            runtime_root or Path(__file__).resolve().parents[2], self._development_mode)
        # Without administrator rights every install ends in not_elevated; the
        # page says so before the first try (asked once, it does not change).
        self._elevated = None
        if elevation_check is not None:
            try:
                self._elevated = bool(elevation_check())
            except Exception:
                self._elevated = None
        self._install_lock_check = install_lock_check or (
            lambda: install_lock.is_locked(self.data_dir))
        finished_install = self._resolve_finished_install()
        self._ingest_external_result()
        if finished_install:
            self._watch_external_result()
        # Right after a manual install_flowshift.ps1 run the automatic policy
        # waits for its next regular check (one development check interval)
        # instead of updating at once: on 21.11. a manual install of an older
        # checkout started FlowShift, which immediately launched a second
        # update while the first one was still running.
        self._manual_install = install_lock.consume_manual_install(self.data_dir, current_version)
        # Update history (Viktor 30.11.): how this version got here (GitHub,
        # Forgejo, another PC, by hand), recorded once per start; a version
        # change without any known step becomes an "unknown source" entry.
        self._history = history if history is not None else update_history.UpdateHistory(self.data_dir)
        external = self._external_result()
        try:
            for entry in self._history.reconcile_start(
                    current_version, manual=self._manual_install, result=external,
                    failure_cause=(classify_install_failure(external.get("error"))
                                   if external and external["result"] != "success" else None)):
                _emit(self._logger, "update_history", update_history.describe(entry))
        except Exception as exc:
            _emit(self._logger, "update_history_failed", f"{type(exc).__name__}: {exc}")
        if self._manual_install is not None:
            hold = (self._development_check_interval if manual_install_hold is None
                    else max(0.0, float(manual_install_hold)))
            self._automatic_hold_until = time.monotonic() + hold
        self._worker = threading.Thread(
            target=self._worker_main,
            name="FlowShiftUpdateWorker",
            daemon=True,
        )
        self._worker.start()
        _emit(self._logger, "update_manager_started", "Update manager worker started")
        for path in removed_plans:
            _emit(self._logger, "stale_update_plan_removed",
                  f"Removed the update plan left by an earlier update run: {path.name}")
        if self._manual_install is not None:
            _emit(self._logger, "manual_install_detected",
                  f"FlowShift {current_version} was installed by hand; automatic updates "
                  "wait for the next regular check")
        for notice in self._machine.snapshot().get("recovery_notices", []):
            if isinstance(notice, dict):
                _emit(self._logger, "update_recovery_notice", notice.get("message", "Recovery notice"))
        self._publish_status()

    @property
    def worker_thread(self):
        return self._worker

    @property
    def policy_thread(self):
        return self._policy_thread

    def channel(self):
        """Currently configured channel; anything unknown falls back to stable."""
        getter = self._channel_getter
        if getter is None:
            settings = self._policy_settings() if self._policy_settings_getter else {}
            value = settings.get("channel")
        else:
            try:
                value = getter()
            except Exception:
                value = None
        return value if value in CHANNELS else CHANNEL_STABLE

    def snapshot(self):
        value = self._machine.snapshot()
        value["development_mode"] = self._development_mode
        value["runtime_layout"] = self._runtime_layout
        value["elevated"] = self._elevated
        channel = self.channel()
        value["channel"] = channel
        value["source"] = dict(CHANNEL_SOURCES[channel])
        descriptor = None
        try:
            if isinstance(value.get("release"), dict):
                descriptor = ReleaseDescriptor(**value["release"])
        except (TypeError, ValueError):
            pass
        managed_asset_ready = (
            value.get("state") == DOWNLOADED
            and self._downloaded_asset(descriptor) is not None
        )
        channel_matches = descriptor is None or descriptor.channel == channel
        value["can_install"] = bool(not self._development_mode and managed_asset_ready
                                    and channel_matches)
        checked = value.get("checked_channel")
        if checked is not None and checked != channel and value.get("state") in _SWITCHED_CHANNEL_STATES:
            # The last check (and its version, notes, error or download) belongs
            # to the other channel: shown as "not checked yet" until the
            # automatic re-check after the switch (or a click on Check).
            value.update(state=IDLE, latest_version=None, release_notes="", release_url=None)
            error = value.get("last_error")
            if isinstance(error, dict) and error.get("operation") in {"check", "download"}:
                value["last_error"] = None
        error = value.get("last_error")
        if (channel == CHANNEL_STABLE and isinstance(error, dict)
                and error.get("code") in FORGEJO_ONLY_ERRORS):
            value["last_error"] = None
            if value.get("state") == ERROR:
                value["state"] = IDLE
        if self._development_mode:
            value["blocked_reason"] = "development_checkout"
        elif not channel_matches:
            value["blocked_reason"] = ERROR_CHANNEL_CHANGED
        elif not managed_asset_ready:
            value["blocked_reason"] = "update_not_downloaded"
        else:
            value["blocked_reason"] = None
        value["automatic_install_held"] = bool(
            descriptor is not None and descriptor.version == self._failed_install_version())
        value["last_install"] = self._last_install()
        value["last_installed"] = self._history.last_installed()
        value["history"] = self._history.entries(HISTORY_SHOWN)
        value["network_retry_seconds"] = self.network_retry_remaining()
        with self._admission_lock:
            value["active_operation"] = self._active_operation
            value["reservation_held"] = self._reservation_held
            value["install_pending"] = self._install_pending
            value["shutting_down"] = self._shutdown.is_set()
            value["automatic_policy_running"] = bool(
                self._policy_thread is not None and self._policy_thread.is_alive())
        value["automatic_hold_seconds"] = round(self.automatic_hold_remaining())
        return value

    def _publish_status(self):
        if self._status_callback is not None:
            try:
                self._status_callback(self.snapshot())
            except Exception:
                pass

    def _transition(self, target, **changes):
        value = self._machine.transition(target, **changes)
        self._publish_status()
        return value

    def _patch(self, **changes):
        value = self._machine.patch(**changes)
        self._publish_status()
        return value

    def _admit(self, operation):
        with self._admission_lock:
            if self._shutdown.is_set():
                return ManagerResult(RESULT_SHUTTING_DOWN, operation,
                                     "Update manager is shutting down")
            if self._active_operation is not None:
                return ManagerResult(RESULT_ALREADY_RUNNING, operation,
                                     f"{self._active_operation} is already running")
            self._active_operation = operation
            try:
                self._commands.put_nowait(operation)
            except queue.Full:
                self._active_operation = None
                return ManagerResult(RESULT_ALREADY_RUNNING, operation,
                                     "Update command queue is busy")
        _emit(self._logger, f"{operation}_queued", f"Update {operation} queued")
        self._policy_wakeup.set()
        self._publish_status()
        return ManagerResult(RESULT_QUEUED, operation, f"Update {operation} queued")

    def check_for_updates(self):
        result = self._admit("check")
        if result.status == RESULT_QUEUED:
            self._last_check_admitted = time.monotonic()
        return result

    def _descriptor(self):
        release = self._machine.snapshot().get("release")
        if not isinstance(release, dict):
            return None
        try:
            return ReleaseDescriptor(**release)
        except (TypeError, ValueError):
            return None

    def _downloaded_asset(self, descriptor):
        record = self._machine.snapshot().get("downloaded_asset")
        if not isinstance(record, dict) or descriptor is None:
            return None
        try:
            asset = DownloadedAsset(**record)
        except (TypeError, ValueError):
            return None
        expected_name = asset_basename(descriptor.version, descriptor.channel)
        expected_path = self.data_dir / "updates" / "downloads" / expected_name
        if (asset.basename != expected_name or asset.version != descriptor.version
                or asset.size != descriptor.installer_size
                or asset.sha256 != descriptor.installer_sha256
                or not _same_path(asset.path, expected_path)):
            return None
        try:
            if not expected_path.is_file() or expected_path.stat().st_size != asset.size:
                return None
        except OSError:
            return None
        return asset

    def _updater_compatible(self, descriptor):
        try:
            return version.parse_semver(self.updater_version) >= version.parse_semver(
                descriptor.minimum_updater_version)
        except ValueError:
            return False

    def download_update(self):
        with self._admission_lock:
            if self._shutdown.is_set():
                return ManagerResult(RESULT_SHUTTING_DOWN, "download",
                                     "Update manager is shutting down")
            if self._active_operation is not None:
                return ManagerResult(RESULT_ALREADY_RUNNING, "download",
                                     f"{self._active_operation} is already running")

        descriptor = self._descriptor()
        state = self._machine.snapshot()["state"]
        if descriptor is None or descriptor.relation != "newer" or state not in {
                UPDATE_AVAILABLE, ERROR, DOWNLOADED}:
            return ManagerResult(RESULT_NOT_AVAILABLE, "download",
                                 "No validated update is available")
        if descriptor.channel != self.channel():
            return ManagerResult(RESULT_NOT_AVAILABLE, "download",
                                 "The update channel changed; check again first",
                                 ERROR_CHANNEL_CHANGED)
        if not self._updater_compatible(descriptor):
            message = (f"Updater {self.updater_version} is older than required "
                       f"{descriptor.minimum_updater_version}")
            self._set_error(ERROR_INCOMPATIBLE_UPDATER, message, "download")
            _emit(self._logger, ERROR_INCOMPATIBLE_UPDATER, message)
            return ManagerResult(RESULT_NOT_AVAILABLE, "download", message,
                                 ERROR_INCOMPATIBLE_UPDATER)
        return self._admit("download")

    def _acquire_reservation(self, automatic):
        try:
            reserved = self._reserve(bool(automatic))
        except Exception as exc:
            return _safe_result(False, f"reservation_error:{type(exc).__name__}")
        if reserved is False:
            return _safe_result(False, "reservation_unavailable")
        with self._admission_lock:
            self._reservation_held = True
        try:
            return _safe_result(self._safety_query())
        except Exception:
            return _safe_result(False)

    def _release_reservation(self):
        with self._admission_lock:
            held = self._reservation_held
            self._reservation_held = False
        if held:
            try:
                self._release()
            except Exception as exc:
                _emit(self._logger, "update_reservation_release_failed", str(exc))
        self._publish_status()

    def install_update(self, automatic=False):
        operation = "install"
        with self._admission_lock:
            if self._shutdown.is_set():
                return ManagerResult(RESULT_SHUTTING_DOWN, operation,
                                     "Update manager is shutting down")
            if self._active_operation is not None or self._install_pending:
                running = self._active_operation or "install"
                return ManagerResult(RESULT_ALREADY_RUNNING, operation,
                                     f"{running} is already running")
            if self._development_mode:
                blocker = {"safe": False, "reason": "development_checkout",
                           "blockers": ["development_checkout"]}
                return ManagerResult(RESULT_BLOCKED, operation,
                                     "Install is disabled in development mode",
                                     ERROR_DEVELOPMENT_MODE, blocker)
            self._active_operation = "install_prepare"

        if self._install_locked():
            # Another installation (manual install, update runner, uninstall)
            # is running. Nothing changes here; the policy tries again later.
            with self._admission_lock:
                self._active_operation = None
            blocker = {"safe": False, "reason": ERROR_INSTALL_BUSY,
                       "blockers": [ERROR_INSTALL_BUSY]}
            return ManagerResult(RESULT_BLOCKED, operation,
                                 "Another FlowShift installation is running",
                                 ERROR_INSTALL_BUSY, blocker)

        descriptor = self._descriptor()
        asset = self._downloaded_asset(descriptor)
        state = self._machine.snapshot()["state"]
        if (state != DOWNLOADED or descriptor is None or asset is None
                or descriptor.channel != self.channel()):
            with self._admission_lock:
                self._active_operation = None
            return ManagerResult(RESULT_NOT_AVAILABLE, operation,
                                 "No currently verified managed asset is ready to install")

        safety = self._acquire_reservation(automatic)
        if not safety["safe"] and not automatic:
            self._release_reservation()
            with self._admission_lock:
                self._active_operation = None
            _emit(self._logger, "install_blocked", f"Update install blocked: {safety['reason']}")
            self._publish_status()
            return ManagerResult(RESULT_BLOCKED, operation,
                                 f"Update install blocked: {safety['reason']}",
                                 ERROR_INSTALL_BLOCKED, safety)

        try:
            if safety["safe"]:
                self._transition(INSTALL_HANDOFF, last_error=None)
            else:
                self._transition(WAITING_FOR_IDLE, last_error=None)
                _emit(self._logger, "install_waiting_for_idle",
                      f"Automatic update waiting for idle: {safety['reason']}")
        except InvalidStateTransition:
            self._release_reservation()
            with self._admission_lock:
                self._active_operation = None
            return ManagerResult(RESULT_NOT_AVAILABLE, operation,
                                 "Update state changed before install admission")

        with self._admission_lock:
            self._active_operation = operation
            self._install_pending = True
            try:
                self._commands.put_nowait(operation)
            except queue.Full:
                self._active_operation = None
                self._install_pending = False
                queue_busy = True
            else:
                queue_busy = False
        if queue_busy:
            self._set_error("install_queue_busy", "Update command queue is busy", operation)
            self._release_reservation()
            return ManagerResult(RESULT_ALREADY_RUNNING, operation, "Update command queue is busy")
        _emit(self._logger, "install_queued", "Update install queued")
        self._policy_wakeup.set()
        self._publish_status()
        message = ("Automatic update is waiting for runtime idle"
                   if not safety["safe"] else "Update install handoff queued")
        return ManagerResult(RESULT_QUEUED, operation, message,
                             blocker=safety if not safety["safe"] else None)

    def _worker_main(self):
        while True:
            try:
                command = self._commands.get(timeout=0.1)
            except queue.Empty:
                if self._shutdown.is_set():
                    break
                continue
            try:
                if command == "check":
                    self._run_check()
                elif command == "download":
                    self._run_download()
                elif command == "install":
                    self._run_install()
            except Exception as exc:
                self._set_error("manager_internal_error",
                                f"Update {command} failed internally: {type(exc).__name__}",
                                command)
                _emit(self._logger, "manager_internal_error", str(exc))
                if command == "install":
                    self._release_reservation()
                    with self._admission_lock:
                        self._install_pending = False
            finally:
                with self._admission_lock:
                    self._active_operation = None
                self._commands.task_done()
                self._policy_wakeup.set()
                self._publish_status()
            if self._shutdown.is_set():
                break

    def _run_check(self):
        now = utc_now()
        channel = self.channel()
        self._transition(
            CHECKING,
            last_error=None,
            checked_channel=channel,
            checked_source=CHANNEL_SOURCES[channel]["source"],
            timestamps={**self._machine.snapshot()["timestamps"], "check_started_at": now},
        )
        _emit(self._logger, "check_started", f"Update check started (channel {channel})")
        if self._shutdown.is_set():
            self._set_error(ERROR_OPERATION_INTERRUPTED, "Update check interrupted by shutdown", "check")
            return
        arguments = {"current_version": self.current_version, "logger": self._logger}
        if self._discovery_takes_channel:
            arguments["channel"] = channel
        elif channel != CHANNEL_STABLE:
            self._set_error("invalid_channel", "Discovery supports only the stable channel", "check")
            return
        if self._discovery_takes_token and self._token_provider is not None:
            arguments["token_provider"] = self._token_provider
        try:
            result = self._discovery(**arguments)
        except Exception as exc:
            self._set_error("discovery_error",
                            f"Update discovery failed: {type(exc).__name__}", "check")
            _emit(self._logger, "check_failed", "Update discovery raised an exception")
            return
        if self._shutdown.is_set():
            self._set_error(ERROR_OPERATION_INTERRUPTED, "Update check interrupted by shutdown", "check")
            return
        if not isinstance(result, UpdateResult):
            self._set_error("invalid_discovery_result", "Discovery returned an invalid result", "check")
            return

        completed = utc_now()
        if result.status != STATUS_ERROR:
            self._network_failures = 0
        timestamps = {**self._machine.snapshot()["timestamps"], "check_completed_at": completed}
        result_record = {
            "status": result.status,
            "error_code": result.error_code,
            "message": result.message,
            "at": completed,
        }
        if (result.status == STATUS_UPDATE_AVAILABLE and result.release is not None
                and result.release.relation == "newer"):
            descriptor = asdict(result.release)
            self._transition(
                UPDATE_AVAILABLE,
                latest_version=result.release.version,
                last_check_at=completed,
                last_successful_check_at=completed,
                release_url=result.release.release_url,
                release_notes=result.release.release_notes,
                release=descriptor,
                downloaded_asset=None,
                last_error=None,
                last_update_result=result_record,
                timestamps=timestamps,
            )
            _emit(self._logger, "check_update_available",
                  f"Update {result.release.version} is available")
            return
        if (result.status in {STATUS_UP_TO_DATE, STATUS_NO_STABLE_RELEASE}
                or (result.release is not None and result.release.relation in {"same", "older"})):
            descriptor = asdict(result.release) if result.release is not None else None
            self._transition(
                UP_TO_DATE,
                latest_version=result.release.version if result.release is not None else None,
                last_check_at=completed,
                last_successful_check_at=completed,
                release_url=result.release.release_url if result.release is not None else None,
                release_notes=result.release.release_notes if result.release is not None else "",
                release=descriptor,
                downloaded_asset=None,
                last_error=None,
                last_update_result=result_record,
                timestamps=timestamps,
            )
            _emit(self._logger, "check_up_to_date", "FlowShift is up to date")
            return
        code = result.error_code or "discovery_error"
        self._set_error(code, result.message or "Update discovery failed", "check",
                        result_record=result_record, timestamps=timestamps,
                        host=getattr(result, "host", None))
        if code in NETWORK_RETRY_CODES:
            self._network_failures += 1
            self._last_check_failed_at = time.monotonic()
            _emit(self._logger, "check_retry_scheduled",
                  f"Update check failed on the network ({code}); FlowShift checks again by itself "
                  f"in {self._network_retry_delay() / 60:.0f} min")
        else:
            self._network_failures = 0
        _emit(self._logger, "check_failed", result.message or code)

    def _run_download(self):
        descriptor = self._descriptor()
        if descriptor is None:
            self._set_error("release_descriptor_missing",
                            "Validated release descriptor is unavailable", "download")
            return
        if not self._updater_compatible(descriptor):
            self._set_error(ERROR_INCOMPATIBLE_UPDATER,
                            "Current updater does not meet the release minimum", "download")
            return
        timestamps = {**self._machine.snapshot()["timestamps"],
                      "download_started_at": utc_now(), "download_completed_at": None}
        self._transition(
            DOWNLOADING,
            downloaded_asset=None,
            download_progress={
                "bytes_downloaded": 0,
                "bytes_total": descriptor.installer_size,
                "percentage": 0.0,
                "bytes_per_second": 0.0,
                "eta_seconds": None,
            },
            last_error=None,
            timestamps=timestamps,
        )
        _emit(self._logger, "download_started", f"Downloading update {descriptor.version}")

        def progress(value):
            self._machine.patch(download_progress=value)

        try:
            asset = download_installer(
                descriptor,
                self.data_dir,
                self.current_version,
                transport=self._download_transport,
                progress_callback=progress,
                should_abort=self._shutdown.is_set,
                logger=self._logger,
                token_provider=self._token_provider,
            )
        except DownloadError as exc:
            self._set_error(exc.code, str(exc), "download", host=getattr(exc, "host", None))
            _emit(self._logger, "download_failed", f"{exc.code}: {exc}")
            return
        if self._shutdown.is_set():
            self._set_error(ERROR_OPERATION_INTERRUPTED,
                            "Installer download interrupted by shutdown", "download")
            return
        completed = utc_now()
        timestamps = {**self._machine.snapshot()["timestamps"],
                      "download_completed_at": completed}
        asset_record = asdict(asset)
        self._transition(
            DOWNLOADED,
            downloaded_asset=asset_record,
            last_error=None,
            last_update_result={
                "status": DOWNLOADED,
                "version": descriptor.version,
                "reused": asset.reused,
                "at": completed,
            },
            timestamps=timestamps,
        )
        _emit(self._logger, "download_completed",
              f"Verified update {descriptor.version} downloaded")

    def _automatic_install_enabled(self):
        getter = self._policy_settings_getter
        if getter is None:
            return True
        try:
            settings = getter()
        except Exception:
            return False
        return (isinstance(settings, dict)
                and settings.get("enabled") is True
                and settings.get("policy") == "install")

    def _run_install(self):
        descriptor = self._descriptor()
        asset = self._downloaded_asset(descriptor)
        if descriptor is None or asset is None or self._handoff is None:
            self._set_error("install_data_invalid",
                            "Verified update handoff data is unavailable", "install")
            self._release_reservation()
            with self._admission_lock:
                self._install_pending = False
            return

        while self._machine.snapshot()["state"] == WAITING_FOR_IDLE:
            if self._shutdown.is_set():
                self._set_error(ERROR_OPERATION_INTERRUPTED,
                                "Update install interrupted by shutdown", "install")
                self._release_reservation()
                with self._admission_lock:
                    self._install_pending = False
                return
            if not self._automatic_install_enabled():
                self._transition(DOWNLOADED, last_error=None)
                self._release_reservation()
                with self._admission_lock:
                    self._install_pending = False
                _emit(self._logger, "install_wait_cancelled", "Automatic updates were disabled")
                return
            try:
                safety = _safe_result(self._safety_query())
            except Exception:
                safety = _safe_result(False)
            if safety["safe"]:
                self._transition(INSTALL_HANDOFF, last_error=None)
                break
            _emit(self._logger, "install_waiting_for_idle",
                  f"Automatic update still waiting for idle: {safety['reason']}")
            if self._shutdown.wait(self._install_retry_interval):
                continue

        if self._shutdown.is_set():
            self._set_error(ERROR_OPERATION_INTERRUPTED,
                            "Update install interrupted by shutdown", "install")
            self._release_reservation()
            with self._admission_lock:
                self._install_pending = False
            return
        _emit(self._logger, "install_handoff_started",
              f"Handing update {descriptor.version} to external updater")
        try:
            self._handoff(descriptor, asset)
        except Exception as exc:
            code = getattr(exc, "code", "handoff_failed")
            self._set_error(code, str(exc) or "External updater handoff failed", "install")
            self._release_reservation()
            with self._admission_lock:
                self._install_pending = False
            _emit(self._logger, "install_handoff_failed", f"{code}: {exc}")
            return

        self._transition(INSTALLING, last_error=None)
        self._history.record(
            "install_started", version=descriptor.version, from_version=self.current_version,
            source=(update_history.SOURCE_FORGEJO if descriptor.channel == CHANNEL_DEVELOPMENT
                    else update_history.SOURCE_GITHUB))
        _emit(self._logger, "external_updater_started",
              f"External updater acknowledged update {descriptor.version}")
        try:
            self._shutdown_callback()
        except Exception as exc:
            _emit(self._logger, "runtime_shutdown_request_failed", str(exc))

    def _set_error(self, code, message, operation, result_record=None, timestamps=None, host=None):
        occurred_at = utc_now()
        error = {"code": code, "message": message, "operation": operation, "at": occurred_at}
        if isinstance(host, str) and host:
            # Which address failed (api.github.com, github.com, the GitHub
            # file host or Forgejo): shown with the error and sent to the
            # other PC with the update state.
            error["host"] = host[:253]
        changes = {
            "last_error": error,
            "last_update_result": result_record or {
                "status": ERROR,
                "error_code": code,
                "message": message,
                "operation": operation,
                "at": occurred_at,
            },
        }
        if operation == "check":
            changes["last_check_at"] = occurred_at
        if timestamps is not None:
            changes["timestamps"] = timestamps
        try:
            self._transition(ERROR, **changes)
        except InvalidStateTransition:
            self._patch(**changes)

    def _resolve_finished_install(self):
        """The runtime stopped for an install and now runs its target version.

        The external updater starts the new version for its health check and
        writes ``last_update_result.json`` only after that check, so the new
        process finds the "installing" state of the old one and, at most, the
        result of an earlier run. Running the target version is the success:
        ``up_to_date`` instead of "interrupted" (BOOK-Viktor 28.11. 18:31,
        ``state=error`` after a successful update). Returns True when it did.
        """
        snapshot = self._machine.snapshot()
        error = snapshot.get("last_error")
        if not (snapshot.get("state") == ERROR and isinstance(error, dict)
                and error.get("code") == "interrupted_operation"
                and error.get("operation") in _INSTALL_OPERATIONS):
            return False
        asset = snapshot.get("downloaded_asset")
        targets = {snapshot.get("latest_version"),
                   asset.get("version") if isinstance(asset, dict) else None}
        if self.current_version not in targets:
            return False
        notices = [item for item in snapshot.get("recovery_notices", [])
                   if not (isinstance(item, dict) and item.get("code") == "interrupted_operation")]
        self._machine.transition(
            UP_TO_DATE,
            latest_version=self.current_version,
            downloaded_asset=None,
            last_error=None,
            recovery_notices=notices,
        )
        _emit(self._logger, "install_finished",
              f"Update to {self.current_version} installed; this is the new version "
              "(the updater writes its result after its health check)")
        return True

    def _watch_external_result(self, timeout=RESULT_WATCH_SECONDS, interval=RESULT_WATCH_INTERVAL):
        """Read ``last_update_result.json`` again once the updater wrote it."""
        path = self.data_dir / "updates" / "last_update_result.json"

        def stamp():
            try:
                return path.stat().st_mtime_ns
            except OSError:
                return None

        first = stamp()

        def watch():
            deadline = time.monotonic() + timeout
            while not self._shutdown.wait(interval):
                if stamp() != first:
                    self._ingest_external_result()
                    self._publish_status()
                    return
                if time.monotonic() >= deadline:
                    return

        thread = threading.Thread(target=watch, name="FlowShiftUpdateResultWatch", daemon=True)
        thread.start()
        return thread

    def _ingest_external_result(self):
        path = self.data_dir / "updates" / "last_update_result.json"
        try:
            if not path.is_file():
                return
            with path.open("r", encoding="utf-8") as stream:
                value = json.load(stream)
            if not isinstance(value, dict) or type(value.get("schema_version")) is not int \
                    or value.get("schema_version") != 1:
                raise ValueError("invalid result schema")
            for key in ("from_version", "to_version", "started_at", "finished_at"):
                if not isinstance(value.get(key), str) or not value[key]:
                    raise ValueError(f"invalid result field: {key}")
            if value.get("result") not in EXTERNAL_RESULT_STATUSES:
                raise ValueError("invalid update result")
            if value.get("error") is not None and not isinstance(value.get("error"), str):
                raise ValueError("invalid result error")
            if set(value) - {"schema_version", "from_version", "to_version", "started_at",
                             "finished_at", "result", "error"}:
                raise ValueError("unexpected result field")
            if value["result"] == "success":
                if (value["to_version"] != self.current_version
                        and value["from_version"] != self.current_version):
                    # A record of an earlier run (BOOK-Viktor 28.11. 18:31: the
                    # updater starts the new version for its health check before
                    # it writes the result of this run). Not an error.
                    self._machine.patch(last_update_result=value)
                elif value["to_version"] == self.current_version:
                    try:
                        self._machine.transition(
                            UP_TO_DATE,
                            latest_version=self.current_version,
                            downloaded_asset=None,
                            download_progress={
                                "bytes_downloaded": 0,
                                "bytes_total": None,
                                "percentage": 0.0,
                                "bytes_per_second": 0.0,
                                "eta_seconds": None,
                            },
                            release=None,
                            last_error=None,
                            last_update_result=value,
                        )
                    except InvalidStateTransition:
                        self._machine.patch(last_update_result=value)
                else:
                    self._machine.transition(
                        ERROR,
                        last_error={
                            "code": "external_result_version_mismatch",
                            "message": "Successful update result does not match the running version",
                            "operation": "startup_recovery",
                            "at": utc_now(),
                        },
                        last_update_result=value,
                    )
            else:
                changes = {"last_update_result": value}
                last_error = self._machine.snapshot().get("last_error")
                if (isinstance(last_error, dict)
                        and last_error.get("code") == "interrupted_operation"
                        and last_error.get("operation") in _INSTALL_OPERATIONS):
                    # The runtime stopped for the update and the updater
                    # restarted it after a failure: report that failure instead
                    # of a generic "operation did not complete".
                    changes["last_error"] = {
                        "code": "update_install_failed",
                        "message": (f"Installing {value['to_version']} did not succeed; "
                                    f"{value['from_version']} keeps running"),
                        "operation": "install",
                        "cause": classify_install_failure(value.get("error")),
                        "at": value["finished_at"],
                    }
                    changes["recovery_notices"] = [
                        item for item in self._machine.snapshot().get("recovery_notices", [])
                        if not (isinstance(item, dict)
                                and item.get("code") == "interrupted_operation")]
                self._machine.patch(**changes)
            _emit(self._logger, "external_update_result_loaded",
                  f"Loaded external update result: {value['result']}")
        except (OSError, UnicodeError, ValueError, json.JSONDecodeError) as exc:
            snapshot = self._machine.snapshot()
            notices = list(snapshot.get("recovery_notices", []))
            notices.append({
                "code": "invalid_external_update_result",
                "message": f"External update result was ignored: {type(exc).__name__}",
                "path": str(path),
                "detected_at": utc_now(),
            })
            self._machine.patch(recovery_notices=notices)
            _emit(self._logger, "external_update_result_invalid", str(exc))

    def start_automatic_updates(self, settings_getter, readiness_predicate,
                                startup_delay=5.0, poll_interval=5.0,
                                startup_wait=None):
        """Start the single nonblocking automatic-policy scheduler."""
        if not callable(settings_getter) or not callable(readiness_predicate):
            raise TypeError("automatic update settings and readiness callbacks are required")
        with self._admission_lock:
            if self._shutdown.is_set():
                return False
            if self._policy_thread is not None:
                return False
            self._policy_settings_getter = settings_getter
            delay = min(10.0, max(2.0, float(startup_delay)))
            interval = min(3600.0, max(0.05, float(poll_interval)))
            self._policy_thread = threading.Thread(
                target=self._policy_main,
                args=(readiness_predicate, delay, interval, startup_wait),
                name="FlowShiftUpdatePolicy",
                daemon=True,
            )
            self._policy_thread.start()
        _emit(self._logger, "automatic_updates_scheduled",
              f"Automatic update policy scheduled after {delay:.1f}s")
        self._publish_status()
        return True

    def _install_locked(self):
        try:
            return bool(self._install_lock_check())
        except Exception:
            return False

    def automatic_hold_remaining(self):
        """Seconds the automatic policy still waits after a manual install."""
        until = self._automatic_hold_until
        if until is None:
            return 0.0
        return max(0.0, until - time.monotonic())

    def _policy_settings(self):
        try:
            value = self._policy_settings_getter()
        except Exception:
            return {}
        return value if isinstance(value, dict) else {}

    def _policy_main(self, readiness_predicate, startup_delay, poll_interval, startup_wait):
        while not self._shutdown.is_set():
            try:
                if readiness_predicate():
                    break
            except Exception:
                pass
            self._policy_wakeup.wait(poll_interval)
            self._policy_wakeup.clear()
        if startup_wait is None:
            if self._shutdown.wait(startup_delay):
                return
        else:
            try:
                if startup_wait(self._shutdown, startup_delay):
                    return
            except Exception as exc:
                _emit(self._logger, "automatic_startup_wait_failed", str(exc))
                return

        hold = self.automatic_hold_remaining()
        if hold > 0:
            _emit(self._logger, "automatic_updates_held",
                  f"Automatic updates wait {hold / 60:.0f} min after the manual installation")
            if self._shutdown.wait(hold):
                return

        self._policy_started_at = time.monotonic()
        settings = self._policy_settings()
        if settings.get("enabled") is True and settings.get("check_on_start") is True:
            self.check_for_updates()

        while not self._shutdown.is_set():
            settings = self._policy_settings()
            if settings.get("enabled") is True:
                policy = settings.get("policy", "notify")
                snapshot = self.snapshot()
                if snapshot.get("active_operation") is None:
                    if self._periodic_check_due(snapshot):
                        self.check_for_updates()
                    elif snapshot.get("state") == UPDATE_AVAILABLE and policy in {"download", "install"}:
                        self.download_update()
                    elif (snapshot.get("state") == DOWNLOADED and policy == "install"
                          and snapshot.get("can_install") is True
                          and not snapshot.get("automatic_install_held")):
                        self.install_update(automatic=True)
            self._policy_wakeup.wait(poll_interval)
            self._policy_wakeup.clear()

    def _last_install(self):
        """Outcome of the last external update run in plain fields for the WebGUI.

        ``cause`` names what went wrong (see classify_install_failure); the raw
        updater error with its local paths stays in update.log.
        """
        value = self._external_result()
        if value is None:
            return None
        result = value["result"]
        return {
            "from_version": value["from_version"],
            "to_version": value["to_version"],
            "result": result,
            "finished_at": value["finished_at"],
            "installed": value["to_version"] == self.current_version,
            "cause": None if result == "success" else classify_install_failure(value.get("error")),
        }

    def _external_result(self):
        path = self.data_dir / "updates" / "last_update_result.json"
        try:
            with path.open("r", encoding="utf-8") as stream:
                value = json.load(stream)
        except (OSError, UnicodeError, ValueError):
            return None
        if (not isinstance(value, dict) or value.get("result") not in EXTERNAL_RESULT_STATUSES
                or not all(isinstance(value.get(key), str) and value[key]
                           for key in ("from_version", "to_version", "finished_at"))
                or (value.get("error") is not None and not isinstance(value.get("error"), str))):
            return None
        return value

    def _failed_install_version(self):
        """Target version of the last external update that did not succeed.

        The automatic policy does not hand the same version over again (the
        development channel re-checks every 15 minutes and would otherwise stop
        and roll back FlowShift in a loop); a click on Install still can.
        """
        value = self._external_result()
        if value is not None and value["result"] != "success":
            return value["to_version"]
        return None

    def _network_retry_delay(self):
        delays = self._network_retry_delays
        return delays[min(max(self._network_failures, 1), len(delays)) - 1]

    def network_retry_remaining(self):
        """Seconds until the automatic re-check after a network failure, else None."""
        if self._network_failures <= 0 or self._last_check_failed_at is None:
            return None
        return max(0, round(self._last_check_failed_at + self._network_retry_delay() - time.monotonic()))

    def _periodic_check_due(self, snapshot):
        """Re-check after a channel switch and on both channels every interval.

        Development: every 15 minutes. Stable: every few hours, counted from
        the last check or, without one (check on start off), from the start of
        the automatic policy, so switching "Check on start" off still means no
        check right at start.
        """
        if snapshot.get("state") not in _PERIODIC_CHECK_STATES:
            return False
        channel = snapshot.get("channel")
        checked = snapshot.get("checked_channel")
        if checked is not None and checked != channel:
            return True
        last = self._last_check_admitted
        error = snapshot.get("last_error")
        if (snapshot.get("state") == ERROR and self._network_failures > 0
                and self._last_check_failed_at is not None and isinstance(error, dict)
                and error.get("operation") == "check" and error.get("code") in NETWORK_RETRY_CODES
                and time.monotonic() - self._last_check_failed_at >= self._network_retry_delay()):
            return True
        if channel == CHANNEL_DEVELOPMENT:
            return last is None or time.monotonic() - last >= self._development_check_interval
        if last is None:
            last = self._policy_started_at
        return last is not None and time.monotonic() - last >= self._stable_check_interval

    def wait_for_quiescence(self, timeout=5.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._admission_lock:
                if self._active_operation is None:
                    return True
            time.sleep(0.005)
        return False

    def shutdown(self, timeout=5.0):
        timeout = max(0.0, float(timeout))
        deadline = time.monotonic() + timeout
        self._shutdown.set()
        self._policy_wakeup.set()
        _emit(self._logger, "update_manager_shutdown", "Update manager shutdown requested")
        policy = self._policy_thread
        if policy is not None and threading.current_thread() is not policy:
            policy.join(max(0.0, deadline - time.monotonic()))
        if threading.current_thread() is not self._worker:
            self._worker.join(max(0.0, deadline - time.monotonic()))
        self._publish_status()
        return (not self._worker.is_alive()
                and (policy is None or not policy.is_alive()))
