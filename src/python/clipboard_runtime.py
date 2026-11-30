"""FlowShift clipboard runtime manager (Layer 2: sync + transfer orchestration).

Wires the tested foundation (clipboard_model / clipboard_store /
clipboard_protocol) into a working per-profile sync that runs over the existing
framed peer link. It is deliberately transport-agnostic: it never touches sockets
directly — the runtime passes a ``send_fn(identity, msg)`` callback and routes
incoming ``clipboard_*`` messages to ``handle(identity, msg)``. That keeps this
module pure enough to unit-test two managers against each other in memory
(``test_clipboard_sync.py``) with no Windows APIs and no network.

Responsibilities:
  * one ClipboardStore per peer/profile identity (lazy)
  * capture a local clipboard text/blob item into the relevant store(s)
  * on profile activation: send our manifest so the peer pulls what it lacks
  * on manifest: diff, request only-missing (auto) / mark large ones manual
  * on request: stream the requested items as chunked transfers
  * on transfer: reassemble (resume/hash-verified) and store, marking available
"""
from __future__ import annotations

import copy
from collections import deque
import os
import tempfile
import threading
import time
import uuid

import uuid as _uuid
import clipboard_model as cbm
import clipboard_events as cbe
import clipboard_protocol as cbp
import clipboard_files as cf
import clipboard_flow_control_v2 as cfc2
import clipboard_materialize_v2 as cmat
import clipboard_manifest_v2 as cman2
import clipboard_preflight_v2 as cpf2
import clipboard_resume_v2 as cres2
import clipboard_streaming_v2 as cstr2
import clipboard_transfer_control_v2 as cctl2
import clipboard_transport_v2 as ctv2
import clipboard_sources as csrc
import clipboard_image as ci
import clipboard_html as chm
import clipboard_preview as cpv
import clipboard_transfer as ctt
from clipboard_store import ClipboardStore, profile_dir_name


_MAX_COMPLETED_RECEIPTS = 256
_COMPLETED_RECEIPT_TTL_SECONDS = 5 * 60
_STREAM_V2_PREFLIGHT_LIFETIME_SECONDS = 15 * 60
_UPDATE_DEFER_LOG_INTERVAL_SECONDS = 30.0
_STREAM_V2_MAINTENANCE_INTERVAL_SECONDS = 1.0
_STREAM_V2_LOG_INTERVAL_SECONDS = 5.0
_STREAM_V2_LOG_KEYS_MAX = 256
# A cancelled transfer is remembered this long after its session is dropped,
# so a late offer or resume_request for it is refused instead of opening a
# fresh stage nobody feeds (it held the peer's next transfer until its
# preflight timeout).
_STREAM_V2_ENDED_TTL_SECONDS = 600.0
_STREAM_V2_ENDED_MAX = 512

# History sync on connect (Viktor 30.11.: right after switching over, dozens of
# history items went out at once, the clipboard sends timed out and were tried
# again and again, and input lagged until forwarding ended). The receiving PC
# asks for what it lacks (hash diff) in small portions, one portion at a time,
# waits while someone controls a PC or the preview runs, and tries an item at
# most SYNC_MAX_ATTEMPTS times with a growing pause.
SYNC_PORTION_ITEMS = 4
SYNC_PORTION_BYTES = 2 * 1024 * 1024
SYNC_MAX_ATTEMPTS = 3
SYNC_RETRY_BASE_S = 5.0
SYNC_RETRY_MAX_S = 300.0
SYNC_GIVE_UP_S = 30 * 60.0        # a given-up item is asked for again after this
SYNC_PORTION_TIMEOUT_S = 30.0     # plus SYNC_PORTION_TIMEOUT_S per MiB; not counted while paused
SYNC_TICK_S = 0.5
SYNC_ATTEMPTS_MAX_KEYS = 4096

# Update idle gate (Phase 3, section 23). Stage states that own uncommitted
# transfer work and must block an update install.
STREAM_V2_BUSY_STATES = frozenset((
    "preflight", "accepted", "sending_manifest", "receiving", "transferring",
    "verifying", "finalizing", "resuming",
))
# Stage states whose journal is complete on disk; an update may proceed.
STREAM_V2_IDLE_STATES = frozenset(("paused", "waiting_reconnect"))
STREAM_V2_TERMINAL_STATES = frozenset(("completed", "cancelled", "purged", "failed", "rejected"))
# Outgoing journal states a restarted sender may re-offer with T_RESUME_REQUEST.
STREAM_V2_OUTGOING_RESUMABLE_STATES = frozenset((
    "accepted", "sending_manifest", "transferring", "paused", "waiting_reconnect",
    "finalizing",
))
UPDATE_IDLE_POLICY = "paused_and_waiting_reconnect_allow_update"


class ClipboardManager:
    def __init__(self, store_root, device_id, send_fn, settings_fn, log_fn=None,
                 open_channel_fn=None, busy_fn=None):
        self.store_root = store_root
        self.device_id = device_id
        self.send_fn = send_fn            # send_fn(identity, msg)
        self.settings_fn = settings_fn    # -> clipboard settings dict
        # busy_fn() -> why the history sync waits now ("control", "preview") or "".
        self.busy_fn = busy_fn
        # open_channel_fn(identity, channel_hello, timeout) -> connected socket
        # that already passed the JSON channel-ack barrier (stream_v2 data link).
        self.open_channel_fn = open_channel_fn
        self.log = log_fn or (lambda level, msg: None)
        self._stores = {}
        self._lock = threading.Lock()
        self._assemblers = {}             # transfer_id -> {identity, meta, asm}
        self._remote_meta = {}            # identity -> {item_id -> manifest item}
        self._remote_current = {}         # identity -> current remote item_id
        self._remote_revision = {}        # identity -> latest accepted manifest revision
        self._seen_announcements = {}     # identity -> bounded announcement IDs
        self._pending_announcements = {}  # identity -> bounded sent announcement IDs
        self._providers = {}              # device_id -> {state, last_seen_at, identity, item_count}
        self._announcement_apply_lock = threading.Lock()
        self._jobs = {}                   # transfer_id -> TransferJob
        self._jobs_by_item = {}           # item_id -> latest transfer_id
        self._temp_cleanup_done = False
        self._accepting_work = True
        self._update_maintenance = False
        self._shutting_down = False
        self._shutdown_complete = False
        self._active_local_operations = 0
        self._activity_changed = threading.Condition(self._lock)
        self.stats = {"sent_items": 0, "received_items": 0, "failed": 0,
                      "announcements_sent": 0, "announcements_received": 0,
                      "announcement_acks": 0, "announcement_failures": 0}
        self._write_suppressor = cbe.ClipboardWriteSuppressor()
        self._windows_write_lock = threading.Lock()
        self._provider_enabled = True
        self._pending_preflight = {}       # request_id -> threading.Event
        self._pending_preflight_result = {}  # request_id -> preflight response
        self._preflight_approved = set()   # (identity, item_id) tuples approved via handshake
        self._pending_final_acks = {}      # transfer_id -> receiver finalization waiter
        self._completion_send_lock = threading.RLock()
        self._completed_receipts = {}      # transfer_id -> peer/item/payload receipt
        self._deleted_receive_items = set()  # (identity, item_id) commit tombstones
        self._stream_v2_sessions = {}      # transfer_id -> {identity, stage, direction, last_state}
        self._stream_v2_cancelled = {}     # transfer_id -> (identity, monotonic) after the drop
        self._stream_v2_journal_store = None
        self._stream_v2_last_maintenance = None
        self._stream_v2_log_times = {}     # rate-limit key -> last monotonic log time
        self._stream_v2_nonces = ctv2.ChannelNonceRegistry()
        self._stream_v2_flow = None        # lazy FlowControlCoordinator for outgoing sessions
        self._peer_strategies = {}         # identity -> negotiated clipboard transfer strategy
        self._last_update_defer_log = None
        self.last_stream_v2_preflight = None
        self._transfer_queue = ctt.TransferQueue(
            max_parallel=self._settings().get("clipboard_transfer_max_parallel", 1),
            retry_delay_ms=self._settings().get("clipboard_transfer_retry_delay_ms", 500),
            log_fn=self.log,
        )
        # History sync (Viktor 30.11.): items a peer asked for with "auto_sync"
        # are sent on their own lane, so a paused background item never holds
        # up a paste; receiving side see _sync_pump.
        self._sync_send_queue = ctt.TransferQueue(max_parallel=1, maxsize=64, log_fn=self.log)
        self._sync_send_items = set()      # (identity, item_id) on the sync lane
        self._sync = {}                    # identity -> backlog of the running history sync
        self._sync_attempts = {}           # (identity, item_id) -> {"count", "next_at"}
        self._sync_thread = None
        self._sync_wake = threading.Event()
        self._cleanup_temp_roots()

    def _begin_local_operation(self):
        with self._lock:
            if not self._accepting_work or self._update_maintenance:
                return False
            self._active_local_operations += 1
            return True

    def _begin_incoming_operation(self, msg):
        if not isinstance(msg, dict):
            return False
        with self._lock:
            if not self._accepting_work:
                return False
            if self._update_maintenance:
                message_type = msg.get("type")
                transfer_id = msg.get("transfer_id")
                continuation = (message_type in {cbp.T_CHUNK, cbp.T_COMPLETE}
                                and (transfer_id in self._assemblers
                                     or (message_type == cbp.T_COMPLETE
                                         and transfer_id in self._completed_receipts)))
                if not continuation:
                    return False
            self._active_local_operations += 1
            return True

    def _end_local_operation(self):
        with self._lock:
            self._active_local_operations = max(0, self._active_local_operations - 1)
            if self._shutting_down and self._active_local_operations == 0:
                self._completed_receipts.clear()
            self._activity_changed.notify_all()

    def set_update_maintenance(self, enabled):
        """Atomically stop or resume admission without cancelling existing work."""
        with self._lock:
            if enabled:
                self._update_maintenance = True
            elif not self._shutting_down:
                self._update_maintenance = False
            return self._update_maintenance

    # ── stores ──────────────────────────────────────────────────────
    def store(self, identity):
        with self._lock:
            st = self._stores.get(identity)
            if st is None:
                st = ClipboardStore(self.store_root, profile_dir_name(identity))
                self._stores[identity] = st
                for snapshot in st.transfer_sessions_snapshot().values():
                    try:
                        self._restore_session_job_locked(st, snapshot)
                    except (TypeError, ValueError):
                        continue
                try:
                    max_age = self._temp_cleanup_max_age_hours()
                    st.cleanup_temp(max_age)
                    st.cleanup_leases(max_age)
                except Exception:
                    pass
            return st

    def _temp_cleanup_max_age_hours(self):
        settings = self._settings()
        value = settings.get("clipboard_temp_cleanup_max_age_hours")
        if value is None:
            value = settings.get("temp_cleanup_max_age_hours", 24)
        try:
            return int(value)
        except (TypeError, ValueError):
            return 24

    def _restore_session_job_locked(self, st, snapshot):
        session = ctt.TransferSession.from_snapshot(snapshot)
        status_by_state = {
            ctt.TransferSessionState.completed: ctt.TransferStatus.completed,
            ctt.TransferSessionState.cancelled: ctt.TransferStatus.cancelled,
            ctt.TransferSessionState.failed: ctt.TransferStatus.failed,
            ctt.TransferSessionState.paused: ctt.TransferStatus.paused,
            ctt.TransferSessionState.waiting_reconnect: ctt.TransferStatus.retrying,
            ctt.TransferSessionState.created: ctt.TransferStatus.pending,
        }
        job = ctt.make_transfer_job(
            session.transfer_id, st.profile_id, session.item_id, session.direction,
            cbm.KIND_BINARY, "", session.logical_bytes,
            status=status_by_state.get(session.state, ctt.TransferStatus.running),
        )
        transferred = session.logical_bytes - session.remaining_bytes
        if session.direction in ("receive", "incoming"):
            job.received_bytes = transferred
        else:
            job.sent_bytes = transferred
        job.retry_count = session.retry_count
        job.error = (session.error or {}).get("message")
        job.session = session
        job.session_persist = st.save_transfer_session
        self._jobs[job.transfer_id] = job
        self._jobs_by_item[job.item_id] = job.transfer_id
        self._bound_jobs_locked()

    def _cleanup_temp_roots(self):
        if self._temp_cleanup_done:
            return
        max_age = self._temp_cleanup_max_age_hours()
        try:
            incoming = os.path.join(self.store_root, "temp", "incoming")
            csrc.cleanup_temp_tree(incoming, max_age_hours=max_age)
        except Exception:
            pass
        self._temp_cleanup_done = True

    def _settings(self):
        s = self.settings_fn() or {}
        # Accept either an already-normalised dict or a raw clipboard block.
        if isinstance(s, dict) and "history_max_items" in s and "enabled" in s:
            return s
        return cbm.clipboard_settings({"clipboard": s})

    def enabled(self):
        return bool(self._settings().get("enabled"))

    def _enforce(self):
        s = self._settings()
        return (int(s["history_max_items"]), int(float(s["history_max_total_gb"]) * 1e9))

    def _hard_item_bytes(self):
        return int(float(self._settings().get("max_item_gb", 50.0)) * 1e9)

    def _capture_cancelled(self):
        with self._lock:
            return self._shutting_down

    def _with_local_provider(self, item):
        it = copy.deepcopy(item)
        providers = [provider for provider in it.get("providers", [])
                     if provider.get("device_id") != self.device_id]
        if self.device_id:
            payload = it.get("payload") or {}
            state = "available" if self._provider_enabled else "unavailable"
            provider = {"device_id": self.device_id, "state": state,
                        "last_seen_at": time.time()}
            if payload.get("sha256"):
                provider["payload_sha256"] = payload["sha256"]
            if payload.get("size") is not None:
                provider["payload_size"] = payload["size"]
            providers.append(provider)
        it["providers"] = providers
        return cbm.version_item(it)

    def _update_provider_state(self, device_id, state, identity=None):
        with self._lock:
            entry = self._providers.setdefault(device_id, {
                "state": state, "last_seen_at": time.time(),
                "identity": identity, "item_count": 0,
            })
            if state == "available":
                entry["last_seen_at"] = time.time()
                entry["state"] = state
                if identity is not None:
                    entry["identity"] = identity
            elif state == "unconfirmed":
                entry["state"] = "unconfirmed"
                entry["last_seen_at"] = time.time()
                if identity is not None:
                    entry["identity"] = identity
            elif state == "offline":
                entry["state"] = "offline"
                entry["last_seen_at"] = time.time()
            elif state == "stale":
                if entry.get("state") not in ("invalid",):
                    entry["state"] = "stale"
                    entry["last_seen_at"] = time.time()
            elif state == "invalid":
                entry["state"] = "invalid"
                entry["last_seen_at"] = time.time()

    def provider_registry(self):
        with self._lock:
            return {d: dict(e) for d, e in self._providers.items()}

    def on_peer_connected(self, device_id, identity):
        """Peer reconnected — set unconfirmed until manifest confirms availability.

        Outgoing V2 sessions waiting for this peer retry their resume request;
        durable outgoing journals without a live session (sender restart) are
        restored and re-offered.
        """
        self._update_provider_state(device_id, "unconfirmed", identity=identity)
        with self._lock:
            waiting = [record["stage"] for record in self._stream_v2_sessions.values()
                       if record.get("direction") == "outgoing"
                       and record.get("identity") == identity]
        for session in waiting:
            try:
                session.on_peer_connected()
            except Exception:
                pass
        try:
            self.resume_outgoing_stream_v2(identity)
        except Exception as exc:  # defensive: a peer link must never fail on resume scans
            self.log("WARN", f"stream_v2 outgoing resume failed peer={device_id}: "
                             f"{type(exc).__name__}")
        try:
            self.log("INFO", self.history_sync_connect_line(identity))
        except Exception as exc:  # diagnosis only
            self.log("DEBUG", f"clipboard history sync note failed: {exc}")

    def on_peer_disconnected(self, device_id):
        self._update_provider_state(device_id, "offline")
        identity = f"device:{device_id}"
        with self._lock:
            self._peer_strategies.pop(identity, None)
            # The link is gone, so are the requested transfers; the next
            # manifest builds the backlog again (attempt counts stay).
            dropped = self._sync.pop(identity, None)
        if dropped and (dropped["order"] or dropped["outstanding"]):
            self.log("INFO", f"clipboard history sync with {identity} stopped: link closed, "
                             f"{len(dropped['order'])} item(s) still pending")

    # ── history sync on connect: paced, in the background ───────────
    def _sync_enabled(self):
        s = self._settings()
        return bool(s.get("enabled", True)) and bool(s.get("sync_on_activate", True)) \
            and not bool(s.get("manual_only", False))

    def _sync_busy(self):
        if self.busy_fn is None:
            return ""
        try:
            return str(self.busy_fn() or "")
        except Exception:
            return ""

    def history_sync_connect_line(self, identity):
        """One diagnosis line per link: history sync on/off, history size, what is pending."""
        st = self.store(identity)
        items = st.list_items()
        with self._lock:
            entry = self._sync.get(identity)
            pending = list(entry["order"]) if entry else []
            sizes = dict(entry["sizes"]) if entry else {}
        return (f"clipboard history sync with {identity}: "
                f"{'on' if self._sync_enabled() else 'off'}, history {len(items)} item(s) "
                f"{sum(int(it.get('size', 0) or 0) for it in items)} bytes, "
                f"pending {len(pending)} item(s) {sum(sizes.get(i, 0) for i in pending)} bytes")

    def _sync_enqueue(self, identity, profile_id, item_sizes):
        """Take the items a manifest showed missing into the backlog of ``identity``."""
        now = time.monotonic()
        with self._lock:
            entry = self._sync.get(identity)
            if entry is None:
                entry = {"profile_id": profile_id, "order": [], "sizes": {},
                         "outstanding": {}, "paused": "", "received": 0,
                         "given_up": 0, "started_at": time.time(), "last_step": now}
                self._sync[identity] = entry
            entry["profile_id"] = profile_id
            added = 0
            for iid, size in item_sizes:
                if iid in entry["sizes"]:
                    continue
                entry["order"].append(iid)
                entry["sizes"][iid] = max(0, int(size or 0))
                added += 1
        if added:
            self._sync_start_thread()
        return added

    def _sync_start_thread(self):
        with self._lock:
            if self._shutting_down:
                return
            if self._sync_thread is not None and self._sync_thread.is_alive():
                self._sync_wake.set()
                return
            self._sync_thread = threading.Thread(target=self._sync_loop,
                                                 name="clipboard-history-sync", daemon=True)
            self._sync_thread.start()

    def _sync_loop(self):
        while True:
            try:
                self.sync_pump()
            except Exception as exc:  # the sync must never take anything else down
                self.log("WARN", f"clipboard history sync step failed: {exc!r}")
            with self._lock:
                if self._shutting_down or not self._sync:
                    self._sync_thread = None
                    return
            self._sync_wake.wait(SYNC_TICK_S)
            self._sync_wake.clear()

    def sync_pump(self, now=None):
        """One step for every peer with a backlog (also called right after a transfer ends)."""
        with self._lock:
            identities = list(self._sync)
        if not identities:
            return
        busy = self._sync_busy()
        for identity in identities:
            self._sync_step(identity, busy, time.monotonic() if now is None else now)

    def _sync_note_failure_locked(self, identity, entry, iid, now, why):
        key = (identity, iid)
        attempt = self._sync_attempts.setdefault(key, {"count": 0, "next_at": 0.0})
        attempt["count"] += 1
        if attempt["count"] >= SYNC_MAX_ATTEMPTS:
            attempt["next_at"] = now + SYNC_GIVE_UP_S
            if iid in entry["sizes"]:
                entry["order"] = [i for i in entry["order"] if i != iid]
                entry["sizes"].pop(iid, None)
                entry["given_up"] += 1
            return (f"clipboard history sync with {identity}: gave up {iid} after "
                    f"{attempt['count']} attempt(s) ({why}); paste fetches it when needed")
        delay = min(SYNC_RETRY_MAX_S, SYNC_RETRY_BASE_S * (2 ** (attempt["count"] - 1)))
        attempt["next_at"] = now + delay
        if len(self._sync_attempts) > SYNC_ATTEMPTS_MAX_KEYS:
            for old in list(self._sync_attempts)[:len(self._sync_attempts) - SYNC_ATTEMPTS_MAX_KEYS]:
                self._sync_attempts.pop(old, None)
        return (f"clipboard history sync with {identity}: {iid} failed ({why}), "
                f"attempt {attempt['count']}/{SYNC_MAX_ATTEMPTS}, next try in {delay:g} s")

    def _sync_step(self, identity, busy, now):
        st = self.store(identity)
        notes = []
        with self._lock:
            entry = self._sync.get(identity)
            if entry is None:
                return
            elapsed = max(0.0, now - entry["last_step"])
            entry["last_step"] = now
            # 1) Settle the portion on its way.
            for iid in list(entry["outstanding"]):
                item = st.get_item(iid)
                job = self._jobs.get(self._jobs_by_item.get(iid)) if iid in self._jobs_by_item else None
                if item is None or item.get("available"):
                    entry["outstanding"].pop(iid, None)
                    if iid in entry["sizes"]:
                        entry["order"] = [i for i in entry["order"] if i != iid]
                        entry["sizes"].pop(iid, None)
                    if item is not None:
                        entry["received"] += 1
                        self._sync_attempts.pop((identity, iid), None)
                    continue
                # Failed only if a transfer started after the request (not an old one).
                failed = (job is not None and job.direction in ("receive", "incoming")
                          and job.status == ctt.TransferStatus.failed
                          and job.transfer_id != entry["outstanding"][iid]["job_before"])
                # Files come as stream_v2: once its incoming stage was seen and is
                # gone or ended, the item is settled (cancelled: not tried again).
                out = entry["outstanding"][iid]
                stages = [str(getattr(rec["stage"], "state", "") or "")
                          for rec in self._stream_v2_sessions.values()
                          if rec.get("direction") == "incoming"
                          and getattr(rec["stage"], "item_id", None) == iid]
                live = [s for s in stages if s not in STREAM_V2_TERMINAL_STATES]
                if live:
                    out["seen_v2"] = True
                elif out.get("seen_v2") and not failed:
                    entry["outstanding"].pop(iid, None)
                    if "failed" in stages:
                        notes.append(self._sync_note_failure_locked(
                            identity, entry, iid, now, "file transfer failed"))
                    else:
                        entry["order"] = [i for i in entry["order"] if i != iid]
                        entry["sizes"].pop(iid, None)
                        notes.append(f"clipboard history sync with {identity}: {iid} "
                                     "file transfer ended (cancelled), not asked for again")
                    continue
                if not busy:
                    out["budget"] -= elapsed
                if failed or out["budget"] <= 0:
                    entry["outstanding"].pop(iid, None)
                    notes.append(self._sync_note_failure_locked(
                        identity, entry, iid, now, job.error if failed else "no answer in time"))
            # 2) Pause while input or the preview needs the line.
            if busy != entry["paused"]:
                notes.append(f"clipboard history sync with {identity} "
                             + (f"paused ({busy}), {len(entry['order'])} item(s) pending" if busy
                                else f"goes on, {len(entry['order'])} item(s) pending"))
                entry["paused"] = busy
            if busy or entry["outstanding"]:
                portion = []
            elif not entry["order"]:
                portion = None
            else:
                portion, budget = [], 0
                for iid in entry["order"]:
                    attempt = self._sync_attempts.get((identity, iid))
                    if attempt and attempt["next_at"] > now:
                        continue
                    size = entry["sizes"].get(iid, 0)
                    if portion and (len(portion) >= SYNC_PORTION_ITEMS
                                    or budget + size > SYNC_PORTION_BYTES):
                        break
                    portion.append(iid)
                    budget += size
                for iid in portion:
                    size_mib = entry["sizes"].get(iid, 0) / (1024.0 * 1024.0)
                    entry["outstanding"][iid] = {
                        "job_before": self._jobs_by_item.get(iid),
                        "budget": SYNC_PORTION_TIMEOUT_S * (1.0 + size_mib)}
            if portion is None:
                self._sync.pop(identity, None)
                notes.append(f"clipboard history sync with {identity} done: "
                             f"{entry['received']} received, {entry['given_up']} given up")
            profile_id = entry["profile_id"]
        for note in notes:
            self.log("INFO", note)
        if not portion:
            return
        try:
            self.send_fn(identity, cbp.build_request_items(profile_id, portion, True, "auto_sync"))
        except Exception as exc:
            # A failed request never breaks the link or the control: try later.
            with self._lock:
                entry = self._sync.get(identity)
                lines = []
                if entry is not None:
                    for iid in portion:
                        entry["outstanding"].pop(iid, None)
                        lines.append(self._sync_note_failure_locked(
                            identity, entry, iid, now, f"request not sent: {exc}"))
            for line in lines:
                self.log("INFO", line)
            return
        self.log("DEBUG", f"clipboard history sync with {identity}: asked for {len(portion)} "
                          f"item(s), {len(entry['order']) - len(portion)} more pending")

    def history_sync_snapshot(self):
        """Per peer: pending items and bytes, paused why, received/given up (WebGUI)."""
        with self._lock:
            out = {}
            for identity, entry in self._sync.items():
                out[identity] = {
                    "pending_items": len(entry["order"]),
                    "pending_bytes": sum(entry["sizes"].get(i, 0) for i in entry["order"]),
                    "in_progress": len(entry["outstanding"]),
                    "paused": entry["paused"],
                    "received": entry["received"],
                    "given_up": entry["given_up"],
                    "started_at": entry["started_at"],
                }
        return {"enabled": self._sync_enabled(), "running": bool(out),
                "pending_items": sum(v["pending_items"] for v in out.values()),
                "pending_bytes": sum(v["pending_bytes"] for v in out.values()),
                "paused": next((v["paused"] for v in out.values() if v["paused"]), ""),
                "peers": out}

    # ── clipboard transfer strategy negotiated per live peer link ─────
    def set_peer_transfer_strategy(self, identity, strategy):
        """Record the strategy selected by the peer link capability negotiation."""
        strategy = (cbm.STRATEGY_STREAM_V2 if strategy == cbm.STRATEGY_STREAM_V2
                    else ctt.LEGACY_ZIP_V1_STRATEGY)
        with self._lock:
            self._peer_strategies[str(identity)] = strategy
        return strategy

    def peer_transfer_strategy(self, identity):
        """Effective strategy for ``identity``: V2 only when negotiated and not forced legacy."""
        with self._lock:
            negotiated = self._peer_strategies.get(str(identity), ctt.LEGACY_ZIP_V1_STRATEGY)
        if negotiated == cbm.STRATEGY_STREAM_V2 and (
                self.open_channel_fn is None or self._stream_v2_force_legacy()):
            return ctt.LEGACY_ZIP_V1_STRATEGY
        return negotiated

    def _stream_v2_force_legacy(self):
        return bool(self._settings().get("clipboard_transfer_v2_force_legacy"))

    def _stream_v2_eligible(self, identity, item):
        """A locally captured file item can be sent as ``stream_v2`` to this peer."""
        if not isinstance(item, dict) or self.peer_transfer_strategy(identity) != cbm.STRATEGY_STREAM_V2:
            return False
        if item.get("kind") not in (cbm.KIND_FILE, cbm.KIND_FILE_BATCH):
            return False
        if (item.get("payload") or {}).get("encoding") == "object_manifest_v2":
            return False
        if not isinstance(item.get("batch_manifest"), dict) or not item.get("files"):
            return False
        return cf.local_sources_available(item)

    def _register_remote_providers(self, identity, item):
        for provider in item.get("providers", []):
            if not isinstance(provider, dict):
                continue
            did = provider.get("device_id")
            if not did:
                continue
            remote_state = provider.get("state", "unconfirmed")
            valid_states = ("available", "unconfirmed", "offline", "stale", "invalid")
            if remote_state not in valid_states:
                remote_state = "unconfirmed"
            self._update_provider_state(did, remote_state, identity=identity)
            with self._lock:
                entry = self._providers[did]
                entry["item_count"] += 1

    def _announce_capture(self, identity, item):
        # The local history ("This PC") is not a peer: nothing is ever sent to it.
        if not self.device_id or identity == cbm.LOCAL_CLIPBOARD_IDENTITY:
            return False
        st = self.store(identity)
        publication = next((candidate for candidate in st.build_manifest(self.device_id)["items"]
                            if candidate.get("item_id") == item.get("item_id")), None)
        if publication is None:
            return False
        message = cbp.build_announcement(
            uuid.uuid4().hex, st.profile_id, self.device_id, st.revision,
            st.current_item_id, publication)
        with self._lock:
            pending = self._pending_announcements.setdefault(identity, deque(maxlen=256))
            pending.append(message["announcement_id"])
        try:
            self.send_fn(identity, message)
        except Exception as exc:
            with self._lock:
                try:
                    pending.remove(message["announcement_id"])
                except ValueError:
                    pass
            self.stats["announcement_failures"] += 1
            self.log("WARN", f"clipboard announcement failed -> {identity}: {exc}")
            return False
        self.stats["announcements_sent"] += 1
        return True

    @staticmethod
    def _utf8_size_within_limit(text, limit):
        total = 0
        for offset in range(0, len(text), 4096):
            total += len(text[offset:offset + 4096].encode("utf-8"))
            if total > limit:
                return False
        return True

    def _transfer_settings(self):
        s = self._settings()
        return {
            "max_parallel": int(s.get("clipboard_transfer_max_parallel", 1) or 1),
            "max_retries": int(s.get("clipboard_transfer_max_retries",
                                       s.get("max_retries", 5)) or 5),
            "retry_delay_ms": int(s.get("clipboard_transfer_retry_delay_ms", 500) or 500),
            "max_kib_per_sec": int(s.get("clipboard_max_transfer_kib_per_sec", 0) or 0),
            "ram_zip_limit_bytes": int(s.get("clipboard_ram_zip_limit_mb", 256) or 256) * 1024 * 1024,
            "disk_assembler_threshold_bytes": int(
                s.get("clipboard_disk_assembler_threshold_mb", 32) or 32) * 1024 * 1024,
            "temp_cleanup_max_age_hours": int(s.get("clipboard_temp_cleanup_max_age_hours", 24) or 24),
            "final_ack_timeout_ms": int(
                s.get("clipboard_transfer_final_ack_timeout_ms", 30000) or 30000),
            "final_ack_retry_interval_ms": max(1, int(
                s.get("clipboard_transfer_final_ack_retry_interval_ms", 1000) or 1000)),
            "final_ack_retry_count": max(0, min(100, int(
                s.get("clipboard_transfer_final_ack_retry_count", 5) or 0))),
        }

    @staticmethod
    def _error_code_for_exception(exc):
        msg = str(exc).lower()
        if "speicherplatz" in msg or "no space" in msg or "disk full" in msg:
            return cbp.ERR_DISK_FULL
        return cbp.ERR_ABORTED

    def _source_for_item(self, identity, item):
        st = self.store(identity)
        object_path = st.get_object_path_for_item(item.get("item_id"))
        if object_path:
            return csrc.FileTransferSource(object_path, item_id=item.get("item_id", ""),
                                           display_name=item.get("display_name", ""))

        if item.get("kind") in (cbm.KIND_FILE, cbm.KIND_FILE_BATCH):
            s = self._transfer_settings()
            estimate = int(item.get("size", 0) or 0)
            if estimate > s["ram_zip_limit_bytes"]:
                space = ctt.check_disk_space(st.temp_dir, estimate)
                if not space.get("ok"):
                    raise OSError("Nicht genug Speicherplatz")
                disk_free = space.get("free_bytes", 0)
            else:
                disk_free = None
            return cf.build_bundle_source(item, st.temp_dir, s["ram_zip_limit_bytes"],
                                          disk_free_bytes=disk_free)

        data = st.get_data(item.get("item_id"))
        if data is None:
            return None
        return csrc.BytesTransferSource(data, item_id=item.get("item_id", ""),
                                        display_name=item.get("display_name", ""))

    def _start_transfer_queue(self):
        # Recreate with current settings if needed (tests can swap settings_fn).
        s = self._transfer_settings()
        self._transfer_queue = ctt.TransferQueue(
            max_parallel=s["max_parallel"],
            retry_delay_ms=s["retry_delay_ms"],
            log_fn=self.log,
        )

    def _register_job(self, job):
        with self._lock:
            self._jobs[job.transfer_id] = job
            self._jobs_by_item[job.item_id] = job.transfer_id
            self._bound_jobs_locked()
        ctt._persist_job_session(job, force=True)
        return job

    def _bound_jobs_locked(self, maximum=256):
        if len(self._jobs) <= maximum:
            return
        ordered = sorted(self._jobs.values(), key=lambda job: float(job.updated_at or 0))
        for job in ordered[:len(self._jobs) - maximum]:
            self._jobs.pop(job.transfer_id, None)
            if self._jobs_by_item.get(job.item_id) == job.transfer_id:
                self._jobs_by_item.pop(job.item_id, None)

    def _job_for_item(self, item_id):
        with self._lock:
            transfer_id = self._jobs_by_item.get(item_id)
            return self._jobs.get(transfer_id) if transfer_id else None

    def _make_job_from_item(self, identity, item, direction, status=None, error=None,
                            manual_required=False, transfer_id=None, chunk_count=0,
                            total_bytes=None):
        s = self._transfer_settings()
        job = ctt.make_transfer_job(
            transfer_id=transfer_id or uuid.uuid4().hex,
            profile_id=profile_dir_name(identity),
            item_id=item.get("item_id", ""),
            direction=direction,
            kind=item.get("kind", cbm.KIND_BINARY),
            display_name=item.get("display_name", ""),
            total_bytes=(int(item.get("size", 0) or 0) if total_bytes is None
                         else int(total_bytes)),
            chunk_count=chunk_count,
            max_retries=s["max_retries"],
            manual_required=manual_required,
            status=status,
        )
        manifest = item.get("batch_manifest") if isinstance(item.get("batch_manifest"), dict) else {}
        digest = manifest.get("manifest_digest") or item.get("sha256")
        session = ctt.TransferSession(
            transfer_id=job.transfer_id,
            direction=direction,
            item_id=job.item_id,
            item_revision=cbm.item_revision(item),
            profile=job.profile_id,
            peer_identity=str(identity),
            provider=(self.device_id if direction == "send" else str(identity)),
            strategy=ctt.LEGACY_ZIP_V1_STRATEGY,
            manifest_digest=digest,
            logical_bytes=job.total_bytes,
            file_count=int(item.get("file_count", 0) or 0),
        )
        job.session = session
        job.session_persist = self.store(identity).save_transfer_session
        job.session_log = self.log
        if error:
            job.error = str(error)
        registered = self._register_job(job)
        ctt.update_progress(registered, status=registered.status, error=error)
        return registered

    def _write_placeholder_status(self, item, status, error=None):
        md = dict(item.get("metadata", {}) or {})
        md["transfer_status"] = status
        if error:
            md["transfer_error"] = str(error)
        elif "transfer_error" in md:
            md.pop("transfer_error", None)
        item["metadata"] = md
        return item

    def _receive_preflight(self, identity, item, allow_manual=True):
        st = self.store(identity)
        payload = item.get("payload") or {}
        encoding = payload.get("encoding", "raw")
        payload_size = int(item.get("size", 0) or 0)
        logical_size = int(item.get("total_file_size", 0) or 0)
        file_count = int(item.get("file_count", 0) or 0)
        known_transfer_size = payload.get("size")
        content_sha = item.get("sha256", "")
        already_cached = 0
        if content_sha and (st.has_committed_object(content_sha)
                            or self._job_for_item(item.get("item_id"))):
            if known_transfer_size is not None:
                already_cached = int(known_transfer_size)
            else:
                already_cached = payload_size
        materialized = 0
        lease = st.get_lease(item.get("item_id", ""))
        if lease and lease.get("state") == cbm.LEASE_ACTIVE:
            materialized = logical_size or payload_size
        hard = self._hard_item_bytes()
        auto_limit = int(self._settings().get("max_auto_transfer_mb", 100)) * 1024 * 1024
        space = ctt.check_disk_space(st.dir, payload_size)
        free = int(space.get("free_bytes", 0))
        return cbm.compute_transfer_preflight(
            payload_size=payload_size,
            free_bytes=free,
            encoding=encoding,
            known_transfer_size=known_transfer_size,
            logical_size=logical_size,
            file_count=file_count,
            already_cached_bytes=already_cached,
            materialized_size=materialized,
            hard_item_bytes=hard,
            auto_limit_bytes=auto_limit,
            allow_manual=allow_manual,
        )

    # ── stream V2 preflight and receiver session preparation ────────
    def stream_v2_journal_store(self):
        """Lazy shared resume-journal store below the clipboard root."""
        with self._lock:
            if self._stream_v2_journal_store is None:
                self._stream_v2_journal_store = cres2.ResumeJournalStore(
                    os.path.join(self.store_root, "journals"))
            return self._stream_v2_journal_store

    def preflight_stream_v2_receive(self, identity, manifest, *, transfer_id,
                                    incoming_journal=None, allow_manual=True,
                                    lifetime_seconds=_STREAM_V2_PREFLIGHT_LIFETIME_SECONDS):
        """Strategy-aware receive preflight for one ``stream_v2`` manifest.

        Reads free space of the profile store root, applies the hard/auto size
        limits, credits durable resume bytes only from ``incoming_journal`` and
        counts the full remaining payload (also when the received cache is
        disabled). Returns the dict of :func:`clipboard_model.compute_stream_v2_preflight`
        extended with ``acceptance`` (an :class:`AcceptedPreflight` when ``ok``),
        which :class:`IncomingTransferStage` requires before any payload chunk.
        """
        st = self.store(identity)
        cache_enabled = self._cache_enabled()
        try:
            manifest = cman2.validate_manifest(manifest)
        except cman2.ManifestValidationError:
            return self._record_stream_v2_preflight({
                "ok": False, "allowed": False, "strategy": cbm.STRATEGY_STREAM_V2,
                "reason": "invalid_size_metadata", "acceptance": None,
                "cache_enabled": cache_enabled})
        free = int(ctt.check_disk_space(st.dir, 0).get("free_bytes", 0))
        hard = self._hard_item_bytes()
        auto_limit = int(self._settings().get("max_auto_transfer_mb", 100)) * 1024 * 1024
        materialization = 0
        lease = st.get_lease(manifest.get("item_id", ""))
        if lease and lease.get("state") == cbm.LEASE_ACTIVE:
            materialization = int(manifest["total_size"])
        try:
            estimate = cpf2.estimate_stream_v2(
                manifest, free_bytes=free, incoming_journal=incoming_journal,
                materialization_bytes=materialization, hard_item_bytes=hard,
                auto_limit_bytes=auto_limit, allow_manual=bool(allow_manual))
        except cpf2.PreflightV2Error as exc:
            return self._record_stream_v2_preflight({
                "ok": False, "allowed": False, "strategy": cbm.STRATEGY_STREAM_V2,
                "reason": exc.code, "acceptance": None, "free_bytes": free,
                "cache_enabled": cache_enabled})
        result = cbm.compute_stream_v2_preflight(
            int(manifest["total_size"]), free,
            resume_bytes=estimate.durable_resume_bytes,
            journal_present=incoming_journal is not None,
            cache_enabled=cache_enabled,
            metadata_overhead_bytes=(estimate.journal_overhead_bytes
                                     + estimate.manifest_overhead_bytes),
            materialization_bytes=materialization,
            hard_item_bytes=hard, auto_limit_bytes=auto_limit,
            allow_manual=bool(allow_manual))
        # Both computations share one formula; never accept if either rejects.
        if result["ok"] and not estimate.allowed:
            result.update(ok=False, allowed=False, reason=estimate.reason)
        result["acceptance"] = None
        if result["ok"]:
            now = time.monotonic()
            try:
                result["acceptance"] = cpf2.accept_preflight(
                    transfer_id, manifest, estimate, now=now,
                    expires_at=now + max(1.0, float(lifetime_seconds)))
            except cpf2.PreflightV2Error as exc:
                result.update(ok=False, allowed=False, reason=exc.code)
        return self._record_stream_v2_preflight(result)

    def _record_stream_v2_preflight(self, result):
        summary = {key: value for key, value in result.items() if key != "acceptance"}
        with self._lock:
            self.last_stream_v2_preflight = summary
        if not result.get("ok"):
            self.log("INFO", f"stream_v2 preflight rejected reason={result.get('reason')} "
                             f"required={result.get('required_bytes')} "
                             f"free={result.get('free_bytes')}")
        return result

    def prepare_stream_v2_receive(self, identity, manifest, *, transfer_id, peer_id,
                                  provider_id, allow_manual=True, resume=False,
                                  checkpoint_policy=None):
        """Preflight, then create or reopen the receiver stage for a V2 transfer.

        This is the receiver session preparation the V2 transport calls before
        it forwards payload frames. No stage exists, hence no chunk can be
        accepted, unless preflight returned ``ok``. Returns
        ``(preflight_result, stage_or_None)``; the stage is registered for the
        update idle gate until it reaches a terminal state.
        """
        if not self._begin_local_operation():
            return ({"ok": False, "allowed": False, "strategy": cbm.STRATEGY_STREAM_V2,
                     "reason": "shutting_down", "acceptance": None}, None)
        try:
            st = self.store(identity)
            journal_store = self.stream_v2_journal_store()
            journal = None
            if resume:
                try:
                    journal = journal_store.load("incoming", transfer_id)
                except cres2.ResumeJournalError:
                    journal = None
            result = self.preflight_stream_v2_receive(
                identity, manifest, transfer_id=transfer_id,
                incoming_journal=journal, allow_manual=allow_manual)
            if not result["ok"]:
                return result, None
            common = dict(journal_store=journal_store, peer_id=peer_id,
                          profile_id=st.profile_id, provider_id=provider_id,
                          checkpoint_policy=checkpoint_policy,
                          accepted_preflight=result["acceptance"],
                          timeouts=self.stream_v2_timeouts())
            incoming_root = st.object_store_v2.incoming_root
            try:
                if journal is not None:
                    stage = cstr2.IncomingTransferStage.reopen(
                        incoming_root, transfer_id, manifest, **common)
                else:
                    stage = cstr2.IncomingTransferStage.create(
                        incoming_root, transfer_id, manifest, **common)
            except cstr2.StreamV2Error as exc:
                result = dict(result, ok=False, allowed=False, reason=exc.code,
                              acceptance=None)
                return self._record_stream_v2_preflight(result), None
            self.register_stream_v2_session(stage.transfer_id, stage, identity=identity)
            self._log_stream_v2(
                f"stream_v2 {'resume' if journal is not None else 'start'} "
                f"transfer={stage.transfer_id} item={manifest.get('item_id')} "
                f"files={sum(1 for e in manifest['entries'] if e['type'] == 'file')} "
                f"bytes={manifest['total_size']} resume_bytes={stage.resume_bytes}")
            return result, stage
        finally:
            self._end_local_operation()

    def stream_v2_timeouts(self):
        """Finite V2 timeouts (section 21) from the clipboard settings block."""
        return cctl2.TransferTimeouts.from_settings(self._settings())

    def _log_stream_v2(self, message, *, key=None, level="INFO",
                       interval=_STREAM_V2_LOG_INTERVAL_SECONDS):
        """Structured, rate-limited lifecycle log (section 24); never paths or content.

        Without ``key`` the message is logged once per call (lifecycle
        boundaries are rare). With ``key`` repeated events of the same kind are
        limited to one entry per ``interval`` seconds.
        """
        if key is not None:
            now = time.monotonic()
            with self._lock:
                last = self._stream_v2_log_times.get(key)
                if last is not None and now - last < interval:
                    return False
                if len(self._stream_v2_log_times) >= _STREAM_V2_LOG_KEYS_MAX:
                    self._stream_v2_log_times.clear()
                self._stream_v2_log_times[key] = now
        self.log(level, message)
        return True

    def register_stream_v2_session(self, transfer_id, stage, identity=None, direction="incoming"):
        """Track a live V2 stage so the update idle gate can observe its state."""
        with self._lock:
            self._stream_v2_sessions[str(transfer_id)] = {
                "identity": identity, "stage": stage, "direction": direction,
                "last_state": str(getattr(stage, "state", "") or "")}
            if direction == "incoming":
                # History sync: this item is on its way as stream_v2 (see _sync_step).
                item_id = getattr(stage, "item_id", None)
                for entry in self._sync.values():
                    if item_id in entry["outstanding"]:
                        entry["outstanding"][item_id]["seen_v2"] = True

    def unregister_stream_v2_session(self, transfer_id):
        with self._lock:
            return self._drop_stream_v2_session_locked(str(transfer_id))

    def _drop_stream_v2_session_locked(self, transfer_id):
        """Remove a session; a cancelled one is remembered (``_stream_v2_was_cancelled``)."""
        record = self._stream_v2_sessions.pop(transfer_id, None)
        if record is None:
            return False
        if getattr(record["stage"], "cancel_reason", None):
            now = time.monotonic()
            ended = self._stream_v2_cancelled
            for tid, (_identity, at) in list(ended.items()):
                if now - at > _STREAM_V2_ENDED_TTL_SECONDS:
                    del ended[tid]
            while len(ended) >= _STREAM_V2_ENDED_MAX:
                del ended[next(iter(ended))]
            ended[transfer_id] = (record.get("identity"), now)
        return True

    def _stream_v2_was_cancelled(self, transfer_id, identity):
        with self._lock:
            entry = self._stream_v2_cancelled.get(str(transfer_id))
        return (entry is not None and entry[0] == identity
                and time.monotonic() - entry[1] <= _STREAM_V2_ENDED_TTL_SECONDS)

    def _stream_v2_record(self, transfer_id):
        with self._lock:
            return self._stream_v2_sessions.get(str(transfer_id))

    def cancel_stream_v2_session(self, transfer_id, reason="user", *, now=None):
        """Cancel a registered V2 session in any phase (section 21).

        The stage closes its handles, releases buffers and marks its journal
        ``cancelled``; partials stay until :meth:`acknowledge_stream_v2_cancel`
        or the final-ack timeout in :meth:`run_stream_v2_maintenance` purges
        them. A cancelled session no longer counts as busy.
        """
        record = self._stream_v2_record(transfer_id)
        if record is None:
            return {"ok": False, "transfer_id": str(transfer_id), "reason": "unknown_transfer"}
        stage = record["stage"]
        before = str(getattr(stage, "state", "") or "")
        try:
            performed = stage.cancel(reason, now=now)
        except cstr2.StreamV2Error as exc:
            self._log_stream_v2(
                f"stream_v2 cancel failed transfer={stage.transfer_id} code={exc.code}",
                level="WARN")
            return {"ok": False, "transfer_id": stage.transfer_id, "reason": exc.code,
                    "state": stage.state}
        journal = getattr(stage, "journal", None)
        if performed:
            self._log_stream_v2(
                f"stream_v2 cancel transfer={stage.transfer_id} reason={reason} "
                f"from={before} state={stage.state} bytes_done={stage.bytes_done}")
        with self._lock:
            record["last_state"] = str(stage.state)
        return {"ok": bool(performed), "transfer_id": stage.transfer_id,
                "state": stage.state,
                "journal_state": None if journal is None else journal.state,
                "reason": reason}

    def acknowledge_stream_v2_cancel(self, transfer_id):
        """Peer acknowledged the cancel: purge partials and journal, drop the session."""
        record = self._stream_v2_record(transfer_id)
        if record is None:
            return False
        stage = record["stage"]
        st = self.store(record["identity"]) if record.get("identity") else None
        try:
            done = stage.acknowledge_cancel(
                object_store=None if st is None else st.object_store_v2)
        except cstr2.StreamV2Error as exc:
            self._log_stream_v2(
                f"stream_v2 cancel cleanup failed transfer={stage.transfer_id} code={exc.code}",
                level="WARN")
            return False
        if done:
            self._log_stream_v2(f"stream_v2 cleanup transfer={stage.transfer_id} "
                                f"cause=cancel_ack state={stage.state}")
            self.unregister_stream_v2_session(stage.transfer_id)
        return bool(done)

    def publish_stream_v2_session(self, transfer_id, provisional_item, *, make_current=None):
        """Publish a finalized V2 stage honouring the received-cache setting.

        With the received cache disabled the item is published without a cache
        entry; its objects then live only until the lease-bound materialization
        (:meth:`materialize_files_result`) retires them. ``make_current``
        defaults to the legacy rule: the item becomes current when the peer
        reported it as its current item.
        """
        record = self._stream_v2_record(transfer_id)
        if record is None:
            raise cstr2.StreamV2Error("publication_incomplete", "unknown stream_v2 session")
        stage = record["stage"]
        identity = record["identity"]
        st = self.store(identity)
        cache_enabled = self._cache_enabled()
        if make_current is None:
            with self._lock:
                make_current = (provisional_item.get("item_id")
                                == self._remote_current.get(identity))
        item, evicted = stage.publish(st, provisional_item, record_cache=cache_enabled,
                                      make_current=bool(make_current), enforce=self._enforce())
        self.stats["received_items"] += 1
        self._log_stream_v2(
            f"stream_v2 finalization transfer={stage.transfer_id} item={item.get('item_id')} "
            f"bytes={stage.bytes_done} cache={'enabled' if cache_enabled else 'lease_only'}")
        if cache_enabled:
            try:
                self._evict_cache_if_needed(identity)
            except Exception as exc:
                self.log("WARN", f"clipboard cache eviction failed: {exc}")
        self.unregister_stream_v2_session(stage.transfer_id)
        return item, evicted

    # ── stream V2 productive transport: sender sessions ───────────────
    def _stream_v2_flow_coordinator(self):
        with self._lock:
            if self._stream_v2_flow is None:
                timeouts = cctl2.TransferTimeouts.from_settings(self._settings())
                self._stream_v2_flow = cfc2.FlowControlCoordinator(cfc2.FlowControlLimits(
                    window_ack_timeout_seconds=timeouts.window_ack))
            return self._stream_v2_flow

    def _stream_v2_limits(self):
        return self._stream_v2_flow_coordinator().limits

    def _outgoing_stream_v2_for_item(self, identity, item_id):
        with self._lock:
            for record in self._stream_v2_sessions.values():
                session = record["stage"]
                if (record.get("direction") == "outgoing" and record.get("identity") == identity
                        and getattr(session, "item_id", None) == item_id
                        and session.state not in STREAM_V2_TERMINAL_STATES):
                    return session
        return None

    def start_stream_v2_send(self, identity, item_id):
        """Start (or reuse) the outgoing ``stream_v2`` session for a requested file item.

        The session thread performs offer -> accept -> channel -> manifest ->
        windowed payload -> complete -> complete_ack with finite deadlines and
        registers itself so :meth:`stream_v2_status` and the update idle gate
        observe it. Returns the session or None when not eligible.
        """
        if not self._begin_local_operation():
            return None
        try:
            st = self.store(identity)
            item = st.get_item(item_id)
            if not item or not self._stream_v2_eligible(identity, item):
                return None
            existing = self._outgoing_stream_v2_for_item(identity, item_id)
            if existing is not None:
                return existing
            transfer_id = uuid.uuid4().hex
            session = ctv2.OutgoingTransferSession(
                self, identity, item, transfer_id=transfer_id,
                journal_store=self.stream_v2_journal_store(), profile_id=st.profile_id,
                timeouts=self.stream_v2_timeouts(), open_channel_fn=self.open_channel_fn,
                flow_coordinator=self._stream_v2_flow_coordinator(),
                chunk_size=self._stream_v2_limits().chunk_size)
            self.register_stream_v2_session(transfer_id, session, identity=identity,
                                            direction="outgoing")
            self._log_stream_v2(
                f"stream_v2 strategy=stream_v2 direction=outgoing transfer={transfer_id} "
                f"item={item_id} files={item.get('file_count')} bytes={item.get('size')}")
            session.start()
            return session
        finally:
            self._end_local_operation()

    def _on_outgoing_stream_v2_completed(self, session):
        self.stats["sent_items"] += 1

    def resume_outgoing_stream_v2(self, identity):
        """Re-offer durable outgoing ``stream_v2`` journals to a reconnected peer.

        Sender-restart resume (phase 3, section 17): every resumable outgoing
        journal for ``identity`` whose store item still exists with the same
        manifest digest is restored as an :class:`OutgoingTransferSession`
        that sends ``T_RESUME_REQUEST``. Terminal leftovers (``completed``,
        ``cancelled``, ``failed``, ``purging``) are purged; journals whose
        source item vanished or changed are purged as well (the receiver keeps
        its partials until its own timeouts fire). Returns the list of started
        sessions.
        """
        identity = str(identity)
        peer_id = ctv2.peer_device_id(identity)
        if not peer_id or not self.device_id:
            return []
        if not self._begin_local_operation():
            return []
        started = []
        try:
            store = self.stream_v2_journal_store()
            try:
                journals = [journal for journal in store.inventory().outgoing
                            if journal.peer_id == peer_id]
            except cres2.ResumeJournalError as exc:
                self._log_stream_v2(
                    f"stream_v2 outgoing journal scan failed peer={peer_id} code={exc.code}",
                    key=f"resume-scan:{peer_id}", level="WARN")
                return []
            if not journals:
                return []
            st = self.store(identity)
            provider_id = f"device:{self.device_id}"
            for journal in journals:
                transfer_id = journal.transfer_id
                if self._stream_v2_record(transfer_id) is not None:
                    continue
                if journal.state not in STREAM_V2_OUTGOING_RESUMABLE_STATES:
                    self._purge_outgoing_journal(store, transfer_id,
                                                 f"terminal_state:{journal.state}")
                    continue
                if journal.profile_id != st.profile_id or journal.provider_id != provider_id:
                    self._purge_outgoing_journal(store, transfer_id, "identity_mismatch",
                                                 notify_identity=identity)
                    continue
                if self.peer_transfer_strategy(identity) != cbm.STRATEGY_STREAM_V2:
                    self._log_stream_v2(
                        f"stream_v2 outgoing resume deferred transfer={transfer_id} "
                        f"item={journal.item_id} reason=legacy_strategy",
                        key=f"resume-legacy:{transfer_id}")
                    continue
                item = st.get_item(journal.item_id)
                digest = ((item or {}).get("batch_manifest") or {}).get("manifest_digest")
                if (not item or digest != journal.manifest_digest
                        or not item.get("files") or not cf.local_sources_available(item)):
                    self._purge_outgoing_journal(
                        store, transfer_id,
                        "source_missing" if not item else "source_changed",
                        notify_identity=identity)
                    continue
                try:
                    session = ctv2.OutgoingTransferSession.restore(
                        self, identity, item, journal,
                        journal_store=store, profile_id=st.profile_id,
                        timeouts=self.stream_v2_timeouts(), open_channel_fn=self.open_channel_fn,
                        flow_coordinator=self._stream_v2_flow_coordinator(),
                        chunk_size=self._stream_v2_limits().chunk_size)
                except (cres2.ResumeJournalError, cman2.ManifestValidationError) as exc:
                    self._purge_outgoing_journal(store, transfer_id,
                                                 getattr(exc, "code", type(exc).__name__))
                    continue
                self.register_stream_v2_session(transfer_id, session, identity=identity,
                                                direction="outgoing")
                self._log_stream_v2(
                    f"stream_v2 strategy=stream_v2 direction=outgoing transfer={transfer_id} "
                    f"item={journal.item_id} resume=True restart=True "
                    f"files={journal.file_count} bytes={journal.total_size}")
                session.start()
                started.append(session)
            return started
        finally:
            self._end_local_operation()

    def _purge_outgoing_journal(self, store, transfer_id, cause, *, notify_identity=None):
        """Drop an outgoing journal that can no longer be resumed (never partial data).

        With ``notify_identity`` the peer receives ``T_CANCEL`` so it can drop
        its partials right away instead of waiting for its reconnect timeout.
        """
        try:
            store.purge("outgoing", transfer_id)
        except cres2.ResumeJournalError as exc:
            self._log_stream_v2(
                f"stream_v2 outgoing journal purge failed transfer={transfer_id} code={exc.code}",
                level="WARN")
            return False
        self._log_stream_v2(
            f"stream_v2 cleanup transfer={transfer_id} cause={cause} direction=outgoing "
            f"state=purged")
        if notify_identity is not None:
            try:
                self.send_fn(notify_identity, ctv2.build_cancel(transfer_id, cause))
            except Exception as exc:
                self._log_stream_v2(
                    f"stream_v2 cancel notify failed transfer={transfer_id} "
                    f"error={type(exc).__name__}", level="WARN")
        return True

    # ── stream V2 productive transport: control-link routing ─────────
    def _on_stream_v2_control(self, identity, msg):
        msg_type = msg.get("type")
        if msg_type in (ctv2.T_OFFER, ctv2.T_RESUME_REQUEST):
            parsed = ctv2.parse_offer(msg, msg_type)
            if parsed is None:
                self.log("WARN", f"rejected malformed stream_v2 offer from {identity}")
                return
            self._on_stream_v2_offer(identity, parsed, resume=msg_type == ctv2.T_RESUME_REQUEST)
            return
        if msg_type in (ctv2.T_ACCEPT, ctv2.T_RESUME_RESPONSE):
            parsed = ctv2.parse_accept(msg, msg_type)
            if parsed is None:
                self.log("WARN", f"rejected malformed stream_v2 accept from {identity}")
                return
            session = self._stream_v2_outgoing(identity, parsed["transfer_id"])
            if session is not None:
                session.on_accept(parsed)
            return
        if msg_type == ctv2.T_REJECT:
            parsed = ctv2.parse_reject(msg)
            if parsed is None:
                return
            session = self._stream_v2_outgoing(identity, parsed["transfer_id"])
            if session is not None:
                session.on_reject(parsed)
            return
        if msg_type == ctv2.T_CANCEL:
            parsed = ctv2.parse_cancel(msg)
            if parsed is None:
                return
            record = self._stream_v2_record(parsed["transfer_id"])
            if record is None or record.get("identity") != identity:
                # Unknown session: drop an orphaned incoming journal left by a
                # receiver restart, then acknowledge so the peer can purge too.
                if record is None:
                    self._purge_orphan_incoming_stream_v2(
                        identity, parsed["transfer_id"], f"peer:{parsed['reason']}")
                self.send_fn(identity, ctv2.build_cancel_ack(parsed["transfer_id"]))
                return
            session = record["stage"]
            before = str(getattr(session, "state", "") or "")
            if isinstance(session, ctv2.OutgoingTransferSession):
                if not session.on_peer_cancel(parsed):
                    # Already terminal (e.g. rejected after a resume race or
                    # cancelled concurrently): the peer still needs the ACK to
                    # purge its partials, and we keep nothing worth protecting.
                    self.send_fn(identity, ctv2.build_cancel_ack(parsed["transfer_id"]))
                    self.acknowledge_stream_v2_cancel(parsed["transfer_id"])
            elif isinstance(session, ctv2.ReceiverSession):
                session.cancel_from_peer(parsed["reason"])
                self.acknowledge_stream_v2_cancel(parsed["transfer_id"])
            else:
                self.cancel_stream_v2_session(parsed["transfer_id"], f"peer:{parsed['reason']}")
                self.send_fn(identity, ctv2.build_cancel_ack(parsed["transfer_id"]))
                self.acknowledge_stream_v2_cancel(parsed["transfer_id"])
            self._log_stream_v2(
                f"stream_v2 peer cancel transfer={parsed['transfer_id']} reason={parsed['reason']} "
                f"from={before}")
            return
        if msg_type == ctv2.T_CANCEL_ACK:
            parsed = ctv2.parse_cancel_ack(msg)
            if parsed is None:
                return
            record = self._stream_v2_record(parsed["transfer_id"])
            if record is None or record.get("identity") != identity:
                return
            session = record["stage"]
            if isinstance(session, ctv2.OutgoingTransferSession):
                session.on_cancel_ack()
            self.acknowledge_stream_v2_cancel(parsed["transfer_id"])

    def _stream_v2_outgoing(self, identity, transfer_id):
        record = self._stream_v2_record(transfer_id)
        if record is None or record.get("identity") != identity:
            return None
        session = record["stage"]
        return session if isinstance(session, ctv2.OutgoingTransferSession) else None

    def _stream_v2_receiver(self, transfer_id):
        record = self._stream_v2_record(transfer_id)
        if record is None:
            return None
        session = record["stage"]
        return session if isinstance(session, ctv2.ReceiverSession) else None

    def _discard_stream_v2_stage(self, identity, stage):
        """Drop a freshly prepared stage whose offer cannot be honoured."""
        try:
            stage.cancel("offer_rejected")
            st = self.store(identity) if identity else None
            stage.acknowledge_cancel(object_store=None if st is None else st.object_store_v2)
        except cstr2.StreamV2Error:
            pass
        self.unregister_stream_v2_session(stage.transfer_id)

    def _purge_orphan_incoming_stream_v2(self, identity, transfer_id, reason):
        """Purge an incoming journal (and its stage) that has no live session.

        Used when the sender cancels a transfer this runtime only knows from a
        durable journal (receiver restart). The journal must belong to the
        cancelling peer; the stage is reopened through the productive
        :meth:`IncomingTransferStage.reopen` path and purged via
        ``cancel`` + ``acknowledge_cancel`` (same as a live cancel). When the
        provisional item or its manifest is gone the journal is purged alone
        and the stage directory is left for a later recovery pass. Returns True
        when a journal was removed.
        """
        store = self.stream_v2_journal_store()
        try:
            journal = store.load("incoming", transfer_id)
        except cres2.ResumeJournalError as exc:
            if exc.code != "not_found":
                self._log_stream_v2(
                    f"stream_v2 orphan journal load failed transfer={transfer_id} code={exc.code}",
                    level="WARN")
            return False
        if journal.peer_id != ctv2.peer_device_id(identity):
            self._log_stream_v2(
                f"stream_v2 orphan cancel ignored transfer={transfer_id} reason=peer_mismatch",
                level="WARN")
            return False
        st = self.store(identity)
        meta = st.get_item(journal.item_id) or {}
        manifest = meta.get("batch_manifest")
        if not isinstance(manifest, dict) or manifest.get("manifest_digest") != journal.manifest_digest:
            manifest = None
        stage = None
        if manifest is not None and journal.state not in ("completed", "cancelled", "purging"):
            result = self.preflight_stream_v2_receive(
                identity, manifest, transfer_id=transfer_id, incoming_journal=journal,
                allow_manual=True)
            if result.get("ok"):
                try:
                    stage = cstr2.IncomingTransferStage.reopen(
                        st.object_store_v2.incoming_root, transfer_id, manifest,
                        journal_store=store, peer_id=journal.peer_id,
                        profile_id=st.profile_id, provider_id=journal.provider_id,
                        accepted_preflight=result["acceptance"],
                        timeouts=self.stream_v2_timeouts())
                except cstr2.StreamV2Error as exc:
                    self._log_stream_v2(
                        f"stream_v2 orphan stage reopen failed transfer={transfer_id} "
                        f"code={exc.code}", level="WARN")
                    stage = None
        if stage is not None:
            try:
                stage.cancel(reason)
                stage.acknowledge_cancel(object_store=st.object_store_v2)
            except cstr2.StreamV2Error as exc:
                self._log_stream_v2(
                    f"stream_v2 orphan stage purge failed transfer={transfer_id} code={exc.code}",
                    level="WARN")
            if stage.state == "purged":
                self._log_stream_v2(
                    f"stream_v2 cleanup transfer={transfer_id} cause=orphan_cancel "
                    f"reason={reason} state=purged")
                return True
        try:
            removed = store.purge("incoming", transfer_id)
        except cres2.ResumeJournalError as exc:
            self._log_stream_v2(
                f"stream_v2 orphan journal purge failed transfer={transfer_id} code={exc.code}",
                level="WARN")
            return False
        self._log_stream_v2(
            f"stream_v2 cleanup transfer={transfer_id} cause=orphan_cancel reason={reason} "
            f"state=journal_purged stage_retained=True", level="WARN")
        return bool(removed)

    def _on_stream_v2_offer(self, identity, parsed, *, resume):
        transfer_id = parsed["transfer_id"]
        manifest = parsed["manifest"]
        item_id = parsed["item_id"]
        reply_type = ctv2.T_RESUME_RESPONSE if resume else ctv2.T_ACCEPT
        reject_type = ctv2.T_REJECT

        def _reject(reason):
            self._log_stream_v2(
                f"stream_v2 offer rejected transfer={transfer_id} item={item_id} reason={reason}")
            self.send_fn(identity, ctv2.build_reject(transfer_id, item_id, reason, reject_type))

        if identity.startswith("device:") and ctv2.peer_device_id(identity) != parsed["device_id"]:
            _reject("device_mismatch")
            return
        if self._stream_v2_force_legacy():
            _reject("legacy_only")
            return
        record = self._stream_v2_record(transfer_id)
        existing_session = None
        if record is None and self._stream_v2_was_cancelled(transfer_id, identity):
            # Cancelled and already purged here: a resume_request still in
            # flight from the sender must not reopen it.
            _reject("transfer_terminal")
            return
        if record is not None:
            session = record["stage"]
            if (not isinstance(session, ctv2.ReceiverSession) or record.get("identity") != identity
                    or session.item_id != item_id):
                _reject("duplicate_transfer")
                return
            if not resume:
                _reject("duplicate_transfer")
                return
            journal = session.journal
            retryable_failure = (session.state == "failed" and journal is not None
                                 and journal.state == "failed")
            if ((session.state in STREAM_V2_TERMINAL_STATES or session.state == "cancelled")
                    and not retryable_failure):
                _reject("transfer_terminal")
                return
            # Close a channel the peer already considers dead, then reopen from the
            # journal. A retryable receive failure (disk_full, target write/flush,
            # reconnect_timeout) keeps a ``failed`` journal with its partials for
            # exactly this resume; it is not terminal for the transfer.
            session.close_channel()
            session.join(2.0)
            if session.state == "receiving":
                try:
                    session.pause(disconnected=True)
                except cstr2.StreamV2Error:
                    pass
            existing_session = session
        with self._lock:
            self._deleted_receive_items.discard((identity, item_id))
        st = self.store(identity)
        provider_id = f"device:{parsed['device_id']}"
        result, stage = self.prepare_stream_v2_receive(
            identity, manifest, transfer_id=transfer_id, peer_id=parsed["device_id"],
            provider_id=provider_id, allow_manual=True, resume=resume)
        if stage is None:
            _reject(result.get("reason") or "preflight_rejected")
            return
        meta = st.get_item(item_id)
        if meta is None:
            with self._lock:
                meta = (self._remote_meta.get(identity) or {}).get(item_id)
        providers = [{"device_id": parsed["device_id"], "state": "available",
                      "last_seen_at": time.time()}]
        try:
            provisional = ctv2.provisional_item_for_receive(meta, manifest, providers=providers)
            if (not meta or meta.get("batch_manifest") != manifest
                    or meta.get("payload_state") not in ("receiving",)):
                st.add_item(provisional, data=None, enforce=self._enforce(), make_current=False,
                            replace_existing=st.get_item(item_id) is not None)
        except (ValueError, OSError) as exc:
            self._discard_stream_v2_stage(identity, stage)
            _reject("item_identity_conflict" if isinstance(exc, ValueError) else "store_io")
            return
        if existing_session is not None:
            existing_session.replace_stage(stage)
            session = existing_session
        else:
            session = ctv2.ReceiverSession(self, identity, stage, manifest,
                                           timeouts=self.stream_v2_timeouts(),
                                           limits=self._stream_v2_limits())
        self.register_stream_v2_session(transfer_id, session, identity=identity,
                                        direction="incoming")
        nonce = self._stream_v2_nonces.issue(transfer_id, identity)
        journal = stage.journal
        files = ctv2.resume_files_from_journal(journal) if journal is not None else []
        self._log_stream_v2(
            f"stream_v2 strategy=stream_v2 direction=incoming transfer={transfer_id} "
            f"item={item_id} resume={resume} resume_bytes={stage.resume_bytes}")
        self.send_fn(identity, ctv2.build_accept(
            transfer_id, item_id, manifest["manifest_digest"], nonce,
            preflight_lifetime_s=_STREAM_V2_PREFLIGHT_LIFETIME_SECONDS, resume=resume,
            files=files, msg_type=reply_type))

    def accept_stream_v2_channel(self, sock, hello, leftover=b""):
        """Take ownership of a dialled data socket after validating its channel hello.

        Returns True when the socket now belongs to a receiver session (the
        caller must not close it). On any validation failure a negative JSON
        ``channel_ack`` is written, the socket is closed and False is returned.
        The nonce is single-use and never logged.
        """
        import runtime_model as rm
        parsed = ctv2.parse_channel_hello(hello)
        transfer_id = parsed["transfer_id"] if parsed else str(
            (hello or {}).get("transfer_id", "") if isinstance(hello, dict) else "")[:64]

        def _refuse(reason):
            try:
                rm.send_msg(sock, ctv2.build_channel_ack(transfer_id or "invalid", False, reason))
            except Exception:
                pass
            ctv2._close_socket(sock)
            self._log_stream_v2(f"stream_v2 channel refused transfer={transfer_id} reason={reason}",
                                key=f"channel-refused:{reason}", level="WARN")
            return False

        if parsed is None:
            return _refuse("invalid_hello")
        if leftover:
            return _refuse("protocol")
        identity = self._stream_v2_nonces.consume(parsed["channel_nonce"], transfer_id)
        if identity is None:
            return _refuse("invalid_nonce")
        session = self._stream_v2_receiver(transfer_id)
        record = self._stream_v2_record(transfer_id)
        if (session is None or record is None or record.get("identity") != identity
                or session.peer_id != parsed["device_id"]):
            return _refuse("unknown_transfer")
        if session.has_channel() or session.state != "receiving":
            return _refuse("busy")
        try:
            sock.setblocking(True)
            rm.send_msg(sock, ctv2.build_channel_ack(transfer_id, True))
        except Exception:
            ctv2._close_socket(sock)
            return False
        if not session.attach_channel(sock):
            ctv2._close_socket(sock)
            return False
        self._log_stream_v2(f"stream_v2 channel open transfer={transfer_id} item={session.item_id}")
        return True

    def _publish_received_stream_v2(self, session):
        """Commit a verified receiver session into the store like a completed legacy ZIP."""
        identity = session.identity
        item_id = session.item_id
        with self._lock:
            if (identity, item_id) in self._deleted_receive_items:
                raise cstr2.StreamV2Error("publication_incomplete", "item deleted during transfer")
        st = self.store(identity)
        row = st.get_item(item_id)
        if not row or (row.get("batch_manifest") or {}).get("manifest_digest") != \
                session.manifest["manifest_digest"]:
            raise cstr2.StreamV2Error("publication_incomplete", "provisional item is missing")
        item, _evicted = self.publish_stream_v2_session(session.transfer_id, row)
        self.log("INFO", f"clipboard item received from {identity}: {item_id} "
                         f"({session.bytes_done} bytes, {item.get('kind')}, stream_v2)")
        return item

    def _cancel_stream_v2_for_item(self, item_id, identity=None, reason="item_removed"):
        with self._lock:
            targets = [transfer_id for transfer_id, record in self._stream_v2_sessions.items()
                       if getattr(record["stage"], "item_id", None) == item_id
                       and (identity is None or record.get("identity") == identity)]
        for transfer_id in targets:
            self.cancel_stream_v2_session(transfer_id, reason)

    def _shutdown_stream_v2_sessions(self, deadline=None):
        with self._lock:
            sessions = [record["stage"] for record in self._stream_v2_sessions.values()]
        for session in sessions:
            try:
                session.close()
            except Exception as exc:
                self.log("WARN", f"stream_v2 session close failed: {exc}")
        flow = self._stream_v2_flow
        if flow is not None:
            flow.shutdown()
        for session in sessions:
            join = getattr(session, "join", None)
            if callable(join):
                remaining = 1.0 if deadline is None else max(0.0, deadline - time.monotonic())
                try:
                    join(remaining)
                except Exception:
                    pass

    def run_stream_v2_maintenance(self, now=None):
        """Apply finite timeouts to every registered V2 stage (section 21).

        Called from the productive clipboard watcher tick (throttled to
        ``_STREAM_V2_MAINTENANCE_INTERVAL_SECONDS`` unless ``now`` is given) and
        from tests with an explicit clock. Returns a summary with the fired
        timeouts, observed state transitions and pruned sessions.
        """
        explicit = now is not None
        clock = time.monotonic() if now is None else float(now)
        with self._lock:
            last = self._stream_v2_last_maintenance
            if (not explicit and last is not None
                    and clock - last < _STREAM_V2_MAINTENANCE_INTERVAL_SECONDS):
                return {"checked": 0, "fired": [], "transitions": [], "pruned": []}
            self._stream_v2_last_maintenance = clock
            records = list(self._stream_v2_sessions.items())
        fired, transitions, pruned = [], [], []
        for transfer_id, record in records:
            stage = record["stage"]
            identity = record.get("identity")
            object_store = None
            if identity:
                try:
                    object_store = self.store(identity).object_store_v2
                except Exception:
                    object_store = None
            try:
                timeout = stage.check_timeouts(clock, object_store=object_store)
            except cstr2.StreamV2Error as exc:
                timeout = None
                self._log_stream_v2(
                    f"stream_v2 timeout handling failed transfer={transfer_id} code={exc.code}",
                    key=f"timeout-error:{transfer_id}", level="WARN")
            state = str(getattr(stage, "state", "") or "")
            if timeout is not None:
                fired.append((transfer_id, timeout))
                self._log_stream_v2(
                    f"stream_v2 timeout transfer={transfer_id} timeout={timeout} "
                    f"state={state} code={stage.error_code} bytes_done={stage.bytes_done}",
                    level="WARN")
            if state != record.get("last_state"):
                transitions.append((transfer_id, record.get("last_state"), state))
                self._log_stream_v2(
                    f"stream_v2 state transfer={transfer_id} "
                    f"from={record.get('last_state')} to={state}",
                    key=f"state:{transfer_id}:{state}")
                with self._lock:
                    record["last_state"] = state
            if state in ("completed", "purged", "failed", "rejected"):
                pruned.append(transfer_id)
                self.unregister_stream_v2_session(transfer_id)
        return {"checked": len(records), "fired": fired,
                "transitions": transitions, "pruned": pruned}

    def stream_v2_status(self, now=None):
        """Progress and diagnostics for registered V2 sessions (section 22).

        Every record is privacy-safe: ``current_file`` is the manifest-relative
        name; no source, store, stage or journal paths are included.
        """
        clock = time.monotonic() if now is None else float(now)
        with self._lock:
            records = sorted(self._stream_v2_sessions.items())
        out = []
        for transfer_id, record in records:
            stage = record["stage"]
            try:
                status = stage.status(clock)
            except Exception as exc:  # pragma: no cover - defensive
                status = {"transfer_id": transfer_id, "state": "unknown",
                          "error_code": f"status_failed:{type(exc).__name__}"}
            status["identity"] = record.get("identity")
            status["direction"] = record.get("direction", status.get("direction"))
            out.append(status)
        return out

    def transfer_activity_state(self):
        """Report whether any clipboard transfer forbids an update install.

        ``busy`` is True while a legacy job is pending/running/retrying/paused,
        a legacy inbound assembler is open, or a registered V2 stage is in
        preflight, manifest, transfer, verification, finalization or an active
        resume. Policy for ``paused`` / ``waiting_reconnect`` V2 stages
        (``UPDATE_IDLE_POLICY``): they do NOT block an update, but only when the
        journal is durably persisted and no file handle is open
        (``IncomingTransferStage.durably_checkpointed``); otherwise they count as
        busy. Terminal stages are pruned from the registry here.
        """
        blocking_statuses = (
            ctt.TransferStatus.pending,
            ctt.TransferStatus.running,
            ctt.TransferStatus.retrying,
            ctt.TransferStatus.paused,
        )
        states = []
        sessions = 0
        with self._lock:
            for job in self._jobs.values():
                status = getattr(job, "status", None)
                if status in blocking_statuses:
                    sessions += 1
                    states.append(f"legacy:{getattr(status, 'value', status)}")
            if self._assemblers:
                sessions += len(self._assemblers)
                states.append("legacy:receiving")
            for transfer_id, record in list(self._stream_v2_sessions.items()):
                stage = record["stage"]
                state = str(getattr(stage, "state", "") or "")
                if state == "cancelled":
                    # Not busy, but retained until the peer ACK or the final-ack
                    # timeout purges its partials (run_stream_v2_maintenance).
                    continue
                if state in STREAM_V2_TERMINAL_STATES:
                    self._drop_stream_v2_session_locked(transfer_id)
                    continue
                sessions += 1
                if state in STREAM_V2_IDLE_STATES and getattr(stage, "durably_checkpointed", False):
                    states.append(f"stream_v2:{state}:durable")
                    continue
                states.append(f"stream_v2:{state or 'unknown'}")
        busy_states = [state for state in states if not state.endswith(":durable")]
        return {
            "busy": bool(busy_states),
            "states": sorted(states),
            "sessions": sessions,
            "policy": UPDATE_IDLE_POLICY,
        }

    def _log_update_deferral(self, activity):
        now = time.monotonic()
        with self._lock:
            last = self._last_update_defer_log
            if last is not None and now - last < _UPDATE_DEFER_LOG_INTERVAL_SECONDS:
                return
            self._last_update_defer_log = now
        self.log("INFO", "update install deferred: clipboard transfer busy "
                         f"states={','.join(activity['states'])} sessions={activity['sessions']}")

    def _can_request_item(self, identity, meta):
        pre = self._receive_preflight(identity, meta, allow_manual=False)
        if not pre["allowed"]:
            return {"ok": False, "required_bytes": pre["required_download_bytes"],
                    "free_bytes": pre["free_bytes"],
                    "missing_bytes": max(0, pre["peak_required_bytes"] + pre["safety_margin_bytes"]
                                         - pre["free_bytes"]),
                    "reason": pre["reason"]}
        st = self.store(identity)
        required = int(meta.get("size", 0) or 0)
        return ctt.check_disk_space(st.dir, required)

    def _queue_send_item(self, identity, item_id, resume_from=0, send_start=True,
                         transfer_id=None, final_ack_requested=False, background=False):
        if not self._begin_local_operation():
            return None
        try:
            st = self.store(identity)
            item = st.get_item(item_id)
            if not item:
                return None
            data_size = int(item.get("size", 0) or 0)
            chunk_size = cbp.link_chunk_size(data_size)
            chunk_count = cbm.chunk_count(data_size, chunk_size)
            previous_job = self._job_for_item(item_id) if not send_start else None
            job = self._make_job_from_item(identity, item, "send",
                                           status=ctt.TransferStatus.pending,
                                           chunk_count=chunk_count,
                                           transfer_id=transfer_id)
            if previous_job is not None and previous_job.transfer_id == job.transfer_id:
                job.retry_count = previous_job.retry_count
            job.final_ack_requested = bool(final_ack_requested)
            job.background = bool(background)
            key = (identity, item_id)

            def _work(current_job):
                try:
                    self._send_transfer(identity, item_id, current_job, resume_from=resume_from,
                                        send_start=send_start)
                finally:
                    if background:
                        with self._lock:
                            self._sync_send_items.discard(key)

            lane = self._sync_send_queue if background else self._transfer_queue
            if background:
                with self._lock:
                    self._sync_send_items.add(key)
            queued = lane.submit(
                job, _work, block=not send_start, timeout=1.0 if not send_start else None)
            if not queued:
                if background:
                    with self._lock:
                        self._sync_send_items.discard(key)
                ctt.mark_failed(job, "transfer queue full")
            return job
        finally:
            self._end_local_operation()

    # ── local capture ───────────────────────────────────────────────
    def capture_text(self, identity, text, origin_event_id=None):
        """Add one local text copy event to the store for ``identity``."""
        if (not text or not self._utf8_size_within_limit(text, self._hard_item_bytes())
                or not self._begin_local_operation()):
            return None
        try:
            st = self.store(identity)
            item = cbm.version_item(cbm.make_text_item(text, seq=0),
                                    origin_device_id=self.device_id,
                                    origin_event_id=origin_event_id)
            item = self._with_local_provider(item)
            self._register_remote_providers(identity, item)
            try:
                stored, _ = st.add_item(item, data=text.encode("utf-8"), enforce=self._enforce(),
                                        make_current=True)
            except OSError as exc:
                self.log("WARN", f"clipboard text capture failed for {identity}: {exc}")
                return None
            self.log("DEBUG", f"clipboard captured text -> {identity} ({len(text)} chars)")
            self._announce_capture(identity, stored)
            return stored
        finally:
            self._end_local_operation()

    def capture_text_all(self, identities, text):
        event_id = uuid.uuid4().hex
        for ident in identities:
            self.capture_text(ident, text, origin_event_id=event_id)

    def capture_files(self, identity, paths, origin_event_id=None):
        """Add a captured local file / file-batch item (metadata + source paths).

        No blob is stored yet: the transfer bundle (zip) is built lazily on
        request, and a local paste uses the original files without a copy.
        """
        if not self._begin_local_operation():
            return None
        try:
            scan = cf.scan_paths(paths, max_total_bytes=self._hard_item_bytes(),
                                 cancelled=self._capture_cancelled)
            item = cf.make_file_item_from_scan(scan)
            if not item:
                return None
            item = cbm.version_item(item, origin_device_id=self.device_id,
                                    origin_event_id=origin_event_id)
            item = self._with_local_provider(item)
            st = self.store(identity)
            try:
                stored, _ = st.add_item(item, data=None, enforce=self._enforce(), make_current=True)
            except OSError as exc:
                self.log("WARN", f"clipboard file capture failed for {identity}: {exc}")
                return None
            self.log("DEBUG", f"clipboard captured {item['file_count']} file(s) -> {identity}")
            self._announce_capture(identity, stored)
            return stored
        finally:
            self._end_local_operation()

    def capture_files_all(self, identities, paths):
        if not self._begin_local_operation():
            return []
        event_id = uuid.uuid4().hex
        captured = []
        try:
            scan = cf.scan_paths(paths, max_total_bytes=self._hard_item_bytes(),
                                 cancelled=self._capture_cancelled)
            for ident in identities:
                item = cf.make_file_item_from_scan(scan)
                stored = self._capture_scanned_files(ident, item, event_id)
                if stored is not None:
                    captured.append(stored)
            return captured
        finally:
            self._end_local_operation()

    def _capture_scanned_files(self, identity, item, origin_event_id):
        if not item:
            return None
        item = cbm.version_item(item, origin_device_id=self.device_id,
                                origin_event_id=origin_event_id)
        item = self._with_local_provider(item)
        st = self.store(identity)
        try:
            stored, _ = st.add_item(item, data=None, enforce=self._enforce(), make_current=True)
        except OSError as exc:
            self.log("WARN", f"clipboard file capture failed for {identity}: {exc}")
            return None
        self.log("DEBUG", f"clipboard captured {item['file_count']} file(s) -> {identity}")
        self._announce_capture(identity, stored)
        return stored

    def capture_image(self, identity, bmp_bytes, origin_event_id=None):
        """Add a captured clipboard image to the store for identity.

        ``bmp_bytes`` is what ``clipboard_win.read_image`` returns: the PNG
        bytes when the clipboard had a PNG (mime ``image/png``, transparency
        kept), otherwise a BMP built from the DIB (mime ``image/bmp``).
        """
        if (not bmp_bytes or len(bmp_bytes) > self._hard_item_bytes()
                or not self._begin_local_operation()):
            return None
        try:
            st = self.store(identity)
            sha = cbm.sha256_bytes(bmp_bytes)
            w, h = ci.image_size(bmp_bytes)
            mime = "image/png" if ci.image_format(bmp_bytes) == "png" else "image/bmp"
            item = cbm.make_binary_item(sha, len(bmp_bytes), seq=0, kind=cbm.KIND_IMAGE,
                                        mime=mime, display_name=f"Bild {w}x{h}",
                                        available=True)
            item = cbm.version_item(item, origin_device_id=self.device_id,
                                    origin_event_id=origin_event_id)
            item = self._with_local_provider(item)
            try:
                stored, _ = st.add_item(item, data=bmp_bytes, enforce=self._enforce(),
                                        make_current=True)
            except OSError as exc:
                self.log("WARN", f"clipboard image capture failed for {identity}: {exc}")
                return None
            self.log("DEBUG", f"clipboard captured image {w}x{h} {mime} -> {identity}")
            self._announce_capture(identity, stored)
            return stored
        finally:
            self._end_local_operation()

    def capture_image_all(self, identities, bmp_bytes):
        event_id = uuid.uuid4().hex
        for ident in identities:
            self.capture_image(ident, bmp_bytes, origin_event_id=event_id)

    def capture_html(self, identity, cf_html_bytes, origin_event_id=None):
        """Add a captured local HTML copy to the store for ``identity``."""
        if (not cf_html_bytes or len(cf_html_bytes) > self._hard_item_bytes()
                or not self._begin_local_operation()):
            return None
        try:
            parsed = chm.parse_cf_html(cf_html_bytes)
            if not parsed:
                return None
            st = self.store(identity)
            item = cbm.make_html_item(
                cf_html_bytes,
                chm.html_to_preview_text(parsed.get("fragment") or parsed.get("html") or "",
                                         cbm.PREVIEW_TEXT_MAX),
                seq=0,
                source_url=parsed.get("source_url"),
            )
            item = cbm.version_item(item, origin_device_id=self.device_id,
                                    origin_event_id=origin_event_id)
            item = self._with_local_provider(item)
            try:
                stored, _ = st.add_item(item, data=cf_html_bytes, enforce=self._enforce(),
                                        make_current=True)
            except OSError as exc:
                self.log("WARN", f"clipboard html capture failed for {identity}: {exc}")
                return None
            self.log("DEBUG", f"clipboard captured html -> {identity} ({len(cf_html_bytes)} bytes)")
            self._announce_capture(identity, stored)
            return stored
        finally:
            self._end_local_operation()

    def capture_html_all(self, identities, cf_html_bytes):
        event_id = uuid.uuid4().hex
        for ident in identities:
            self.capture_html(ident, cf_html_bytes, origin_event_id=event_id)

    def thumbnail_ppm(self, identity, item_id, max_px=96):
        """Return P6 PPM bytes for an image item's thumbnail, or None."""
        it = self.store(identity).get_item(item_id)
        if not it or it.get("kind") not in (cbm.KIND_IMAGE, cbm.KIND_GIF):
            return None
        data = self.store(identity).get_data(item_id)
        if data is None:
            return None
        try:
            ppm = ci.bmp_to_ppm(data, max_px=max_px)
            if ppm is not None:
                return ppm
            if cbm.is_gif_item(it):
                frames = cpv.gif_frames_to_ppm_frames(data, max_px=max_px, max_frames=1)
                return frames[0]["ppm"] if frames else None
            return None
        except Exception:
            return None

    def preview_frames(self, identity, item_id, max_px=96, max_frames=60, max_preview_bytes=50 * 1024 * 1024):
        """Return animated GIF preview frames for a clipboard item, or None."""
        st = self.store(identity)
        it = st.get_item(item_id)
        if not it or not cbm.is_gif_item(it):
            return None

        data = None
        source = None

        if it.get("kind") in (cbm.KIND_FILE, cbm.KIND_FILE_BATCH):
            local = cf.local_source_paths(it)
            if len(local) == 1 and local[0].lower().endswith(".gif"):
                source = local[0]
            elif it.get("available"):
                dest_root = os.path.join(self.store_root, "temp", "preview")
                paths = self.materialize_files(identity, item_id, dest_root)
                if len(paths or []) == 1 and paths[0].lower().endswith(".gif"):
                    source = paths[0]
        else:
            data = st.get_data(item_id)

        if source:
            try:
                if os.path.getsize(source) > max_preview_bytes:
                    self.log("DEBUG", f"GIF preview failed item={item_id} reason=preview too large")
                    return None
                with open(source, "rb") as f:
                    data = f.read(max_preview_bytes + 1)
                if len(data) > max_preview_bytes:
                    self.log("DEBUG", f"GIF preview failed item={item_id} reason=preview too large")
                    return None
            except Exception as e:
                self.log("DEBUG", f"GIF preview failed item={item_id} reason={e}")
                return None

        if not data or len(data) > max_preview_bytes:
            self.log("DEBUG", f"GIF preview failed item={item_id} reason=no preview data")
            return None

        pkg = cpv.gif_preview_package(data, max_px=max_px, max_frames=max_frames)
        frames = pkg.get("frames") or []
        if frames:
            self.log("DEBUG", f"GIF preview generated item={item_id} frames={len(frames)}")
            return pkg
        self.log("DEBUG", f"GIF preview failed item={item_id} reason=no animated preview")
        return None


    # ── sync entry points ───────────────────────────────────────────
    def on_profile_activated(self, identity):
        if not self.enabled():
            return
        if not self._settings().get("sync_on_activate"):
            return
        self.send_manifest(identity)

    def send_manifest(self, identity):
        if not self._begin_local_operation():
            return False
        try:
            st = self.store(identity)
            self.send_fn(identity, st.build_manifest(self.device_id))
            self.log("DEBUG", f"clipboard manifest sent -> {identity} "
                              f"({len(st.list_items())} items)")
            return True
        finally:
            self._end_local_operation()

    # ── incoming message routing ────────────────────────────────────
    def handle(self, identity, msg):
        if not self._begin_incoming_operation(msg):
            return False
        try:
            t = msg.get("type")
            if t == cbp.T_MANIFEST:
                self._on_manifest(identity, msg)
            elif t == cbp.T_ANNOUNCEMENT:
                self._on_announcement(identity, msg)
            elif t == cbp.T_ANNOUNCEMENT_ACK:
                ack = cbp.parse_announcement_ack(msg)
                if ack:
                    with self._lock:
                        pending = self._pending_announcements.get(identity, deque())
                        if ack["announcement_id"] in pending:
                            pending.remove(ack["announcement_id"])
                            self.stats["announcement_acks"] += 1
            elif t == cbp.T_PREFLIGHT:
                parsed = cbp.parse_preflight(msg)
                if parsed:
                    item = {"item_id": parsed["item_id"], "sha256": parsed["payload_sha256"],
                            "size": parsed["payload_size"],
                            "total_file_size": parsed.get("logical_size") or parsed["payload_size"],
                            "file_count": parsed["file_count"],
                            "kind": "file_batch" if parsed["file_count"] > 1 else "file",
                            "payload": {"encoding": parsed["encoding"],
                                        "size": parsed.get("known_transfer_size")}}
                    pre = self._receive_preflight(identity, item, allow_manual=True)
                    self.send_fn(identity, cbp.build_preflight_response(
                        parsed["profile_id"], parsed["item_id"], pre["allowed"],
                        reason=pre.get("reason"), detail=pre,
                        request_id=parsed.get("request_id")))
            elif t == cbp.T_PREFLIGHT_RESPONSE:
                resp = cbp.parse_preflight_response(msg)
                if resp:
                    rid = resp.get("request_id")
                    if rid:
                        with self._lock:
                            self._pending_preflight_result[rid] = resp
                            ev = self._pending_preflight.pop(rid, None)
                        if ev:
                            ev.set()
                    elif not resp["allowed"]:
                        self.log("INFO", f"preflight rejected for {resp.get('item_id')}: "
                                         f"{resp.get('reason')}")
            elif t == cbp.T_REQUEST:
                self._on_request(identity, msg)
            elif t == cbp.T_START:
                self._on_start(identity, msg)
            elif t == cbp.T_CHUNK:
                self._on_chunk(identity, msg)
            elif t == cbp.T_COMPLETE:
                self._on_complete(identity, msg)
            elif t == cbp.T_ACK:
                self._on_ack(identity, msg)
            elif t == cbp.T_SYNC_RESULT:
                self.log("INFO", f"clipboard sync result from {identity}: "
                                 f"recv={msg.get('received')} skip={msg.get('skipped_existing')} "
                                 f"manual={msg.get('manual_required')} fail={msg.get('failed')}")
            elif t == cbp.T_ERROR:
                self._on_error(identity, msg)
            elif t == cbp.T_RESUME:
                self._on_resume(identity, msg)
            elif t in ctv2.CONTROL_LINK_TYPES:
                self._on_stream_v2_control(identity, msg)
            if t in (cbp.T_COMPLETE, cbp.T_ERROR) and identity in self._sync:
                self.sync_pump()   # next portion of the history sync right away
            return True
        except Exception as exc:
            self.log("WARN", f"rejected invalid clipboard message from {identity}: {exc}")
            return False
        finally:
            self._end_local_operation()

    def _on_announcement(self, identity, msg):
        with self._announcement_apply_lock:
            return self._on_announcement_locked(identity, msg)

    def _on_announcement_locked(self, identity, msg):
        parsed = cbp.parse_announcement(msg)
        if not parsed:
            announcement_id = msg.get("announcement_id") if isinstance(msg, dict) else ""
            if cbm.is_valid_item_id(announcement_id):
                self.send_fn(identity, cbp.build_announcement_ack(
                    announcement_id, "rejected", "invalid"))
            return
        if identity.startswith("device:") and identity.split(":", 1)[1] != parsed["device_id"]:
            self.send_fn(identity, cbp.build_announcement_ack(
                parsed["announcement_id"], "rejected", "device_mismatch"))
            return
        announcement_id = parsed["announcement_id"]
        with self._lock:
            seen = self._seen_announcements.setdefault(identity, deque(maxlen=256))
            duplicate = announcement_id in seen
        if duplicate:
            self.send_fn(identity, cbp.build_announcement_ack(announcement_id, "duplicate"))
            return

        item = parsed["item"]
        st = self.store(identity)
        with self._lock:
            previous_revision = max(self._remote_revision.get(identity, -1), st.remote_revision)
            fresh = parsed["history_revision"] > previous_revision
        existing = st.get_item(item["item_id"])
        if existing and not self._same_item_identity(existing, item):
            self.send_fn(identity, cbp.build_announcement_ack(
                announcement_id, "rejected", "item_identity_conflict"))
            return
        if not existing:
            metadata_item = self._item_from_meta(item, available=False)
            st.add_item(metadata_item, data=None, enforce=self._enforce(),
                        make_current=False)
        else:
            merged = self._merge_provider_metadata(existing, item)
            st.add_item(merged, data=None, enforce=self._enforce(),
                        make_current=False,
                        replace_existing=True)
        if fresh:
            st.track_remote_revision(parsed["history_revision"])
        with self._lock:
            self._remote_meta.setdefault(identity, {})
            existing_meta = self._remote_meta[identity].get(item["item_id"])
            self._remote_meta[identity][item["item_id"]] = (
                self._merge_provider_metadata(existing_meta, item) if existing_meta else copy.deepcopy(item))
            if fresh:
                self._remote_revision[identity] = parsed["history_revision"]
                self._remote_current[identity] = parsed["current_item_id"]
            seen.append(announcement_id)
        self._register_remote_providers(identity, item)
        self.stats["announcements_received"] += 1
        self.send_fn(identity, cbp.build_announcement_ack(announcement_id, "accepted"))

    @staticmethod
    def _merge_provider_metadata(existing, incoming):
        if not ClipboardManager._same_item_identity(existing, incoming):
            return copy.deepcopy(existing)
        incoming_is_newer = cbm.item_revision(incoming) > cbm.item_revision(existing)
        merged = copy.deepcopy(incoming if incoming_is_newer else existing)
        if incoming_is_newer:
            for key in ("seq", "pinned", "payload_state", "available", "files",
                        "source_paths", "base", "compressible_ratio"):
                if key in existing:
                    merged[key] = copy.deepcopy(existing[key])
        providers = {provider.get("device_id"): copy.deepcopy(provider)
                     for provider in merged.get("providers", [])}
        for provider in incoming.get("providers", []):
            device_id = provider.get("device_id")
            previous = providers.get(device_id)
            if (previous is None or provider.get("last_seen_at", 0)
                    >= previous.get("last_seen_at", 0)):
                providers[device_id] = copy.deepcopy(provider)
        merged["providers"] = list(providers.values())
        return cbm.version_item(merged, payload_state=merged.get("payload_state"))

    @staticmethod
    def _same_item_identity(first, second):
        return cbm.same_item_lineage(first, second) or cbm.same_item_lineage(second, first)

    def _on_manifest(self, identity, msg):
        with self._announcement_apply_lock:
            return self._on_manifest_locked(identity, msg)

    def _on_manifest_locked(self, identity, msg):
        parsed = cbm.parse_manifest(msg)
        if not parsed:
            return
        if identity.startswith("device:") and identity.split(":", 1)[1] != parsed["device_id"]:
            return
        if parsed.get("schema_version") == cbm.ITEM_SCHEMA_VERSION:
            for raw, item in zip(msg.get("items", []), parsed["items"]):
                if raw != cbm.manifest_item(item):
                    return
                payload = item.get("payload") or {}
                for provider in item.get("providers", []):
                    if (provider.get("state") == "available" and payload.get("sha256") is not None
                            and (provider.get("payload_sha256") is None
                                 or provider.get("payload_size") is None)):
                        return
                    if (provider.get("payload_sha256") is not None
                            and provider.get("payload_sha256") != payload.get("sha256")):
                        return
                    if (provider.get("payload_size") is not None
                            and provider.get("payload_size") != payload.get("size")):
                        return
        st = self.store(identity)
        local_hashes = st.known_hashes()
        diff = cbm.diff_manifest(local_hashes, parsed["items"],
                                 int(self._settings()["max_auto_transfer_mb"]) * 1024 * 1024)
        with self._lock:
            self._remote_meta.setdefault(identity, {})
            for it in parsed["items"]:
                if it["item_id"] not in self._remote_meta[identity]:
                    self._remote_meta[identity][it["item_id"]] = copy.deepcopy(it)
            previous_revision = max(self._remote_revision.get(identity, -1), st.remote_revision)
            current_is_fresh = parsed["history_revision"] > previous_revision

        manual_ids = set(diff["manual_required"])
        for meta in parsed["items"]:
            iid = meta["item_id"]
            existing_item = st.get_item(iid)
            if existing_item:
                merged = self._merge_provider_metadata(existing_item, meta)
                st.add_item(merged, data=None, enforce=self._enforce(),
                            make_current=False, replace_existing=True)
                self._register_remote_providers(identity, meta)
                continue
            existing_content = next((item for item in st.list_items()
                                     if item.get("sha256") == meta.get("sha256")), None)
            available = bool(existing_content and existing_content.get("available"))
            item = self._item_from_meta(
                meta, available=available,
                transfer_status=(ctt.TransferStatus.waiting_manual if iid in manual_ids else None),
            )
            if available and existing_content:
                for key in ("files", "base", "compressible_ratio"):
                    if key in existing_content:
                        item[key] = copy.deepcopy(existing_content[key])
                item = cbm.version_item(item, payload_state=existing_content.get("payload_state"))
            st.add_item(item, data=None, enforce=self._enforce(),
                        make_current=False)
            self._register_remote_providers(identity, meta)

        if current_is_fresh:
            current_item_id = parsed.get("current_item_id")
            if current_item_id is None or st.get_item(current_item_id):
                st.track_remote_revision(parsed["history_revision"])
            with self._lock:
                self._remote_revision[identity] = parsed["history_revision"]
                self._remote_current[identity] = current_item_id
        with self._lock:
            for meta in parsed["items"]:
                existing_meta = self._remote_meta[identity].get(meta["item_id"])
                if existing_meta:
                    self._remote_meta[identity][meta["item_id"]] = self._merge_provider_metadata(
                        existing_meta, meta)

        # Placeholders for manual-required items so the UI can show a retry icon.
        for iid in diff["manual_required"]:
            meta = self._remote_meta[identity].get(iid)
            if meta:
                item = st.get_item(iid) or self._item_from_meta(
                    meta, available=False, transfer_status=ctt.TransferStatus.waiting_manual)
                self._make_job_from_item(identity, item, "receive",
                                         status=ctt.TransferStatus.waiting_manual,
                                         manual_required=True)

        ready_to_request = []
        failed_disk = []
        for iid in diff["to_request"]:
            meta = self._remote_meta[identity].get(iid)
            if not meta:
                continue
            disk = self._can_request_item(identity, meta)
            if not disk.get("ok"):
                failed_disk.append((iid, disk))
                item = self._item_from_meta(
                    meta, available=False,
                    transfer_status=ctt.TransferStatus.failed,
                    transfer_error="Nicht genug Speicherplatz")
                st.add_item(item, data=None, enforce=self._enforce(),
                            make_current=(st.current_item_id == iid), replace_existing=True)
                self._make_job_from_item(identity, item, "receive",
                                         status=ctt.TransferStatus.failed,
                                         error="Nicht genug Speicherplatz")
                continue
            ready_to_request.append(iid)

        # Only what this PC lacks (hash diff above), asked for in small portions
        # by the history sync (_sync_step), never all at once.
        sync_on = self._sync_enabled()
        missing_bytes = sum(int((self._remote_meta[identity].get(iid) or {}).get("size", 0) or 0)
                            for iid in ready_to_request)
        if ready_to_request and sync_on:
            self._sync_enqueue(identity, parsed["profile_id"], [
                (iid, (self._remote_meta[identity].get(iid) or {}).get("size", 0))
                for iid in ready_to_request])
        # Report what we will do.
        self.send_fn(identity, cbm.build_sync_result(
            received=0, skipped_existing=diff["skipped_existing"],
            manual_required=len(diff["manual_required"]), failed=len(failed_disk)))
        self.log("INFO", f"clipboard manifest from {identity}: "
                         f"missing={len(ready_to_request)} ({missing_bytes} bytes) "
                         f"history_sync={'on' if sync_on else 'off'} "
                         f"skip={diff['skipped_existing']} "
                         f"manual={len(diff['manual_required'])} blocked={len(failed_disk)}")
        if ready_to_request and sync_on:
            self.sync_pump()

    def request_items(self, identity, item_ids, reason="manual_retry"):
        if not self._begin_local_operation():
            return False
        try:
            if item_ids:
                self.send_fn(identity, cbp.build_request_items(
                    profile_id=profile_dir_name(identity), item_ids=list(item_ids),
                    include_data=True, reason=reason))
            return True
        finally:
            self._end_local_operation()

    def _on_request(self, identity, msg):
        req = cbp.parse_request_items(msg)
        if not req:
            return
        st = self.store(identity)
        background = req.get("reason") == "auto_sync"
        for iid in req["item_ids"]:
            it = st.get_item(iid)
            if it:
                if self._stream_v2_eligible(identity, it):
                    if self.start_stream_v2_send(identity, iid) is not None:
                        continue
                if background:
                    with self._lock:
                        if (identity, iid) in self._sync_send_items:
                            continue   # already on the sync lane: an old receiver asked again
                self._queue_send_item(
                    identity, iid, final_ack_requested=req["final_ack"], background=background)
            else:
                self.send_fn(identity, cbp.build_transfer_error(
                    "-", iid, cbp.ERR_NOT_FOUND, "item/data not present"))

    def _blob_for(self, st, item):
        """Return the transfer blob for an item: stored bytes, or a lazily-built
        zip bundle for a locally-captured file item."""
        if item.get("kind") in (cbm.KIND_FILE, cbm.KIND_FILE_BATCH) and item.get("files") \
                and not st.has_object(item.get("sha256", "")):
            try:
                return cf.bundle_for_item(item)
            except Exception as e:
                self.log("WARN", f"clipboard bundle build failed: {e}")
                return None
        return st.get_data(item["item_id"])

    def _send_transfer(self, identity, item_id, job, resume_from=0, send_start=True):
        st = self.store(identity)
        item = st.get_item(item_id)
        if not item:
            ctt.mark_failed(job, "item not present")
            return
        source = None
        try:
            source = self._source_for_item(identity, item)
            if source is None:
                ctt.mark_failed(job, "item/data not present")
                self.send_fn(identity, cbp.build_transfer_error(
                    job.transfer_id, item_id, cbp.ERR_NOT_FOUND, "item/data not present"))
                return

            cs = cbp.link_chunk_size(source.total_bytes)
            chunk_count = cbm.chunk_count(source.total_bytes, cs)
            job.total_bytes = source.total_bytes
            job.chunk_count = chunk_count
            blob_sha = source.sha256
            if job.session is not None and job.session.logical_bytes != source.total_bytes:
                old = job.session
                job.session = ctt.TransferSession(
                    transfer_id=old.transfer_id, direction=old.direction, item_id=old.item_id,
                    item_revision=old.item_revision, profile=old.profile,
                    peer_identity=old.peer_identity, provider=old.provider,
                    strategy=old.strategy, manifest_digest=old.manifest_digest,
                    logical_bytes=source.total_bytes, file_count=old.file_count,
                    created_at=old.created_at,
                )
                ctt._persist_job_session(job)

            # Preflight handshake for new transfers (skip on resume).
            if send_start:
                request_id = str(_uuid.uuid4())
                payload = item.get("payload") or {}
                preflight_msg = cbp.build_preflight(
                    identity, item_id, blob_sha, source.total_bytes,
                    encoding=payload.get("encoding", "raw"),
                    logical_size=item.get("total_file_size") or source.total_bytes,
                    file_count=item.get("file_count", 0),
                    known_transfer_size=payload.get("size"),
                    materialized_size=0,
                    request_id=request_id)
                ev = threading.Event()
                with self._lock:
                    self._pending_preflight[request_id] = ev
                try:
                    self.send_fn(identity, preflight_msg)
                except Exception as exc:
                    with self._lock:
                        self._pending_preflight.pop(request_id, None)
                    ctt.mark_failed(job, f"preflight send failed: {exc}")
                    self.send_fn(identity, cbp.build_transfer_error(
                        job.transfer_id, item_id, cbp.ERR_ABORTED, str(exc)))
                    return
                preflight_timeout = max(5.0, float(self._settings().get("preflight_timeout_sec", 30)))
                got = ev.wait(timeout=preflight_timeout)
                with self._lock:
                    self._pending_preflight.pop(request_id, None)
                    resp = self._pending_preflight_result.pop(request_id, None)
                if not got or resp is None:
                    reason = "preflight_timeout" if not got else "preflight_error"
                    err_code = cbp.ERR_TIMEOUT if not got else cbp.ERR_ABORTED
                    ctt.mark_failed(job, reason)
                    self.send_fn(identity, cbp.build_transfer_error(
                        job.transfer_id, item_id, err_code, reason))
                    self.log("WARN", f"transfer preflight handshake: {reason} item={item_id} "
                                     f"identity={identity}")
                    return
                if not resp.get("allowed"):
                    reason = resp.get("reason", "preflight_rejected")
                    ctt.mark_failed(job, reason)
                    self.send_fn(identity, cbp.build_transfer_error(
                        job.transfer_id, item_id, cbp.ERR_ABORTED, reason))
                    self.log("WARN", f"transfer preflight rejected: {reason} item={item_id} "
                                     f"identity={identity}")
                    return
                with self._lock:
                    self._preflight_approved.add((identity, item_id))

            ctt.advance_job_session(job, ctt.TransferSessionState.transferring)
            if send_start:
                self.send_fn(identity, cbp.build_transfer_start(
                    job.transfer_id, item_id, blob_sha, source.total_bytes, cs,
                    kind=item.get("kind", cbm.KIND_BINARY), mime=item.get("mime", ""),
                    file_count=item.get("file_count", 0),
                    display_name=item.get("display_name", "")))

            start_index = max(0, int(resume_from))
            for c in source.iter_chunks(cs, start_index=start_index):
                self._sync_lane_wait(identity, item_id, job)
                if job.status == ctt.TransferStatus.cancelled:
                    return
                piece = c["data"]
                chunk_sha = c.get("sha256")
                self.send_fn(identity, cbp.build_transfer_chunk(
                    job.transfer_id, item_id, c["index"], c["offset"], piece, chunk_sha))
                ctt.update_progress(job, sent_bytes=c["offset"] + len(piece),
                                    completed_chunk_count=c["index"] + 1,
                                    missing_chunk_count=chunk_count - c["index"] - 1,
                                    next_chunk_index=c["index"] + 1)
                kib = self._transfer_settings()["max_kib_per_sec"]
                if kib > 0:
                    time.sleep(max(0.0, len(piece) / (kib * 1024.0)))

            if job.final_ack_requested:
                ack_event = threading.Event()
                pending_ack = {
                    "identity": identity, "item_id": item_id, "event": ack_event,
                    "status": None,
                }
                with self._lock:
                    if self._shutting_down:
                        ctt.mark_cancelled(job, "clipboard manager shut down")
                        return
                    self._pending_final_acks[job.transfer_id] = pending_ack
                    if self._shutting_down:
                        self._pending_final_acks.pop(job.transfer_id, None)
                        ctt.mark_cancelled(job, "clipboard manager shut down")
                        return
                    ctt.advance_job_session(job, ctt.TransferSessionState.finalizing)
                    ctt.update_progress(job, status=ctt.TransferStatus.awaiting_ack)
                transfer_settings = self._transfer_settings()
                timeout = max(0.001, transfer_settings["final_ack_timeout_ms"] / 1000.0)
                retry_interval = max(
                    0.001, transfer_settings["final_ack_retry_interval_ms"] / 1000.0)
                max_sends = 1 + transfer_settings["final_ack_retry_count"]
                deadline = time.monotonic() + timeout
                complete = cbp.build_transfer_complete(job.transfer_id, item_id, blob_sha)
                complete_send_error = None
                complete_sent = False
                try:
                    for attempt in range(max_sends):
                        if job.status in (ctt.TransferStatus.failed,
                                          ctt.TransferStatus.cancelled):
                            break
                        if attempt and time.monotonic() >= deadline:
                            break
                        try:
                            admitted = self._send_completion_if_admitted(
                                identity, complete)
                        except Exception as exc:
                            complete_send_error = exc
                            admitted = True
                            sent_this_attempt = False
                        else:
                            sent_this_attempt = admitted
                        if not admitted:
                            ctt.mark_cancelled(job, "clipboard manager shut down")
                            break
                        complete_sent = complete_sent or sent_this_attempt
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            break
                        ack_event.wait(timeout=min(retry_interval, remaining))
                        if pending_ack["status"] is not None:
                            break
                    if (complete_sent and pending_ack["status"] is None
                            and time.monotonic() < deadline):
                        ack_event.wait(timeout=deadline - time.monotonic())
                finally:
                    with self._lock:
                        if self._pending_final_acks.get(job.transfer_id) is pending_ack:
                            self._pending_final_acks.pop(job.transfer_id, None)
                if (pending_ack["status"] != cbp.ACK_FINAL_COMPLETE
                        or job.status in (ctt.TransferStatus.failed,
                                          ctt.TransferStatus.cancelled)):
                    if job.status not in (ctt.TransferStatus.failed,
                                          ctt.TransferStatus.cancelled):
                        error = (f"completion send failed: {complete_send_error}"
                                 if not complete_sent and complete_send_error is not None
                                 else "receiver finalization ACK timeout")
                        ctt.mark_failed(job, error)
                    return
            else:
                if not self._send_completion_if_admitted(
                        identity, cbp.build_transfer_complete(job.transfer_id, item_id, blob_sha)):
                    ctt.mark_cancelled(job, "clipboard manager shut down")
                    return
                if job.status == ctt.TransferStatus.failed:
                    return
            ctt.mark_completed(job)
            self.stats["sent_items"] += 1
            self.log("DEBUG", f"clipboard transfer sent {item_id} -> {identity} "
                              f"({source.total_bytes} bytes)")
        except Exception as e:
            ctt.mark_failed(job, str(e))
            self.send_fn(identity, cbp.build_transfer_error(
                job.transfer_id, item_id, self._error_code_for_exception(e), str(e)))
            self.log("WARN", f"clipboard transfer send failed {item_id} -> {identity}: {e}")
        finally:
            if source is not None:
                try:
                    source.cleanup()
                except Exception:
                    pass

    def _sync_lane_wait(self, identity, item_id, job):
        """A history-sync item waits between its chunks while input or the preview needs the line."""
        if not getattr(job, "background", False):
            return
        paused_at = None
        while True:
            busy = self._sync_busy()
            with self._lock:
                stop = self._shutting_down
            if not busy or stop or job.status == ctt.TransferStatus.cancelled:
                if paused_at is not None:
                    self.log("INFO", f"clipboard history item {item_id} -> {identity} goes on "
                                     f"after {time.monotonic() - paused_at:.1f} s")
                return
            if paused_at is None:
                paused_at = time.monotonic()
                self.log("INFO", f"clipboard history item {item_id} -> {identity} paused ({busy})")
            time.sleep(0.2)

    def _send_completion_if_admitted(self, identity, message):
        with self._completion_send_lock:
            with self._lock:
                if self._shutting_down or not self._accepting_work:
                    return False
            self.send_fn(identity, message)
            return True

    def _on_start(self, identity, msg):
        parsed = cbp.parse_transfer_start(msg)
        if parsed is None:
            self.log("WARN", f"rejected malformed clipboard transfer start from {identity}")
            return
        msg = parsed
        with self._lock:
            self._deleted_receive_items.discard((identity, msg["item_id"]))
        with self._lock:
            if not self._accepting_work or self._update_maintenance or self._shutting_down:
                self.send_fn(identity, cbp.build_transfer_error(
                    msg["transfer_id"], msg.get("item_id"), cbp.ERR_ABORTED, "shutting_down"))
                return
        s = self._transfer_settings()
        total_size = int(msg.get("total_size", 0) or 0)
        chunk_count = int(msg.get("chunk_count", 0) or 0)
        meta = None
        with self._lock:
            meta = (self._remote_meta.get(identity) or {}).get(msg.get("item_id"))
            if msg["transfer_id"] in self._assemblers:
                self.log("WARN", f"rejected duplicate clipboard transfer start from {identity}")
                return
        if meta:
            payload = meta.get("payload") or {}
            expected_payload_sha = payload.get("sha256")
            expected_payload_size = payload.get("size")
            if ((expected_payload_sha is not None and expected_payload_sha.lower() != msg["sha256"])
                    or (expected_payload_size is not None
                        and int(expected_payload_size) != msg["total_size"])):
                self.log("WARN", f"rejected clipboard transfer metadata mismatch from {identity}")
                return
        item = self._item_from_meta(meta, available=False) if meta else {
            "item_id": msg.get("item_id"),
            "sha256": msg.get("sha256", ""),
            "kind": msg.get("kind", cbm.KIND_BINARY),
            "mime": msg.get("mime", "application/octet-stream"),
            "size": int(msg.get("total_size", 0) or 0),
            "created_at": None,
            "seq": 0,
            "display_name": msg.get("display_name", ""),
            "preview_text": "",
            "preview_hash": "",
            "file_count": int(msg.get("file_count", 0) or 0),
            "total_file_size": int(msg.get("total_size", 0) or 0),
            "pinned": False,
            "available": False,
        }
        item_id = msg.get("item_id")
        # For preflight-handshake-approved transfers, skip redundant preflight.
        approved = (identity, item_id) in self._preflight_approved
        if not approved:
            preflight = self._receive_preflight(identity, item, allow_manual=True)
            if not preflight["allowed"]:
                reason = preflight.get("reason", "preflight_error")
                err_code = {"disk_full": cbp.ERR_DISK_FULL,
                            "too_large": cbp.ERR_TOO_LARGE}.get(reason, cbp.ERR_ABORTED)
                self.send_fn(identity, cbp.build_transfer_error(
                    msg["transfer_id"], msg.get("item_id"), err_code, reason))
                self.log("WARN", f"transfer preflight rejected: {reason} item={msg.get('item_id')}")
                return
        else:
            with self._lock:
                self._preflight_approved.discard((identity, item_id))
        use_disk = total_size > s["disk_assembler_threshold_bytes"]
        if use_disk:
            space = ctt.check_disk_space(self.store(identity).temp_dir, total_size)
            if not space.get("ok"):
                if meta and not self.store(identity).get_item(item["item_id"]):
                    failed_item = self._item_from_meta(meta, available=False,
                                                       transfer_status=ctt.TransferStatus.failed,
                                                       transfer_error="Nicht genug Speicherplatz")
                    self.store(identity).add_item(failed_item, data=None, enforce=self._enforce())
                    self._make_job_from_item(identity, failed_item, "receive",
                                             status=ctt.TransferStatus.failed,
                                             error="Nicht genug Speicherplatz")
                self.send_fn(identity, cbp.build_transfer_error(
                    msg["transfer_id"], msg.get("item_id"), cbp.ERR_DISK_FULL,
                    "Nicht genug Speicherplatz"))
                self.log("WARN", f"transfer blocked: insufficient disk space item={msg.get('item_id')} "
                                   f"required={space['required_bytes']} free={space['free_bytes']}")
                return
            fd, temp_path = tempfile.mkstemp(prefix=f"{msg['transfer_id']}_", suffix=".part",
                                            dir=self.store(identity).temp_dir)
            os.close(fd)
            try:
                asm = ctt.DiskChunkAssembler(total_size, chunk_count, msg.get("sha256"), temp_path)
            except Exception as e:
                try:
                    os.remove(temp_path)
                except OSError:
                    pass
                self.send_fn(identity, cbp.build_transfer_error(
                    msg["transfer_id"], msg.get("item_id"), self._error_code_for_exception(e), str(e)))
                self.log("WARN", f"clipboard receiver asm init failed for {msg.get('item_id')}: {e}")
                return
        else:
            asm = cbp.ChunkAssembler(total_size, chunk_count, msg.get("sha256"))

        job = self._make_job_from_item(identity, item, "receive",
                                       status=ctt.TransferStatus.running,
                                       transfer_id=msg["transfer_id"],
                                       chunk_count=chunk_count, total_bytes=total_size)
        ctt.advance_job_session(job, ctt.TransferSessionState.transferring)
        with self._lock:
            self._assemblers[msg["transfer_id"]] = {
                "identity": identity,
                "meta": copy.deepcopy(msg),
                "item_meta": copy.deepcopy(item),
                "asm": asm,
                "job": job,
                "cancelled": False,
                "finalizing": False,
                "io_lock": threading.Lock(),
            }

    def _on_chunk(self, identity, msg):
        parsed = cbp.parse_transfer_chunk(msg)
        if parsed is None:
            self.log("WARN", f"rejected malformed clipboard transfer chunk from {identity}")
            return
        with self._lock:
            entry = self._assemblers.get(parsed["transfer_id"])
        if not entry:
            return
        start = entry["meta"]
        index = parsed["chunk_index"]
        expected_length = min(start["chunk_size"], start["total_size"] - parsed["offset"])
        if (entry["identity"] != identity or parsed["item_id"] != start["item_id"]
                or index >= start["chunk_count"]
                or parsed["offset"] != index * start["chunk_size"]
                or expected_length <= 0 or parsed["size"] != expected_length):
            self.log("WARN", f"rejected mismatched clipboard transfer chunk from {identity}")
            return
        with entry["io_lock"]:
            if entry.get("cancelled"):
                return
            asm = entry["asm"]
            if (asm.total_size != start["total_size"]
                    or asm.chunk_count != start["chunk_count"]):
                self.log("WARN", f"rejected inconsistent clipboard transfer chunk from {identity}")
                return
            data = parsed["data"]
            if isinstance(asm, ctt.DiskChunkAssembler):
                status = asm.add_chunk(index, parsed["offset"], data, parsed["sha256"])
            else:
                status = asm.add_chunk(index, data, parsed["sha256"])
        job = entry.get("job")
        if job is not None and status == "ok":
            ctt.update_progress(job, received_bytes=entry["asm"].bytes_received,
                                completed_chunk_count=asm.completed_chunk_count,
                                missing_chunk_count=(asm.chunk_count
                                                     - asm.completed_chunk_count),
                                next_chunk_index=asm.next_index)
        if status == "hash_mismatch":
            # ask for a resume from the first missing index
            if job is not None:
                ctt.mark_retry(job, error="hash mismatch")
                if ctt.should_retry(job):
                    self.send_fn(identity, cbp.build_transfer_resume(
                        msg["transfer_id"], msg["item_id"], asm.next_index))
                else:
                    ctt.mark_failed(job, error="hash mismatch")
                    self.send_fn(identity, cbp.build_transfer_error(
                        msg["transfer_id"], msg["item_id"], cbp.ERR_HASH_MISMATCH,
                        "chunk hash mismatch"))

    def _on_resume(self, identity, msg):
        parsed = cbp.parse_transfer_resume(msg)
        if parsed is None:
            self.log("WARN", f"rejected malformed clipboard transfer resume from {identity}")
            return
        item_id = parsed["item_id"]
        next_index = parsed["next_index"]
        job = self._job_for_item(item_id)
        if (not job or job.transfer_id != parsed["transfer_id"]
                or job.direction not in ("send", "outgoing")
                or (job.session is not None and job.session.peer_identity != identity)
                or next_index > job.chunk_count):
            self.log("INFO", f"clipboard resume requested by {identity} from index {next_index}")
            return
        ctt.mark_retry(job, error=f"resume requested from {next_index}")
        if ctt.should_retry(job):
            self.log("INFO", f"clipboard resume requested by {identity} from index {next_index}")
            background = bool(getattr(job, "background", False))
            (self._sync_send_queue if background else self._transfer_queue).cancel(
                parsed["transfer_id"], "receiver requested transfer resume")
            self._queue_send_item(
                identity, item_id, resume_from=next_index, send_start=False,
                transfer_id=parsed["transfer_id"],
                final_ack_requested=job.final_ack_requested, background=background)
        else:
            ctt.mark_failed(job, error=f"resume limit reached from {next_index}")
            self.log("WARN", f"clipboard resume limit reached for {item_id}")

    def _on_complete(self, identity, msg):
        parsed = cbp.parse_transfer_complete(msg)
        if parsed is None:
            self.log("WARN", f"rejected malformed clipboard transfer completion from {identity}")
            return
        replay_ack = None
        check_persisted_receipt = False
        with self._lock:
            entry = self._assemblers.get(parsed["transfer_id"])
            if entry is None:
                receipt = self._completed_receipts.get(parsed["transfer_id"])
                if receipt is not None and receipt[3] <= time.monotonic():
                    self._completed_receipts.pop(parsed["transfer_id"], None)
                    receipt = None
                if receipt is None:
                    check_persisted_receipt = True
                elif receipt[:3] != (identity, parsed["item_id"], parsed["sha256"]):
                    self.log("WARN", f"rejected mismatched clipboard transfer completion replay "
                                     f"from {identity}")
                    return
                else:
                    check_persisted_receipt = True
            elif entry.get("finalizing"):
                return
            else:
                start = entry["meta"]
                if (entry["identity"] != identity or parsed["item_id"] != start["item_id"]
                        or parsed["sha256"] != start["sha256"]):
                    self.log("WARN", f"rejected mismatched clipboard transfer completion from {identity}")
                    return
                if not entry["asm"].is_complete():
                    self.log("WARN", f"rejected premature clipboard transfer completion from {identity}")
                    return
                entry["finalizing"] = True
        if check_persisted_receipt:
            if not self._has_persisted_completed_receipt(identity, parsed):
                return
            replay_ack = cbp.build_transfer_ack(
                parsed["transfer_id"], parsed["item_id"])
        if replay_ack is not None:
            self.send_fn(identity, replay_ack)
            return
        msg = parsed
        job = entry.get("job")
        st = self.store(identity)
        meta = entry.get("item_meta")
        asm = entry["asm"]
        committed = False
        commit_log = None
        expected_payload_sha = entry["meta"].get("sha256")
        if msg.get("sha256") != expected_payload_sha:
            self.stats["failed"] += 1
            if job is not None:
                ctt.mark_failed(job, "completion hash mismatch")
            try:
                asm.cleanup()
            except Exception:
                pass
            return
        temp_path = None
        try:
            if entry.get("cancelled"):
                return
            entry["io_lock"].acquire()
            if isinstance(asm, ctt.DiskChunkAssembler):
                result = asm.finalize()
                temp_path = result["path"]
                payload_data = None
                object_source_path = temp_path
                item = self._item_from_meta(meta, available=True) if meta else cbm.make_binary_item(
                    msg.get("sha256", result["sha256"]), result["size"], seq=0)
                try:
                    item = self._bind_received_payload(
                        item, result["sha256"], result["size"])
                    item = self._with_local_provider(item)
                except ValueError as exc:
                    self.stats["failed"] += 1
                    if job is not None:
                        ctt.mark_failed(job, str(exc))
                    return
                space = ctt.check_disk_space(st.dir, result["size"])
                if not space["ok"]:
                    self.stats["failed"] += 1
                    if job is not None:
                        ctt.mark_failed(job, "Nicht genug Speicherplatz")
                    self.send_fn(identity, cbp.build_transfer_error(
                        msg["transfer_id"], msg.get("item_id"), cbp.ERR_DISK_FULL,
                        "Nicht genug Speicherplatz"))
                    self.log("WARN", f"transfer blocked: insufficient disk space item={msg.get('item_id')} "
                                       f"required={space['required_bytes']} free={space['free_bytes']}")
                    return
                payload_sha = result["sha256"]
                payload_size = result["size"]
            else:
                try:
                    data = asm.assemble()
                except ValueError as e:
                    self.stats["failed"] += 1
                    if job is not None:
                        ctt.mark_failed(job, str(e))
                    self.send_fn(identity, cbp.build_transfer_error(
                        msg["transfer_id"], msg.get("item_id"), cbp.ERR_HASH_MISMATCH, str(e)))
                    self.log("WARN", f"clipboard transfer verify failed from {identity}: {e}")
                    return
                item = self._item_from_meta(meta, available=True) if meta else cbm.make_binary_item(
                    msg.get("sha256", cbm.sha256_bytes(data)), len(data), seq=0)
                try:
                    item = self._bind_received_payload(
                        item, cbm.sha256_bytes(data), len(data))
                    item = self._with_local_provider(item)
                except ValueError as exc:
                    self.stats["failed"] += 1
                    if job is not None:
                        ctt.mark_failed(job, str(exc))
                    return
                space = ctt.check_disk_space(st.dir, len(data))
                if not space["ok"]:
                    self.stats["failed"] += 1
                    if job is not None:
                        ctt.mark_failed(job, "Nicht genug Speicherplatz")
                    self.send_fn(identity, cbp.build_transfer_error(
                        msg["transfer_id"], msg.get("item_id"), cbp.ERR_DISK_FULL,
                        "Nicht genug Speicherplatz"))
                    self.log("WARN", f"transfer blocked: insufficient disk space item={msg.get('item_id')} "
                                       f"required={space['required_bytes']} free={space['free_bytes']}")
                    return
                payload_data = data
                object_source_path = None
                payload_sha = cbm.sha256_bytes(data)
                payload_size = len(data)

            if job is None or job.session is None:
                raise ValueError("receiver finalization has no transfer session")
            completed_session = ctt.TransferSession.from_snapshot(job.session.snapshot())
            progress = completed_session.progress
            progress["payload_sha256"] = msg["sha256"]
            completed_session.update_progress(remaining_bytes=0, progress=progress)
            ctt._advance_session_state(completed_session, ctt.TransferSessionState.completed)
            completed_snapshot = completed_session.snapshot()
            with self._lock:
                commit_allowed = (not entry.get("cancelled")
                                  and (identity, item["item_id"])
                                  not in self._deleted_receive_items)
                if commit_allowed:
                    st.commit_received_item(
                        item, completed_snapshot, data=payload_data,
                        object_source_path=object_source_path, enforce=self._enforce(),
                        make_current=(item["item_id"] == self._remote_current.get(identity)),
                        replace_existing=bool(st.get_item(item["item_id"])),
                        received_cache=self._received_cache_record(
                            identity, item, payload_sha, payload_size))
                    committed = True
            if not commit_allowed:
                return
            commit_log = (f"clipboard item received from {identity}: {item['item_id']} "
                          f"({payload_size} bytes, {item.get('kind')})")
            self.stats["received_items"] += 1
            job.session = completed_session
            ctt.mark_completed(job)
            with self._lock:
                now = time.monotonic()
                expired = [transfer_id for transfer_id, receipt
                           in self._completed_receipts.items() if receipt[3] <= now]
                for transfer_id in expired:
                    self._completed_receipts.pop(transfer_id, None)
                self._completed_receipts.pop(msg["transfer_id"], None)
                self._completed_receipts[msg["transfer_id"]] = (
                    identity, msg["item_id"], msg["sha256"],
                    now + _COMPLETED_RECEIPT_TTL_SECONDS)
                while len(self._completed_receipts) > _MAX_COMPLETED_RECEIPTS:
                    self._completed_receipts.pop(next(iter(self._completed_receipts)))
        except Exception as exc:
            self.stats["failed"] += 1
            if job is not None:
                session = job.session
                job.session = None
                try:
                    ctt.mark_failed(job, str(exc))
                finally:
                    job.session = session
            self.send_fn(identity, cbp.build_transfer_error(
                msg.get("transfer_id", "-"), msg.get("item_id", ""),
                self._error_code_for_exception(exc), str(exc)))
            self.log("WARN", f"clipboard receive finalization failed from {identity}: {exc}")
        finally:
            if entry.get("io_lock") and entry["io_lock"].locked():
                entry["io_lock"].release()
            if isinstance(asm, ctt.DiskChunkAssembler):
                try:
                    asm.cleanup()
                except Exception:
                    pass
            with self._lock:
                if self._assemblers.get(msg["transfer_id"]) is entry:
                    self._assemblers.pop(msg["transfer_id"], None)
        if committed:
            try:
                self.log("INFO", commit_log)
            except Exception:
                pass
            try:
                self._evict_cache_if_needed(identity)
            except Exception as exc:
                self.log("WARN", f"clipboard cache eviction failed after receive commit: {exc}")
            try:
                self.send_fn(identity, cbp.build_transfer_ack(
                    msg["transfer_id"], msg["item_id"]))
            except Exception as exc:
                self.log("WARN", f"clipboard final ACK delivery failed to {identity}: {exc}")

    def _has_persisted_completed_receipt(self, identity, completion):
        st = self.store(identity)
        snapshot = st.transfer_sessions_snapshot().get(completion["transfer_id"])
        try:
            session = ctt.TransferSession.from_snapshot(snapshot)
        except (TypeError, ValueError):
            return False
        if (session.state != ctt.TransferSessionState.completed
                or session.direction not in ("receive", "incoming")
                or session.profile != profile_dir_name(identity)
                or session.peer_identity != identity
                or session.item_id != completion["item_id"]
                or session.progress.get("payload_sha256") != completion["sha256"]):
            return False
        item = st.get_item(completion["item_id"])
        if not item:
            return False
        payload = item.get("payload") or {}
        if (payload.get("sha256") != completion["sha256"]
                or payload.get("size") != session.logical_bytes):
            return False
        if st.verify_object(item["sha256"], payload["size"], completion["sha256"],
                            local_device_id=self.device_id):
            return True
        try:
            invalidated = st.invalidate_completed_receipt(
                completion["transfer_id"], completion["item_id"], item["sha256"],
                local_device_id=self.device_id)
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            self.log("WARN", f"clipboard completed receipt invalidation failed: {exc}")
            with self._lock:
                job = self._jobs.get(completion["transfer_id"])
                if job is not None:
                    job.status = ctt.TransferStatus.failed
                    job.error = ("persisted clipboard object integrity failure; "
                                 "quarantine retry required")
            return False
        with self._lock:
            affected_items = invalidated["affected_item_ids"]
            affected_hashes = invalidated["affected_hashes"]
            removed_transfers = invalidated["removed_transfer_ids"]
            for transfer_id, receipt in list(self._completed_receipts.items()):
                if (transfer_id in removed_transfers or receipt[1] in affected_items
                        or receipt[2] in affected_hashes):
                    self._completed_receipts.pop(transfer_id, None)
            for transfer_id, job in self._jobs.items():
                if transfer_id not in removed_transfers and job.item_id not in affected_items:
                    continue
                job.status = ctt.TransferStatus.failed
                job.error = "persisted clipboard object is missing or corrupt"
                if job.session is not None:
                    failed = job.session.snapshot()
                    failed["state"] = ctt.TransferSessionState.failed
                    failed["error"] = {
                        "code": "persisted_object_invalid",
                        "message": job.error,
                        "retryable": True,
                    }
                    failed["updated_at"] = max(time.time(), failed["updated_at"])
                    job.session = ctt.TransferSession.from_snapshot(failed)
        return False

    def _on_ack(self, identity, msg):
        parsed = cbp.parse_transfer_ack(msg)
        if parsed is None:
            self.log("WARN", f"rejected malformed clipboard transfer ACK from {identity}")
            return
        with self._lock:
            pending = self._pending_final_acks.get(parsed["transfer_id"])
            if (pending is None or pending["identity"] != identity
                    or pending["item_id"] != parsed["item_id"]):
                return
            pending["status"] = parsed["status"]
            pending["event"].set()

    def _on_error(self, identity, msg):
        parsed = cbp.parse_transfer_error(msg)
        if parsed is None:
            self.log("WARN", f"rejected malformed clipboard transfer error from {identity}")
            return
        with self._lock:
            job = self._jobs.get(parsed["transfer_id"])
        if parsed["transfer_id"] != "-" and (job is None
                or job.item_id != parsed["item_id"]
                or (job.session is not None and job.session.peer_identity != identity)):
            self.log("WARN", f"rejected mismatched clipboard transfer error from {identity}")
            return
        self.stats["failed"] += 1
        if job is not None:
            ctt.mark_failed(job, parsed["message"] or parsed["code"])
        with self._lock:
            pending = self._pending_final_acks.get(parsed["transfer_id"])
            if pending is not None:
                pending["status"] = "failed"
                pending["event"].set()
            entry = self._assemblers.pop(parsed["transfer_id"], None)
        if entry is not None:
            try:
                entry["asm"].cleanup()
            except Exception:
                pass
        self.log("WARN", f"clipboard transfer error from {identity}: "
                         f"{parsed['code']} {parsed['message']}")

    # ── helpers ─────────────────────────────────────────────────────
    @staticmethod
    def _item_from_meta(meta, available, transfer_status=None, transfer_error=None):
        it = copy.deepcopy(meta)
        it["seq"] = 0
        it["pinned"] = False
        it["available"] = bool(available)
        if isinstance(meta.get("metadata"), dict):
            it["metadata"] = dict(meta["metadata"])
        if transfer_status or transfer_error:
            md = dict(it.get("metadata", {}) or {})
            if transfer_status:
                md["transfer_status"] = transfer_status
            if transfer_error:
                md["transfer_error"] = transfer_error
            it["metadata"] = md
        return cbm.version_item(it, payload_state="cached" if available else "metadata_only")

    @staticmethod
    def _bind_received_payload(item, payload_sha256, payload_size):
        it = copy.deepcopy(item)
        payload = dict(it.get("payload") or {})
        if payload.get("encoding", "raw") == "raw" and it.get("sha256") != payload_sha256:
            raise ValueError("payload content hash mismatch")
        payload["sha256"] = payload_sha256
        payload["size"] = int(payload_size)
        it["payload"] = payload
        return cbm.version_item(it, payload_state="cached")

    def _received_cache_record(self, identity, item, payload_sha256, payload_size):
        content_sha = item.get("sha256", "")
        if cbm.is_valid_sha256(content_sha) and self._cache_enabled():
            providers = [{"device_id": identity.split(":", 1)[1]
                          if identity.startswith("device:") else identity,
                          "state": "available", "last_seen_at": time.time()}]
            return content_sha, payload_sha256, payload_size, providers
        return None

    def _cache_enabled(self):
        return bool(self._settings().get("cache_received_payloads", True))

    def _global_cache_enforce(self):
        """Enforce cache_max_total_gb limit across all stores with proper dedup accounting."""
        limit_gb = float(self._settings().get("cache_max_total_gb", 10.0))
        limit_bytes = int(limit_gb * 1e9)
        stores = []
        protected = set()
        with self._lock:
            for identity, st in list(self._stores.items()):
                stores.append((identity, st))
                protected |= st.cache_protected_hashes()
                protected |= st.active_lease_hashes()
            for job in list(self._jobs.values()):
                if job.status in (ctt.TransferStatus.running, ctt.TransferStatus.pending,
                                  ctt.TransferStatus.retrying):
                    for _, st in stores:
                        item = st.get_item(job.item_id)
                        if item and item.get("sha256"):
                            protected.add(item["sha256"])
                            break

        cache_by_hash = {}
        for _, st in stores:
            for content_sha, entry in st.cache_entries_snapshot().items():
                if not cbm.is_valid_sha256(content_sha) or not isinstance(entry, dict):
                    continue
                record = cache_by_hash.setdefault(content_sha, {
                    "size": 0, "last_access": 0, "stores": [],
                })
                record["size"] = max(record["size"], entry.get("payload_size", 0) or 0)
                record["last_access"] = max(
                    record["last_access"], entry.get("last_access", 0) or 0)
                record["stores"].append(st)

        total_before = sum(record["size"] for record in cache_by_hash.values())
        if total_before <= limit_bytes:
            return {"limit_satisfied": True, "freed_bytes": 0,
                    "remaining_bytes": total_before, "limit_bytes": limit_bytes}
        remaining_excess = total_before - limit_bytes
        total_freed = 0
        candidates = sorted(
            ((content_sha, record) for content_sha, record in cache_by_hash.items()
             if content_sha not in protected),
            key=lambda pair: (pair[1]["last_access"], pair[0]))
        for content_sha, record in candidates:
            if remaining_excess <= 0:
                break
            removed = False
            for st in record["stores"]:
                removed = st.remove_cache_entry(
                    content_sha, local_device_id=self.device_id) or removed
            if removed:
                freed = record["size"]
                remaining_excess -= freed
                total_freed += freed
        total_after = total_before - total_freed
        limit_satisfied = total_after <= limit_bytes
        return {
            "limit_satisfied": limit_satisfied,
            "freed_bytes": total_freed,
            "remaining_bytes": total_after,
            "limit_bytes": limit_bytes,
            "over_bytes": max(0, total_after - limit_bytes) if not limit_satisfied else 0,
        }

    def _evict_cache_if_needed(self, identity, force=False):
        if not self._cache_enabled() and not force:
            return {}
        st = self.store(identity)
        st.remove_ghost_cache_entries()
        with self._lock:
            protected = st.cache_protected_hashes()
            for job in list(self._jobs.values()):
                if job.status in (ctt.TransferStatus.running, ctt.TransferStatus.pending,
                                  ctt.TransferStatus.retrying):
                    for _ident, _st in list(self._stores.items()):
                        item = _st.get_item(job.item_id)
                        if item and item.get("sha256"):
                            protected.add(item["sha256"])
                            break
            protected |= st.active_lease_hashes()
        max_cache_mb = int(self._settings().get("cache_max_mb", 256))
        target_bytes = max_cache_mb * 1024 * 1024
        snap = st.cache_snapshot()
        current_bytes = snap.get("unique_bytes", 0)
        result = {}
        if current_bytes > target_bytes:
            # Only the excess is evicted (LRU, unprotected). An unbounded
            # evict_cache() would retire every unprotected V2 item and free
            # its objects even while the cache is under budget.
            result = st.evict_cache(protected_hashes=protected,
                                    target_unique_bytes=current_bytes - target_bytes,
                                    local_device_id=self.device_id)
        self._global_cache_enforce()
        return result

    # ── materialization leases ──────────────────────────────────────
    def retire_leases_for_sequence(self, current_sequence):
        """A newer clipboard sequence retires every lease bound to an older one.

        Retired leases become stale (tree retained); leases older than the
        configured temp cleanup age are then removed. Never fatal: lease
        bookkeeping must not interrupt clipboard capture.
        """
        try:
            current = int(current_sequence)
        except (TypeError, ValueError):
            return {}
        with self._lock:
            stores = list(self._stores.items())
        max_age = self._temp_cleanup_max_age_hours()
        retired = {}
        for identity, st in stores:
            try:
                stale = st.release_stale_leases(current)
                if stale:
                    retired[identity] = stale
                st.cleanup_leases(max_age)
            except Exception as exc:
                self.log("WARN", f"clipboard lease retirement failed for {identity}: {exc}")
        return retired

    # ── GUI/control helpers ─────────────────────────────────────────
    def list_items(self, identity):
        return self.store(identity).list_items()

    def get_text(self, identity, item_id):
        data = self.store(identity).get_data(item_id)
        if data is None:
            return None
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            return None

    def get_html(self, identity, item_id):
        it = self.store(identity).get_item(item_id)
        if not it or it.get("kind") != cbm.KIND_HTML:
            return None
        return self.store(identity).get_data(item_id)

    def item_kind(self, identity, item_id):
        it = self.store(identity).get_item(item_id)
        return it.get("kind") if it else None

    def materialize_files(self, identity, item_id, dest_root):
        result = self.materialize_files_result(identity, item_id, dest_root)
        return result.get("paths") if result.get("ok") else None

    def materialize_files_result(self, identity, item_id, dest_root):
        if not self._begin_local_operation():
            return {"ok": False, "error": "clipboard manager is shut down"}
        try:
            return self._materialize_files_result(identity, item_id, dest_root)
        finally:
            self._end_local_operation()

    def _materialize_files_result(self, identity, item_id, dest_root):
        """Return absolute file paths for a file/batch item so they can be put on
        the Windows clipboard (CF_HDROP).

        Locally-captured items return their original source paths (no copy).
        Received items are unpacked from their zip bundle into ``dest_root/item``.
        Returns {ok, paths, error}. The compat wrapper ``materialize_files`` still
        returns the list or None.
        """
        st = self.store(identity)
        it = st.get_item(item_id)
        if not it or it.get("kind") not in (cbm.KIND_FILE, cbm.KIND_FILE_BATCH):
            return {"ok": False, "error": "not file/batch"}
        local = cf.local_source_paths(it)
        if local:
            return {"ok": True, "paths": local}
        if (it.get("payload") or {}).get("encoding") == "object_manifest_v2":
            return self._materialize_v2_result(st, identity, item_id, dest_root)
        object_path = st.get_object_path_for_item(item_id)
        if not object_path:
            return {"ok": False, "error": "file data not present (download/retry)"}
        required = int(it.get("total_file_size", 0) or it.get("size", 0) or 0)
        space = ctt.check_disk_space(dest_root, required)
        if not space["ok"]:
            self.log("WARN", f"transfer blocked: insufficient disk space item={item_id} "
                              f"required={space['required_bytes']} free={space['free_bytes']}")
            return {"ok": False, "error": "Nicht genug Speicherplatz", "space": space}
        dest = os.path.join(dest_root, profile_dir_name(identity), item_id)
        try:
            paths = cf.unpack_bundle_roots_file(
                object_path, dest,
                expected_logical_bytes=required,
                expected_file_count=int(it.get("file_count", 0) or 0),
                hard_item_bytes=self._hard_item_bytes())
            for path in paths:
                try:
                    csrc.mark_active(path)
                except Exception:
                    pass
            try:
                st.set_lease(item_id, dest)
            except Exception:
                pass
            return {"ok": True, "paths": paths, "lease": True}
        except Exception as e:
            self.log("WARN", f"clipboard unpack failed: {e}")
            return {"ok": False, "error": f"unpack failed: {e}"}

    def _materialize_v2_result(self, st, identity, item_id, dest_root):
        """Materialize a published object_manifest_v2 item by hardlink or verified copy."""
        try:
            manifest = st.v2_manifest_for_item(item_id)
        except Exception as e:
            self.log("WARN", f"clipboard v2 manifest unavailable item={item_id}: {e}")
            manifest = None
        if manifest is None:
            return {"ok": False, "error": "file data not present (download/retry)"}
        required = int(manifest.get("total_size", 0) or 0)
        space = ctt.check_disk_space(dest_root, required)
        if not space["ok"]:
            self.log("WARN", f"transfer blocked: insufficient disk space item={item_id} "
                              f"required={space['required_bytes']} free={space['free_bytes']}")
            return {"ok": False, "error": "Nicht genug Speicherplatz", "space": space}
        dest = os.path.join(dest_root, profile_dir_name(identity), item_id)
        try:
            result = cmat.materialize_manifest(
                st.object_store_v2, manifest, dest, hard_item_bytes=self._hard_item_bytes())
        except cmat.MaterializationError as e:
            self.log("WARN", f"clipboard materialization failed item={item_id} code={e.code}")
            return {"ok": False, "error": f"materialization failed: {e}", "code": e.code}
        except Exception as e:
            self.log("WARN", f"clipboard materialization failed item={item_id}: {e}")
            return {"ok": False, "error": f"materialization failed: {e}"}
        paths = list(result.roots)
        for path in paths:
            try:
                csrc.mark_active(path)
            except Exception:
                pass
        try:
            st.set_lease(item_id, dest)
        except Exception:
            pass
        self.log("INFO", f"clipboard materialized item={item_id} strategy={result.strategy} "
                         f"linked={result.linked_files} copied={result.copied_files} "
                         f"bytes={result.bytes}")
        lease_only = False
        if not self._cache_enabled():
            # Section 20: with the received cache disabled the bytes belong to the
            # lease alone. Retire the store objects now; hardlinked lease files
            # keep their data until the lease tree is removed, copies are freed
            # immediately. No persistent object or ZIP remains after lease end.
            try:
                lease_only = bool(st.retire_v2_item_objects(item_id, local_device_id=self.device_id))
            except Exception as e:
                self.log("WARN", f"clipboard lease-only retirement failed item={item_id}: {e}")
            if lease_only:
                self._log_stream_v2(
                    f"stream_v2 cleanup item={item_id} cause=lease_only strategy={result.strategy}")
        return {"ok": True, "paths": paths, "lease": True, "strategy": result.strategy,
                "lease_only": lease_only}

    def delete_item(self, identity, item_id):
        st = self.store(identity)
        with self._lock:
            self._deleted_receive_items.add((identity, item_id))
        st.release_leases_for_item(item_id)
        self._remove_item_transfer_state(item_id, identity)
        deleted = st.delete_item(item_id)
        return deleted

    def delete_items(self, identity, item_ids):
        """Delete the selected items of one profile at once (no confirmation).

        Same lifecycle as ``delete_item`` per id, but one index write. Returns
        the ids that were deleted. The Windows clipboard is left unchanged,
        also when the current item is among them.
        """
        st = self.store(identity)
        ids = [item_id for item_id in dict.fromkeys(item_ids)
               if isinstance(item_id, str) and item_id]
        with self._lock:
            for item_id in ids:
                self._deleted_receive_items.add((identity, item_id))
        for item_id in ids:
            st.release_leases_for_item(item_id)
            self._remove_item_transfer_state(item_id, identity)
        return st.delete_items(ids)

    def clear_area(self, identity, pinned):
        """Delete every pinned (``pinned=True``) or every not pinned item of a
        profile; the other area stays. Same lifecycle as ``delete_items``.

        Clearing the not pinned area also cancels receives of new items still
        running for the profile, because they would land there. Returns the
        deleted ids.
        """
        pinned = bool(pinned)
        items = self.store(identity).list_items()
        known = {item.get("item_id") for item in items}
        item_ids = [item.get("item_id") for item in items
                    if bool(item.get("pinned")) == pinned]
        if not pinned:
            with self._lock:
                for entry in self._assemblers.values():
                    item_id = entry["meta"]["item_id"]
                    if (entry.get("identity") == identity and item_id not in known
                            and item_id not in item_ids):
                        item_ids.append(item_id)
        return self.delete_items(identity, item_ids)

    def clear(self, identity):
        item_ids = [item.get("item_id") for item in self.store(identity).list_items()]
        with self._lock:
            for entry in self._assemblers.values():
                if entry.get("identity") == identity:
                    item_id = entry["meta"]["item_id"]
                    self._deleted_receive_items.add((identity, item_id))
                    entry["cancelled"] = True
                    if item_id not in item_ids:
                        item_ids.append(item_id)
        for item_id in item_ids:
            with self._lock:
                self._deleted_receive_items.add((identity, item_id))
            self._remove_item_transfer_state(item_id, identity)
        cleared = self.store(identity).clear()
        return cleared

    def _remove_item_transfer_state(self, item_id, identity=None):
        cancelled_ids = []
        cleanup_entries = []
        self._cancel_stream_v2_for_item(item_id, identity)
        with self._lock:
            transfer_ids = [transfer_id for transfer_id, job in self._jobs.items()
                            if job.item_id == item_id]
            for transfer_id in transfer_ids:
                self._jobs.pop(transfer_id, None)
                entry = self._assemblers.get(transfer_id)
                if entry is not None and (identity is None or entry["identity"] == identity):
                    entry["cancelled"] = True
                    if not entry.get("finalizing"):
                        cleanup_entries.append((transfer_id, entry))
                cancelled_ids.append(transfer_id)
            self._jobs_by_item.pop(item_id, None)
        for transfer_id in cancelled_ids:
            self._transfer_queue.cancel(transfer_id, "clipboard item removed")
            self._sync_send_queue.cancel(transfer_id, "clipboard item removed")
        for transfer_id, entry in cleanup_entries:
            with entry["io_lock"]:
                try:
                    entry["asm"].cleanup()
                except Exception:
                    pass
            with self._lock:
                if self._assemblers.get(transfer_id) is entry:
                    self._assemblers.pop(transfer_id, None)

    def reset_current(self, identity):
        """Reset current_item_id to None (e.g. clipboard was cleared externally)."""
        return self.store(identity).reset_current()

    def enable_provider(self):
        """Re-enable this device as an available content provider."""
        self._provider_enabled = True

    def disable_provider(self):
        """Stop offering this device as a content provider.

        Future items will mark this device's provider state as
        "unavailable".  Existing items are not retroactively changed.
        """
        self._provider_enabled = False

    def provider_snapshot(self):
        """Return provider state including registry and enabled flag."""
        with self._lock:
            registry = {d: dict(e) for d, e in self._providers.items()}
        return {"provider_enabled": self._provider_enabled, "registry": registry}

    def set_pinned(self, identity, item_id, pinned):
        return self.store(identity).set_pinned(item_id, pinned)

    def mark_current(self, identity, item_id):
        """Persist an item as current after a successful Windows clipboard write."""
        return self.store(identity).set_current(item_id)

    def perform_windows_write(self, identity, item_id, formats, primary_format, digest,
                              write_fn, sequence_fn, mark_current=True):
        """Run one Windows write and commit suppression/current state on success.

        ``mark_current=False`` is for text FlowShift derives from an item (the
        copy button of a file card): the watcher still recognizes the write as
        FlowShift's own and records no new item, but the clipboard does not
        hold the item itself, so it does not become current.
        """
        if not self._begin_local_operation():
            return False
        try:
            with self._windows_write_lock:
                before = int(sequence_fn() or 0)
                token = self._write_suppressor.prepare(
                    item_id, formats, primary_format, digest, before)
                success = False
                write_sequence = None
                try:
                    result = write_fn()
                    if isinstance(result, tuple) and len(result) == 2:
                        success = bool(result[0])
                        write_sequence = int(result[1] or 0)
                    else:
                        success = bool(result)
                    return success
                finally:
                    after = (write_sequence if write_sequence is not None
                             else int(sequence_fn() or 0))
                    self._write_suppressor.finish(token, success, after)
                    if success and mark_current:
                        try:
                            self.mark_current(identity, item_id)
                        except Exception as exc:
                            self.log("WARN", f"clipboard current-item persistence failed: {exc}")
                        try:
                            st = self.store(identity)
                            st.bind_lease_sequence(item_id, after)
                        except Exception as exc:
                            self.log("WARN", f"clipboard lease binding failed: {exc}")
                        # A later FlowShift write retires the previous sequence's leases.
                        if after:
                            self.retire_leases_for_sequence(after)
        finally:
            self._end_local_operation()

    def consume_write_suppression(self, sequence, observed_formats, primary_format, digest):
        return self._write_suppressor.consume(
            sequence, observed_formats, primary_format, digest)

    def write_suppression_snapshot(self):
        return self._write_suppressor.snapshot()

    @staticmethod
    def text_digest(text):
        return cbe.text_digest(text)

    @staticmethod
    def bytes_digest(data):
        return cbe.bytes_digest(data)

    @staticmethod
    def file_list_digest(paths):
        return cbe.file_list_digest(paths)

    def progress_snapshot(self):
        """item_id -> unified transfer progress records for the UI progressbars."""
        out = {}
        with self._lock:
            jobs = {item_id: self._jobs.get(transfer_id)
                    for item_id, transfer_id in self._jobs_by_item.items()}
            for key, job in self._jobs.items():
                if key == getattr(job, "item_id", None):
                    jobs[key] = job
            stores = dict(self._stores)
        auto_limit = int(self._settings().get("max_auto_transfer_mb", 100)) * 1024 * 1024
        for st in stores.values():
            for item in st.list_items():
                iid = item.get("item_id")
                if not iid:
                    continue
                job = jobs.get(iid)
                out[iid] = ctt.progress_from_item(item, job, auto_limit_bytes=auto_limit)
        return out

    def activity_snapshot(self):
        """Return all clipboard work relevant to safe runtime shutdown/update."""
        blocking_statuses = (
            ctt.TransferStatus.pending,
            ctt.TransferStatus.running,
            ctt.TransferStatus.retrying,
            ctt.TransferStatus.paused,
        )
        with self._lock:
            jobs = list(self._jobs.values())
            assembler_ids = sorted(self._assemblers)
            accepting = self._accepting_work
            update_maintenance = self._update_maintenance
            shutting_down = self._shutting_down
            shutdown_complete = self._shutdown_complete
            local_operations = self._active_local_operations
        status_counts = {}
        for job in jobs:
            status = getattr(job, "status", None)
            if status in blocking_statuses:
                status_counts[status] = status_counts.get(status, 0) + 1
        queue_activity = self._transfer_queue.activity_snapshot()
        sync_lane = self._sync_send_queue.activity_snapshot()
        if sync_lane.get("blocking"):
            queue_activity = dict(queue_activity, blocking=True, sync_lane=sync_lane)
        blocking_jobs = sum(status_counts.values())
        # Update idle gate: V2 stages join the legacy blockers. Failure of the
        # V2 accounting must never hide the legacy answer, so fall back to it.
        try:
            transfer_activity = self.transfer_activity_state()
        except Exception as exc:  # pragma: no cover - defensive fallback
            self.log("WARN", f"transfer_activity_state failed: {exc}")
            transfer_activity = None
        v2_busy = bool(transfer_activity and transfer_activity["busy"])
        blocking = bool(blocking_jobs or assembler_ids or local_operations
                        or queue_activity.get("blocking") or v2_busy)
        if blocking and update_maintenance and transfer_activity is not None \
                and transfer_activity["busy"]:
            self._log_update_deferral(transfer_activity)
        return {
            "accepting": bool(accepting and not update_maintenance),
            "update_maintenance": update_maintenance,
            "shutting_down": shutting_down,
            "shutdown_complete": shutdown_complete,
            "blocking": blocking,
            "blocking_jobs": blocking_jobs,
            "blocking_job_statuses": status_counts,
            "active_assemblers": len(assembler_ids),
            "assembler_transfer_ids": assembler_ids,
            "active_local_operations": local_operations,
            "transfer_queue": queue_activity,
            "transfer_activity": transfer_activity,
            "write_suppression": self.write_suppression_snapshot(),
        }

    def diagnostics(self, identity):
        """Return clipboard runtime diagnostics for the given profile."""
        st = self.store(identity)
        items = st.list_items()
        cache = st.cache_snapshot()
        leases = st.lease_snapshot()
        activity = self.activity_snapshot()
        return {
            "profile_id": st.profile_id,
            "store": {
                "item_count": len(items),
                "total_bytes": st.total_size(),
                "available_count": sum(1 for it in items if it.get("available")),
                "pinned_count": sum(1 for it in items if it.get("pinned")),
            },
            "cache": cache,
            "leases": leases,
            "activity": activity,
            "stream_v2": self.stream_v2_status(),
        }

    def shutdown(self, timeout=5.0):
        """Stop admission and tear down transfer resources within ``timeout``."""
        timeout = max(0.0, float(timeout))
        deadline = time.monotonic() + timeout
        with self._completion_send_lock:
            with self._lock:
                self._accepting_work = False
                self._update_maintenance = True
                self._shutting_down = True
                self._completed_receipts.clear()
                pending_final_acks = list(self._pending_final_acks.items())
                self._pending_final_acks.clear()
                for transfer_id, pending in pending_final_acks:
                    pending["status"] = "cancelled"
                    job = self._jobs.get(transfer_id)
                    if job is not None and job.status not in (
                            ctt.TransferStatus.completed, ctt.TransferStatus.failed,
                            ctt.TransferStatus.cancelled):
                        ctt.mark_cancelled(job, "clipboard manager shut down")
                    pending["event"].set()

        queue_complete = self._transfer_queue.shutdown(
            timeout=max(0.0, deadline - time.monotonic()), cancel_pending=True)
        queue_complete = self._sync_send_queue.shutdown(
            timeout=max(0.0, deadline - time.monotonic()), cancel_pending=True) and queue_complete
        with self._lock:
            self._sync.clear()
        self._sync_wake.set()
        self._shutdown_stream_v2_sessions(deadline)

        with self._lock:
            while self._active_local_operations:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._activity_changed.wait(timeout=remaining)
            local_complete = self._active_local_operations == 0
            entries = list(self._assemblers.values()) if local_complete else []
            if local_complete:
                self._assemblers.clear()
                self._completed_receipts.clear()

        cleanup_complete = True
        for entry in entries:
            job = entry.get("job")
            if job is not None and job.status not in (
                    ctt.TransferStatus.completed, ctt.TransferStatus.failed,
                    ctt.TransferStatus.cancelled):
                ctt.mark_cancelled(job, "clipboard manager shut down")
            asm = entry.get("asm")
            if isinstance(asm, ctt.DiskChunkAssembler):
                try:
                    asm.cleanup()
                    if (os.path.exists(asm.temp_path)
                            or os.path.exists(csrc.active_marker_path(asm.temp_path))):
                        cleanup_complete = False
                except Exception as exc:
                    cleanup_complete = False
                    self.log("WARN", f"clipboard assembler cleanup failed: {exc}")

        with self._lock:
            if queue_complete and local_complete:
                for job in self._jobs.values():
                    if job.status in (
                            ctt.TransferStatus.pending, ctt.TransferStatus.running,
                            ctt.TransferStatus.retrying, ctt.TransferStatus.paused):
                        ctt.mark_cancelled(job, "clipboard manager shut down")
            jobs_complete = not any(
                job.status in (
                    ctt.TransferStatus.pending, ctt.TransferStatus.running,
                    ctt.TransferStatus.retrying, ctt.TransferStatus.paused)
                for job in self._jobs.values())
            assemblers_complete = not self._assemblers
            self._shutdown_complete = bool(
                queue_complete and local_complete and assemblers_complete
                and jobs_complete and cleanup_complete)
            return self._shutdown_complete
