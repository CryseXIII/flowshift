"""Windows Firewall rules for the FlowShift port (Viktor 28.11.).

BOOK-Viktor found LAPTOP-K85O4NIN with the network search, but every
connection to it timed out. The installer (also from a USB package) adds
``FlowShift (TCP)`` and ``FlowShift (UDP)`` for port 45781 in all network
profiles, but only when ``New-NetFirewallRule`` works, and the runtime never
checked them afterwards. A block rule for Python (created when someone
clicked Cancel in the Windows "allow access" prompt) wins over them.

This module:

- ``query_script``: PowerShell that lists the inbound rules that matter (the
  FlowShift rules, rules for the FlowShift port, rules for a Python program)
  and the firewall profiles, as JSON. Reading needs no admin rights.
- ``evaluate``: pure; whether TCP and UDP reach the port in the Domain,
  Private and Public profile, which block rules stop it, one plain sentence.
- ``repair_script`` / ``repair_command``: add both rules for all profiles and
  switch off the block rules for FlowShift's own Python (switched off, not
  deleted); run elevated, through the Windows administrator prompt when the
  runtime is not elevated.
- ``FirewallCheck``: the state the WebGUI shows (Peers page) with a button.

The pure parts run on any OS; only the runners need Windows.
"""
from __future__ import annotations

import base64
import json
import ntpath
import os
import subprocess
import sys
import threading
import time

from version import CREATE_NO_WINDOW

DEFAULT_PORT = 45781
RULE_PREFIX = "FlowShift"
RULE_TCP = "FlowShift (TCP)"
RULE_UDP = "FlowShift (UDP)"
PROFILES = ("Domain", "Private", "Public")
PROTOCOLS = ("TCP", "UDP")
QUERY_TIMEOUT = 45
REPAIR_TIMEOUT = 180

STATUS_DONE = "done"
STATUS_CANCELLED = "cancelled"
STATUS_FAILED = "failed"


# ── Query ───────────────────────────────────────────────────────────
def query_script(port=DEFAULT_PORT):
    """PowerShell printing ``{"rules": [...], "profiles": [...]}`` as JSON."""
    port = int(port)
    return (
        "$ErrorActionPreference = 'SilentlyContinue'\n"
        "$ports = @{}; foreach ($f in Get-NetFirewallPortFilter -All) { $ports[[string]$f.InstanceID] = $f }\n"
        "$apps = @{}; foreach ($f in Get-NetFirewallApplicationFilter -All) { $apps[[string]$f.InstanceID] = $f }\n"
        "$rules = foreach ($r in Get-NetFirewallRule -Direction Inbound -Enabled True) {\n"
        "  $p = $ports[[string]$r.Name]; $a = $apps[[string]$r.Name]\n"
        "  $lp = (@($p.LocalPort) | ForEach-Object { [string]$_ }) -join ','\n"
        "  $prog = [string]$a.Program\n"
        f"  if (([string]$r.DisplayName) -notlike '{RULE_PREFIX}*' -and $prog -notmatch 'python' "
        f"-and (',' + $lp + ',') -notmatch ',{port},') {{ continue }}\n"
        "  [pscustomobject]@{ name = [string]$r.Name; display = [string]$r.DisplayName;"
        " action = [string]$r.Action; profile = [string]$r.Profile;"
        " protocol = [string]$p.Protocol; local_port = $lp; program = $prog }\n"
        "}\n"
        "$profiles = foreach ($f in Get-NetFirewallProfile) {\n"
        "  [pscustomobject]@{ name = [string]$f.Name; enabled = [string]$f.Enabled;"
        " allow_inbound_rules = [string]$f.AllowInboundRules }\n"
        "}\n"
        "ConvertTo-Json -InputObject @{ rules = @($rules); profiles = @($profiles) } -Depth 4 -Compress\n"
    )


def parse_query(text):
    """The JSON of ``query_script``; None when it is unreadable."""
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    rules = data.get("rules")
    profiles = data.get("profiles")
    if isinstance(rules, dict):
        rules = [rules]
    if isinstance(profiles, dict):
        profiles = [profiles]
    return {"rules": [r for r in rules or [] if isinstance(r, dict)],
            "profiles": [p for p in profiles or [] if isinstance(p, dict)]}


# ── Evaluation ──────────────────────────────────────────────────────
def _rule_profiles(value):
    """``"Domain, Private"`` -> {"Domain", "Private"}; ``Any``/empty -> all."""
    text = str(value or "").strip()
    if not text or text.lower() == "any":
        return set(PROFILES)
    out = set()
    for part in text.replace(";", ",").split(","):
        part = part.strip().capitalize()
        if part in PROFILES:
            out.add(part)
    return out or set(PROFILES)


def _covers_protocol(rule, protocol):
    value = str(rule.get("protocol") or "Any").strip().upper()
    return value in ("", "ANY", protocol)


def _covers_port(rule, port):
    text = str(rule.get("local_port") or "Any").strip()
    if not text or text.lower() == "any":
        return True
    for part in text.split(","):
        part = part.strip()
        if "-" in part:
            low, _, high = part.partition("-")
            try:
                if int(low) <= port <= int(high):
                    return True
            except ValueError:
                continue
        elif part == str(port):
            return True
    return False


def _norm_path(value, expand=os.path.expandvars):
    text = str(value or "").strip().strip('"')
    if not text or text.lower() == "any":
        return ""
    return expand(text).replace("/", "\\").lower()


def own_programs(executable=None, base_executable=None):
    """Python programs FlowShift runs as (venv launcher and the real interpreter)."""
    out = []
    for exe in (executable or sys.executable, base_executable or getattr(sys, "_base_executable", "")):
        if not exe:
            continue
        folder, name = ntpath.split(str(exe))
        out.append(str(exe))
        low = name.lower()
        if low == "pythonw.exe":
            out.append(ntpath.join(folder, "python.exe"))
        elif low == "python.exe":
            out.append(ntpath.join(folder, "pythonw.exe"))
    seen, result = set(), []
    for item in out:
        key = _norm_path(item)
        if key and key not in seen:
            seen.add(key)
            result.append(item)
    return result


def _covers_program(rule, programs, expand=os.path.expandvars):
    program = _norm_path(rule.get("program"), expand)
    if not program:
        return True
    return program in {_norm_path(p, expand) for p in programs or ()}


def evaluate(data, port=DEFAULT_PORT, programs=(), expand=os.path.expandvars):
    """Whether TCP and UDP ``port`` reach FlowShift in every profile.

    Returns ``{"checked", "ok", "missing": [{"protocol", "profiles"}],
    "blocking": [{"name", "display", "protocol", "profiles"}],
    "inbound_off": [profile], "text"}``.
    """
    port = int(port)
    data = data if isinstance(data, dict) else {}
    rules = [r for r in data.get("rules") or [] if isinstance(r, dict)]
    off, closed = set(), set()
    for profile in data.get("profiles") or []:
        if not isinstance(profile, dict):
            continue
        name = str(profile.get("name") or "").strip().capitalize()
        if name not in PROFILES:
            continue
        if str(profile.get("enabled") or "").strip().lower() == "false":
            off.add(name)
        elif str(profile.get("allow_inbound_rules") or "").strip().lower() == "false":
            closed.add(name)
    missing, blocking = [], []
    block_names = set()
    for protocol in PROTOCOLS:
        allowed = set(off)
        for rule in rules:
            if not (_covers_protocol(rule, protocol) and _covers_port(rule, port)
                    and _covers_program(rule, programs, expand)):
                continue
            action = str(rule.get("action") or "").strip().lower()
            profiles = _rule_profiles(rule.get("profile")) - off
            if action == "allow":
                allowed |= profiles
            elif action == "block" and profiles:
                key = str(rule.get("name") or rule.get("display") or "")
                if (key, protocol) in block_names:
                    continue
                block_names.add((key, protocol))
                blocking.append({"name": str(rule.get("name") or ""),
                                 "display": str(rule.get("display") or rule.get("name") or "?"),
                                 "protocol": protocol, "profiles": sorted(profiles, key=PROFILES.index)})
        lacking = [p for p in PROFILES if p not in allowed]
        if lacking:
            missing.append({"protocol": protocol, "profiles": lacking})
    inbound_off = [p for p in PROFILES if p in closed]
    result = {"checked": True, "ok": not (missing or blocking or inbound_off),
              "port": port, "missing": missing, "blocking": blocking, "inbound_off": inbound_off}
    result["text"] = summary_text(result)
    return result


def summary_text(result):
    """One plain sentence for the Peers page and the log."""
    if not result.get("checked"):
        return result.get("reason") or "Windows Firewall was not checked."
    port = result.get("port", DEFAULT_PORT)
    if result.get("ok"):
        return (f"Windows Firewall lets other PCs reach FlowShift: port {port} is open for TCP "
                "and UDP in all network profiles.")
    parts = []
    for row in result.get("missing") or []:
        parts.append(f"{row['protocol']} port {port} is not open in the "
                     f"{', '.join(row['profiles'])} profile")
    blocks = result.get("blocking") or []
    if blocks:
        names = sorted({b["display"] for b in blocks})
        parts.append("a blocking rule stops it (" + ", ".join(names[:3])
                     + (" ..." if len(names) > 3 else "") + ")")
    if result.get("inbound_off"):
        parts.append("incoming connections are switched off completely in the "
                     f"{', '.join(result['inbound_off'])} profile")
    return ("Windows Firewall on this PC blocks other PCs: " + "; ".join(parts)
            + ". Other PCs find this PC in the network search but cannot connect. "
            "Click 'Set up firewall' (Windows asks for administrator rights).")


# ── Repair ──────────────────────────────────────────────────────────
def _ps_quote(value):
    return "'" + str(value).replace("'", "''") + "'"


def repair_script(port=DEFAULT_PORT, disable_rule_names=()):
    """PowerShell (run elevated): both FlowShift rules for all profiles, block rules off.

    Exits 0 when the rules were added, 1 otherwise.
    """
    port = int(port)
    lines = [
        "$ErrorActionPreference = 'Stop'",
        "try {",
        f"  Get-NetFirewallRule -DisplayName '{RULE_PREFIX}*' -ErrorAction SilentlyContinue"
        " | Remove-NetFirewallRule -ErrorAction SilentlyContinue",
        f"  $null = New-NetFirewallRule -DisplayName {_ps_quote(RULE_TCP)} -Direction Inbound"
        f" -Protocol TCP -LocalPort {port} -Action Allow -Profile Any",
        f"  $null = New-NetFirewallRule -DisplayName {_ps_quote(RULE_UDP)} -Direction Inbound"
        f" -Protocol UDP -LocalPort {port} -Action Allow -Profile Any",
    ]
    names = [n for n in dict.fromkeys(str(n) for n in disable_rule_names or ()) if n]
    if names:
        lines.append("  Disable-NetFirewallRule -Name " + ",".join(_ps_quote(n) for n in names)
                     + " -ErrorAction SilentlyContinue")
    lines += ["  exit 0", "} catch {", "  exit 1", "}"]
    return "\n".join(lines) + "\n"


def _encoded(script):
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


def repair_command(script, elevated):
    """Command line for ``subprocess``; not elevated: through the administrator prompt."""
    inner = ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-EncodedCommand", _encoded(script)]
    if elevated:
        return ["powershell"] + inner
    args = ",".join(_ps_quote(a) for a in inner)
    wrapper = ("$ErrorActionPreference = 'Stop'; try { $p = Start-Process -FilePath powershell "
               f"-Verb RunAs -Wait -PassThru -WindowStyle Hidden -ArgumentList {args}; "
               "exit $p.ExitCode } catch { Write-Output ('UAC: ' + $_.Exception.Message); exit 2 }")
    return ["powershell", "-NoProfile", "-NonInteractive", "-Command", wrapper]


def repair_outcome(returncode, output=""):
    """``(status, message)`` of a repair run."""
    if returncode == 0:
        return STATUS_DONE, "Firewall rules for FlowShift added (TCP and UDP, all network profiles)."
    if returncode == 2:
        text = str(output or "").lower()
        if "cancel" in text or "abgebrochen" in text or "1223" in text:
            return STATUS_CANCELLED, ("The administrator prompt was cancelled; nothing changed. "
                                      "Click the button again and confirm the Windows prompt.")
        return STATUS_FAILED, ("Windows did not start the administrator prompt: "
                               + (str(output or "").strip()[:160] or "unknown reason") + ".")
    return STATUS_FAILED, ("Adding the firewall rules failed. Run the FlowShift installer on this "
                           "PC once more (it adds them), or add port "
                           f"{DEFAULT_PORT} for TCP and UDP by hand.")


# ── Runners (Windows) ───────────────────────────────────────────────
def is_elevated():
    if os.name != "nt":
        return False
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _powershell(args, timeout):
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                          creationflags=CREATE_NO_WINDOW)


class FirewallCheck:
    """Last check of this PC's firewall, the button's repair run, thread-safe."""

    def __init__(self, port=DEFAULT_PORT, run=_powershell, platform=os.name,
                 programs=None, elevated=is_elevated, clock=time.time):
        # ``port`` may be a callable: the port of the configuration at check time.
        self._port_source = port
        self._run = run
        self._platform = platform
        self._programs = list(programs) if programs is not None else own_programs()
        self._elevated = elevated
        self._clock = clock
        self._lock = threading.Lock()
        self._busy = threading.Lock()
        self._state = {"checked": False, "ok": None, "port": self._port,
                       "reason": "not checked yet", "text": "Windows Firewall not checked yet."}
        self._last_repair = None

    @property
    def _port(self):
        try:
            value = self._port_source() if callable(self._port_source) else self._port_source
            value = int(value or DEFAULT_PORT)
        except (TypeError, ValueError):
            return DEFAULT_PORT
        return value if 0 < value < 65536 else DEFAULT_PORT

    def state(self):
        with self._lock:
            out = json.loads(json.dumps(self._state))
            out["supported"] = self._platform == "nt"
            if self._last_repair:
                out["repair"] = dict(self._last_repair)
            return out

    def _set(self, state):
        state = dict(state)
        state.setdefault("port", self._port)
        state["at"] = int(self._clock())
        with self._lock:
            self._state = state

    def check(self):
        """Read the rules (no admin rights needed); returns the new state."""
        if self._platform != "nt":
            self._set({"checked": False, "ok": None, "reason": "not Windows",
                       "text": "Windows Firewall is only checked on Windows."})
            return self.state()
        try:
            proc = self._run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
                              "Bypass", "-EncodedCommand", _encoded(query_script(self._port))],
                             QUERY_TIMEOUT)
            data = parse_query(proc.stdout) if proc.returncode == 0 else None
        except Exception as exc:
            data = None
            reason = f"check failed: {exc.__class__.__name__}"
        else:
            reason = "" if data is not None else f"check failed (exit {proc.returncode})"
        if data is None:
            self._set({"checked": False, "ok": None, "reason": reason,
                       "text": "Windows Firewall could not be read on this PC."})
        else:
            self._set(evaluate(data, self._port, self._programs))
        return self.state()

    def repair(self):
        """Add the rules (administrator prompt), then check again; returns the state."""
        if self._platform != "nt":
            return self.check()
        if not self._busy.acquire(blocking=False):
            state = self.state()
            state["repair"] = {"status": "running", "message": "The firewall is being set up already."}
            return state
        try:
            current = self.check()
            names = [b["name"] for b in current.get("blocking") or [] if b.get("name")]
            script = repair_script(self._port, names)
            try:
                proc = self._run(repair_command(script, self._elevated()), REPAIR_TIMEOUT)
                status, message = repair_outcome(proc.returncode, (proc.stdout or "") + (proc.stderr or ""))
            except Exception as exc:
                status, message = STATUS_FAILED, f"Adding the firewall rules failed: {exc.__class__.__name__}."
            if status == STATUS_DONE and names:
                message += f" {len(names)} blocking rule(s) for FlowShift's Python switched off."
            with self._lock:
                self._last_repair = {"status": status, "message": message, "at": int(self._clock())}
            return self.check()
        finally:
            self._busy.release()
