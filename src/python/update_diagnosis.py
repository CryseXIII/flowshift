"""Update state of a PC in plain words, for this PC and for the PC it is connected to.

Viktor 28.11.: LAPTOP-K85O4NIN (USB install, ``0.7.1-dev.6``) failed every
update check on Stable, and the only way to learn why was to walk over to it.
Since ``0.7.8`` every FlowShift sends its own update state to the paired PCs it
is connected to (``peer_update_diagnosis``, after the hello and whenever the
state changes): version, channel, how it was installed, last check, last
problem and the last install run. The other PC shows it under Settings >
Software Update > "Update state of the other PCs".

Only plain fields cross the link (codes, versions, times, one bounded line of
text); paths, log lines and access data never do. The receiving PC words the
codes it knows itself and uses the sender's line only for codes it does not
know (a newer sender). Older FlowShift versions do not send it; for them the
receiving PC says so instead of showing an empty row.

``runtime_layout`` also answers, for this PC, why it cannot update itself when
it does not run from ``Program Files\\FlowShift``: an unpacked USB package
started from its folder is told apart from a developer's Git checkout.
"""
from __future__ import annotations

from pathlib import Path
import re
import threading
import time

import version

T_DIAGNOSIS = "peer_update_diagnosis"
# First version that sends T_DIAGNOSIS (named in the text for older peers).
FIRST_SENDING_VERSION = "0.7.8"

LAYOUT_INSTALLED = "installed"
LAYOUT_UNPACKED_PACKAGE = "unpacked_package"
LAYOUT_SOURCE_CHECKOUT = "source_checkout"

_CODE = re.compile(r"^[a-z0-9][a-z0-9_:.-]{0,63}$")
_VERSION = re.compile(r"^[0-9A-Za-z.+-]{1,64}$")
_TIME = re.compile(r"^[0-9T:.+Z-]{1,40}$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")
_HOST = re.compile(r"^[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?$")
SOURCES = ("github", "forgejo", "peer", "manual", "unknown")
MAX_TEXT = 600
CHANNELS = ("stable", "development")
VARIANTS = ("installed", "usb", "source")
POLICIES = ("notify", "download", "install")
OPERATIONS = ("check", "download", "install")

# What went wrong, in plain words with what to do on that PC. Same meaning as
# the hints of the WebGUI (SoftwareUpdateSection.jsx), shortened to one line.
PROBLEM_TEXT = {
    "offline": "No internet connection on that PC.",
    "dns_error": "The DNS lookup failed on that PC (no internet, or the DNS server of its network, "
                 "for example a Pi-hole, did not answer).",
    "dns_blocked": "A DNS filter in the network of that PC (for example Pi-hole) blocks GitHub "
                   "(the name resolves to 0.0.0.0).",
    "tls_error": "The secure connection (TLS) failed on that PC: usually a security program or proxy "
                 "that inspects HTTPS, or a wrong clock.",
    "proxy_error": "The proxy set on that PC refused the connection to GitHub.",
    "timeout": "GitHub did not answer in time (internet connection of that PC).",
    "transport_error": "The connection to GitHub was cut off (internet connection, proxy or a "
                       "security program on that PC).",
    "rate_limit": "GitHub refused the check for now (too many requests from that network); "
                  "it works again within an hour.",
    "server_error": "GitHub had a server problem; the next check usually works.",
    "http_error": "GitHub answered unexpectedly; the next check usually works.",
    "no_release": "GitHub shows no published FlowShift version.",
    "missing_asset": "The newest release on GitHub is incomplete; nothing was downloaded.",
    "invalid_release": "The newest release on GitHub failed the safety check; nothing was downloaded.",
    "invalid_manifest": "The newest release on GitHub failed the safety check; nothing was downloaded.",
    "digest_mismatch": "The checksums of the newest release on GitHub differ; nothing was downloaded.",
    "invalid_version": "The version of the FlowShift on that PC is unreadable (VERSION file damaged); "
                       "install FlowShift there once more.",
    "incompatible_updater": "That FlowShift is too old to install the newest version by itself; run "
                            "FlowShift-Setup.exe from the GitHub release page there once.",
    "download_http_error": "The download from GitHub failed (internet connection).",
    "download_timeout": "The download from GitHub took too long (internet connection).",
    "download_transport_error": "The download from GitHub failed (internet connection).",
    "download_interrupted": "The download was interrupted.",
    "download_filesystem_error": "The installer could not be saved on that PC (disk full or no access "
                                 "to the FlowShift data folder).",
    "size_mismatch": "The downloaded installer did not match the published size and was not used.",
    "hash_mismatch": "The downloaded installer did not match the published checksum and was not used.",
    "not_elevated": "FlowShift runs there without administrator rights, so it cannot install. Start it "
                    "with the FlowShift desktop icon or sign out and in again; if that Windows account "
                    "is not an administrator, run FlowShift-Setup.exe there once with an administrator.",
    "runner_missing": "The FlowShift updater is missing in its program folder; run FlowShift-Setup.exe "
                      "there once.",
    "install_missing": "FlowShift is not in its program folder (Program Files\\FlowShift); install it "
                       "there once.",
    "development_mode": "That FlowShift does not run from its installed program folder, so it cannot "
                        "update itself.",
    "install_busy": "Another FlowShift installation was running; nothing was changed.",
    "ack_timeout": "The updater did not start; restarting that PC usually helps.",
    "runner_launch_failed": "The updater could not be started on that PC.",
    "source_unreachable": "Forgejo is not reachable from that PC (development channel needs your own "
                          "network or VPN).",
    "credentials_missing": "The development channel needs the Forgejo access on that PC.",
    "credentials_rejected": "Forgejo refused the access stored on that PC.",
    "node_missing": "Development versions need Node.js 24 or newer on that PC.",
    "invalid_source_archive": "The source archive from Forgejo failed the check.",
    "operation_interrupted": "FlowShift was closed during the update step.",
    "manager_internal_error": "The update step failed inside FlowShift (details in its log).",
    "discovery_error": "The update check failed inside FlowShift (details in its log).",
}

INSTALL_CAUSE_TEXT = {
    "program_folder_in_use": "Windows did not let FlowShift replace its program folder (a program had "
                             "it open).",
    "runtime_did_not_stop": "FlowShift did not stop in time for the update.",
    "installer_failed": "The new version could not be set up; the previous version was put back "
                        "(install.log on that PC has the details).",
    "new_version_did_not_start": "The new version did not start correctly; the previous version was "
                                 "put back.",
    "rollback_failed": "The update failed and the previous version could not be put back; run "
                       "FlowShift-Setup.exe there once.",
    "other": "The update could not be installed (update.log on that PC has the details).",
}

LAYOUT_TEXT = {
    LAYOUT_UNPACKED_PACKAGE: (
        "This FlowShift runs straight from an unpacked folder (for example a USB package), not "
        "from its program folder Program Files\\FlowShift, so it cannot update itself. In that "
        "folder double-click install_flowshift.bat once and accept the Windows prompt; your "
        "settings are kept and from then on updates install by themselves."),
    LAYOUT_SOURCE_CHECKOUT: (
        "This FlowShift runs from a development checkout (Git folder), not from its program "
        "folder, so it does not install updates; run install_flowshift.bat in the checkout."),
}

_OPERATION_WORD = {"check": "check", "download": "download", "install": "install"}


def _code(value):
    return value if isinstance(value, str) and _CODE.match(value) else None


def _version(value):
    return value if isinstance(value, str) and _VERSION.match(value) else None


def _time(value):
    return value if isinstance(value, str) and _TIME.match(value) else None


def _choice(value, allowed):
    return value if value in allowed else None


def _host(value):
    return value if isinstance(value, str) and _HOST.match(value) else None


def _installed(value):
    """``last_installed`` of the update history in plain fields, or None."""
    if not isinstance(value, dict) or not _version(value.get("version")):
        return None
    peer = _text(value.get("peer"), 80)
    return {"version": value["version"], "at": _time(value.get("at")),
            "source": _choice(value.get("source"), SOURCES), "peer": peer or None}


def _text(value, limit=MAX_TEXT):
    if not isinstance(value, str):
        return ""
    return _CONTROL.sub(" ", value).strip()[:limit]


def runtime_layout(runtime_root, development_mode):
    """How this FlowShift runs: installed, an unpacked package, or a Git checkout."""
    if not development_mode:
        return LAYOUT_INSTALLED
    try:
        root = Path(runtime_root)
        if (root / ".git").exists():
            return LAYOUT_SOURCE_CHECKOUT
        if (root / "install_flowshift.ps1").is_file() or (root / "offline").is_dir():
            return LAYOUT_UNPACKED_PACKAGE
    except (OSError, TypeError, ValueError):
        pass
    return LAYOUT_SOURCE_CHECKOUT


def build(snapshot, *, app_version, variant, settings=None, layout=LAYOUT_INSTALLED):
    """``peer_update_diagnosis`` of this PC from its update manager snapshot."""
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    settings = settings if isinstance(settings, dict) else {}
    error = snapshot.get("last_error") if isinstance(snapshot.get("last_error"), dict) else None
    install = snapshot.get("last_install") if isinstance(snapshot.get("last_install"), dict) else None
    msg = {
        "type": T_DIAGNOSIS,
        "version": _version(app_version),
        "variant": _choice(variant, VARIANTS),
        "layout": layout if layout in LAYOUT_TEXT or layout == LAYOUT_INSTALLED else None,
        "channel": _choice(snapshot.get("channel"), CHANNELS),
        "automatic": bool(settings.get("enabled")) if "enabled" in settings else None,
        "policy": _choice(settings.get("policy"), POLICIES),
        "state": _code(snapshot.get("state")),
        "latest_version": _version(snapshot.get("latest_version")),
        "last_check_at": _time(snapshot.get("last_check_at")),
        "last_successful_check_at": _time(snapshot.get("last_successful_check_at")),
        "elevated": snapshot.get("elevated") if isinstance(snapshot.get("elevated"), bool) else None,
        "error": None,
        "last_install": None,
    }
    if error is not None and _code(error.get("code")):
        msg["error"] = {
            "code": error["code"],
            "operation": _choice(error.get("operation"), OPERATIONS),
            "at": _time(error.get("at")),
            "message": _text(error.get("message"), 200),
            "host": _host(error.get("host")),
        }
    msg["last_installed"] = _installed(snapshot.get("last_installed"))
    if install is not None and _version(install.get("to_version")):
        msg["last_install"] = {
            "result": _code(install.get("result")),
            "from_version": _version(install.get("from_version")),
            "to_version": install["to_version"],
            "cause": _code(install.get("cause")),
            "finished_at": _time(install.get("finished_at")),
            "installed": install.get("installed") is True,
        }
    msg["text"] = describe(msg)
    return msg


def validate(msg):
    """Checked copy of a received ``peer_update_diagnosis`` or None."""
    if not isinstance(msg, dict) or msg.get("type") != T_DIAGNOSIS:
        return None
    version = _version(msg.get("version"))
    if version is None:
        return None
    error = msg.get("error") if isinstance(msg.get("error"), dict) else None
    install = msg.get("last_install") if isinstance(msg.get("last_install"), dict) else None
    clean = {
        "type": T_DIAGNOSIS,
        "version": version,
        "variant": _choice(msg.get("variant"), VARIANTS),
        "layout": msg.get("layout") if msg.get("layout") in (
            LAYOUT_INSTALLED, LAYOUT_UNPACKED_PACKAGE, LAYOUT_SOURCE_CHECKOUT) else None,
        "channel": _choice(msg.get("channel"), CHANNELS),
        "automatic": msg.get("automatic") if isinstance(msg.get("automatic"), bool) else None,
        "policy": _choice(msg.get("policy"), POLICIES),
        "state": _code(msg.get("state")),
        "latest_version": _version(msg.get("latest_version")),
        "last_check_at": _time(msg.get("last_check_at")),
        "last_successful_check_at": _time(msg.get("last_successful_check_at")),
        "elevated": msg.get("elevated") if isinstance(msg.get("elevated"), bool) else None,
        "error": None,
        "last_install": None,
        "sender_text": _text(msg.get("text")),
    }
    if error is not None and _code(error.get("code")):
        clean["error"] = {
            "code": error["code"],
            "operation": _choice(error.get("operation"), OPERATIONS),
            "at": _time(error.get("at")),
            "message": _text(error.get("message"), 200),
            "host": _host(error.get("host")),
        }
    clean["last_installed"] = _installed(msg.get("last_installed"))
    if install is not None and _version(install.get("to_version")):
        clean["last_install"] = {
            "result": _code(install.get("result")),
            "from_version": _version(install.get("from_version")),
            "to_version": install["to_version"],
            "cause": _code(install.get("cause")),
            "finished_at": _time(install.get("finished_at")),
            "installed": install.get("installed") is True,
        }
    return clean


def problem_text(diagnosis):
    """The one current problem in plain words, or "" when there is none."""
    layout = diagnosis.get("layout")
    if layout in LAYOUT_TEXT:
        return LAYOUT_TEXT[layout]
    error = diagnosis.get("error")
    if isinstance(error, dict) and error.get("code"):
        known = PROBLEM_TEXT.get(error["code"])
        word = _OPERATION_WORD.get(error.get("operation"), "update step")
        if known:
            host = error.get("host")
            return f"The last {word} failed: {known}" + (f" Address: {host}." if host else "")
        # A code of a newer sender: its own line, else its raw message.
        return (diagnosis.get("sender_text")
                or f"The last {word} failed: {error.get('message') or error['code']}")
    install = diagnosis.get("last_install")
    if (isinstance(install, dict) and install.get("result") not in (None, "success")
            and not install.get("installed")):
        cause = INSTALL_CAUSE_TEXT.get(install.get("cause") or "other", INSTALL_CAUSE_TEXT["other"])
        return f"Installing {install.get('to_version')} failed: {cause}"
    if diagnosis.get("elevated") is False:
        return PROBLEM_TEXT["not_elevated"]
    return ""


def describe(diagnosis):
    """Short state line for the other PC: what it runs and what is wrong, if anything."""
    problem = problem_text(diagnosis)
    if problem:
        return problem
    state = diagnosis.get("state")
    latest = diagnosis.get("latest_version")
    if diagnosis.get("automatic") is False:
        return "Automatic updates are switched off on that PC."
    if state == "up_to_date":
        return "Up to date."
    if state in {"update_available", "downloading", "downloaded", "waiting_for_idle",
                 "install_handoff", "installing", "restarting"} and latest:
        return {
            "update_available": f"Version {latest} found, not downloaded yet.",
            "downloading": f"Downloading version {latest}.",
            "downloaded": f"Version {latest} downloaded, ready to install.",
            "waiting_for_idle": f"Installs version {latest} as soon as nothing runs.",
        }.get(state, f"Installing version {latest}.")
    if state == "checking":
        return "Checking for updates right now."
    if not diagnosis.get("last_check_at"):
        return "Has not checked for updates since it started."
    return ""


def old_peer_text(remote_version):
    try:
        sends = version.parse_semver(remote_version) >= version.parse_semver(FIRST_SENDING_VERSION)
    except ValueError:
        sends = False
    if sends:
        return (f"FlowShift {remote_version} on that PC has not reported its update state yet; "
                "it does right after connecting.")
    return (f"FlowShift {remote_version} on that PC does not report its update state over the "
            f"connection yet (FlowShift {FIRST_SENDING_VERSION} or newer does). Look at Settings > "
            "Software Update there once, or update it with a USB package.")


class RemoteDiagnoses:
    """Last update state each paired PC reported (kept after the link ends)."""

    def __init__(self, clock=time.time):
        self._lock = threading.Lock()
        self._items = {}
        self._clock = clock

    def on_message(self, identity, msg):
        clean = validate(msg)
        if clean is None or not identity:
            return False
        clean["received_at"] = self._clock()
        with self._lock:
            self._items[identity] = clean
        return True

    def view(self, identity, remote_version=None, connected=False):
        """Row for /api/status peers[]: the reported state, or why there is none."""
        with self._lock:
            item = dict(self._items[identity]) if identity in self._items else None
        if item is not None and (not remote_version or item["version"] == remote_version):
            item.pop("type", None)
            sender_text = item.pop("sender_text", "")
            item["available"] = True
            item["connected"] = bool(connected)
            item["problem"] = problem_text(dict(item, sender_text=sender_text))
            item["text"] = describe(dict(item, sender_text=sender_text))
            return item
        if connected and remote_version:
            return {"available": False, "connected": True, "version": remote_version,
                    "text": old_peer_text(remote_version)}
        return None


class Broadcaster:
    """Sends this PC's diagnosis to each link once, then only when it changed."""

    def __init__(self):
        self._lock = threading.Lock()
        self._last = None

    def changed(self, msg):
        key = {k: v for k, v in msg.items() if k != "text"}
        with self._lock:
            if key == self._last:
                return False
            self._last = key
            return True
