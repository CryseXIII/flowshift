"""Update history of this PC: every update step with time, version and source.

Viktor 30.11.: LAPTOP-K85O4NIN got ``0.7.8`` after four manual runs of the
install script, and neither PC showed whether the connection between them had
also offered, transferred or installed an update. Since ``0.7.9`` every
FlowShift keeps one short history in ``%ProgramData%\\FlowShift\\updates\\
update_history.json`` and shows it under Settings > Software Update ("Update
history", "Last installed: version, when, from where").

Sources: ``github`` (Stable), ``forgejo`` (Development), ``peer`` (another PC
over the connection, with its name) and ``manual`` (install script, USB package
or Setup.exe started by hand). A version change that none of them explains is
recorded as ``unknown`` at the next start: nothing gets installed without an
entry.

Events on this PC (receiver of an update) and about the other PC (sender):

- ``offer_received`` / ``declined`` / ``transferred`` / ``install_started`` /
  ``installed`` / ``install_failed``: what happened here;
- ``offered`` / ``peer_declined`` / ``peer_no_answer`` / ``peer_transferred`` /
  ``peer_installed`` / ``peer_failed`` / ``install_requested``: what this PC
  did for another PC and what that PC answered.

Only plain fields are stored (codes, versions, times, PC names, one bounded
reason line); no paths and no access data. ``record`` never raises: a full disk
only loses the entry, never the update.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import threading
import uuid

FILE_NAME = "update_history.json"
SCHEMA_VERSION = 1
MAX_ENTRIES = 200
# The same step for the same PC and version again within this time (every new
# link offers again, a declined offer is declined again) is not a new entry.
# Install steps are always recorded.
REPEAT_SECONDS = 6 * 3600
ALWAYS_RECORDED = frozenset({"first_seen", "installed", "install_started", "install_failed"})

SOURCE_GITHUB = "github"
SOURCE_FORGEJO = "forgejo"
SOURCE_PEER = "peer"
SOURCE_MANUAL = "manual"
SOURCE_UNKNOWN = "unknown"
SOURCES = (SOURCE_GITHUB, SOURCE_FORGEJO, SOURCE_PEER, SOURCE_MANUAL, SOURCE_UNKNOWN)

# How a manual installation was started (manual_install.json "installed_by").
MANUAL_HOW = {
    "setup": "FlowShift-Setup.exe started by hand",
    "usb": "install_flowshift.bat of a USB package",
    "script": "install_flowshift.bat / install script",
}

EVENTS = (
    "first_seen", "offer_received", "declined", "transferred", "transfer_failed",
    "install_started", "installed", "install_failed",
    "offered", "install_requested", "peer_declined", "peer_no_answer", "peer_transferred",
    "peer_installed", "peer_failed",
)

# Why an install run failed (update_manager.classify_install_failure codes).
FAILURE_TEXT = {
    "program_folder_in_use": "A program kept the program folder open.",
    "runtime_did_not_stop": "FlowShift did not stop in time.",
    "installer_failed": "The new version could not be set up (install.log).",
    "new_version_did_not_start": "The new version did not start correctly.",
    "rollback_failed": "The previous version could not be put back.",
    "other": "The updater did not finish (update.log).",
}

_VERSION = re.compile(r"^[0-9A-Za-z.+-]{1,64}$")
_CODE = re.compile(r"^[a-z0-9][a-z0-9_:.-]{0,63}$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")
MAX_TEXT = 300
MAX_NAME = 80


def _now():
    return datetime.now(timezone.utc).replace(microsecond=0)


def _stamp(value):
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _version(value):
    return value if isinstance(value, str) and _VERSION.match(value) else None


def _text(value, limit=MAX_TEXT):
    if not isinstance(value, str):
        return None
    value = _CONTROL.sub(" ", value).strip()[:limit]
    return value or None


def _clean(entry):
    """Checked copy of one stored entry or None."""
    if not isinstance(entry, dict) or entry.get("event") not in EVENTS:
        return None
    at = _parse(entry.get("at"))
    if at is None:
        return None
    clean = {"at": _stamp(at), "event": entry["event"],
             "version": _version(entry.get("version")),
             "from_version": _version(entry.get("from_version")),
             "source": entry.get("source") if entry.get("source") in SOURCES else None,
             "peer": _text(entry.get("peer"), MAX_NAME),
             "reason": _text(entry.get("reason")),
             "how": entry.get("how") if entry.get("how") in MANUAL_HOW else None}
    code = entry.get("code")
    clean["code"] = code if isinstance(code, str) and _CODE.match(code) else None
    return clean


def source_label(entry):
    source = entry.get("source")
    if source == SOURCE_GITHUB:
        return "GitHub (Stable)"
    if source == SOURCE_FORGEJO:
        return "Forgejo (Development)"
    if source == SOURCE_PEER:
        return f"the other PC {entry.get('peer')}" if entry.get("peer") else "the other PC"
    if source == SOURCE_MANUAL:
        return f"by hand ({MANUAL_HOW[entry['how']]})" if entry.get("how") in MANUAL_HOW else "by hand"
    if source == SOURCE_UNKNOWN:
        return "unknown source"
    return ""


def describe(entry):
    """One line in plain words for the Software Update page."""
    version = entry.get("version") or "?"
    peer = entry.get("peer") or "the other PC"
    source = source_label(entry)
    reason = entry.get("reason")
    tail = f": {reason}" if reason else ""
    event = entry.get("event")
    if event == "first_seen":
        return f"FlowShift {version} runs; the update history starts here."
    if event == "installed":
        before = f" (was {entry['from_version']})" if entry.get("from_version") else ""
        if entry.get("from_version") == entry.get("version"):
            before = " again (same version)"
        text = f"Installed {version}{before} from {source}."
        if entry.get("source") == SOURCE_UNKNOWN:
            text = (f"FlowShift {version}{before} started for the first time, but no update or "
                    "installation step of FlowShift recorded it (for example an installer of an "
                    "older version).")
        return text
    if event == "install_failed":
        return f"Installing {version} from {source} failed{tail or '.'}"
    if event == "install_started":
        return f"Installation of {version} from {source} started."
    if event == "offer_received":
        return f"{peer} offered FlowShift {version}."
    if event == "declined":
        return f"Offer of FlowShift {version} from {peer} not taken{tail or '.'}"
    if event == "transferred":
        return f"FlowShift {version} received from {peer} and checked."
    if event == "transfer_failed":
        return f"Receiving FlowShift {version} from {peer} failed{tail or '.'}"
    if event == "offered":
        return f"Offered FlowShift {version} to {peer}."
    if event == "install_requested":
        return f"Asked {peer} to install FlowShift {version} now."
    if event == "peer_declined":
        return f"{peer} did not take FlowShift {version}{tail or '.'}"
    if event == "peer_no_answer":
        return f"{peer} did not answer the offer of FlowShift {version} (older FlowShift there)."
    if event == "peer_transferred":
        return f"{peer} received FlowShift {version} from this PC."
    if event == "peer_installed":
        return f"{peer} runs FlowShift {version} now (installed from this PC)."
    if event == "peer_failed":
        return f"Update of {peer} to FlowShift {version} failed{tail or '.'}"
    return f"{event} {version}"


class UpdateHistory:
    """Bounded, persistent history; safe to call from any thread."""

    def __init__(self, data_dir, clock=_now):
        self._path = Path(data_dir) / "updates" / FILE_NAME
        self._clock = clock
        self._lock = threading.Lock()
        self._entries, self._last_run_version = self._load()

    @property
    def path(self):
        return self._path

    def _load(self):
        try:
            value = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, ValueError):
            return [], None
        if not isinstance(value, dict) or not isinstance(value.get("entries"), list):
            return [], None
        entries = [clean for clean in (_clean(item) for item in value["entries"]) if clean]
        return entries[-MAX_ENTRIES:], _version(value.get("last_run_version"))

    def _save(self):
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self._path.with_name(f".{self._path.name}.{uuid.uuid4().hex}.tmp")
            temporary.write_text(json.dumps({
                "schema_version": SCHEMA_VERSION,
                "last_run_version": self._last_run_version,
                "entries": self._entries,
            }, indent=1) + "\n", encoding="utf-8")
            os.replace(temporary, self._path)
        except OSError:
            pass

    def record(self, event, *, version=None, source=None, peer=None, from_version=None,
               reason=None, code=None, how=None, at=None):
        """Add one entry; returns it, or None when it repeats the last one."""
        now = self._clock()
        entry = _clean({"at": at or _stamp(now), "event": event, "version": version,
                        "from_version": from_version, "source": source, "peer": peer,
                        "reason": reason, "code": code, "how": how})
        if entry is None:
            return None
        with self._lock:
            if event not in ALWAYS_RECORDED:
                for previous in reversed(self._entries):
                    age = (now - (_parse(previous["at"]) or now)).total_seconds()
                    if age >= REPEAT_SECONDS:
                        break
                    if (previous["event"] == entry["event"] and previous["code"] == entry["code"]
                            and previous["peer"] == entry["peer"]
                            and previous["version"] == entry["version"]):
                        return None
            self._entries.append(entry)
            del self._entries[:-MAX_ENTRIES]
            self._save()
        return entry

    def entries(self, limit=50):
        with self._lock:
            items = [dict(item) for item in self._entries[-max(0, int(limit)):]]
        items.reverse()
        for item in items:
            item["text"] = describe(item)
        return items

    def last_installed(self):
        with self._lock:
            for item in reversed(self._entries):
                if item["event"] == "installed":
                    found = dict(item)
                    break
            else:
                return None
        found["source_label"] = source_label(found)
        found["text"] = describe(found)
        return found

    def _pending_install(self, version):
        """Latest ``install_started`` for ``version`` after the last installed one."""
        for item in reversed(self._entries):
            if item["event"] == "installed":
                return None
            if item["event"] == "install_started" and item["version"] == version:
                return item
        return None

    def reconcile_start(self, current_version, manual=None, result=None, failure_cause=None):
        """Called once per start: records how ``current_version`` got here.

        ``manual`` is the consumed ``manual_install.json`` (or None), ``result``
        the updater's ``last_update_result.json`` (or None), ``failure_cause``
        its failure as a code (``classify_install_failure``; the raw updater
        error with its local paths stays in update.log). Returns the new
        entries.
        """
        added = []
        with self._lock:
            previous = self._last_run_version
            pending_current = self._pending_install(current_version)
            pending_other = None
            for item in reversed(self._entries):
                if item["event"] in {"installed", "install_failed"}:
                    break
                if item["event"] == "install_started" and item["version"] != current_version:
                    pending_other = item
                    break
            self._last_run_version = current_version
        result = result if isinstance(result, dict) else None
        if isinstance(manual, dict) and manual.get("version") == current_version:
            added.append(self.record(
                "installed", version=current_version, from_version=previous, source=SOURCE_MANUAL,
                how=manual.get("installed_by") if manual.get("installed_by") in MANUAL_HOW else None,
                at=manual.get("finished_at") if _parse(manual.get("finished_at")) else None))
        elif previous != current_version:
            if pending_current is not None:
                added.append(self.record(
                    "installed", version=current_version, from_version=previous,
                    source=pending_current["source"], peer=pending_current["peer"],
                    at=result.get("finished_at") if result and result.get("to_version") == current_version
                    and _parse(result.get("finished_at")) else None))
            elif previous is None:
                added.append(self.record("first_seen", version=current_version))
            else:
                added.append(self.record("installed", version=current_version, from_version=previous,
                                         source=SOURCE_UNKNOWN))
        if pending_other is not None and previous == current_version:
            failed = bool(result and result.get("to_version") == pending_other["version"]
                          and result.get("result") != "success")
            cause = failure_cause if failed and isinstance(failure_cause, str) else None
            added.append(self.record(
                "install_failed", version=pending_other["version"], from_version=current_version,
                source=pending_other["source"], peer=pending_other["peer"], code=cause,
                reason=(f"{FAILURE_TEXT.get(cause, FAILURE_TEXT['other'])} "
                        f"FlowShift {current_version} runs again.")))
        with self._lock:
            self._save()
        return [entry for entry in added if entry]
