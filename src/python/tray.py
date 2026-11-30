"""
FlowShift Tray v0.2.1
Critical fixes: 64-bit dwExtraInfo, exception-safe hooks, union init
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes
import base64
import copy
import functools
import json
import os
import queue
import socket
import struct
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import runtime_model as rm
import platform_capabilities as caps
import remote_preview as rprev
import input_backends
import version
import config_schema as config_store
import flowshift_diagnostics as diag
import clipboard_model as cbm
import clipboard_events as cbe
import clipboard_files as cfiles
import clipboard_file_preview as cfp
import clipboard_protocol as cbp
import clipboard_html as chtml
import clipboard_transfer as ctt
import clipboard_transport_v2 as ctv2
import clipboard_win
import event_log
import web_api
import overlay_actions as oact
import action_handlers
import hotkey_status as hks
import input_trigger as it
import edge_handover as eh
import lan_scan
import link_sender as lsend
import firewall_rules
import autostart
import wheel_gesture as wg
import update_credentials
import update_diagnosis
import update_history
import update_handoff
import usb_package
import peer_update
import peer_discovery
import peer_discovery as pdisc
import peer_reach
import peer_route
import preview_capture
import preview_stream as pstream
import preview_window
import runtime_singleton
from update_manager import UpdateManager, is_development_mode
from update_runtime import RuntimeMaintenanceGate
from update_safety import is_safe_to_install_update
from clipboard_runtime import ClipboardManager
from overlay_controller import OverlayController
import webgui_health
from runtime_model import (  # noqa: F401  (re-exported for legacy imports/tests)
    MOD_CTRL, MOD_SHIFT, MOD_ALT, MOD_WIN, MOD_NAMES, MODIFIER_VKS, VK_NAMES,
    vk_name, mods_name, format_hotkey,
    HotkeyBinding, load_hotkeys, default_hotkeys, sync_hotkeys,
    peer_identity, canonical_peer_identity, make_forward_action, parse_forward_action,
    resolve_peer_by_action, is_forward_action, is_return_action,
    peer_display_name, find_peer_by_identity, normalize_peer,
    default_display_layout, normalize_display_layout, opposite_edge,
    clamp01, edge_position_to_point, point_to_edge_position,
    EdgeSession, edge_session_to_dict,
    FramedReader, PressTracker,
    scale_mouse_point, normalize_absolute, diff_connectors,
    send_msg, recv_msg, recv_exact,
    is_extended_key, MouseCoalescer, mouse_settings, DEFAULT_MOUSE_SETTINGS,
    plan_activation, fwd_switch_ok, resolve_mouse_settings,
)

# Input backend for this OS (Windows here). Used to advertise real capabilities
# in the hello handshake. Capture/injection stay in the native paths below.
_backend = input_backends.get_backend("windows")

# Cache version info once (git calls are relatively slow; no CMD window).
_local_version = version.version_info()

BASE = os.path.dirname(__file__)


def _resolve_data_dir():
    """Directory for runtime data (config, logs). Env override for installed use.

    The installed service runs from %ProgramFiles% (read-only for non-admins), so
    config + logs live in %ProgramData%\\FlowShift via FLOWSHIFT_LOG_DIR. When run
    straight from the repo (dev), everything stays next to this file.
    """
    d = os.environ.get("FLOWSHIFT_LOG_DIR")
    if d:
        try:
            os.makedirs(d, exist_ok=True)
        except OSError:
            return BASE
        return d
    return BASE


DATA_DIR = _resolve_data_dir()
CONFIG_FILE = os.environ.get("FLOWSHIFT_CONFIG") or os.path.join(DATA_DIR, "config.json")
LOG_FILE = os.path.join(DATA_DIR, "flowshift.log")
RUNTIME_MUTEX_NAME = "FlowShift_Runtime_Mutex"

WM_DESTROY = 0x0002
WM_COMMAND = 0x0111
WM_MEASUREITEM = 0x002C
WM_DRAWITEM = 0x002B
WM_WINDOWPOSCHANGING = 0x0046
WM_APP = 0x8000
WM_TRAYICON = WM_APP + 1
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205

WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208
WM_MOUSEWHEEL = 0x020A
WM_XBUTTONDOWN = 0x020B
WM_XBUTTONUP = 0x020C
WM_MOUSEHWHEEL = 0x020E
WM_LBUTTONDBLCLK = 0x0203

NIM_ADD = 0
NIM_MODIFY = 1
NIM_DELETE = 2
NIF_MESSAGE = 1
NIF_ICON = 2
NIF_TIP = 4
NIF_INFO = 0x10
NIIF_WARNING = 0x2

INPUT_KEYBOARD = 1
INPUT_MOUSE = 0
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x01000
MOUSEEVENTF_XDOWN = 0x0080
MOUSEEVENTF_XUP = 0x0100
MOUSEEVENTF_VIRTUALDESK = 0x4000

# Signature of FlowShift's own SendInput; injected flags of the hook events
# are read by edge_handover.hook_origin (own vs. other program vs. touch).
INJECTED_EXTRA_INFO = 0x46535348

MF_STRING = 0
MF_SEPARATOR = 0x0800
MF_OWNERDRAW = 0x0100
TPM_RETURNCMD = 0x0100
TPM_LEFTALIGN = 0
TPM_BOTTOMALIGN = 0x0020

ODT_MENU = 1
ODS_SELECTED = 0x0001
ODS_GRAYED = 0x0002
ODS_DISABLED = 0x0004

COLOR_MENU = 4
COLOR_MENUTEXT = 7
COLOR_HIGHLIGHT = 13
COLOR_HIGHLIGHTTEXT = 14

DT_SINGLELINE = 0x0020
DT_VCENTER = 0x0004
DT_LEFT = 0x0000
DT_NOPREFIX = 0x0800
TRANSPARENT = 1
DEFAULT_GUI_FONT = 17

# 1001 (Settings, the legacy Tk window) and 1002 (Start/Stop forwarding) were
# removed from the tray menu (Viktor 26.11.); the IDs stay unused.
ID_STARTUP = 1003
ID_EXIT = 1004
ID_WEB_GUI = 1005
ID_WEB_DIR = 1006
ID_WEB_CLIPBOARD = 1007
ID_DATA_DIR = 1008

def _webgui_config_path():
    """Path to webgui config.json (port setting etc.)."""
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "webgui", "config.json")

def _read_webgui_url(default="http://127.0.0.1:5000"):
    try:
        path = _webgui_config_path()
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            port = cfg.get("port", 5000)
            return f"http://localhost:{port}/"
    except Exception:
        pass
    return default


def webgui_route_url(route=""):
    base = _read_webgui_url().rstrip("/")
    route = str(route or "").strip("/")
    return f"{base}/{route}" if route else f"{base}/"


def open_webgui(route=""):
    import webbrowser
    webbrowser.open(webgui_route_url(route))


ID_HK_BASE = 2000
ID_HK_KILL = 2999
ID_HK_CLIP_ALT = 2998    # Ctrl+Alt+V -> open FlowShift clipboard overlay
ID_HK_CLIP_CWV = 2997    # Ctrl+Win+V -> open FlowShift clipboard overlay
ID_HK_CLIP_WINV = 2996   # Win+V (only when intercept_win_v is on)
ID_HK_WHEEL = 2995       # the one command wheel hotkey (config["command_wheel"]["hotkey"])

# RegisterHotKey uses different bit layout than tray internal mods
WM_HOTKEY = 0x0312
WM_RELOAD_HOTKEYS = WM_APP + 2  # posted to the window thread on config change
WM_APP_QUIT = WM_APP + 3        # posted to the window thread to quit the message loop
RHK_ALT = 0x0001
RHK_CTRL = 0x0002
RHK_SHIFT = 0x0004
RHK_WIN = 0x0008
RHK_MOD_NONE = 0x0000
RHK_NOREPEAT = 0x4000

def tray_mods_to_rhk(tray_mods):
    """Map tray internal mod bits to RegisterHotKey mod bits."""
    rhk = 0
    if tray_mods & MOD_CTRL: rhk |= RHK_CTRL
    if tray_mods & MOD_SHIFT: rhk |= RHK_SHIFT
    if tray_mods & MOD_ALT: rhk |= RHK_ALT
    if tray_mods & MOD_WIN: rhk |= RHK_WIN
    return rhk

_log_lock = threading.Lock()
_rate_limit_lock = threading.Lock()
_rate_limit_last = {}
_config_mtime = 0.0
_connector_threads = {}
_connector_lock = threading.Lock()
_connector_wakeup = threading.Event()
_shutdown_requested = False
_shutdown_event = threading.Event()
_runtime_started_at = time.time()
_runtime_guard = None   # runtime_singleton lock + mutex, held while running
_overlay_controller = None
_update_manager = None
# Forgejo access for the development channel (Windows Credential Manager).
_update_credentials = update_credentials.default_store()
_update_maintenance_gate = RuntimeMaintenanceGate()


def log(level, msg):
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{stamp}] [{level}] {msg}"
    with _log_lock:
        try:
            print(line)
        except Exception:
            pass
        size = 0
        try:
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(line + "\n")
                size = f.tell()
        except Exception:
            pass
        # Size limit: flowshift.log -> .1 -> .2 -> .3 (about 20 MB at most).
        if size >= rm.LOG_MAX_BYTES:
            rm.rotate_log_file(LOG_FILE, rm.LOG_MAX_BYTES, rm.LOG_BACKUPS)
    # INFO, WARN and ERROR also go to the WebGUI Event Log with kind and device
    # (outside the lock: nothing in the event bus logs, but a slow page must
    # not hold up others).
    try:
        web_api.publish_log_entry(event_log.BUFFER.record(level, msg))
    except Exception:
        pass


def _event_log_devices():
    """Configured peers for the Event Log device filter: (name, [host, device_id]).

    Read without ``istate.lock``: ``log`` also runs while that lock is held.
    """
    rows = []
    for peer in list((istate.config or {}).get("peers") or []):
        if not isinstance(peer, dict):
            continue
        name = str(peer.get("display_name") or peer.get("name") or peer.get("host") or "").strip()
        if name:
            rows.append((name, [str(peer.get("host") or "").strip(),
                                str(peer.get("device_id") or "").strip().lower()]))
    return rows


def _open_log_folder():
    """Explorer on the folder of flowshift.log (Event Log page button)."""
    if not hasattr(os, "startfile"):
        return False
    os.startfile(DATA_DIR)
    return True


def log_rate_limited(key, level, msg, interval=0.5):
    now = time.monotonic()
    with _rate_limit_lock:
        last = _rate_limit_last.get(key, 0.0)
        if now - last < interval:
            return False
        _rate_limit_last[key] = now
    log(level, msg)
    return True


# ── Worker supervision ──────────────────────────────────────────────
# Runtime workers must never die silently: a crashed worker (e.g. the
# forward_loop NameError bug) previously stopped forwarding without any visible
# signal. Every worker runs through ``run_worker`` which catches + logs the full
# traceback and marks the worker failed; the status snapshot exposes health so
# the GUI can show it, and ``forwarding_ready`` refuses to swallow input when the
# forward_loop is not alive.
_worker_lock = threading.Lock()
_workers = {}  # name -> {"thread","started_at","failed","last_error"}

# Workers whose death breaks forwarding and must surface as a runtime error.
CRITICAL_WORKERS = (
    "forward_loop", "inject_loop", "network_thread",
    "connect_to_peers", "local_control_thread",
)


def _register_worker(name, thread):
    with _worker_lock:
        _workers[name] = {
            "thread": thread,
            "started_at": time.time(),
            "failed": False,
            "last_error": None,
        }


def _mark_worker_failed(name, err):
    with _worker_lock:
        w = _workers.get(name)
        if w is not None:
            w["failed"] = True
            w["last_error"] = repr(err)


def run_worker(name, target):
    """Run a worker function, logging any crash (with traceback) instead of
    letting the thread die silently."""
    try:
        log("INFO", f"worker started: {name}")
        target()
    except Exception as e:
        tb = traceback.format_exc()
        log("ERROR", f"worker crashed: {name}: {e!r}\n{tb}")
        _mark_worker_failed(name, e)
    finally:
        # A clean exit during shutdown is normal; otherwise this is noteworthy.
        level = "INFO" if _shutdown_event.is_set() else "WARN"
        log(level, f"worker exited: {name}")


def start_worker(name, target):
    t = threading.Thread(target=run_worker, args=(name, target), name=name, daemon=True)
    _register_worker(name, t)
    t.start()
    return t


def worker_health():
    out = {}
    with _worker_lock:
        items = list(_workers.items())
    for name, w in items:
        alive = bool(w["thread"] and w["thread"].is_alive())
        out[name] = {
            "alive": alive,
            "failed": bool(w["failed"]),
            "last_error": w["last_error"],
            "started_at": w["started_at"],
        }
    return out


def critical_workers_down():
    """Names of critical workers that are dead or crashed (ignored during shutdown)."""
    if _shutdown_event.is_set():
        return []
    down = []
    health = worker_health()
    for name in CRITICAL_WORKERS:
        w = health.get(name)
        if w is None or not w["alive"] or w["failed"]:
            down.append(name)
    return down


def forward_loop_healthy():
    if _shutdown_event.is_set():
        return True
    w = worker_health().get("forward_loop")
    return bool(w and w["alive"] and not w["failed"])


# ── Event-pipeline diagnostics ──────────────────────────────────────
_pipeline_lock = threading.Lock()
_pipeline = {
    "events_queued": 0,        # events put on the forward queue by hooks/synthetic
    "events_forwarded": 0,     # events actually sent to a peer
    "events_send_failed": 0,   # send attempts that failed
    "input_batches_received": 0,  # input batches received from a peer
    "events_injected": 0,      # events injected locally by inject_loop
    "inject_failed": 0,        # inject attempts that raised
}


def pipe_inc(key, n=1):
    with _pipeline_lock:
        _pipeline[key] = _pipeline.get(key, 0) + n


def pipeline_snapshot():
    with _pipeline_lock:
        d = dict(_pipeline)
    try:
        d["event_queue_size"] = istate.event_queue.qsize()
        d["inject_queue_size"] = istate.inject_queue.qsize()
    except Exception:
        d["event_queue_size"] = -1
        d["inject_queue_size"] = -1
    return d


# ── Session context (Session 0 = service, cannot do interactive input) ──
def session_info():
    info = {"session_id": None, "interactive": True, "username": None,
            "is_service_session": False}
    try:
        import getpass
        info["username"] = getpass.getuser()
    except Exception:
        pass
    try:
        kernel32.ProcessIdToSessionId.argtypes = [ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong)]
        kernel32.ProcessIdToSessionId.restype = ctypes.c_int
        pid = kernel32.GetCurrentProcessId()
        sid = ctypes.c_ulong(0)
        if kernel32.ProcessIdToSessionId(pid, ctypes.byref(sid)):
            s = int(sid.value)
            info["session_id"] = s
            info["is_service_session"] = (s == 0)
            info["interactive"] = (s != 0)
    except Exception:
        pass
    return info


def signal_main_quit():
    """Make the MAIN window thread leave its message loop.

    ``PostQuitMessage`` only affects the calling thread's queue, so calling it
    from a worker/hook thread never stops the main ``GetMessageW`` loop (the
    process would linger and keep holding the singleton mutex -> next start
    fails). Instead we post a message to the window; ``wnd_proc`` (which runs on
    the main thread) then calls ``PostQuitMessage``.
    """
    try:
        if _hwnd:
            user32.PostMessageW(_hwnd, WM_APP_QUIT, 0, 0)
        else:
            user32.PostQuitMessage(0)
    except Exception:
        pass


def request_shutdown(reason):
    global _shutdown_requested
    if _shutdown_requested:
        return
    _shutdown_requested = True
    _shutdown_event.set()
    log("INFO", f"shutdown requested: {reason}")
    _preview_stop("shutdown", notify=False)
    _preview_out_stop("shutdown", notify=True)
    if _preview_window is not None:
        _preview_window.close()
    try:
        if not _clip_mgr.shutdown(timeout=2.0):
            log("WARN", "clipboard manager did not quiesce before shutdown timeout")
        else:
            log("INFO", "clipboard manager shutdown complete")
    except Exception as e:
        log("WARN", f"clipboard manager shutdown failed: {e}")
    try:
        _file_previews.shutdown(timeout=1.0)
    except Exception as e:
        log("WARN", f"clipboard file preview shutdown failed: {e}")
    try:
        if _update_manager is not None:
            if not _update_manager.shutdown(timeout=3.0):
                log("WARN", "update manager did not quiesce before shutdown timeout")
            else:
                log("INFO", "update manager shutdown complete")
    except Exception as e:
        log("WARN", f"update manager shutdown failed: {e}")
    try:
        with istate.lock:
            istate.active = False
            istate.active_peer = None
            istate.active_peer_label = None
    except Exception:
        pass
    try:
        istate.set_clip(False)
    except Exception:
        pass
    try:
        # Release anything we injected locally so no key/button stays stuck.
        release_injected_inputs("shutdown")
    except Exception:
        pass
    try:
        _cancel_active_edge_session(reason, notify_remote=True)
    except Exception:
        pass
    try:
        close_all_peer_connections("shutdown")
    except Exception:
        pass
    try:
        if _overlay_controller is not None:
            _overlay_controller.shutdown(grace_period=2.0)
    except Exception as e:
        log("WARN", f"overlay shutdown failed: {e}")
    try:
        web_api.shutdown_api_server()
    except Exception:
        pass
    try:
        _hook_mgr.stop()
    except Exception:
        pass
    try:
        _wheel_hook.stop()
    except Exception:
        pass
    try:
        remove_tray()
    except Exception:
        pass
    # Quit the main message loop ON the main thread (not this worker thread).
    signal_main_quit()
    log("INFO", "shutdown complete")

try:
    if ctypes.sizeof(ctypes.c_void_p) == 8:
        ULONG_PTR = ctypes.c_ulonglong
    else:
        ULONG_PTR = ctypes.c_ulong
except Exception:
    ULONG_PTR = ctypes.c_size_t

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
shell32 = ctypes.windll.shell32
gdi32 = ctypes.windll.gdi32

# Fix 64-bit truncation on GetModuleHandleW (default restype is 32-bit c_int!)
kernel32.GetModuleHandleW.restype = ctypes.c_void_p

# Set argtypes for user32 functions to avoid 64-bit pointer issues
user32.CreateWindowExW.argtypes = [
    ctypes.c_uint,    ctypes.c_wchar_p, ctypes.c_wchar_p,  ctypes.c_uint,
    ctypes.c_int,     ctypes.c_int,     ctypes.c_int,      ctypes.c_int,
    ctypes.c_void_p,  ctypes.c_void_p,  ctypes.c_void_p,   ctypes.c_void_p,
]
user32.CreateWindowExW.restype = ctypes.c_void_p
user32.RegisterClassExW.argtypes = [ctypes.c_void_p]
user32.RegisterClassExW.restype = ctypes.c_ushort
_PTR_INT = ctypes.c_ssize_t if hasattr(ctypes, "c_ssize_t") else (ctypes.c_longlong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_long)

user32.DefWindowProcW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, _PTR_INT]
user32.DefWindowProcW.restype = _PTR_INT
user32.RegisterHotKey.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_uint]
user32.RegisterHotKey.restype = ctypes.c_int
user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.GetMessageW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint]
user32.GetMessageW.restype = ctypes.c_int
user32.LoadImageW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
user32.LoadImageW.restype = ctypes.c_void_p
user32.CreatePopupMenu.restype = ctypes.c_void_p
user32.AppendMenuW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_wchar_p]
user32.AppendMenuW.restype = ctypes.c_int
user32.TrackPopupMenu.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p]
user32.TrackPopupMenu.restype = ctypes.c_int
user32.DrawTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint]
user32.DrawTextW.restype = ctypes.c_int
user32.FillRect.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
user32.FillRect.restype = ctypes.c_int
user32.GetSysColor.argtypes = [ctypes.c_int]
user32.GetSysColor.restype = ctypes.c_uint
user32.GetSysColorBrush.argtypes = [ctypes.c_int]
user32.GetSysColorBrush.restype = ctypes.c_void_p
gdi32.GetStockObject.argtypes = [ctypes.c_int]
gdi32.GetStockObject.restype = ctypes.c_void_p
gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
gdi32.SelectObject.restype = ctypes.c_void_p
gdi32.SetBkMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
gdi32.SetBkMode.restype = ctypes.c_int
gdi32.SetTextColor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
gdi32.SetTextColor.restype = ctypes.c_uint
gdi32.GetTextExtentPoint32W.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int, ctypes.c_void_p]
gdi32.GetTextExtentPoint32W.restype = ctypes.c_int
user32.GetDC.argtypes = [ctypes.c_void_p]
user32.GetDC.restype = ctypes.c_void_p
user32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
user32.ReleaseDC.restype = ctypes.c_int
user32.DestroyMenu.argtypes = [ctypes.c_void_p]
user32.DestroyMenu.restype = ctypes.c_int
user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
user32.SetForegroundWindow.restype = ctypes.c_int
user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = ctypes.c_void_p
user32.IsWindow.argtypes = [ctypes.c_void_p]
user32.IsWindow.restype = ctypes.c_int
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short


def ctrl_key_down():
    """True while a Control key is held (VK_CONTROL / VK_LCONTROL / VK_RCONTROL)."""
    return any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in (0x11, 0xA2, 0xA3))
user32.GetCursorPos.argtypes = [ctypes.c_void_p]
user32.GetCursorPos.restype = ctypes.c_int
user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, _PTR_INT]
user32.PostMessageW.restype = ctypes.c_int
user32.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
user32.SetWindowLongPtrW.restype = ctypes.c_void_p
user32.LoadCursorW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
user32.LoadCursorW.restype = ctypes.c_void_p
user32.DestroyWindow.argtypes = [ctypes.c_void_p]
user32.DestroyWindow.restype = ctypes.c_int
user32.UnregisterHotKey.argtypes = [ctypes.c_void_p, ctypes.c_int]
user32.UnregisterHotKey.restype = ctypes.c_int
user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
user32.ShowWindow.restype = ctypes.c_int
user32.PostThreadMessageW.argtypes = [ctypes.c_ulong, ctypes.c_uint, ctypes.c_size_t, _PTR_INT]
user32.PostThreadMessageW.restype = ctypes.c_int
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.SetCursorPos.restype = ctypes.c_int
# SendInput: check the return value (number of events inserted) + GetLastError.
user32.SendInput.argtypes = [ctypes.c_uint, ctypes.c_void_p, ctypes.c_int]
user32.SendInput.restype = ctypes.c_uint

KILL_FILE = os.path.join(os.environ.get("TEMP", "."), "flowshift_kill")
_emergency_stop = False
_menu_text_by_id = {}
LOCAL_CTRL_HOST = "127.0.0.1"
LOCAL_CTRL_PORT = 45782

LRESULT = _PTR_INT
WPARAM = ctypes.c_size_t
LPARAM = _PTR_INT
HICON = ctypes.c_void_p
HWND = ctypes.c_void_p
HINSTANCE = ctypes.c_void_p
HHOOK = ctypes.c_void_p
HMENU = ctypes.c_void_p
HANDLE = ctypes.c_void_p


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_uint), ("style", ctypes.c_uint),
        ("lpfnWndProc", ctypes.c_void_p), ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int), ("hInstance", HINSTANCE),
        ("hIcon", HICON), ("hCursor", HANDLE), ("hbrBackground", HANDLE),
        ("lpszMenuName", ctypes.c_wchar_p), ("lpszClassName", ctypes.c_wchar_p),
        ("hIconSm", HICON),
    ]

class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", HWND), ("message", ctypes.c_uint),
        ("wParam", WPARAM), ("lParam", LPARAM),
        ("time", ctypes.c_ulong), ("pt", POINT),
    ]

class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_uint), ("hwnd", HWND), ("uID", ctypes.c_uint),
        ("uFlags", ctypes.c_uint), ("uCallbackMessage", ctypes.c_uint),
        ("hIcon", HICON), ("szTip", ctypes.c_wchar * 128),
        # Balloon fields (NOTIFYICONDATAW V3 layout) for show_tray_notification
        # and notify_user.
        ("dwState", ctypes.c_uint), ("dwStateMask", ctypes.c_uint),
        ("szInfo", ctypes.c_wchar * 256), ("uTimeoutOrVersion", ctypes.c_uint),
        ("szInfoTitle", ctypes.c_wchar * 64), ("dwInfoFlags", ctypes.c_uint),
        ("guidItem", ctypes.c_ubyte * 16),
    ]

class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", ctypes.c_ulong), ("scanCode", ctypes.c_ulong),
        ("flags", ctypes.c_ulong), ("time", ctypes.c_ulong),
        ("dwExtraInfo", ULONG_PTR),
    ]

class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", POINT), ("mouseData", ctypes.c_ulong),
        ("flags", ctypes.c_ulong), ("time", ctypes.c_ulong),
        ("dwExtraInfo", ULONG_PTR),
    ]

class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long), ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong), ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong), ("dwExtraInfo", ULONG_PTR),
    ]

class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong), ("time", ctypes.c_ulong),
        ("dwExtraInfo", ULONG_PTR),
    ]

class INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]

class INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("u", INPUT_UNION)]

class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long), ("top", ctypes.c_long),
        ("right", ctypes.c_long), ("bottom", ctypes.c_long),
    ]


class SIZE(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


class MEASUREITEMSTRUCT(ctypes.Structure):
    _fields_ = [
        ("CtlType", ctypes.c_uint),
        ("CtlID", ctypes.c_uint),
        ("itemID", ctypes.c_uint),
        ("itemWidth", ctypes.c_uint),
        ("itemHeight", ctypes.c_uint),
        ("itemData", ctypes.c_size_t),
    ]


class DRAWITEMSTRUCT(ctypes.Structure):
    _fields_ = [
        ("CtlType", ctypes.c_uint),
        ("CtlID", ctypes.c_uint),
        ("itemID", ctypes.c_uint),
        ("itemAction", ctypes.c_uint),
        ("itemState", ctypes.c_uint),
        ("hwndItem", ctypes.c_void_p),
        ("hDC", ctypes.c_void_p),
        ("rcItem", RECT),
        ("itemData", ctypes.c_size_t),
    ]


# vk_name / mods_name / format_hotkey are imported from runtime_model.


def measure_menu_text(text):
    hdc = user32.GetDC(None)
    if not hdc:
        return 120, 24
    font = gdi32.GetStockObject(DEFAULT_GUI_FONT)
    old_font = gdi32.SelectObject(hdc, font)
    try:
        size = SIZE()
        if not gdi32.GetTextExtentPoint32W(hdc, text, len(text), ctypes.byref(size)):
            return max(120, len(text) * 9 + 20), 24
        return size.cx + 28, max(24, size.cy + 8)
    finally:
        if old_font:
            gdi32.SelectObject(hdc, old_font)
        user32.ReleaseDC(None, hdc)


def draw_menu_item(dis):
    text = _menu_text_by_id.get(dis.itemID, "")
    rc = RECT(dis.rcItem.left, dis.rcItem.top, dis.rcItem.right, dis.rcItem.bottom)
    selected = bool(dis.itemState & ODS_SELECTED)
    disabled = bool(dis.itemState & (ODS_DISABLED | ODS_GRAYED))

    bg_color = COLOR_HIGHLIGHT if selected else COLOR_MENU
    fg_color = COLOR_HIGHLIGHTTEXT if selected else (COLOR_MENUTEXT if not disabled else COLOR_MENUTEXT)
    user32.FillRect(dis.hDC, ctypes.byref(rc), user32.GetSysColorBrush(bg_color))
    gdi32.SetBkMode(dis.hDC, TRANSPARENT)
    gdi32.SetTextColor(dis.hDC, user32.GetSysColor(fg_color))

    font = gdi32.GetStockObject(DEFAULT_GUI_FONT)
    old_font = gdi32.SelectObject(dis.hDC, font)
    try:
        rc.left += 14
        rc.right -= 8
        user32.DrawTextW(dis.hDC, text, -1, ctypes.byref(rc), DT_LEFT | DT_SINGLELINE | DT_VCENTER | DT_NOPREFIX)
    finally:
        if old_font:
            gdi32.SelectObject(dis.hDC, old_font)


def _pythonw_exe():
    exe = sys.executable
    if exe.lower().endswith("python.exe"):
        w = exe[:-len("python.exe")] + "pythonw.exe"
        if os.path.exists(w):
            return w
    return exe


def load_config():
    cfg = config_store.load_config(CONFIG_FILE, {
        "device_name": "Unbekannt", "device_id": "", "port": 45781, "peers": [],
    })

    needs_save = False
    device_id = str(cfg.get("device_id", "")).strip().lower()
    if len(device_id) != 8 or any(c not in "0123456789abcdef" for c in device_id):
        cfg["device_id"] = __import__("uuid").uuid4().hex[:8]
        needs_save = True
    if not cfg.get("device_name"):
        cfg["device_name"] = os.environ.get("COMPUTERNAME", "Unbekannt")
        needs_save = True

    peers = [normalize_peer(p) for p in (cfg.get("peers", []) or []) if isinstance(p, dict)]
    if peers != (cfg.get("peers", []) or []):
        cfg["peers"] = peers
        needs_save = True
    # Entries with a device ID are known as device:<id>; edge and hotkeys follow.
    if rm.migrate_peer_identities(cfg):
        log("INFO", "peer identities migrated to device ids (edges and hotkeys follow)")
        needs_save = True

    display_layout, layout_warnings = normalize_display_layout(cfg.get("display_layout"), peers)
    if cfg.get("display_layout") != display_layout:
        cfg["display_layout"] = display_layout
        needs_save = True
    for warn in layout_warnings:
        log("WARN", f"display layout migration: {warn}")

    # Remote preview: hand-edited invalid values fall back to their defaults.
    if "remote_preview" in cfg:
        remote_preview = rprev.normalize_settings(cfg.get("remote_preview"))
        if cfg.get("remote_preview") != remote_preview:
            cfg["remote_preview"] = remote_preview
            needs_save = True

    # Normalise hotkeys: migrate legacy index-based actions to stable identities,
    # add hotkeys for new peers, keep labels in sync. Persist if it changed.
    if sync_hotkeys(cfg):
        needs_save = True
    # Command wheel blocks from before 0.7.0-dev.49: Ctrl+right click becomes the main
    # hotkey, a self-chosen hotkey and the side button become extra hotkeys.
    if oact.migrate_wheel_config(cfg):
        log("INFO", "command wheel hotkeys migrated: main="
                    f"{it.display(oact.wheel_config_from(cfg)['hotkey']) or 'none'}")
        needs_save = True

    if needs_save or not os.path.exists(CONFIG_FILE):
        save_config(cfg)

    try:
        global _config_mtime
        _config_mtime = os.path.getmtime(CONFIG_FILE)
    except OSError:
        _config_mtime = 0.0

    log("DEBUG", f"config loaded device={cfg.get('device_name', '?')} peers={len(cfg.get('peers', []))} port={cfg.get('port', 45781)}")
    return cfg


def save_config(cfg):
    if not isinstance(cfg, dict):
        cfg = dict(cfg or {})
    cfg["peers"] = [normalize_peer(p) for p in (cfg.get("peers", []) or []) if isinstance(p, dict)]
    layout, layout_warnings = normalize_display_layout(cfg.get("display_layout"), cfg["peers"])
    cfg["display_layout"] = layout
    for warn in layout_warnings:
        log("WARN", f"display layout validation: {warn}")
    sync_hotkeys(cfg)
    normalized = config_store.save_config(CONFIG_FILE, cfg)
    cfg.clear()
    cfg.update(normalized)
    global _config_mtime
    try:
        _config_mtime = os.path.getmtime(CONFIG_FILE)
    except OSError:
        pass


def reload_config_if_changed(force=False):
    global _config_mtime
    try:
        current = os.path.getmtime(CONFIG_FILE)
    except OSError:
        current = 0.0

    if not force and current == _config_mtime:
        return False

    cfg = load_config()
    with istate.lock:
        istate.config = cfg
        istate.hotkeys = load_hotkeys(cfg)
    log("INFO", f"config reloaded peers={len(cfg.get('peers', []))} hotkeys={len(istate.hotkeys)}")
    # OS-level hotkeys must be re-registered on the window thread.
    if _hwnd:
        try:
            user32.PostMessageW(_hwnd, WM_RELOAD_HOTKEYS, 0, 0)
        except Exception:
            pass
    return True


# default_hotkeys is imported from runtime_model.



def _is_ipv4(ip):
    try:
        socket.inet_aton(ip)
        return ip.count(".") == 3
    except OSError:
        return False


_local_ipv4_cache = None
_local_ipv4_cache_ts = 0.0
_LOCAL_IPV4_TTL = 30.0


def get_local_ipv4s():
    global _local_ipv4_cache, _local_ipv4_cache_ts
    if _local_ipv4_cache is not None and (time.monotonic() - _local_ipv4_cache_ts) < _LOCAL_IPV4_TTL:
        return list(_local_ipv4_cache)

    ips = []
    seen = set()

    def add(ip):
        if not ip:
            return
        ip = str(ip).strip()
        if not _is_ipv4(ip):
            return
        if ip.startswith("127.") or ip.startswith("169.254."):
            return
        if ip in seen:
            return
        seen.add(ip)
        ips.append(ip)

    ps_cmd = (
        "Get-NetIPAddress -AddressFamily IPv4 | "
        "Where-Object { $_.IPAddress -and $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } | "
        "Select-Object IPAddress | ConvertTo-Json -Compress"
    )
    for shell in ("powershell", "pwsh"):
        try:
            proc = subprocess.run(
                [shell, "-NoProfile", "-Command", ps_cmd],
                capture_output=True,
                text=True,
                timeout=3,
                creationflags=version.CREATE_NO_WINDOW,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                data = json.loads(proc.stdout)
                if isinstance(data, dict):
                    data = [data]
                for item in data:
                    add(item.get("IPAddress"))
                if ips:
                    _local_ipv4_cache = tuple(ips)
                    _local_ipv4_cache_ts = time.monotonic()
                    return ips
        except FileNotFoundError:
            continue
        except Exception:
            pass

    try:
        host = socket.gethostname()
        for info in socket.getaddrinfo(host, None, socket.AF_INET, socket.SOCK_STREAM):
            add(info[4][0])
    except Exception:
        pass

    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        add(s.getsockname()[0])
        s.close()
    except Exception:
        pass

    if not ips:
        ips = ["127.0.0.1"]

    _local_ipv4_cache = tuple(ips)
    _local_ipv4_cache_ts = time.monotonic()
    return list(_local_ipv4_cache)


_local_networks_cache = None
_local_networks_cache_ts = 0.0


def get_local_ipv4_networks():
    """IPv4 adapters with prefix length and adapter name, for the broadcast scan."""
    global _local_networks_cache, _local_networks_cache_ts
    if _local_networks_cache is not None and (time.monotonic() - _local_networks_cache_ts) < _LOCAL_IPV4_TTL:
        return [dict(item) for item in _local_networks_cache]
    ps_cmd = (
        "Get-NetIPAddress -AddressFamily IPv4 | "
        "Select-Object IPAddress,PrefixLength,InterfaceAlias | ConvertTo-Json -Compress"
    )
    for shell in ("powershell", "pwsh"):
        try:
            proc = subprocess.run(
                [shell, "-NoProfile", "-Command", ps_cmd],
                capture_output=True,
                text=True,
                timeout=3,
                creationflags=version.CREATE_NO_WINDOW,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                networks = lan_scan.parse_netipaddress(proc.stdout)
                if networks:
                    _local_networks_cache = tuple(networks)
                    _local_networks_cache_ts = time.monotonic()
                    return [dict(item) for item in networks]
        except FileNotFoundError:
            continue
        except Exception:
            pass
    # Without PowerShell: the addresses only, the scan assumes /24 and says so.
    return lan_scan.adapter_networks(get_local_ipv4s())


def is_local_host(host):
    value = str(host or "").strip().lower()
    if not value:
        return False
    if value in {"localhost", "::1", "127.0.0.1", "0.0.0.0"}:
        return True
    if value.startswith("127."):
        return True
    if value in {str(os.environ.get("COMPUTERNAME", "")).strip().lower(),
                 str(socket.gethostname()).strip().lower()}:
        return True
    try:
        if value in {ip.strip().lower() for ip in get_local_ipv4s()}:
            return True
    except Exception:
        pass
    try:
        if value in {info[4][0].strip().lower() for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET, socket.SOCK_STREAM)}:
            return True
    except Exception:
        pass
    return False


def is_self_peer(peer):
    if not isinstance(peer, dict):
        return False
    local_device_id = str(istate.config.get("device_id", "")).strip().lower()
    remote_device_id = str(peer.get("device_id", "")).strip().lower()
    if local_device_id and remote_device_id and local_device_id == remote_device_id:
        return True
    if is_local_host(peer.get("host", "")):
        return True
    local_name = (istate.config.get("device_name", "") or os.environ.get("COMPUTERNAME", "")).strip().lower()
    remote_name = str(peer.get("name") or peer.get("display_name") or "").strip().lower()
    remote_host = str(peer.get("host", "")).strip().lower()
    return bool(local_name and remote_name and local_name == remote_name) or bool(local_name and remote_host == local_name)


def get_virtual_screen_spec():
    left = int(user32.GetSystemMetrics(76))
    top = int(user32.GetSystemMetrics(77))
    width = int(user32.GetSystemMetrics(78))
    height = int(user32.GetSystemMetrics(79))
    return {"left": left, "top": top, "width": max(1, width), "height": max(1, height)}


def format_screen_spec(spec):
    if not isinstance(spec, dict):
        return "-"
    return f"{spec.get('width', '?')}x{spec.get('height', '?')}@{spec.get('left', '?')},{spec.get('top', '?')}"


def _clip_stream_v2_enabled():
    """The productive typed transport is active unless the user forces legacy."""
    try:
        return not bool(cbm.clipboard_settings(istate.config).get(
            "clipboard_transfer_v2_force_legacy"))
    except Exception:
        return False


def _local_capabilities():
    """Backend capabilities plus the clipboard stream V2 and remote preview advertisements."""
    capabilities = caps.normalize_capabilities(_backend.get_capabilities(), _backend.os_name)
    capabilities[caps.CLIPBOARD_STREAM_V2] = bool(
        _backend.os_name == "windows" and _clip_stream_v2_enabled())
    capabilities[caps.REMOTE_PREVIEW] = _remote_preview_enabled()
    capabilities[caps.REMOTE_PREVIEW_STREAM] = bool(
        capabilities[caps.REMOTE_PREVIEW] and _preview_can_send()[0])
    capabilities[caps.EDGE_HOME] = True
    capabilities[caps.INPUT_EXTRA_BUTTONS] = bool(_backend.os_name == "windows")
    return capabilities


def build_local_hello(msg_type="hello"):
    """Build a protocol-v1 hello/ping/pong advertising OS + capabilities + version.

    Backward compatible: old peers ignore the extra fields; new peers read
    ``os`` / ``desktop`` / ``input_backend`` / ``capabilities`` / version info.
    """
    msg = caps.build_hello(
        istate.config.get("device_id", ""),
        istate.config.get("device_name", "") or os.environ.get("COMPUTERNAME", ""),
        get_virtual_screen_spec(),
        _backend.os_name,
        getattr(_backend, "desktop", caps.detect_desktop(_backend.os_name)),
        getattr(_backend, "input_backend", caps.detect_input_backend(_backend.os_name)),
        _local_capabilities(),
        port=istate.config.get("port", 45781),
        msg_type=msg_type,
    )
    msg["timestamp"] = time.time()
    msg["app_version"] = _local_version["app_version"]
    msg["git_commit"] = _local_version["git_commit"]
    msg["git_branch"] = _local_version["git_branch"]
    msg["update_protocol"] = peer_update.UPDATE_PROTOCOL
    # Which peer sits at which edge here (arrangement check on the other PC).
    msg["display_edges"] = _wire_display_edges()
    return msg


# Mouse scaling, HotkeyBinding and load_hotkeys are imported from runtime_model.
def _scale_mouse_point(x, y, source_spec, target_spec):
    return scale_mouse_point(x, y, source_spec, target_spec)


def _current_cursor_pos():
    pt = POINT()
    try:
        if user32.GetCursorPos(ctypes.byref(pt)):
            return int(pt.x), int(pt.y)
    except Exception:
        pass
    return None


def current_interaction_target():
    with istate.lock:
        return rm.get_interaction_target(istate.active, istate.active_peer)


def overlay_status_snapshot():
    controller = _overlay_controller
    if controller is None:
        return {
            "enabled": False,
            "process_alive": False,
            "ipc_connected": False,
            "ready": False,
            "mode": None,
            "visible": False,
            "restart_count": 0,
            "last_error": "overlay controller is not initialized",
        }
    return controller.snapshot()


WEBGUI_NOTICE_INTERVAL_S = 600.0
_webgui_notice_lock = threading.Lock()
_webgui_notice_last = {}


def _webgui_health_snapshot():
    """Check the served WebGUI against the running program VERSION (file stats only)."""
    return web_api.webgui_health_report(version.APP_VERSION)


def notify_user(title, text, key=None, interval=WEBGUI_NOTICE_INTERVAL_S):
    """Show a tray balloon; ``key`` rate-limits repeats of the same notice."""
    now = time.monotonic()
    if key is not None:
        with _webgui_notice_lock:
            last = _webgui_notice_last.get(key)
            if last is not None and now - last < interval:
                return False
            _webgui_notice_last[key] = now
    nid = _tray_nid
    if nid is None:
        return False
    try:
        balloon = NOTIFYICONDATAW()
        ctypes.memmove(ctypes.byref(balloon), ctypes.byref(nid), ctypes.sizeof(NOTIFYICONDATAW))
        balloon.uFlags = NIF_INFO
        balloon.szInfoTitle = str(title)[:63]
        balloon.szInfo = str(text)[:255]
        balloon.dwInfoFlags = NIIF_WARNING
        return bool(shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(balloon)))
    except Exception as exc:
        log("WARN", f"tray notification failed: {exc!r}")
        return False


def report_webgui_problem(report, context="startup"):
    """Log and surface a WebGUI that is missing or does not match the program."""
    if not isinstance(report, dict) or report.get("ok"):
        return False
    log("WARN", f"webgui check failed context={context} state={report.get('state')} "
                f"webgui_version={report.get('webgui_version')} "
                f"app_version={report.get('app_version')} "
                f"missing={','.join(report.get('missing_files') or []) or '-'}")
    return notify_user(
        "FlowShift: WebGUI needs an update",
        f"{report.get('message', '')} {report.get('action') or ''}".strip(),
        key=f"webgui:{report.get('state')}",
    )


def _overlay_gave_up(reason):
    log("ERROR", f"overlay host disabled after repeated start failures: {reason}")
    report = _webgui_health_snapshot()
    if not report.get("ok"):
        report_webgui_problem(report, context="overlay")
        return
    notify_user(
        "FlowShift: overlay unavailable",
        "Command wheel and clipboard overlay could not start after several "
        f"attempts ({str(reason)[:120]}). See flowshift.log; reinstall FlowShift "
        "if this persists.",
        key="overlay:gave_up",
    )


_overlay_prev_foreground = None
_overlay_prev_lock = threading.Lock()


def _remember_foreground_window():
    """Record the window that owns the foreground before an overlay appears.

    Keyboard actions from the command wheel are injected into this window
    after the overlay is hidden again; never into the overlay itself.
    """
    global _overlay_prev_foreground
    try:
        hwnd = user32.GetForegroundWindow()
    except Exception:
        hwnd = None
    if hwnd:
        with _overlay_prev_lock:
            _overlay_prev_foreground = int(hwnd)


def _restore_foreground_window():
    with _overlay_prev_lock:
        hwnd = _overlay_prev_foreground
    if not hwnd:
        return False
    try:
        if not user32.IsWindow(ctypes.c_void_p(hwnd)):
            return False
        return bool(user32.SetForegroundWindow(ctypes.c_void_p(hwnd)))
    except Exception:
        return False


def _request_overlay_impl(mode, interaction_target=None, cursor_position=None,
                          payload=None, wait=False):
    controller = _overlay_controller
    if controller is None:
        return {
            "ok": False,
            "supported": False,
            "reason": "overlay controller is not initialized",
        }
    webgui = _webgui_health_snapshot()
    if not webgui.get("overlay_ready"):
        # Without overlay.html the host can only time out; do not spawn it.
        report_webgui_problem(webgui, context=f"overlay:{mode}")
        return {"ok": False, "supported": True, "reason": webgui.get("message")}
    target = interaction_target or current_interaction_target()
    data = {} if payload is None else payload
    position = cursor_position if cursor_position is not None else _current_cursor_pos()
    if position is None:
        return {
            "ok": False,
            "supported": True,
            "reason": "cursor position is unavailable",
        }
    _remember_foreground_window()
    if wait:
        if isinstance(position, dict):
            x, y = position.get("x"), position.get("y")
        elif isinstance(position, (tuple, list)) and len(position) == 2:
            x, y = position
        else:
            return {
                "ok": False,
                "supported": False,
                "reason": "cursor_position must contain integer x and y coordinates",
            }
        return controller.show(mode, target, x, y, data)
    return controller.request_overlay(mode, target, position, data)


def request_overlay(mode, interaction_target=None, cursor_position=None,
                    payload=None, wait=False):
    if not _begin_update_sensitive_work("overlay_show"):
        return {
            "ok": False,
            "supported": True,
            "reason": "update maintenance is active",
        }
    try:
        return _request_overlay_impl(mode, interaction_target, cursor_position, payload, wait)
    finally:
        _end_update_sensitive_work("overlay_show")


def hide_overlay(reason="runtime"):
    if _overlay_controller is None:
        return {
            "ok": False,
            "supported": False,
            "reason": "overlay controller is not initialized",
        }
    return _overlay_controller.hide(reason=reason)


def ping_overlay():
    return _overlay_controller.ping() if _overlay_controller is not None else False


def _clipboard_profile_identity():
    """The profile the clipboard overlay opens with: active peer, else local history."""
    with istate.lock:
        if istate.active_peer:
            return istate.active_peer
    return cbm.LOCAL_CLIPBOARD_IDENTITY


def clipboard_overlay_payload():
    """Show payload for the clipboard overlay: profile identities only, no paths."""
    profiles = []
    for row in web_api._clipboard_profile_rows(istate):
        if row.get("identity") == cbm.LOCAL_CLIPBOARD_IDENTITY:
            profiles.append({"identity": row["identity"], "label": row.get("label"),
                             "connected": True})
        else:
            profiles.append(
                {"identity": row["identity"],
                 "label": row.get("display_name") or row.get("name") or row.get("host")
                 or row["identity"],
                 "connected": bool(row.get("connected"))})
    return {"profile": _clipboard_profile_identity() or "", "profiles": profiles}


def write_clipboard_text(text, item_id="card-text"):
    """Write safe UI-generated text (file card copy button) on the API thread.

    Goes through the write suppression like every FlowShift write, so the
    clipboard watcher does not record the text as a new history item.
    """
    return bool(_clip_mgr.perform_windows_write(
        cbm.LOCAL_CLIPBOARD_IDENTITY, item_id, {"text"}, "text", _clip_mgr.text_digest(text),
        lambda: clipboard_win.set_text(text, return_sequence=True),
        clipboard_win.get_sequence_number, mark_current=False))


def show_clipboard_overlay(source="hotkey"):
    """Open the clipboard overlay at the cursor without blocking the caller."""
    result = request_overlay("clipboard", payload=clipboard_overlay_payload())
    if not (isinstance(result, dict) and result.get("ok")):
        log("WARN", f"clipboard overlay request failed source={source}: "
                    f"{(result or {}).get('reason') if isinstance(result, dict) else result}")
    return result


def probe_overlay(mode):
    """Open an overlay with its real content for the host's screen measurement.

    The host writes the ``overlay pixel`` lines to flowshift.log about 0.4 s
    after the show; this waits only for the show itself.
    """
    if mode == "command_wheel":
        with istate.lock:
            cfg = istate.config
        payload = oact.wheel_payload(cfg)
    elif mode == "clipboard":
        payload = clipboard_overlay_payload()
    else:
        return {"ok": False, "supported": False, "reason": "unsupported overlay mode"}
    log("INFO", f"overlay probe requested mode={mode}")
    return request_overlay(mode, payload=payload, wait=True)


def show_command_wheel(source="hotkey", hold=False):
    """Open the wheel at the cursor. ``hold`` marks a held trigger (hold-and-swipe)."""
    with istate.lock:
        cfg = istate.config
    payload = oact.wheel_payload(cfg)
    if hold:
        payload["hold"] = True
    result = request_overlay("command_wheel", payload=payload)
    if not (isinstance(result, dict) and result.get("ok")):
        log("WARN", f"command wheel request failed source={source}: "
                    f"{(result or {}).get('reason') if isinstance(result, dict) else result}")
    return result


# ── Command wheel hold-and-swipe ────────────────────────────────────
# The trigger press opens the wheel and starts a hold; the release is reported
# to the overlay host, which decides tap (stay open for clicking) vs. hold
# (run the sector in the swipe direction, or close inside the dead zone).
_wheel_hold = wg.HoldTracker()
WHEEL_HOTKEY_POLL_S = 0.015
WHEEL_MODIFIER_RELEASE_TIMEOUT_S = 1.0
_WHEEL_MODIFIER_VKS = (0x10, 0x11, 0x12, 0x5B, 0x5C)  # Shift, Ctrl, Alt, LWin, RWin


def begin_wheel_hold(source):
    """Trigger pressed: open the wheel once and remember the press time.

    Returns False for a repeated press while a hold is running (keyboard
    autorepeat) and while forwarding to another device, where the wheel does
    not open locally.
    """
    with istate.lock:
        forwarding = bool(istate.active)
    if forwarding:
        log("DEBUG", f"command wheel trigger ignored while forwarding source={source}")
        return False
    if not _wheel_hold.press(source):
        return False
    result = show_command_wheel(source=source, hold=True)
    if not (isinstance(result, dict) and result.get("ok")):
        _wheel_hold.cancel()
        return False
    return True


def end_wheel_hold(source):
    """Trigger released: hand the held time to the overlay host off the caller's thread."""
    held_ms = _wheel_hold.release(source)
    if held_ms is None:
        return False
    threading.Thread(target=_finish_wheel_hold, args=(held_ms, source),
                     name="wheel-release", daemon=True).start()
    return True


def _wait_wheel_modifiers_released(timeout=WHEEL_MODIFIER_RELEASE_TIMEOUT_S):
    """Wait (bounded) until Ctrl/Alt/Shift/Win of the trigger are up.

    Otherwise a swiped Copy (Ctrl+C) would reach the window as Ctrl+Alt+C while
    the user still holds the rest of Ctrl+Alt+Space.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in _WHEEL_MODIFIER_VKS):
            return True
        time.sleep(WHEEL_HOTKEY_POLL_S)
    return False


def _finish_wheel_hold(held_ms, source):
    controller = _overlay_controller
    if controller is None:
        return None
    result = controller.wheel_release(held_ms)
    outcome = result.get("outcome")
    action_id = result.get("action_id")
    log("INFO", f"command wheel release source={source} held_ms={held_ms} outcome={outcome}"
                + (f" action={action_id}" if action_id else ""))
    if outcome != wg.OUTCOME_EXECUTE:
        return result
    try:
        action = copy.deepcopy(oact.get_action(action_id))
    except oact.ActionError as exc:
        log("WARN", f"command wheel swipe rejected action: {exc.code}")
        return result
    if not _wait_wheel_modifiers_released():
        log("WARN", "command wheel swipe: modifier keys still held, running action anyway")
    return execute_action(action, {"source": "wheel_swipe"},
                          channel=action_handlers.CHANNEL_WHEEL_SWIPE)


def _watch_wheel_hotkey_release(vk):
    """RegisterHotKey reports only the press; poll the key until it is released."""
    deadline = time.monotonic() + wg.MAX_HOLD_SECONDS
    while time.monotonic() < deadline:
        if not user32.GetAsyncKeyState(vk) & 0x8000:
            break
        time.sleep(WHEEL_HOTKEY_POLL_S)
    end_wheel_hold("hotkey")


_wheel_key_vks = {}  # RegisterHotKey id -> vk of the wheel's keyboard hotkeys


def on_wheel_hotkey(hk_id=ID_HK_WHEEL):
    """WM_HOTKEY of a wheel keyboard hotkey (window thread, must not block)."""
    vk = _wheel_key_vks.get(hk_id)
    if vk is None:
        return
    if begin_wheel_hold("hotkey"):
        threading.Thread(target=_watch_wheel_hotkey_release, args=(vk,),
                         name="wheel-hotkey-release", daemon=True).start()


def reload_hotkeys():
    """Re-register OS hotkeys on the window thread after a config change (never blocks)."""
    if _hwnd:
        try:
            user32.PostMessageW(_hwnd, WM_RELOAD_HOTKEYS, 0, 0)
            return True
        except Exception:
            return False
    return False


def _run_key_action(action, context):
    """Handler ``keys``: hide the overlay, give the previously focused window
    the foreground back and enqueue the key sequence for ``inject_loop``."""
    try:
        events = oact.key_events_for(action)
    except oact.ActionError as exc:
        return {"ok": False, "reason": exc.code}
    hide_overlay(reason="action")
    restored = _restore_foreground_window()
    if restored:
        time.sleep(0.05)
    for event in events:
        istate.inject_queue.put(event)
    log("INFO", f"overlay action {action['id']} injected keys={len(events)} "
                f"foreground_restored={restored}")
    return {"ok": True, "reason": None if restored else "foreground_not_restored"}


def _run_runtime_action(action, context):
    """Handler ``runtime``: dispatch to the matching overlay or clipboard operation."""
    operation = action.get("operation")
    if operation == "open_clipboard":
        result = show_clipboard_overlay(source="command_wheel")
        ok = bool(isinstance(result, dict) and result.get("ok"))
        return {"ok": ok, "reason": None if ok else str((result or {}).get("reason"))}
    if operation == "clipboard_sync":
        ident = _clipboard_profile_identity()
        if not ident:
            return {"ok": False, "reason": "no_profile"}
        hide_overlay(reason="action")
        if ident != cbm.LOCAL_CLIPBOARD_IDENTITY:
            _clip_mgr.send_manifest(ident)
        web_api.publish_event({"type": "clipboard_update", "profiles": [ident]})
        log("INFO", f"overlay action clipboard_sync profile={ident}")
        return {"ok": True, "reason": None}
    return {"ok": False, "reason": "unknown_operation"}


# Handler table of execute_action; each handler carries its risk class.
_action_handlers = action_handlers.build_registry(
    {"keys": _run_key_action, "runtime": _run_runtime_action},
    log=lambda message: log("INFO", message))


def execute_action(action, context=None, channel=action_handlers.CHANNEL_WEB_API):
    """Perform one validated registry action through the central check.

    ``channel`` is set only by the tray: ``wheel_swipe`` for a swiped wheel
    action, ``web_api`` for the API route (bound when the tray registers this
    function with ``web_api``). It never comes from a request body; an unknown
    channel is refused. Returns ``{"ok": bool, "reason": str | None}``.
    """
    if not isinstance(action, dict) or "id" not in action:
        return {"ok": False, "reason": "invalid_action"}
    if not _begin_update_sensitive_work("overlay_action"):
        return {"ok": False, "reason": "update_maintenance_active"}
    try:
        return _action_handlers.dispatch(action, context, channel)
    finally:
        _end_update_sensitive_work("overlay_action")


# Received relative moves become absolute positions (rm.AbsoluteMoveTracker);
# sums of the moves of the running control session on both sides, for the
# line "estimated against reported" at the edge switch (Viktor 30.11.).
_abs_move = rm.AbsoluteMoveTracker()
_received_moves = rm.MoveTally()   # target: moves injected here
_sent_moves = rm.MoveTally()       # source: moves sent to the controlled PC


def _clamp_to_monitor(x, y):
    """``(x, y)`` kept on the nearest monitor, as Windows keeps a real mouse."""
    return rm.clamp_to_rect(x, y, _monitor_rect_at(x, y))


def _set_cursor_pos(x, y):
    try:
        ok = bool(user32.SetCursorPos(int(x), int(y)))
        _abs_move.reset()
        if not ok:
            log("ERROR", f"SetCursorPos failed for ({int(x)}, {int(y)}) err={kernel32.GetLastError()}")
        return ok
    except Exception as e:
        log("ERROR", f"SetCursorPos exception for ({x}, {y}): {e}")
        return False


def _current_runtime_identity():
    return canonical_peer_identity(istate.config)


def _session_dict(session):
    return edge_session_to_dict(session)


def _make_edge_session(role, source_peer, target_peer, source_exit_edge, target_entry_edge, orthogonal_position, source_screen=None):
    sid = __import__("uuid").uuid4().hex
    now = time.time()
    source_ident = canonical_peer_identity(source_peer) if isinstance(source_peer, dict) else str(source_peer or "").strip()
    target_ident = canonical_peer_identity(target_peer) if isinstance(target_peer, dict) else str(target_peer or "").strip()
    return _session_dict(EdgeSession(
        session_id=sid,
        role=role,
        source_identity=source_ident,
        target_identity=target_ident,
        source_exit_edge=str(source_exit_edge).strip().lower(),
        target_entry_edge=str(target_entry_edge).strip().lower(),
        orthogonal_position=clamp01(orthogonal_position),
        started_at=now,
        last_activity=now,
        active=True,
        source_screen=source_screen,
        target_screen=None,
        source_display_name=peer_display_name(source_peer) if isinstance(source_peer, dict) else str(source_peer or ""),
        target_display_name=peer_display_name(target_peer) if isinstance(target_peer, dict) else str(target_peer or ""),
        return_edge=str(target_entry_edge).strip().lower(),
    ))


def _update_edge_session(**patch):
    with istate.lock:
        session = dict(istate.edge_session or {})
        session.update({k: v for k, v in patch.items() if v is not None})
        session["last_activity"] = time.time()
        istate.edge_session = session if session else None
        return _session_dict(istate.edge_session)


def _clear_edge_session():
    with istate.lock:
        prev = dict(istate.edge_session or {}) if istate.edge_session else None
        istate.edge_session = None
        return prev


def _send_protocol_message(identity, msg):
    link = find_link_by_identity(identity)
    slot = _slot_for_send(link)
    if not slot:
        return False
    try:
        _slot_send(slot, msg)
        return True
    except Exception as e:
        log("DEBUG", f"protocol send failed to {identity}: {e}")
        return False


def _send_edge_message(identity, msg):
    if _send_protocol_message(identity, msg):
        return True
    log("WARN", f"edge message send failed to {identity}: {msg.get('type')}")
    return False


def _cursor_at_edge(edge, x, y, screen, threshold_px):
    edge = str(edge).strip().lower()
    left = int(screen.get("left", 0))
    top = int(screen.get("top", 0))
    right = left + max(1, int(screen.get("width", 1))) - 1
    bottom = top + max(1, int(screen.get("height", 1))) - 1
    threshold = max(0, int(threshold_px))
    if edge == "west":
        return x <= left + threshold
    if edge == "east":
        return x >= right - threshold
    if edge == "north":
        return y <= top + threshold
    if edge == "south":
        return y >= bottom - threshold
    return False


def _edge_session_active():
    with istate.lock:
        return dict(istate.edge_session) if isinstance(istate.edge_session, dict) else None


def _edge_session_matches(session, session_id=None):
    if not isinstance(session, dict):
        return False
    if session_id and str(session.get("session_id", "")) != str(session_id):
        return False
    return bool(session.get("active", True))


def _edge_session_cooldown_until(kind="source"):
    with istate.lock:
        return istate.edge_cooldown_until if kind == "source" else istate.edge_return_cooldown_until


def _set_edge_session_cooldown(kind, ms):
    until = time.monotonic() + (max(0, int(ms)) / 1000.0)
    with istate.lock:
        if kind == "source":
            istate.edge_cooldown_until = until
        else:
            istate.edge_return_cooldown_until = until
    return until


def _clear_edge_session_state():
    prev = _clear_edge_session()
    with istate.lock:
        istate.edge_cooldown_until = max(istate.edge_cooldown_until, time.monotonic() + 0.0)
    return prev


def _cancel_active_edge_session(reason, notify_remote=True):
    session = _edge_session_active()
    if not session:
        return False
    remote_identity = session.get("target_identity") if session.get("role") == "source" else session.get("source_identity")
    if notify_remote and remote_identity:
        _send_edge_message(remote_identity, {
            "type": "edge_cancel",
            "session_id": session.get("session_id"),
            "source_identity": session.get("source_identity"),
            "target_identity": session.get("target_identity"),
            "reason": reason,
        })
    _clear_edge_session()
    log("INFO", f"edge session cancelled: {reason}")
    if session.get("role") == "target":
        # Source ended it (hotkey, cancel) or the link dropped: the pointer
        # here stays where it was and must not switch back by itself.
        _hold_edges_after_return([session.get("target_entry_edge")], reason,
                                 session.get("source_display_name") or session.get("source_identity"))
    web_api.publish_event({"type": "status_update"})
    return True


# ── Edge handover: who controls whom (edge_handover, Viktor 30.11.) ──
# Ends without moving the pointer inwards: the caller puts it at an edge.
_HOME_REASONS = frozenset({"edge-return", "edge-home"})
_control_watchdog = eh.ControlWatchdog()
_edge_cancelled_ids = []          # session IDs the other PC cancelled before they started here
# monotonic times: last physical mouse move here (always-on mouse hook), last
# movement forwarded to the PC this one drives.
_input_times = {"local_mouse": 0.0, "forwarded_move": 0.0}
_input_origin_stats = eh.InputOriginStats()
_layout_broadcast = {"edges": None}


def _note_edge_cancelled(session_id):
    sid = str(session_id or "").strip()[:64]
    if not sid:
        return
    with istate.lock:
        _edge_cancelled_ids.append(sid)
        del _edge_cancelled_ids[:-16]


def _edge_cancel_seen(session_id):
    with istate.lock:
        return str(session_id or "") in _edge_cancelled_ids


def _same_peer(a, b):
    """True when two identities (device:, endpoint:, aliases) name one PC."""
    a, b = str(a or "").strip(), str(b or "").strip()
    if not a or not b:
        return False
    if a == b:
        return True
    da, db = eh.device_id_of(a), eh.device_id_of(b)
    if da and db:
        return da == db
    link_a = find_link_by_identity(a)
    return link_a is not None and link_a is find_link_by_identity(b)


def _forwarding_to(identity):
    with istate.lock:
        active, peer = istate.active, istate.active_peer
    return bool(active and peer and _same_peer(peer, identity))


def _controlling_identity():
    """Identity of the connected PC that controls this one right now, else ""."""
    with istate.lock:
        for link in istate.peers.values():
            if link.get("remote_forwarding_active") and (link.get("inbound") or link.get("outbound")):
                return link.get("identity") or ""
    return ""


def _peer_supports(identity, capability):
    link = find_link_by_identity(identity)
    if not isinstance(link, dict):
        return False
    slot = _slot_for_send(link)
    capabilities = (slot or {}).get("capabilities") or link.get("capabilities") or {}
    return capabilities.get(capability) is True


def _come_home(identity, exit_edge, orthogonal, reason="edge-home"):
    """The pointer this PC drove reached an edge of ``identity`` that leads here.

    Forwarding ends on both sides (fwd_state active=False), the pointer stands
    at the matching edge of this PC and clicks and keys work here at once.
    """
    session = _edge_session_active()
    with istate.lock:
        label = istate.active_peer_label or identity
        layout_cfg = dict(istate.config.get("display_layout", {}) or {})
    edge = eh.home_edge(exit_edge)
    screen = ((session or {}).get("source_screen") if (session or {}).get("role") == "source"
              else None) or get_virtual_screen_spec()
    deactivate_forward(reason)   # releases keys, ends preview and hooks, tells the other PC
    x, y = edge_position_to_point(edge, orthogonal, screen, int(layout_cfg.get("inset_px", 24)))
    _set_cursor_pos(x, y)
    if session and session.get("role") == "source":
        _clear_edge_session()
    _hold_edges_after_return([edge], reason, label)
    _set_edge_session_cooldown("source", int(layout_cfg.get("return_cooldown_ms", 400)))
    log("INFO", f"edge home: the mouse left {label} over its {exit_edge} edge and is back on "
                f"this PC at its {edge} edge; clicks and keys work here again")
    web_api.publish_event({"type": "status_update"})
    return True


def _handle_edge_home(identity, msg):
    parsed = eh.parse_home_message(msg)
    if parsed is None:
        log("WARN", f"edge_home from {identity} ignored: invalid message")
        return False
    exit_edge, orthogonal, _session_id = parsed
    if not _forwarding_to(identity):
        log("INFO", f"edge_home from {identity} ignored: this PC does not control it")
        return False
    return _come_home(identity, exit_edge, orthogonal, "edge-home")


def _send_edge_home(controller, edge, x, y, spec, session, layout, now):
    """This PC is controlled and the driven pointer reached an edge to the controller."""
    orth = point_to_edge_position(edge, x, y, spec)
    link_identity = (find_link_by_identity(controller) or {}).get("identity") or controller
    label = ((session or {}).get("source_display_name")
             or (find_link_by_identity(controller) or {}).get("display_name") or controller)
    sent = False
    if _peer_supports(controller, caps.EDGE_HOME):
        sent = _send_edge_message(controller, eh.home_message(
            edge, orth, (session or {}).get("session_id", ""), _current_runtime_identity()))
    if session and session.get("role") == "target":
        _clear_edge_session()
    edges = [edge] + ([session.get("target_entry_edge")] if session else [])
    _hold_edges_after_return(edges, "edge-home", label)
    _set_edge_session_cooldown("target", int(layout.get("cooldown_ms", 600)))
    if sent:
        _control_watchdog.note_home_sent(link_identity, now)
        log("INFO", f"edge home: the pointer {label} drives reached this PC's {edge} edge, "
                    f"which leads to {label}; {label} takes its mouse back")
    else:
        # Older FlowShift there: it does not know edge_home, but it stops
        # forwarding on request (its pointer stays where it was).
        log("INFO", f"edge home: {label} runs an older FlowShift; asking it to stop "
                    "controlling this PC")
        threading.Thread(target=request_remote_deactivate, args=(controller, "edge-home"),
                         name="edge-home-release", daemon=True).start()
    web_api.publish_event({"type": "status_update"})
    return sent


def _watchdog_tick(now, session):
    """Fall back to local when it stays unclear who controls (ControlWatchdog)."""
    with istate.lock:
        active = bool(istate.active)
        peer = istate.active_peer
        label = istate.active_peer_label or peer or ""
    peer_link = find_link_by_identity(peer) if active and peer else None
    target_source = (session.get("source_identity") or "") if session and session.get("role") == "target" else ""
    source_link = find_link_by_identity(target_source) if target_source else None
    actions = _control_watchdog.observe(
        now,
        local_active=active,
        active_peer=label,
        active_peer_controls_us=bool(isinstance(peer_link, dict) and peer_link.get("remote_forwarding_active")),
        forwarding_ready=forwarding_ready() if active else True,
        hooks_running=bool(_hook_mgr.running),
        target_session_source=((session or {}).get("source_display_name") or target_source) if target_source else "",
        target_source_controls_us=bool(isinstance(source_link, dict) and source_link.get("remote_forwarding_active")),
        controlled_by=_controlling_identity(),
    )
    for action, reason, message in actions:
        log("WARN", message)
        try:
            if action == "local":
                deactivate_forward(reason)
            elif action == "stop_hooks":
                _hook_mgr.stop()
            elif action == "clear_target":
                _clear_edge_session()
                web_api.publish_event({"type": "status_update"})
            elif action == "ask_release":
                controller = _controlling_identity()
                if controller:
                    threading.Thread(target=request_remote_deactivate, args=(controller, reason),
                                     name="watchdog-release", daemon=True).start()
        except Exception as e:
            log("WARN", f"control watchdog action {action} failed: {e!r}")
    return actions


def _wire_display_edges():
    """``{edge: device_id}`` of this PC's layout (hello and layout_info)."""
    try:
        with istate.lock:
            peers_cfg = [normalize_peer(p) for p in list(istate.config.get("peers", []))]
            layout, _warnings = normalize_display_layout(istate.config.get("display_layout"), peers_cfg)
        return eh.wire_edges(layout, peers_cfg)
    except Exception:
        return {}


def _broadcast_layout_if_changed(layout, peers_cfg):
    """Tell every connected PC when this PC's arrangement changed."""
    edges = eh.wire_edges(layout, peers_cfg)
    previous = _layout_broadcast["edges"]
    _layout_broadcast["edges"] = edges
    if previous is None or previous == edges:
        return False
    with istate.lock:
        slots = [_slot_for_send(link) for link in istate.peers.values()]
    for slot in slots:
        if slot:
            try:
                _slot_send(slot, {"type": eh.MSG_LAYOUT_INFO, "edges": edges})
            except Exception as e:
                log("DEBUG", f"layout_info send failed: {e}")
    log("INFO", f"arrangement sent to connected PCs: {edges or 'no edges'}")
    return True


def _handle_layout_info(identity, msg):
    edges = eh.parse_wire_edges(msg.get("edges"))
    with istate.lock:
        link = _find_link_locked({identity})
        if isinstance(link, dict):
            link["display_edges"] = edges
    web_api.publish_event({"type": "status_update"})


def _arrangement_view(peer, link, own_edges, own_device_id, own_name):
    """Arrangement hint of one peer row (None when mirrored or unknown)."""
    if not isinstance(link, dict):
        return None
    peer_device_id = str(peer.get("device_id") or link.get("device_id") or "").strip().lower()
    mismatch = eh.arrangement_mismatch(own_edges, own_device_id, peer_device_id,
                                       link.get("display_edges"))
    if not mismatch:
        return None
    name = peer.get("name") or peer.get("display_name") or peer_device_id
    return dict(mismatch, peer_identity=peer_identity(peer), peer_name=name,
                message=eh.mismatch_message(mismatch, name, own_name))


def mirror_arrangement(peer_ref):
    """Put ``peer_ref`` at the edges that mirror its own arrangement of this PC."""
    with istate.lock:
        peers_cfg = [normalize_peer(p) for p in list(istate.config.get("peers", []))]
        peer = find_peer_by_identity(peer_ref, peers_cfg)
        if peer is None:
            return {"ok": False, "error": "unknown_peer"}
        ident = canonical_peer_identity(peer)
        link = _find_link_locked({ident, peer_identity(peer)})
        remote = (link or {}).get("display_edges")
        own_id = str(istate.config.get("device_id", "")).strip().lower()
        name = peer_display_name(peer)
        if not isinstance(link, dict) or remote is None:
            return {"ok": False, "error": "no_arrangement_from_peer",
                    "message": f"{name} is not connected or runs an older FlowShift"}
        there = sorted(e for e, d in remote.items() if d == own_id)
        if not there:
            return {"ok": False, "error": "peer_has_no_edge_here",
                    "message": f"{name} has this PC at no edge; mirror it on {name}"}
        layout, _warnings = normalize_display_layout(istate.config.get("display_layout"), peers_cfg)
        mirrored, placed, replaced = eh.mirror_layout(layout, ident, there)
        mirrored, warnings = normalize_display_layout(mirrored, peers_cfg)
        cfg = dict(istate.config)
        cfg["display_layout"] = mirrored
        istate.config = cfg
    save_config(cfg)
    log("INFO", f"arrangement mirrored: {name} now sits {', '.join(placed)} here "
                f"({name} has this PC {', '.join(there)})")
    web_api.publish_event({"type": "status_update"})
    return {"ok": True, "layout": mirrored, "placed": placed, "replaced": replaced,
            "warnings": warnings}


# Edges held back after a return until the mouse left them once (Viktor 27.11.).
_edge_rearm = rm.EdgeRearmGuard()


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_ulong), ("rcMonitor", RECT),
                ("rcWork", RECT), ("dwFlags", ctypes.c_ulong)]


def _monitor_rect_at(x, y, work=False):
    """Rectangle of the monitor under (x, y) in virtual-screen pixels, else None.

    ``work=True`` gives the work area (without the taskbar)."""
    try:
        user32.MonitorFromPoint.argtypes = [POINT, ctypes.c_ulong]
        user32.MonitorFromPoint.restype = ctypes.c_void_p
        user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(MONITORINFO)]
        user32.GetMonitorInfoW.restype = ctypes.c_int
        handle = user32.MonitorFromPoint(POINT(int(x), int(y)), 2)  # MONITOR_DEFAULTTONEAREST
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if not handle or not user32.GetMonitorInfoW(handle, ctypes.byref(info)):
            return None
        r = info.rcWork if work else info.rcMonitor
        return {"left": int(r.left), "top": int(r.top),
                "width": max(1, int(r.right) - int(r.left)), "height": max(1, int(r.bottom) - int(r.top))}
    except Exception as e:
        log("DEBUG", f"monitor lookup failed at ({x}, {y}): {e}")
        return None


def _current_display_layout():
    with istate.lock:
        peers_cfg = [normalize_peer(p) for p in list(istate.config.get("peers", []))]
        layout, _warnings = normalize_display_layout(istate.config.get("display_layout"), peers_cfg)
    return layout


def _hold_edges_after_return(edges, reason, peer_label="", move_cursor=False):
    """Hold back the edges of a return until the mouse has left them once.

    ``edges`` are the session's edges; every edge whose band the pointer
    touches right now is added. ``move_cursor`` (return to this PC by hotkey,
    cancel or lost link): a pointer left at an edge is moved inwards by the
    re-arm distance, on the monitor it is on. Returns the held edges.
    """
    try:
        layout = _current_display_layout()
        spec = get_virtual_screen_spec()
        threshold = int(layout.get("threshold_px", EDGE_THRESHOLD))
        distance = int(layout.get("rearm_distance_px", rm.EDGE_REARM_DISTANCE_PX))
        pos = _current_cursor_pos()
        near = rm.edges_at_point(pos[0], pos[1], spec, threshold) if pos else []
        held = [e for e in dict.fromkeys([str(e or "").strip().lower() for e in (edges or [])] + near)
                if e in rm.DISPLAY_EDGES]
        if move_cursor and pos and near:
            x, y = rm.point_moved_inward(pos[0], pos[1], near, max(distance, threshold + 1), spec,
                                         _monitor_rect_at(pos[0], pos[1]))
            if (x, y) != tuple(pos) and _set_cursor_pos(x, y):
                # Not an edge return (that puts the pointer itself): control
                # ended by hotkey, cancel or a lost link.
                log("DEBUG", f"control ended ({reason}): pointer moved inwards "
                             f"{pos[0]},{pos[1]} -> {x},{y}")
        if held:
            _edge_rearm.hold(held, time.monotonic(), reason, peer_label)
            log("DEBUG", f"edge rearm hold {','.join(held)} ({reason})")
        return held
    except Exception as e:
        log("WARN", f"edge rearm hold failed: {e!r}")
        return []


def _edge_held_back(edge, kind):
    """True while the re-arm guard holds ``edge``; logs the first refusal once."""
    state = _edge_rearm.check(edge)
    if state == "armed":
        return False
    if state == "held_first":
        detail = _edge_rearm.detail(edge) or {}
        layout = _current_display_layout()
        log("INFO", rm.edge_held_back_message(
            edge, kind, detail.get("peer", ""),
            layout.get("rearm_distance_px", rm.EDGE_REARM_DISTANCE_PX),
            layout.get("rearm_ms", rm.EDGE_REARM_MS)))
    return True


def _link_wire_identity(identity):
    """Identity the connected PC knows itself by: ``device:<id>`` from its hello."""
    link = find_link_by_identity(identity)
    device_id = str((link or {}).get("device_id") or "").strip().lower()
    return f"device:{device_id}" if device_id else identity


def _socket_local_host(conn):
    try:
        return conn.getsockname()[0]
    except Exception:
        return None


# Last screen edge the other PC refused (Dashboard hint instead of only the log).
_edge_rejection = {"value": None}


def _note_edge_rejection(target_peer, edge, reason):
    """Remember (with ``reason`` None: clear) the last refused edge switch."""
    if reason is None:
        if _edge_rejection["value"] is not None:
            _edge_rejection["value"] = None
            web_api.publish_event({"type": "status_update"})
        return
    name = peer_display_name(target_peer) if isinstance(target_peer, dict) else str(target_peer or "")
    previous = _edge_rejection["value"]
    _edge_rejection["value"] = {
        "peer": name,
        "identity": canonical_peer_identity(target_peer) if isinstance(target_peer, dict) else "",
        "edge": str(edge or ""),
        "reason": str(reason)[:64],
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    if not previous or previous.get("reason") != reason or previous.get("peer") != name:
        web_api.publish_event({"type": "status_update"})


def edge_rejection_snapshot():
    value = _edge_rejection["value"]
    return dict(value) if value else None


def _learn_peer_device_id(host, ports, device_id, display_name=""):
    """A hand-entered peer answered with its device ID: store it in the entry.

    Edge, hotkeys and everything else that pointed at ``endpoint:<host>:<port>``
    move to ``device:<id>`` (``rm.adopt_peer_device_id``). Never raises.
    """
    if not device_id or not host:
        return None
    try:
        with istate.lock:
            new_identity = rm.adopt_peer_device_id(istate.config, host, ports, device_id, display_name)
            if not new_identity:
                return None
            save_config(istate.config)
            istate.hotkeys = load_hotkeys(istate.config)
    except Exception as e:
        log("WARN", f"peer device id for {host} not stored: {e!r}")
        return None
    log("INFO", f"peer {host} identified as {new_identity} ({display_name or '-'}); "
                "entry, edge and hotkeys now use it")
    if _hwnd:
        try:
            user32.PostMessageW(_hwnd, WM_RELOAD_HOTKEYS, 0, 0)
        except Exception:
            pass
    web_api.publish_event({"type": "status_update"})
    return new_identity


_edge_failure = None
_edge_failure_lock = threading.Lock()


def _note_edge_failure(reason, edge, peer_label="", detail=""):
    """Keep the last dropped edge switch for the WebGUI (status edge_switching.last_failure)."""
    global _edge_failure
    notice = rm.edge_failure_notice(reason, edge, peer_label, detail)
    with _edge_failure_lock:
        prev = _edge_failure
        _edge_failure = notice
    # The edge watcher repeats a missing peer every 40 ms: publish on change
    # or every few seconds only.
    if (prev is None or prev.get("message") != notice["message"]
            or notice["at"] - prev.get("at", 0) > 5.0):
        web_api.publish_event({"type": "status_update"})
    return notice


def _clear_edge_failure():
    global _edge_failure
    with _edge_failure_lock:
        had = _edge_failure is not None
        _edge_failure = None
    return had


def _edge_failure_snapshot():
    with _edge_failure_lock:
        return dict(_edge_failure) if _edge_failure else None


def _start_source_edge_session_impl(source_exit_edge, target_peer, orthogonal_position,
                                    target_entry_edge=None, source_screen=None):
    if not isinstance(target_peer, dict):
        return False
    target_identity = canonical_peer_identity(target_peer)
    source_identity = _current_runtime_identity()
    if not target_entry_edge:
        target_entry_edge = opposite_edge(source_exit_edge)
    if not target_entry_edge:
        return False
    blocked = _peer_switch_block(target_identity)
    if blocked:
        # The peer installs or restarts: a message instead of a silent fail.
        _tell_switch_blocked(target_identity, blocked)
        _set_edge_session_cooldown("source", 1500)
        return False
    ok, err = ensure_peer_connected(target_peer, timeout=3.0)
    if not ok:
        reach = _peer_reach.sentence(peer_identity(target_peer))
        if reach:
            err = f"{err}. {reach}"
        log("WARN", f"edge trigger connection failed: {err}")
        blocked = _peer_switch_block(target_identity)
        if blocked:
            _tell_switch_blocked(target_identity, blocked)
        else:
            _note_edge_failure(rm.EDGE_FAILURE_CONNECTION, source_exit_edge,
                               peer_display_name(target_peer), err)
        return False

    # The other PC controls this one: it stops first, then the edge switch
    # starts (before, edge_enter went first and the other PC cancelled the
    # session it had just accepted while it gave up control, Viktor 30.11.).
    link = find_link_by_identity(target_identity)
    if isinstance(link, dict) and link.get("remote_forwarding_active"):
        de = request_remote_deactivate(target_identity, "edge-switch", timeout=3.0)
        if not fwd_switch_ok(de.get("status")):
            log("WARN", f"edge switch: {peer_display_name(target_peer)} did not stop controlling "
                        f"this PC ({de.get('status')}); no switch")
            _set_edge_session_cooldown("source", 1500)
            _note_edge_failure(rm.EDGE_FAILURE_REJECTED, source_exit_edge,
                               peer_display_name(target_peer), "remote-deactivate-failed")
            return False
        with istate.lock:
            l2 = _find_link_locked({target_identity})
            if isinstance(l2, dict):
                l2["remote_forwarding_active"] = False
                l2["remote_forwarding_source"] = ""

    session = _make_edge_session(
        "source",
        istate.config,
        target_peer,
        source_exit_edge,
        target_entry_edge,
        orthogonal_position,
        source_screen=source_screen,
    )
    session_id = session["session_id"]
    # The other PC checks the target against its own identity (device:<id>);
    # a hand-entered entry may still say endpoint:<host>:<port> here.
    wire_target = _link_wire_identity(target_identity)
    _register_edge_waiter(session_id)
    if not _send_edge_message(target_identity, {
        "type": "edge_enter",
        "session_id": session_id,
        "source_identity": source_identity,
        "target_identity": wire_target,
        "source_display_name": session.get("source_display_name", ""),
        "target_display_name": session.get("target_display_name", ""),
        "source_exit_edge": source_exit_edge,
        "target_entry_edge": target_entry_edge,
        "orthogonal_position": clamp01(orthogonal_position),
        "source_screen": source_screen or get_virtual_screen_spec(),
    }):
        log("WARN", "edge_enter send failed; cancelling session")
        _cancel_edge_waiter(session_id)
        _cancel_active_edge_session("edge-enter-send-failed", notify_remote=False)
        _note_edge_failure(rm.EDGE_FAILURE_SEND, source_exit_edge, peer_display_name(target_peer))
        return False

    log("INFO", f"edge_enter sent {source_identity} -> {wire_target} {source_exit_edge}->{target_entry_edge}")
    result = _await_edge_result(session_id, 3.0)
    _cancel_edge_waiter(session_id)
    if result.get("type") == "edge_enter_reject" or not result.get("ok", False):
        reason = result.get("error", result.get("message", "unknown"))
        log("WARN", f"edge_enter rejected: {reason}")
        _note_edge_rejection(target_peer, source_exit_edge,
                             result.get("error") or result.get("status") or "unknown")
        _set_edge_session_cooldown("source", int(result.get("cooldown_ms", 600) or 600))
        detail = result.get("error") or ("timeout" if result.get("status") == "timeout" else result.get("message", ""))
        _note_edge_failure(rm.EDGE_FAILURE_REJECTED, source_exit_edge, peer_display_name(target_peer), detail)
        return False
    _note_edge_rejection(None, None, None)

    link = find_link_by_identity(target_identity)
    still_controlled = isinstance(link, dict) and link.get("remote_forwarding_active")
    if _edge_cancel_seen(session_id) or still_controlled:
        # Cancelled over there before it started here, or the other PC took
        # control meanwhile: never forward into that (no dead state).
        log("WARN", f"edge switch to {peer_display_name(target_peer)} dropped: "
                    + ("cancelled by the other PC" if not still_controlled
                       else "the other PC controls this one again"))
        if still_controlled:
            _send_edge_message(target_identity, {
                "type": "edge_cancel",
                "session_id": session_id,
                "source_identity": source_identity,
                "target_identity": target_identity,
                "reason": "remote-forwarding-active",
            })
        _set_edge_session_cooldown("source", int(session.get("cooldown_ms", 600) or 600))
        return False

    with istate.lock:
        istate.edge_session = session
        istate.active = True
        istate.active_peer = target_identity
        istate.active_peer_label = session.get("target_display_name") or peer_display_name(target_peer)
        istate.active_mouse = resolve_mouse_settings(istate.config, target_peer)
        istate._mouse_last_pos = _current_cursor_pos()
        istate.set_clip(True)
    istate.sent_tracker.clear()
    _sent_moves.reset(result.get("entry_point"), result.get("target_screen"))
    _hook_mgr.start()
    _notify_fwd_state(target_identity, True)
    _clip_sync_on_activate(target_identity)
    _set_edge_session_cooldown("source", int(result.get("cooldown_ms", session.get("cooldown_ms", 600)) or session.get("cooldown_ms", 600)))
    log("INFO", f"edge session started source {source_identity} -> {target_identity} {source_exit_edge}->{target_entry_edge}")
    _clear_edge_failure()
    web_api.publish_event({"type": "status_update"})
    return True


def _start_source_edge_session(source_exit_edge, target_peer, orthogonal_position,
                               target_entry_edge=None, source_screen=None):
    if not _begin_update_sensitive_work("source_edge_entry"):
        return False
    try:
        return _start_source_edge_session_impl(
            source_exit_edge, target_peer, orthogonal_position,
            target_entry_edge=target_entry_edge, source_screen=source_screen)
    finally:
        _end_update_sensitive_work("source_edge_entry")


def _enter_target_edge_session_impl(msg, local_host=None, identity=None):
    source_identity = str(msg.get("source_identity", "")).strip()
    target_identity = str(msg.get("target_identity", "")).strip() or _current_runtime_identity()
    with istate.lock:
        own_device_id = istate.config.get("device_id", "")
        own_port = istate.config.get("port", 45781)
        own_config = dict(istate.config)
    # A PC that typed this PC in by address calls it endpoint:<ip>:<port>
    # (sources up to 0.7.1 even after learning the device ID): accepted when
    # it is this PC's address and port.
    if (rm.identity_is_self(target_identity, own_config, get_local_ipv4s())
            or rm.edge_target_matches(target_identity, _current_runtime_identity(), own_device_id,
                                      own_port, [local_host] if local_host else [])):
        target_identity = _current_runtime_identity()
    else:
        log("WARN", f"ignoring edge_enter for foreign target {target_identity}")
        if source_identity:
            _send_edge_message(source_identity, {
                "type": "edge_enter_reject",
                "session_id": str(msg.get("session_id", "")).strip(),
                "ok": False,
                "error": "invalid_target",
            })
        return False
    session_id = str(msg.get("session_id", "")).strip()
    if not session_id or not source_identity:
        log("WARN", "edge_enter rejected: missing session or source identity")
        return False
    target_entry_edge = str(msg.get("target_entry_edge", "")).strip().lower()
    source_exit_edge = str(msg.get("source_exit_edge", "")).strip().lower()
    orthogonal = clamp01(msg.get("orthogonal_position", 0.0))
    if target_entry_edge not in {"north", "south", "east", "west"} or source_exit_edge not in {"north", "south", "east", "west"}:
        _send_edge_message(source_identity, {
            "type": "edge_enter_reject",
            "session_id": session_id,
            "ok": False,
            "error": "invalid_edge",
        })
        return False
    if identity and _forwarding_to(identity):
        # This PC drives the sender's pointer (an older FlowShift there starts
        # its own switch from it). Recent movement from here: the mouse comes
        # home and the other PC does not start forwarding; else a person sits
        # there and takes over, after this PC stopped (Viktor 30.11.).
        recent = time.monotonic() - _input_times["forwarded_move"] < eh.FORWARDED_INPUT_WINDOW_S
        if eh.incoming_enter_decision(True, recent) == "home":
            _come_home(identity, source_exit_edge, orthogonal, "edge-home")
            # After fwd_state active=False (deactivate_forward): the other PC
            # holds its edge first, then reads the refusal.
            _send_edge_message(identity, {
                "type": "edge_enter_reject",
                "session_id": session_id,
                "ok": False,
                "error": eh.REJECT_CONTROLLED_BY_YOU,
                "cooldown_ms": 1500,
            })
            return False
        log("INFO", f"edge takeover: someone at {identity} moved its own mouse to an edge; "
                    "this PC stops controlling it")
        deactivate_forward("remote-takeover")
    if _edge_session_active():
        _send_edge_message(source_identity, {
            "type": "edge_enter_reject",
            "session_id": session_id,
            "ok": False,
            "error": "busy",
        })
        return False
    target_identity = _current_runtime_identity()
    session = {
        "session_id": session_id,
        "role": "target",
        "source_identity": source_identity,
        "target_identity": target_identity,
        "source_exit_edge": source_exit_edge,
        "target_entry_edge": target_entry_edge,
        "orthogonal_position": orthogonal,
        "started_at": time.time(),
        "last_activity": time.time(),
        "active": True,
        "source_screen": msg.get("source_screen"),
        "target_screen": get_virtual_screen_spec(),
        "source_display_name": str(msg.get("source_display_name", "")),
        "target_display_name": str(msg.get("target_display_name", "")),
        "return_edge": target_entry_edge,
    }
    x, y = edge_position_to_point(target_entry_edge, orthogonal, get_virtual_screen_spec(), int(istate.config.get("display_layout", {}).get("inset_px", 24)))
    if not _set_cursor_pos(x, y):
        _send_edge_message(source_identity, {
            "type": "edge_enter_reject",
            "session_id": session_id,
            "ok": False,
            "error": "set_cursor_failed",
        })
        return False
    with istate.lock:
        istate.edge_session = session
    _received_moves.reset((x, y), session["target_screen"])
    # entry_point/target_screen: the source sums its moves from there (older
    # sources ignore both).
    if not _send_edge_message(source_identity, {
        "type": "edge_enter_ack",
        "session_id": session_id,
        "ok": True,
        "entry_point": [int(x), int(y)],
        "target_screen": session["target_screen"],
    }):
        log("WARN", f"edge_enter_ack send failed for {session_id}; clearing target session")
        _clear_edge_session()
        return False
    # The pointer came in at the entry edge: it only goes back once it was
    # inside by the re-arm distance (no bounce straight back to the source).
    _edge_rearm.hold([target_entry_edge], time.monotonic(), "edge-enter",
                     session.get("source_display_name") or source_identity)
    _set_edge_session_cooldown("target", int(istate.config.get("display_layout", {}).get("return_cooldown_ms", 400)))
    log("INFO", f"edge session entered target {source_identity} -> {target_identity} {source_exit_edge}->{target_entry_edge}")
    web_api.publish_event({"type": "status_update"})
    return True


def _enter_target_edge_session(msg, local_host=None, identity=None):
    if not _begin_update_sensitive_work("target_edge_entry"):
        source_identity = str(msg.get("source_identity", "")).strip()
        if source_identity:
            _send_edge_message(source_identity, {
                "type": "edge_enter_reject",
                "session_id": str(msg.get("session_id", "")).strip(),
                "ok": False,
                "error": "update_maintenance",
            })
        return False
    try:
        return _enter_target_edge_session_impl(msg, local_host=local_host, identity=identity)
    finally:
        _end_update_sensitive_work("target_edge_entry")


def _handle_edge_return(msg):
    session = _edge_session_active()
    if not session:
        log("WARN", "edge_return received without an active session")
        return False
    if session.get("session_id") and msg.get("session_id") and str(session.get("session_id")) != str(msg.get("session_id")):
        log("WARN", f"edge_return session mismatch: {msg.get('session_id')}")
        return False
    if session.get("role") != "source":
        log("WARN", f"edge_return received on non-source role={session.get('role')}")
        return False

    source_screen = session.get("source_screen") or get_virtual_screen_spec()
    edge = session.get("source_exit_edge") or "east"
    orth = clamp01(msg.get("orthogonal_position", session.get("orthogonal_position", 0.5)))
    inset = int(istate.config.get("display_layout", {}).get("inset_px", 24))
    moves = _sent_moves.snapshot()
    log("INFO", f"edge return from {session.get('target_display_name') or session.get('target_identity')}: "
                + rm.edge_return_diagnosis(rm.point_or_none(msg.get("pointer")), moves["estimate"], moves))
    # End the session before forwarding: deactivate_forward publishes the
    # status, and that snapshot must not still show the finished session
    # (idle preview next to an active edge session). For "edge-return" it
    # does not read the session.
    _clear_edge_session()
    deactivate_forward("edge-return")   # also ends the remote preview (_preview_stop)
    x, y = edge_position_to_point(edge, orth, source_screen, inset)
    _set_cursor_pos(x, y)
    _hold_edges_after_return([edge], "edge-return",
                             session.get("target_display_name") or session.get("target_identity"))
    _set_edge_session_cooldown("source", int(istate.config.get("display_layout", {}).get("return_cooldown_ms", 400)))
    log("INFO", f"edge session ended return {session.get('source_identity')} <- {session.get('target_identity')}")
    web_api.publish_event({"type": "status_update"})
    return True


def _handle_edge_cancel(msg):
    session = _edge_session_active()
    if not session or (msg.get("session_id") and session.get("session_id")
                       and str(session.get("session_id")) != str(msg.get("session_id"))):
        # A switch of this PC may still wait for its answer: it must not
        # start after the other side already cancelled it.
        _note_edge_cancelled(msg.get("session_id"))
    if session and msg.get("session_id") and session.get("session_id") and str(session.get("session_id")) != str(msg.get("session_id")):
        return False
    if session and session.get("role") == "source":
        # Also ends the remote preview (_preview_stop); a target has none.
        deactivate_forward(str(msg.get("reason", "edge-cancel")))
    _clear_edge_session()
    if session and session.get("role") == "target":
        _hold_edges_after_return([session.get("target_entry_edge")], str(msg.get("reason", "edge-cancel")),
                                 session.get("source_display_name") or session.get("source_identity"))
    _set_edge_session_cooldown("source", int(istate.config.get("display_layout", {}).get("cooldown_ms", 600)))
    log("INFO", f"edge session cancelled remote reason={msg.get('reason', 'unknown')}")
    web_api.publish_event({"type": "status_update"})
    return True


class MaintenanceAdmissionQueue(queue.Queue):
    """Queue that closes direct producers when update maintenance is reserved."""

    def __init__(self, work_kind):
        super().__init__()
        self._work_kind = work_kind

    def put(self, item, block=True, timeout=None):
        if not _begin_update_sensitive_work(self._work_kind):
            return False
        try:
            super().put(item, block=block, timeout=timeout)
            return True
        finally:
            _end_update_sensitive_work(self._work_kind)

    def put_cleanup(self, item, block=True, timeout=None):
        super().put(item, block=block, timeout=timeout)
        return True


class InputState:
    def __init__(self):
        self.active = False
        self.active_peer = None          # stable peer identity string, or None
        self.active_peer_label = None    # display name for UI/logging
        self._mods = 0
        self.event_queue = MaintenanceAdmissionQueue("forward_queue")
        self.inject_queue = MaintenanceAdmissionQueue("inject_queue")
        self.config = load_config()
        self.hotkeys = load_hotkeys(self.config)
        self.peers = {}
        self.lock = threading.RLock()
        self.kb_hook = HHOOK()
        self.ms_hook = HHOOK()
        self.enabled = True
        self._mouse_last_pos = None      # last forwarded source mouse position
        self.active_mouse = None         # resolved mouse settings for the active peer
        self.edge_session = None         # current EdgeSession as dict
        self.edge_cooldown_until = 0.0
        self.edge_return_cooldown_until = 0.0
        self.sent_tracker = PressTracker()    # keys/buttons we forwarded to a peer
        self.inject_tracker = PressTracker()  # keys/buttons we injected locally

    def update_mods(self, vk, down):
        bit = {0x11: 1, 0xA2: 1, 0xA3: 1, 0x10: 2, 0xA0: 2, 0xA1: 2,
               0x12: 4, 0xA4: 4, 0xA5: 4, 0x5B: 8, 0x5C: 8}.get(vk, 0)
        if down:
            self._mods |= bit
        else:
            self._mods &= ~bit

    def current_mods(self):
        return self._mods

    def reset_mods(self, mods):
        self._mods = int(mods or 0)

    def find_hotkey(self, mods, vk):
        for hk in self.hotkeys:
            if hk.matches(mods, vk):
                return hk
        return None

    def get_capture_region(self):
        r = self.config.get("capture_region")
        if r:
            return (r["x"], r["y"], r["x"] + r["width"], r["y"] + r["height"])
        return None

    def set_clip(self, enable):
        try:
            if enable:
                region = self.get_capture_region()
                if region:
                    r = RECT(region[0], region[1], region[2], region[3])
                    user32.ClipCursor(ctypes.byref(r))
                else:
                    user32.ClipCursor(None)
            else:
                user32.ClipCursor(None)
        except Exception:
            pass


istate = InputState()


# ── Clipboard (Layer 2: manager + watcher) ──────────────────────────
CLIPBOARD_ROOT = os.path.join(DATA_DIR, "clipboard")


def _clip_send(identity, msg):
    """Send a clipboard_* message to a peer over its link slot."""
    link = find_link_by_identity(identity)
    slot = _slot_for_send(link)
    if not slot:
        log("DEBUG", f"clipboard send: no connection for {identity}")
        raise ConnectionError(f"no connection for peer {identity}")
    try:
        _slot_send(slot, msg)
    except Exception as e:
        log("DEBUG", f"clipboard send failed to {identity}: {e}")
        raise


def _clip_settings():
    return cbm.clipboard_settings(istate.config)


def _clip_channel_endpoint(identity):
    """Host and listening port to dial for a peer's stream_v2 data channel."""
    link = find_link_by_identity(identity)
    if not link:
        return None
    host = link.get("host")
    port = link.get("listen_port")
    with istate.lock:
        for peer in istate.config.get("peers", []):
            if peer_identity(peer) == link.get("identity") or (
                    peer.get("device_id") and f"device:{str(peer['device_id']).strip().lower()}"
                    == link.get("identity")):
                host = peer.get("host") or host
                port = int(peer.get("port", port or 45781))
                break
    if not host or not port:
        return None
    return host, int(port)


def _clip_open_channel(identity, hello, timeout):
    """Dial the peer's listener for a dedicated stream_v2 data channel.

    Sends the bounded JSON channel hello, waits for the JSON channel ack and
    returns the socket switched to typed frames. Raises on refusal or timeout
    so the sender session pauses instead of silently succeeding.
    """
    endpoint = _clip_channel_endpoint(identity)
    if endpoint is None:
        raise ConnectionError(f"no channel endpoint for peer {identity}")
    host, port = endpoint

    def _connect(connect_timeout):
        # Out of the adapter of the running link (peer_route, Viktor 28.11.).
        peer = find_config_peer_by_token(identity) or {}
        sock = _dial_peer(peer, host, port, min(10.0, float(connect_timeout)),
                          first=_link_local_address(identity))[0]
        _set_tcp_nodelay(sock)
        return sock

    return ctv2.open_channel_socket(_connect, hello, timeout)


def _clip_target_identities():
    """Return peer identities to capture clipboard *to*, based on direction_mode.

    ``bidirectional_manual`` sends changes to all configured peers (legacy
    behaviour).  ``source_to_target`` only captures when the local device is
    actively forwarding, and only to the current target — clipboard data never
    flows from the target back to the source, nor while idle.

    **Important**: when clipboard is enabled but NOT actively forwarding (e.g.
    the user just copied files before switching to a peer), we fall back to ALL
    configured peers so that locally captured items are always available for
    any future forward activation.
    """
    mode = _clip_settings().get("direction_mode", "source_to_target")
    all_idents = [peer_identity(p) for p in istate.config.get("peers", [])]
    # The local history always captures, so the clipboard is usable with no
    # peer configured. Peer profiles capture in addition, as before.
    if mode == "bidirectional_manual":
        return [cbm.LOCAL_CLIPBOARD_IDENTITY] + [i for i in all_idents
                                                 if i != cbm.LOCAL_CLIPBOARD_IDENTITY]
    # source_to_target
    if istate.active and istate.active_peer:
        if istate.active_peer == cbm.LOCAL_CLIPBOARD_IDENTITY:
            return [cbm.LOCAL_CLIPBOARD_IDENTITY]
        return [istate.active_peer, cbm.LOCAL_CLIPBOARD_IDENTITY]
    # Idle — still capture to all peers so items are ready for any activation.
    return [cbm.LOCAL_CLIPBOARD_IDENTITY] + [i for i in all_idents
                                             if i != cbm.LOCAL_CLIPBOARD_IDENTITY]


def _clip_sync_busy():
    """Why the clipboard history sync waits now, or "" (Viktor 30.11.).

    Input and the preview pictures go first: while this PC controls another,
    is controlled, or a preview runs, history items wait.
    """
    if istate.active:
        return "control"
    with istate.lock:
        if any(link.get("remote_forwarding_active") for link in istate.peers.values()):
            return "controlled"
    try:
        if _preview_session.state != rprev.IDLE or _preview_out.get("streamer") is not None:
            return "preview"
    except NameError:   # preview state not built yet (start-up)
        pass
    return ""


def _clip_sync_on_activate(identity):
    """Send the manifest for the history sync off the switch path (it can wait for the line)."""
    def _run():
        try:
            _clip_mgr.on_profile_activated(identity)
        except Exception as e:
            log("DEBUG", f"clipboard on_activate error: {e}")
    threading.Thread(target=_run, name="clipboard-sync-start", daemon=True).start()


_clip_mgr = ClipboardManager(CLIPBOARD_ROOT, "", _clip_send, _clip_settings, log,
                             open_channel_fn=_clip_open_channel, busy_fn=_clip_sync_busy)
# File-card previews (thumbnails, animations, video stills, type icons),
# generated in the background into a size-limited cache.
_file_previews = cfp.FilePreviewService(os.path.join(CLIPBOARD_ROOT, "previews"),
                                        settings_fn=_clip_settings, log_fn=log)
_clip_capture_lock = threading.Lock()
_clip_capture_state = {
    "mode": "not_started",
    "running": False,
    "fallback_reason": None,
    "last_sequence": 0,
    "last_event_at": None,
    "last_capture_error": None,
    "queue": {"capacity": 8, "depth": 0, "submitted": 0, "coalesced": 0,
              "dropped": 0, "closed": False},
}


def _update_clip_capture_status(**changes):
    with _clip_capture_lock:
        _clip_capture_state.update(changes)


def clipboard_capture_snapshot():
    with _clip_capture_lock:
        snapshot = dict(_clip_capture_state)
        snapshot["queue"] = dict(_clip_capture_state.get("queue") or {})
    snapshot["write_suppression"] = _clip_mgr.write_suppression_snapshot()
    return snapshot


def _begin_update_sensitive_work(kind):
    """Admit runtime work atomically against update-maintenance reservation."""
    return _update_maintenance_gate.begin(
        kind, shutting_down=_shutdown_requested or _shutdown_event.is_set())


def _end_update_sensitive_work(kind):
    _update_maintenance_gate.end(kind)


def update_maintenance_snapshot():
    return _update_maintenance_gate.snapshot()


def _runtime_install_safety():
    with istate.lock:
        remote_forwarding = any(
            isinstance(link, dict) and link.get("remote_forwarding_active")
            for link in istate.peers.values())
        forwarding = bool(istate.active or remote_forwarding)
        edge_session = edge_session_to_dict(istate.edge_session)
        sent_pressed = istate.sent_tracker.snapshot()
        injected_pressed = istate.inject_tracker.snapshot()
    pipeline = pipeline_snapshot()
    pipeline["pressed_state"] = {
        "sent": sent_pressed,
        "injected": injected_pressed,
        "active": bool(sent_pressed["active"] or injected_pressed["active"]),
    }
    maintenance = update_maintenance_snapshot()
    additional = [f"runtime_admission_active:{kind}"
                  for kind, count in sorted(maintenance["active_admissions"].items())
                  if count > 0]
    overlay = overlay_status_snapshot()
    snapshot = {
        "shutting_down": _shutdown_requested or _shutdown_event.is_set(),
        "forwarding_active": forwarding,
        "edge_session": edge_session,
        "clipboard_activity": _clip_mgr.activity_snapshot(),
        "pipeline": pipeline,
        "overlay_command_active": bool(overlay.get("visible")),
        "additional_blockers": additional,
    }
    result = is_safe_to_install_update(snapshot)
    result["snapshot"] = snapshot
    return result


def _reserve_update_maintenance(automatic=False):
    _update_maintenance_gate.reserve()
    _clip_mgr.set_update_maintenance(True)
    result = _runtime_install_safety()
    log("INFO", f"update maintenance reserved automatic={bool(automatic)} "
                f"safe={result['safe']} reason={result['reason']}")
    return result


def _release_update_maintenance():
    _clip_mgr.set_update_maintenance(False)
    _update_maintenance_gate.release(shutting_down=_shutdown_requested)
    log("INFO", "update maintenance reservation released")


def _update_runtime_root():
    return Path(__file__).resolve().parents[2]


def _resolve_update_data_dir():
    override = os.environ.get("FLOWSHIFT_DATA_DIR")
    if override:
        return Path(override)
    runtime_root = _update_runtime_root()
    if not is_development_mode(runtime_root):
        if os.environ.get("FLOWSHIFT_CONFIG"):
            return Path(CONFIG_FILE).resolve().parent
        program_data = os.environ.get("PROGRAMDATA")
        if program_data:
            return Path(program_data) / "FlowShift"
        return Path(CONFIG_FILE).resolve().parent
    local_data = os.environ.get("LOCALAPPDATA") or os.environ.get("TEMP")
    if local_data:
        return Path(local_data) / "FlowShift" / "development"
    return Path.home() / ".flowshift" / "development"


def _update_log(code, message):
    log("INFO", f"update {code}: {message}")


def _handoff_runtime_update(release, asset):
    return update_handoff.handoff_update(release, asset, _update_runtime_root())


def _update_status_event(_snapshot):
    try:
        web_api.publish_event({"type": "status_update"})
    except Exception:
        pass
    if isinstance(_snapshot, dict):
        _broadcast_update_diagnosis(_snapshot)


# ── Update state for the paired PCs (update_diagnosis.py, Viktor 28.11.) ───
# Each PC tells the paired PCs it is connected to how its own updates stand,
# so nobody has to walk to the other PC to read its Software Update page.
_remote_update_diagnoses = update_diagnosis.RemoteDiagnoses()
_update_diagnosis_broadcaster = update_diagnosis.Broadcaster()


def _local_update_diagnosis(snapshot=None):
    manager = _update_manager
    if snapshot is None:
        if manager is None:
            return None
        try:
            snapshot = manager.snapshot()
        except Exception:
            return None
    with istate.lock:
        settings = config_store.normalize_updates(istate.config.get("updates"))
    return update_diagnosis.build(
        snapshot, app_version=version.APP_VERSION, variant=install_variant(),
        settings=settings, layout=snapshot.get("runtime_layout") or update_diagnosis.LAYOUT_INSTALLED)


def _paired_link_identities():
    with istate.lock:
        identities = [link["identity"] for link in istate.peers.values()
                      if link.get("inbound") or link.get("outbound")]
    peers, own = _configured_peers(), _own_device_id()
    return [ident for ident in identities if peer_update.trusted_peer(peers, ident, own) is not None]


def _send_update_diagnosis(identity, msg=None):
    msg = msg or _local_update_diagnosis()
    if msg is None:
        return
    try:
        _clip_send(identity, msg)
    except Exception as e:
        log("DEBUG", f"update diagnosis not sent to {identity}: {e!r}")


def _broadcast_update_diagnosis(snapshot):
    """Send the changed update state to every connected paired PC (own thread)."""
    try:
        msg = _local_update_diagnosis(snapshot)
    except Exception:
        return
    if msg is None or not _update_diagnosis_broadcaster.changed(msg):
        return

    def send_all():
        for identity in _paired_link_identities():
            _send_update_diagnosis(identity, msg)
    threading.Thread(target=send_all, name="FlowShiftUpdateDiagnosis", daemon=True).start()


def _critical_update_readiness():
    health = worker_health()
    return all(health.get(name, {}).get("alive") is True for name in CRITICAL_WORKERS)


_update_history = None


def _get_update_history():
    """One update history per process, shared by the update manager and the
    update over the connection (update_history.py, Viktor 30.11.)."""
    global _update_history
    if _update_history is None:
        _update_history = update_history.UpdateHistory(_resolve_update_data_dir())
    return _update_history


def _init_update_manager():
    global _update_manager
    if _update_manager is not None:
        return _update_manager
    data_dir = _resolve_update_data_dir()
    _update_manager = UpdateManager(
        data_dir=data_dir,
        current_version=version.APP_VERSION,
        updater_version=version.APP_VERSION,
        logger=_update_log,
        runtime_root=_update_runtime_root(),
        safety_query=_runtime_install_safety,
        reserve=_reserve_update_maintenance,
        release=_release_update_maintenance,
        handoff=_handoff_runtime_update,
        shutdown_callback=lambda: request_shutdown("update-handoff"),
        status_callback=_update_status_event,
        channel_getter=lambda: config_store.normalize_updates(
            istate.config.get("updates"))["channel"],
        token_provider=update_credentials.token_provider(_update_credentials),
        elevation_check=update_handoff.is_elevated,
        history=_get_update_history(),
    )
    log("INFO", f"update manager initialized state={_update_manager.snapshot()['state']} "
                f"data_dir={data_dir}")
    return _update_manager


# ── Updates from a connected FlowShift (peer_update.py, Viktor 25.11.) ─────
# The PC with the higher version offers its installed program over the peer
# link; this PC decides with Settings > Software Update > "Updates from
# connected devices" and installs through the same external updater.
_peer_update = None
_peer_package_cache = None
# What this PC shows per peer while it updates an older one (Dashboard, tray
# messages, the "is being updated" answer at the screen edge).
_peer_update_monitor = None
# PCs that dialed in with this PC in their list but are not in this PC's list
# (Peers page: "add it here too", only after a click).
_pair_requests = peer_discovery.PairRequests()


def _peer_update_settings():
    with istate.lock:
        return istate.config.get("updates")


def _configured_peers():
    with istate.lock:
        return [dict(peer) for peer in istate.config.get("peers", []) if isinstance(peer, dict)]


def _own_device_id():
    with istate.lock:
        return peer_update.normalize_device_id(istate.config.get("device_id"))


def _peer_update_busy():
    """Another update or installation runs: the peer update waits for it."""
    manager = _update_manager
    if manager is not None:
        try:
            snapshot = manager.snapshot()
        except Exception:
            return "update_state_unknown"
        if snapshot.get("active_operation") or snapshot.get("install_pending"):
            return "update_operation_active"
    try:
        import install_lock
        if install_lock.is_locked(_resolve_update_data_dir()):
            return "install_busy"
    except Exception:
        pass
    return None


def _open_peer_update_channel(peer, hello):
    endpoint = peer_update.peer_endpoint(peer)
    if endpoint is None:
        raise peer_update.PeerPackageError("no_address", "The device has no address in the device list.")
    # Same adapter as the link to that PC (or the way that worked last).
    first = _link_local_address(peer_identity(peer)) if isinstance(peer, dict) else ""
    channel = peer_update.open_socket_channel(
        endpoint, hello,
        connect=lambda ep, timeout: _dial_peer(peer, ep[0], ep[1], timeout, first=first)[0])
    _set_tcp_nodelay(channel._sock)
    return channel


def _handoff_peer_package(from_version, to_version, path, size, sha256):
    return update_handoff.handoff_peer_package(
        from_version, to_version, path, size, sha256, _update_runtime_root())


def _send_peer_update_status(identity, msg):
    """Receiver -> sending PC: one step of its update (display only)."""
    _clip_send(identity, msg)


def _peer_switch_block(identity):
    """Plain reason why switching to ``identity`` waits, else None."""
    monitor = _peer_update_monitor
    if monitor is None or not identity:
        return None
    try:
        return monitor.switch_block(identity)
    except Exception:
        return None


def _tell_switch_blocked(identity, text):
    log("INFO", f"switch to {identity} refused: {text}")
    notify_user("FlowShift: switching waits", text, key=f"peer-update-switch:{identity}", interval=15.0)
    web_api.publish_event({"type": "status_update"})


def _init_peer_update():
    global _peer_update, _peer_package_cache, _peer_update_monitor
    if _peer_update is not None:
        return _peer_update
    _peer_update_monitor = peer_update.PeerUpdateMonitor(
        version.APP_VERSION,
        notify=lambda title, text: notify_user(title, text, key=f"peer-update-monitor:{title}"),
        log=log,
        on_change=lambda: _update_status_event(None),
        local_name=_local_device_label,
        history=_get_update_history(),
    )
    data_dir = _resolve_update_data_dir()
    development = is_development_mode(_update_runtime_root())
    if not development:
        # Only an installed FlowShift offers its program; a checkout has no
        # stamped WebGUI to pack.
        _peer_package_cache = peer_update.PackageCache(
            _update_runtime_root(), data_dir / "updates" / peer_update.OUTBOX_DIR, log=log)
    _peer_update = peer_update.PeerUpdateController(
        data_dir=data_dir,
        installed_version=version.APP_VERSION,
        settings_getter=_peer_update_settings,
        own_device_id_getter=_own_device_id,
        open_channel=_open_peer_update_channel,
        handoff=_handoff_peer_package,
        safety_query=_runtime_install_safety,
        busy_check=_peer_update_busy,
        reserve=_reserve_update_maintenance,
        release=_release_update_maintenance,
        shutdown_callback=lambda: request_shutdown("peer-update-handoff"),
        report=_send_peer_update_status,
        pairing_hint=_peer_pairing_hint,
        notify=lambda title, text: notify_user(title, text, key=f"peer-update:{title}"),
        log=log,
        status_callback=lambda: _update_status_event(None),
        development_mode=development,
        history=_get_update_history(),
    )
    return _peer_update


def _offer_peer_update(identity, remote_version, name):
    """Offer this PC's package to a paired peer that runs an older version."""
    if _peer_package_cache is None or _shutdown_event.is_set():
        return
    if not peer_update.should_offer(version.APP_VERSION, remote_version):
        return
    # The offer carries only version, size and SHA-256; the receiver decides
    # whether it trusts this PC, and the package itself is only served to
    # devices in this PC's own device list (peer_update.serve_socket).

    def send_offer():
        msg = _peer_package_cache.offer_message(
            istate.config.get("device_name", "") or os.environ.get("COMPUTERNAME", ""))
        if msg is None:
            return
        try:
            _clip_send(identity, msg)
            log("INFO", f"peer update: offered {msg['version']} to {name} (runs {remote_version})")
        except Exception as exc:
            log("INFO", f"peer update: offer to {name} not sent: {exc!r}")
            return
        if _peer_update_monitor is not None:
            # A receiver of 0.7.8-dev.5 or newer answers every offer; silence
            # is shown as "no answer" with the likely causes.
            _peer_update_monitor.on_offer_sent(identity, name, msg["version"])

    threading.Thread(target=send_offer, name="FlowShiftPeerUpdateOffer", daemon=True).start()


def _local_device_label():
    with istate.lock:
        name = str(istate.config.get("device_name", "") or "").strip()
    return name or os.environ.get("COMPUTERNAME", "") or "this PC"


def request_peer_install(identity):
    """Sender: "Install update on <PC> now" (Dashboard). Only possible when
    that PC allowed updates from this one; returns ``(ok, status)``."""
    monitor = _peer_update_monitor
    if monitor is None or not isinstance(identity, str) or not identity:
        return False, "not_available"
    view = monitor.view(identity)
    if not view:
        return False, "no_update"
    if not view.get("remote_install"):
        return False, "not_allowed_there" if not view.get("trusts_sender") else "not_possible_now"
    try:
        _clip_send(identity, {"type": peer_update.T_INSTALL_REQUEST, "version": version.APP_VERSION})
    except Exception as exc:
        log("INFO", f"peer update: install request to {identity} not sent: {exc!r}")
        return False, "not_connected"
    monitor.install_requested(identity)
    return True, "requested"


def _peer_pairing_hint(identity):
    """Receiver: why a device that offered is not paired here. An entry typed
    in by address without device ID may be it (it confirms itself at the next
    connection or ping); otherwise the device is not in the list at all."""
    peers = _configured_peers()
    if any(not str(peer.get("device_id") or "").strip() and str(peer.get("host") or "").strip()
           for peer in peers):
        _verify_address_entries(identity)
        return peer_update.PAIRING_ADDRESS_ENTRY
    return peer_update.PAIRING_MISSING


# Address entries (typed in, no device ID yet) whose address was checked lately.
_address_checks = {}
_address_checks_lock = threading.Lock()
ADDRESS_CHECK_INTERVAL = 120.0


def _verify_address_entries(identity):
    """A device that is not in the list called in while an entry typed in by
    address has no device ID yet: ping that address. When it answers with
    the caller's device ID, the entry takes it (``ping_peer`` ->
    ``rm.learn_peer_device``), exactly as after an own connection to that
    address. The caller's own claims (name, address) never upgrade an entry:
    only what answers at the address the user typed in (no loss of safety
    against today's rule, Karte 722 replaces it with secured pairing)."""
    if not isinstance(identity, str) or not identity.startswith("device:"):
        return
    now = time.monotonic()
    targets = []
    with _address_checks_lock:
        for peer in _configured_peers():
            if str(peer.get("device_id") or "").strip() or not str(peer.get("host") or "").strip():
                continue
            ref = peer_identity(peer)
            if now - _address_checks.get(ref, -ADDRESS_CHECK_INTERVAL) < ADDRESS_CHECK_INTERVAL:
                continue
            _address_checks[ref] = now
            targets.append(ref)
    if not targets:
        return

    def check():
        for ref in targets:
            try:
                ping_peer(ref, quiet=True)
            except Exception:
                pass

    threading.Thread(target=check, name="FlowShiftAddressCheck", daemon=True).start()


def _capture_clipboard_sequence(sequence):
    settings = _clip_settings()
    hard_limit = int(float(settings.get("max_item_gb", 50.0)) * 1e9)
    idents = _clip_target_identities()
    if not idents:
        return
    observed = set()
    if clipboard_win.has_files():
        observed.add("files")
    if clipboard_win.has_image():
        observed.add("image")
    if clipboard_win.has_html():
        observed.add("html")
    if clipboard_win.has_text():
        observed.add("text")

    if "files" in observed:
        paths = clipboard_win.read_files(max_paths=100000)
        if not paths:
            return
        if clipboard_win.get_sequence_number() != sequence:
            raise RuntimeError("clipboard changed while reading files")
        digest = _clip_mgr.file_list_digest(paths)
        if _clip_mgr.consume_write_suppression(sequence, observed, "files", digest):
            return
        _clip_mgr.capture_files_all(idents, paths)
    elif "image" in observed:
        data = clipboard_win.read_image(max_bytes=hard_limit)
        if not data:
            return
        if clipboard_win.get_sequence_number() != sequence:
            raise RuntimeError("clipboard changed while reading image")
        digest = _clip_mgr.bytes_digest(data)
        if _clip_mgr.consume_write_suppression(sequence, observed, "image", digest):
            return
        _clip_mgr.capture_image_all(idents, data)
    elif "html" in observed:
        data = clipboard_win.read_html(max_bytes=hard_limit)
        if not data:
            return
        if clipboard_win.get_sequence_number() != sequence:
            raise RuntimeError("clipboard changed while reading html")
        digest = _clip_mgr.bytes_digest(data)
        if _clip_mgr.consume_write_suppression(sequence, observed, "html", digest):
            return
        _clip_mgr.capture_html_all(idents, data)
        if settings.get("capture_plaintext_alongside_html"):
            text = clipboard_win.read_text(max_bytes=hard_limit * 2)
            if text:
                _clip_mgr.capture_text_all(idents, text)
    else:
        text = clipboard_win.read_text(max_bytes=hard_limit * 2)
        if not text:
            # Clipboard is effectively empty / cleared externally.
            # Try consume suppression first in case this is a delayed event
            # after our own write that was already coalesced out of the
            # event queue — otherwise the next identical copy would be
            # treated as new.  If nothing matches, reset current_item_id
            # so we don't report a stale item as current.
            empty_digest = _clip_mgr.text_digest("")
            suppressed = _clip_mgr.consume_write_suppression(
                sequence, set(), "text", empty_digest)
            if not suppressed:
                for ident in idents:
                    _clip_mgr.reset_current(ident)
            return
        if clipboard_win.get_sequence_number() != sequence:
            raise RuntimeError("clipboard changed while reading text")
        digest = _clip_mgr.text_digest(text)
        if _clip_mgr.consume_write_suppression(sequence, observed, "text", digest):
            return
        _clip_mgr.capture_text_all(idents, text)

    if clipboard_win.get_sequence_number() != sequence:
        raise RuntimeError("clipboard changed during capture")
    web_api.publish_event({"type": "clipboard_update", "profiles": list(idents)})


def clipboard_watcher():
    """Capture listener events, falling back to sequence polling if unavailable."""
    _clip_mgr.device_id = istate.config.get("device_id", "")
    events = cbe.BoundedClipboardEvents(capacity=8)
    listener = clipboard_win.ClipboardListener(
        lambda sequence: events.submit(sequence, "listener"))
    last_seq = clipboard_win.get_sequence_number()
    listener_started = listener.start()
    mode = "event_listener" if listener_started else "sequence_poll"
    fallback_reason = None if listener_started else listener.snapshot().get("error") or "listener_start_failed"
    retry_counts = {}
    _update_clip_capture_status(mode=mode, running=True, fallback_reason=fallback_reason,
                                last_sequence=last_seq, queue=events.snapshot())
    log("INFO", f"clipboard capture mode={mode}"
        + (f" fallback_reason={fallback_reason}" if fallback_reason else ""))
    try:
        while not _shutdown_event.is_set():
            if mode == "event_listener" and not listener.running:
                mode = "sequence_poll"
                fallback_reason = listener.snapshot().get("error") or "listener_stopped"
                _update_clip_capture_status(mode=mode, fallback_reason=fallback_reason)
                log("WARN", f"clipboard listener stopped; using sequence polling: {fallback_reason}")
            # Finite transfer V2 timeouts run on this tick (throttled internally).
            try:
                _clip_mgr.run_stream_v2_maintenance()
            except Exception as exc:
                log_rate_limited("clip-v2-maintenance", "DEBUG",
                                 f"clipboard transfer maintenance error: {exc}", interval=5.0)
            if mode == "sequence_poll":
                if _shutdown_event.wait(0.4):
                    break
                current = clipboard_win.get_sequence_number()
                if current == last_seq:
                    _update_clip_capture_status(queue=events.snapshot())
                    continue
                events.submit(current, "sequence_poll")
            event = events.get(timeout=0.5 if mode == "event_listener" else 0)
            _update_clip_capture_status(queue=events.snapshot())
            if event is None:
                continue
            sequence = event["sequence"]
            if sequence == last_seq:
                continue
            # Every newer clipboard sequence retires the previous sequence's
            # materialization leases (non-fatal bookkeeping).
            try:
                _clip_mgr.retire_leases_for_sequence(sequence)
            except Exception as exc:
                log_rate_limited("clip-lease-retire", "DEBUG",
                                 f"clipboard lease retirement error: {exc}", interval=5.0)
            if not _clip_settings().get("enabled"):
                last_seq = sequence
                _update_clip_capture_status(last_sequence=sequence,
                                            last_event_at=event["created_at"])
                continue
            try:
                _capture_clipboard_sequence(sequence)
                retry_counts.pop(sequence, None)
                last_seq = sequence
                _update_clip_capture_status(last_sequence=sequence,
                                            last_event_at=event["created_at"],
                                            last_capture_error=None)
            except clipboard_win.ClipboardTooLarge as exc:
                retry_counts.pop(sequence, None)
                last_seq = sequence
                _update_clip_capture_status(last_sequence=sequence,
                                            last_event_at=event["created_at"],
                                            last_capture_error=str(exc))
                log("WARN", f"clipboard capture rejected: {exc}")
            except cfiles.CaptureLimitError as exc:
                retry_counts.pop(sequence, None)
                last_seq = sequence
                _update_clip_capture_status(last_sequence=sequence,
                                            last_event_at=event["created_at"],
                                            last_capture_error=str(exc))
                log("WARN", f"clipboard capture rejected: {exc}")
            except clipboard_win.ClipboardReadError as exc:
                attempts = retry_counts.get(sequence, 0) + 1
                retry_counts[sequence] = attempts
                _update_clip_capture_status(last_capture_error=str(exc))
                if attempts < 5 and not _shutdown_event.wait(0.02):
                    latest = clipboard_win.get_sequence_number()
                    events.submit(latest if latest != sequence else sequence, "read_retry")
                else:
                    last_seq = sequence
                log_rate_limited("clip-read-err", "DEBUG",
                                 f"clipboard read retry {attempts}: {exc}", interval=2.0)
            except Exception as exc:
                _update_clip_capture_status(last_capture_error=str(exc))
                latest = clipboard_win.get_sequence_number()
                if latest != sequence:
                    events.submit(latest, "capture_retry")
                log_rate_limited("clip-watch-err", "DEBUG",
                                 f"clipboard watcher error: {exc}", interval=5.0)
    finally:
        events.close()
        listener.stop()
        _update_clip_capture_status(running=False, queue=events.snapshot())


# ── Peer connection registry (keyed by stable identity, not display name) ──
def _safe_close(conn):
    try:
        conn.close()
    except Exception:
        pass


def _break_link_socket(conn):
    """Wake the read loop of a link whose writer failed: it ends and the connector dials again."""
    try:
        conn.shutdown(socket.SHUT_RDWR)
    except Exception:
        pass


def _link_writer_broke(conn, exc):
    """A frame could not be written: the link is cut, close it so it connects again."""
    _note_link_fault(conn, f"send failed: {exc!r}")
    _break_link_socket(conn)


def _close_slot_writer(slot, reason):
    writer = slot.get("writer") if isinstance(slot, dict) else None
    if writer is not None:
        writer.close(reason)


def _slot_send(slot, msg, timeout=None):
    """Send ``msg`` on a link slot through its writer (input first, pictures last).

    Raises like ``send_msg`` (``lsend.Dropped`` only for preview pictures).
    Slots without a writer (built by hand in tests) use the slot lock.
    """
    writer = slot.get("writer")
    if writer is not None:
        return writer.send(msg, timeout=timeout)
    with slot["lock"]:
        send_msg(slot["conn"], msg)
    return True


def _find_link_locked(keys):
    for link in istate.peers.values():
        if link["identity"] in keys or (link["aliases"] & keys):
            return link
    return None


def install_peer_connection(identity, aliases, direction, conn, meta):
    """Register (or replace) a peer connection under a stable identity.

    A stale connection of the same direction is closed so we never leak sockets.
    """
    keys = {identity} | set(aliases)
    replaced = None
    became_connected = False
    remote_os = meta.get("os") or "unknown"
    remote_capabilities = caps.normalize_capabilities(
        meta.get("capabilities"), remote_os)
    local_capabilities = _local_capabilities()
    clipboard_strategy = caps.select_clipboard_transfer_strategy(
        local_capabilities, remote_capabilities, True)
    with istate.lock:
        link = _find_link_locked(keys)
        if link is None:
            link = {
                "identity": identity,
                "aliases": set(),
                "device_id": meta.get("device_id", ""),
                "display_name": meta.get("display_name", ""),
                "host": meta.get("host"),
                "port": meta.get("port"),
                "screen": meta.get("screen"),
                "os": meta.get("os"),
                "capabilities": remote_capabilities,
                "version": meta.get("version"),
                "inbound": None,
                "outbound": None,
                "remote_forwarding_active": False,
                "remote_forwarding_source": "",
                "connected_at": time.time(),
                "last_seen": time.time(),
            }
            istate.peers[identity] = link
        became_connected = not bool(link.get("inbound") or link.get("outbound"))
        link["aliases"] |= keys
        if meta.get("device_id"):
            link["device_id"] = meta["device_id"]
        if meta.get("display_name"):
            link["display_name"] = meta["display_name"]
        if meta.get("screen"):
            link["screen"] = meta["screen"]
        if meta.get("os"):
            link["os"] = meta["os"]
        link["capabilities"] = remote_capabilities
        if meta.get("version"):
            link["version"] = meta["version"]
        if meta.get("listen_port"):
            link["listen_port"] = meta["listen_port"]
        if meta.get("link_mode"):
            link["link_mode"] = meta["link_mode"]
        link["display_edges"] = meta.get("display_edges")
        link["clipboard_transfer_strategy"] = clipboard_strategy
        link["last_seen"] = time.time()
        old = link.get(direction)
        if old and old.get("conn") is not conn:
            replaced = old.get("conn")
        link[direction] = {
            "conn": conn,
            "host": meta.get("host"),
            "port": meta.get("port"),
            "device_id": meta.get("device_id", ""),
            "display_name": meta.get("display_name", ""),
            "screen": meta.get("screen"),
            "capabilities": remote_capabilities,
            "clipboard_transfer_strategy": clipboard_strategy,
            "lock": threading.Lock(),
            # Own writer thread: input before clipboard before preview pictures.
            "writer": lsend.LinkWriter(conn, name=f"{link['display_name'] or identity} {direction}",
                                       log=log, on_broken=lambda exc, c=conn: _link_writer_broke(c, exc)),
        }
        replaced_slot = old if replaced is not None else None
        label = link["display_name"]
        manager = globals().get("_clip_mgr")
        remote_device_id = link.get("device_id")
        set_strategy = getattr(manager, "set_peer_transfer_strategy", None)
        if callable(set_strategy):
            try:
                set_strategy(link["identity"], clipboard_strategy)
            except Exception as exc:
                log("WARN", f"clipboard strategy update failed: {exc}")
        if became_connected and manager is not None and remote_device_id:
            try:
                manager.on_peer_connected(remote_device_id, link["identity"])
            except Exception as exc:
                log("WARN", f"clipboard peer-connect update failed: {exc}")
    if replaced is not None:
        _close_slot_writer(replaced_slot, "replaced")
        _safe_close(replaced)
        log("INFO", f"replaced stale {direction} connection for {label}")
    log("INFO", f"capability negotiation dir={direction} "
                f"local_stream_v2={local_capabilities.get(caps.CLIPBOARD_STREAM_V2) is True} "
                f"remote_stream_v2={remote_capabilities.get(caps.CLIPBOARD_STREAM_V2) is True} "
                f"clipboard_strategy={clipboard_strategy}")
    log("INFO", f"peer linked {label} dir={direction} identity={identity}")
    if became_connected:
        try:
            local = conn.getsockname()[0]
            way = peer_route.adapter_label(local, _route_adapters()) if local and local != "0.0.0.0" else ""
        except Exception:
            way = ""
        _offer_control_again(identity, keys, label, way)
    return link


def remove_peer_connection(conn):
    """Drop a connection from the registry. Returns the link if it became empty."""
    removed_link = None
    with istate.lock:
        for key, link in list(istate.peers.items()):
            changed = False
            for d in ("inbound", "outbound"):
                slot = link.get(d)
                if slot and slot.get("conn") is conn:
                    _close_slot_writer(slot, "closed")
                    link[d] = None
                    changed = True
            if changed and not link["inbound"] and not link["outbound"]:
                removed_link = link
                del istate.peers[key]
                manager = globals().get("_clip_mgr")
                remote_device_id = removed_link.get("device_id")
                if manager is not None and remote_device_id:
                    try:
                        manager.on_peer_disconnected(remote_device_id)
                    except Exception as exc:
                        log("WARN", f"clipboard peer-disconnect update failed: {exc}")
    if removed_link:
        session = _edge_session_active()
        remote_identity = removed_link.get("identity")
        if session and rm.edge_session_touches_remote(session, remote_identity):
            _cancel_active_edge_session("peer-disconnected", notify_remote=False)
    return removed_link


def close_all_peer_connections(reason):
    with istate.lock:
        links = list(istate.peers.values())
        istate.peers.clear()
    count = 0
    for link in links:
        for d in ("inbound", "outbound"):
            slot = link.get(d)
            if slot:
                _close_slot_writer(slot, reason)
                _safe_close(slot["conn"])
                count += 1
    if count:
        log("INFO", f"closed {count} peer connection(s): {reason}")


def find_link_by_identity(identity):
    if not identity:
        return None
    with istate.lock:
        return _find_link_locked({identity})


def _slot_for_send(link):
    if not isinstance(link, dict):
        return None
    return link.get("outbound") or link.get("inbound")


def _send_events_via_slot(slot, events):
    src_screen = get_virtual_screen_spec()
    payload = []
    for ev in events:
        e = dict(ev)
        e.setdefault("source_screen", src_screen)
        payload.append(e)
    try:
        _slot_send(slot, {"type": "input", "events": payload}, timeout=lsend.INPUT_WAIT_TIMEOUT)
        return True
    except Exception as e:
        log("ERROR", f"failed to send {len(payload)} event(s) to peer: {e!r}")
        return False


def _send_events_to_identity(identity, events):
    link = find_link_by_identity(identity)
    slot = _slot_for_send(link)
    if not slot:
        log("DEBUG", f"cannot send events, no connection for {identity}")
        return False
    return _send_events_via_slot(slot, events)


def release_injected_inputs(reason):
    """Inject key_up / mouseup for everything we injected but never released."""
    events = istate.inject_tracker.release_events()
    if not events:
        return
    log("INFO", f"releasing {len(events)} stuck injected input(s): {reason}")
    for ev in events:
        try:
            inject(ev)
        except Exception:
            pass


def _notify_fwd_state(identity, active):
    """Tell a peer whether we are actively forwarding to them (fwd_state message)."""
    link = find_link_by_identity(identity)
    slot = _slot_for_send(link)
    if not slot:
        return
    local_name = (istate.config.get("device_name", "") or
                  os.environ.get("COMPUTERNAME", "")).strip() or "Unbekannt"
    try:
        _slot_send(slot, {
            "type": "fwd_state",
            "active": active,
            "source_name": local_name,
        })
        log("DEBUG", f"fwd_state sent to {identity}: active={active}")
    except Exception as e:
        log("DEBUG", f"fwd_state notify failed to {identity}: {e}")
    if active:
        # Both switch paths (hotkey/tray and screen edge) end here.
        _preview_request(identity)


# ── Remote screen preview (Kanban card 833) ──────────────────────────
# Source (controlling PC): preview_request on every switch, preview window
# while pictures come, preview_ack per complete picture, preview_stop on the
# return. Target: checks pairing and its own setting, answers preview_accept
# and runs a PreviewStreamer (preview_stream) that sends JPEG pictures of the
# screen with the mouse over the same link, with flow control. Every function
# here only logs its errors so input forwarding is never affected.
_preview_lock = threading.Lock()
_preview_session = rprev.PreviewSession()
# Source side: link the open request went to, and what came back on it.
_preview_peer = {"identity": None, "conn": None, "name": ""}
_preview_view = {"assembler": None, "stats": None, "notice": "", "first": False}
_preview_window = None
_preview_window_error = ""
# Target side: the one stream this PC sends (one controlling PC at a time).
_preview_out_lock = threading.Lock()
_preview_out = {"identity": None, "conn": None, "session_id": None, "streamer": None, "name": "",
                "cursor": None}
_preview_send_check = None   # cached (ok, text) of _preview_can_send


def _remote_preview_settings():
    return rprev.normalize_settings(istate.config.get("remote_preview"))


def _remote_preview_enabled():
    try:
        return _remote_preview_settings()["enabled"] is True
    except Exception:
        return False


def _preview_can_send():
    """``(ok, text)``: can this PC take and send pictures of its screen?"""
    global _preview_send_check
    if _preview_send_check is None:
        if sys.platform != "win32":
            _preview_send_check = (False, "screen pictures are only taken on Windows")
        else:
            try:
                from PIL import ImageGrab  # noqa: F401,PLC0415 - Pillow, runtime dependency
                _preview_send_check = (True, "")
            except Exception as e:
                _preview_send_check = (False, f"Pillow (screen capture) is missing: {e}")
    return _preview_send_check


def _preview_window_get():
    """The preview window, created on first use; ``None`` when it cannot exist here."""
    global _preview_window, _preview_window_error
    if _preview_window is None and not _preview_window_error:
        try:
            _preview_window = preview_window.PreviewWindow(log)
        except Exception as e:
            _preview_window_error = f"{e.__class__.__name__}: {e}"
            log("WARN", f"remote_preview window not available: {_preview_window_error}")
    return _preview_window


def _peer_preview_view(capabilities):
    """What a connected peer can do for the preview, in a plain sentence (Peers, Settings)."""
    capabilities = capabilities if isinstance(capabilities, dict) else {}
    if capabilities.get(caps.REMOTE_PREVIEW_STREAM) is True:
        return {"code": "ready", "text": "sends its picture"}
    if capabilities.get(caps.REMOTE_PREVIEW) is True:
        return {"code": rprev.REASON_PEER_TOO_OLD, "text": rprev.reason_text(rprev.REASON_PEER_TOO_OLD)}
    return {"code": rprev.REASON_DISABLED,
            "text": "Remote Preview is off on that PC, or it runs a FlowShift version without it"}


def preview_status_snapshot():
    """Dashboard and Settings > Remote Preview: state, reason in words, live numbers.

    Called under ``istate.lock`` (``build_status_snapshot``): takes no other lock
    than the preview's own.
    """
    snap = _preview_session.snapshot()
    with _preview_lock:
        peer_name = _preview_peer["name"]
        stats = _preview_view["stats"]
        assembler = _preview_view["assembler"]
        notice = _preview_view["notice"]
    receiving = stats.snapshot() if stats is not None else None
    if receiving is not None and assembler is not None:
        receiving["dropped"] = assembler.dropped
    with _preview_out_lock:
        streamer = _preview_out["streamer"]
        sending = dict(streamer.snapshot(), peer=_preview_out["name"]) if streamer else None
    can_send, send_text = _preview_can_send()
    reason = snap["reason"]
    try:
        fps_set = _remote_preview_settings()["fps"]
    except Exception:
        fps_set = None
    return {
        "preview_state": snap["state"],
        "preview_reason": reason,
        "preview": {
            "state": snap["state"], "reason": reason,
            "reason_text": rprev.reason_text(reason) if reason else "",
            "peer": peer_name, "notice": notice, "receiving": receiving, "sending": sending,
            "fps_set": fps_set,
            "can_send": can_send, "can_send_text": send_text,
            "window_error": _preview_window_error,
        },
    }


def _preview_request(identity):
    """Source side: ask the new forwarding target for a preview; never raises.

    Every way out is logged (INFO, also in the Event Log): BOOK-Viktor's log
    had no single preview line, because a switched-off setting and a missing
    link returned silently.
    """
    try:
        if not _remote_preview_enabled():
            log_rate_limited("preview-off", "INFO",
                             f"remote_preview not requested on switch to {identity}: the setting "
                             "is off on this PC (Settings > Remote Preview)", interval=600.0)
            return False
        link = find_link_by_identity(identity)
        slot = _slot_for_send(link)
        if not slot:
            log("INFO", f"remote_preview not requested: no connection to {identity}")
            return False
        offered = link.get("capabilities") or {}
        if offered.get(caps.REMOTE_PREVIEW) is not True:
            log("INFO", f"remote_preview not requested: {identity} does not offer remote_preview "
                        "(the setting is off on the other PC, or it runs an older FlowShift)")
            return False
        session_id = rprev.new_session_id()
        if not _preview_session.request(session_id):
            log("DEBUG", "remote_preview request skipped: a session is already open")
            return False
        name = str(link.get("name") or link.get("display_name") or identity)
        if _preview_window_get() is None:
            # Honest state instead of a request whose pictures could not be shown.
            _preview_session.reject(session_id, rprev.REASON_WINDOW_UNAVAILABLE)
            log("WARN", f"remote_preview not requested from {name}: "
                        f"{rprev.reason_text(rprev.REASON_WINDOW_UNAVAILABLE)} ({_preview_window_error})")
            web_api.publish_event({"type": "status_update"})
            return False
        if offered.get(caps.REMOTE_PREVIEW_STREAM) is not True:
            log("INFO", f"remote_preview: {name} offers the preview without picture transfer "
                        f"(older FlowShift {((link.get('version') or {}).get('app_version') or '?')}); "
                        "asking anyway, it will refuse")
        with _preview_lock:
            _preview_peer.update(identity=identity, conn=slot["conn"], name=name)
            _preview_view.update(assembler=None, stats=None, notice="", first=False)
        _slot_send(slot, rprev.build_request(session_id, _remote_preview_settings()))
        log("INFO", f"remote_preview requested from {name} session={session_id}")
        web_api.publish_event({"type": "status_update"})
        return True
    except Exception as e:
        log("WARN", f"remote_preview request failed: {e!r}")
        _preview_stop("request-failed", notify=False)
        return False


def _preview_stop(reason, notify=True, conn=None):
    """End the preview session and return to ``idle``; never raises.

    Called on return, edge cancel, deactivation, connection end and shutdown.
    ``conn`` (connection end) only stops a session requested over that socket.
    ``notify`` sends ``preview_stop`` when the peer still has an open request.
    """
    try:
        with _preview_lock:
            identity = _preview_peer["identity"]
            if conn is not None and _preview_peer["conn"] is not conn:
                return False
            name = _preview_peer["name"]
            stats = _preview_view["stats"]
            _preview_peer.update(identity=None, conn=None, name="")
            _preview_view.update(assembler=None, stats=None, notice="", first=False)
        if _preview_window is not None:
            _preview_window.hide()
        if stats is not None:
            got = stats.snapshot()
            log("INFO", f"remote_preview pictures from {name}: {got['frames']} received, "
                        f"{got['kb']} KB")
        before = _preview_session.snapshot()["state"]
        session_id = _preview_session.stop()
        if session_id and notify and identity:
            slot = _slot_for_send(find_link_by_identity(identity))
            if slot:
                try:
                    _slot_send(slot, rprev.build_stop(session_id))
                except Exception as e:
                    log("DEBUG", f"remote_preview stop notify failed to {identity}: {e}")
        _preview_session.stopped()
        if before != rprev.IDLE:
            log("INFO", f"remote_preview stopped ({reason}) state=idle")
            web_api.publish_event({"type": "status_update"})
        return True
    except Exception as e:
        log("WARN", f"remote_preview stop failed ({reason}): {e!r}")
        return False


def _slot_for_conn(identity, conn):
    """The link slot that owns ``conn``; ``None`` when the socket left the link."""
    with istate.lock:
        link = _find_link_locked({identity})
        if not isinstance(link, dict):
            return None
        for direction in ("outbound", "inbound"):
            slot = link.get(direction)
            if isinstance(slot, dict) and slot.get("conn") is conn:
                return slot
    return None


def _send_on_conn(identity, conn, msg):
    """Send on exactly this socket through its slot writer; raises when the link is gone."""
    slot = _slot_for_conn(identity, conn)
    if slot is None:
        raise ConnectionError("link closed")
    _slot_send(slot, msg)


def _input_desktop_locked():
    """True while Windows shows the sign-in or lock screen (no picture can be taken)."""
    try:
        # HDESK is pointer sized: without restype a 64-bit handle would be cut.
        user32.OpenInputDesktop.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        user32.OpenInputDesktop.restype = ctypes.c_void_p
        user32.GetUserObjectInformationW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p,
                                                     ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong)]
        user32.GetUserObjectInformationW.restype = ctypes.c_int
        user32.CloseDesktop.argtypes = [ctypes.c_void_p]
        handle = user32.OpenInputDesktop(0, False, 0x0001)   # DESKTOP_READOBJECTS
        if not handle:
            return True
        try:
            buf = ctypes.create_unicode_buffer(64)
            needed = ctypes.c_ulong(0)
            if not user32.GetUserObjectInformationW(handle, 2, buf, ctypes.sizeof(buf),
                                                    ctypes.byref(needed)):   # UOI_NAME
                return False
            return buf.value.lower() != "default"
        finally:
            user32.CloseDesktop(handle)
    except Exception:
        return False


def _cursor_pos():
    pt = POINT()
    if user32.GetCursorPos(ctypes.byref(pt)):
        return int(pt.x), int(pt.y)
    return None


def _lower_thread_priority():
    """Picture work runs below normal priority: input injection always goes first."""
    if sys.platform == "win32":
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentThread.restype = ctypes.c_void_p
        kernel32.SetThreadPriority.argtypes = [ctypes.c_void_p, ctypes.c_int]
        kernel32.SetThreadPriority(kernel32.GetCurrentThread(), -1)   # BELOW_NORMAL


def _preview_out_stop(reason, identity=None, conn=None, session_id=None, notify=False):
    """Target side: end the stream (all of it, or only when it matches); never raises."""
    try:
        with _preview_out_lock:
            if _preview_out["streamer"] is None:
                return False
            if identity is not None and _preview_out["identity"] != identity:
                return False
            if conn is not None and _preview_out["conn"] is not conn:
                return False
            if session_id is not None and _preview_out["session_id"] != session_id:
                return False
            streamer = _preview_out["streamer"]
            out = dict(_preview_out)
            _preview_out.update(identity=None, conn=None, session_id=None, streamer=None, name="",
                                cursor=None)
        if out.get("cursor") is not None:
            out["cursor"].stop()
        streamer.stop()
        if notify:
            try:
                _send_on_conn(out["identity"], out["conn"], rprev.build_stop(out["session_id"], reason))
            except Exception as e:
                log("DEBUG", f"remote_preview stop notify failed to {out['name']}: {e}")
        log("INFO", f"remote_preview sending to {out['name']} stopped ({reason})")
        web_api.publish_event({"type": "status_update"})
        return True
    except Exception as e:
        log("WARN", f"remote_preview sending stop failed ({reason}): {e!r}")
        return False


def _preview_out_start(identity, conn, name, session_id, fields):
    """Target side: accept the request and start sending; returns a reject reason or ''."""
    with _preview_out_lock:
        current = _preview_out["identity"]
    if current is not None and current != identity:
        return rprev.REASON_BUSY
    # A new request of the same PC replaces its old stream (e.g. a quick re-switch).
    _preview_out_stop("replaced", identity=identity)
    settings = dict(_remote_preview_settings(), fps=fields["fps"], max_width=fields["max_width"],
                    monitor=fields["monitor"], cursor_crop=fields["cursor_crop"])
    # A source since 0.7.9 lays the mouse over the picture itself
    # (preview_cursor, sent apart and at once); older ones get it drawn in.
    overlay = fields.get("cursor_overlay") is True
    capture = preview_capture.StreamCapture(
        settings, _monitor_rects, _cursor_pos, _monitor_rect_at,
        desktop_locked=_input_desktop_locked, log=log,
        cursor=None if overlay else preview_capture.draw_cursor)
    feed = pstream.CursorFeed(session_id, _cursor_pos,
                              lambda msg: _send_on_conn(identity, conn, msg), log=log) if overlay else None
    streamer = pstream.PreviewStreamer(
        session_id, settings["fps"], capture,
        lambda msg: _send_on_conn(identity, conn, msg), log=log,
        on_end=lambda reason: _preview_out_stop(reason, session_id=session_id,
                                                notify=reason != pstream.REASON_SEND_FAILED))
    try:
        _send_on_conn(identity, conn, pstream.build_accept(session_id, settings))
    except Exception as e:
        log("INFO", f"remote_preview accept to {name} not sent: {e!r}")
        return ""
    with _preview_out_lock:
        _preview_out.update(identity=identity, conn=conn, session_id=session_id,
                            streamer=streamer, name=name, cursor=feed)
    streamer.start(thread_setup=_lower_thread_priority)
    if feed is not None:
        feed.start()
    log("INFO", f"remote_preview accepted for {name} session={session_id} fps={settings['fps']} "
                f"max_width={settings['max_width']} monitor={settings['monitor']} "
                f"cursor_crop={settings['cursor_crop']} "
                f"mouse={'sent apart' if overlay else 'in the picture'}")
    web_api.publish_event({"type": "status_update"})
    return ""


def _answer_preview_request(identity, conn, name, msg, peer_meta):
    """Target side: check pairing, the own setting and capture, then accept or refuse."""
    ok, fields = rprev.parse_message(msg)
    if ok:
        session_id = fields["session_id"]
        # Paired: the same rule as the update from a connected PC.
        allowed, reason = rprev.preview_authorization(peer_meta, peer_update.trusted_peer(
            _configured_peers(), identity, _own_device_id()))
        if allowed:
            can_send, send_text = _preview_can_send()
            if not _remote_preview_enabled():
                reason = rprev.REASON_DISABLED
            elif not can_send:
                reason = rprev.REASON_CAPTURE_UNAVAILABLE
                log_rate_limited("preview-cannot-send", "WARN",
                                 f"remote_preview cannot send: {send_text}", interval=600.0)
            else:
                reason = _preview_out_start(identity, conn, name, session_id, fields)
                if not reason:
                    return
    else:
        session_id = msg.get("session_id")
        reason = fields
        if not rprev.valid_session_id(session_id):
            log_rate_limited(f"preview-invalid-{identity}", "WARN",
                             f"remote_preview request from {name} dropped: {reason}", interval=5.0)
            return
    _reply_on_conn(identity, conn, rprev.build_reject(session_id, reason))
    log_rate_limited(f"preview-refused-{identity}", "INFO",
                     f"remote_preview request from {name} refused reason={reason}: "
                     f"{rprev.reason_text(reason)}", interval=2.0)


def _handle_preview_message(identity, conn, name, msg, peer_meta):
    """Dispatch one ``preview_*`` message from a peer; never raises."""
    try:
        kind = msg.get("type")
        if kind == rprev.PREVIEW_REQUEST:
            _answer_preview_request(identity, conn, name, msg, peer_meta)
            return
        stream_kind = kind in pstream.MESSAGE_TYPES
        ok, fields = (pstream.parse_stream_message(msg) if stream_kind
                      else rprev.parse_message(msg))
        if not ok:
            log_rate_limited(f"preview-invalid-{identity}", "WARN",
                             f"remote_preview {kind} from {name} dropped: {fields}", interval=5.0)
            return
        session_id = fields["session_id"]
        # Target side: the controlling PC confirms pictures or ends the stream.
        with _preview_out_lock:
            streamer = (_preview_out["streamer"] if _preview_out["identity"] == identity
                        and _preview_out["session_id"] == session_id else None)
        if kind == pstream.PREVIEW_ACK:
            if streamer is None or not streamer.on_ack(fields["seq"]):
                log("DEBUG", f"remote_preview ack {fields['seq']} from {name} discarded")
            return
        if kind == rprev.PREVIEW_STOP and streamer is not None:
            _preview_out_stop(f"peer-{fields['reason']}", session_id=session_id)
            return
        # Source side: answers and pictures of the PC we control.
        with _preview_lock:
            ours = _preview_peer["identity"] == identity
        if not ours or session_id != _preview_session.session_id:
            log("DEBUG", f"remote_preview {kind} from {name} discarded: foreign session")
            return
        if kind == rprev.PREVIEW_REJECT:
            if _preview_session.reject(session_id, fields["reason"]):
                log("INFO", f"remote_preview rejected reason={fields['reason']} peer={name}: "
                            f"{rprev.reason_text(fields['reason'])}")
                web_api.publish_event({"type": "status_update"})
        elif kind == rprev.PREVIEW_ACCEPT:
            _preview_accepted(identity, name, session_id, fields)
        elif kind == pstream.PREVIEW_FRAME:
            _preview_frame(identity, conn, name, session_id, fields)
        elif kind == pstream.PREVIEW_CURSOR:
            # The other PC's real mouse, apart from the pictures: shown at once.
            window = _preview_window
            if window is not None and _preview_session.snapshot()["state"] == rprev.STREAMING:
                window.cursor(fields["x"], fields["y"])
        elif kind == pstream.PREVIEW_STATUS:
            _preview_peer_status(name, fields["reason"])
        elif kind == rprev.PREVIEW_STOP:
            _preview_stop(f"peer-{fields['reason']}", notify=False)
            log("INFO", f"remote_preview ended by {name}: {rprev.reason_text(fields['reason'])}")
    except Exception as e:
        log("WARN", f"remote_preview message from {name} failed: {e!r}")


def _preview_title(name, fps=None, notice=None):
    return preview_window.caption(name, fps=fps, notice=notice)


def _preview_accepted(identity, name, session_id, fields):
    """Source side: the other PC sends pictures now; open the window in its corner."""
    if not _preview_session.accept(session_id):
        return
    with _preview_lock:
        _preview_view.update(assembler=pstream.FrameAssembler(), stats=pstream.ReceiveStats(),
                             notice="", first=False)
    settings = _remote_preview_settings()
    window = _preview_window_get()
    if window is not None:
        pos = None
        try:
            pos = _cursor_pos()
        except Exception:
            pos = None
        area = (_monitor_rect_at(*pos, work=True) if pos else None) or {
            "left": 0, "top": 0, "width": 1280, "height": 720}
        window.show(settings["window"]["corner"], settings["window"]["width_px"], area,
                    _preview_title(name, notice="waiting for the first picture"))
    log("INFO", f"remote_preview streaming from {name} session={session_id} fps={fields['fps']} "
                f"max_width={fields['max_width']}; preview window "
                f"{'open' if window is not None else 'not available'}")
    web_api.publish_event({"type": "status_update"})


def _preview_frame(identity, conn, name, session_id, fields):
    """Source side: one part of a picture; a complete picture is shown and confirmed."""
    if _preview_session.snapshot()["state"] != rprev.STREAMING:
        return
    with _preview_lock:
        assembler, stats = _preview_view["assembler"], _preview_view["stats"]
        first = not _preview_view["first"]
        notice = _preview_view["notice"]
    if assembler is None:
        return
    picture = assembler.add(fields)
    if picture is None:
        return
    # Confirm first: the other PC may send the next picture while this one is painted.
    try:
        _send_on_conn(identity, conn, pstream.build_ack(session_id, picture["seq"]))
    except Exception as e:
        log("DEBUG", f"remote_preview ack to {name} failed: {e!r}")
    stats.add(len(picture["jpeg"]))
    window = _preview_window
    if window is not None:
        window.frame(picture["jpeg"], picture["width"], picture["height"],
                     _preview_title(name, fps=stats.snapshot()["fps"], notice=notice or None),
                     rect=picture.get("rect"))
    if first:
        with _preview_lock:
            _preview_view["first"] = True
        log("INFO", f"remote_preview first picture from {name}: {picture['width']}x{picture['height']} "
                    f"{len(picture['jpeg']) // 1024} KB")
        web_api.publish_event({"type": "status_update"})


def _preview_peer_status(name, reason):
    """Source side: the other PC cannot take pictures right now (or can again)."""
    text = pstream.status_text(reason) if reason else ""
    with _preview_lock:
        _preview_view["notice"] = text
    window = _preview_window
    if window is not None and reason:
        short = "screen locked" if reason == pstream.REASON_SCREEN_LOCKED else "no picture right now"
        window.notice(_preview_title(name, notice=short))
    log("INFO", f"remote_preview {name}: {text}" if reason else
                f"remote_preview {name}: pictures come again")
    web_api.publish_event({"type": "status_update"})


def _refresh_remote_preview_capability(identity, hello):
    """A repeated hello (sent after the setting changed) updates only the preview capabilities."""
    try:
        parsed = caps.parse_hello(hello)["capabilities"]
        offered = {key: parsed.get(key) is True
                   for key in (caps.REMOTE_PREVIEW, caps.REMOTE_PREVIEW_STREAM)}
        with istate.lock:
            link = _find_link_locked({identity})
            if not isinstance(link, dict):
                return
            for holder in (link, link.get("inbound"), link.get("outbound")):
                if isinstance(holder, dict) and isinstance(holder.get("capabilities"), dict):
                    holder["capabilities"].update(offered)
    except Exception as e:
        log("DEBUG", f"remote_preview capability refresh from {identity} failed: {e!r}")


def _monitor_rects():
    """All monitors as ``{left, top, width, height, primary}`` (EnumDisplayMonitors order)."""
    rects = []
    try:
        proc_type = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
                                       ctypes.POINTER(RECT), ctypes.c_void_p)
        user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(MONITORINFO)]
        user32.GetMonitorInfoW.restype = ctypes.c_int

        def collect(handle, _hdc, _rect, _data):
            info = MONITORINFO()
            info.cbSize = ctypes.sizeof(MONITORINFO)
            if user32.GetMonitorInfoW(handle, ctypes.byref(info)):
                r = info.rcMonitor
                rects.append({"left": int(r.left), "top": int(r.top),
                              "width": max(1, int(r.right) - int(r.left)),
                              "height": max(1, int(r.bottom) - int(r.top)),
                              "primary": bool(info.dwFlags & 1)})  # MONITORINFOF_PRIMARY
            return 1

        callback = proc_type(collect)
        user32.EnumDisplayMonitors(None, None, callback, None)
    except Exception as e:
        log("WARN", f"remote_preview monitor list failed: {e!r}")
    return rects


SELF_TEST_WINDOW_SECONDS = 2.0


def _self_test_loopback(jpeg, width, height):
    ok, detail, _ms = pstream.loopback_transfer(jpeg, width, height, rm.send_msg, rm.recv_msg)
    return ok, detail


def _self_test_window(jpeg, width, height):
    """Open the real preview window with the test picture for a moment."""
    if _preview_session.snapshot()["state"] in (rprev.REQUESTED, rprev.STREAMING):
        return False, ("the window shows the other PC right now; run the self-test again after "
                       "returning to this PC")
    window = _preview_window_get()
    if window is None:
        return False, f"the window cannot be opened here: {_preview_window_error}"
    settings = _remote_preview_settings()
    pos = _cursor_pos()
    area = (_monitor_rect_at(*pos, work=True) if pos else None) or {
        "left": 0, "top": 0, "width": 1280, "height": 720}
    before = window.painted
    title = _preview_title("Self-test", notice="this is where the other PC appears")
    window.show(settings["window"]["corner"], settings["window"]["width_px"], area, title)
    window.frame(jpeg, width, height, title)
    painted = window.wait_painted(before + 1, 3.0)
    if painted:
        time.sleep(SELF_TEST_WINDOW_SECONDS)
    if _preview_session.snapshot()["state"] not in (rprev.REQUESTED, rprev.STREAMING):
        window.hide()
    if not painted:
        return False, f"the window did not draw the picture: {window.last_error or 'no answer in 3 s'}"
    return True, (f"shown for {SELF_TEST_WINDOW_SECONDS:g} s in the corner "
                  f"{settings['window']['corner'].replace('_', ' ')}, "
                  f"{settings['window']['width_px']} px wide, without taking the focus")


def preview_self_test(frames=preview_capture.SELF_TEST_FRAMES):
    """WebGUI Settings > Remote Preview: every step of the preview on this PC (no second PC)."""
    settings = _remote_preview_settings()
    cursor_rect = None
    try:
        pos = _cursor_pos()
        if pos:
            cursor_rect = _monitor_rect_at(*pos)
    except Exception:
        cursor_rect = None
    report = preview_capture.self_test(settings, _monitor_rects(), cursor_rect,
                                       frames=frames, log=log, loopback=_self_test_loopback,
                                       show_window=_self_test_window)
    report["state"] = preview_status_snapshot()
    return report


def announce_remote_preview_capability():
    """Send a fresh hello on every link after the remote_preview setting changed."""
    with istate.lock:
        slots = [link.get(d) for link in istate.peers.values() for d in ("inbound", "outbound")
                 if link.get(d)]
    hello = build_local_hello("hello")
    for slot in slots:
        try:
            _slot_send(slot, hello)
        except Exception as e:
            log("DEBUG", f"remote_preview capability announce failed: {e}")
    log("INFO", f"remote_preview capability announced enabled={_remote_preview_enabled()} "
                f"links={len(slots)}")
    if not _remote_preview_enabled():
        _preview_stop("disabled")
        _preview_out_stop(rprev.REASON_DISABLED, notify=True)


# ── Flying direction switch: fwd_control request/response over the link ──
_fwd_control_lock = threading.Lock()
_fwd_control_waiters = {}  # identity -> {"event": Event, "result": dict}

_edge_protocol_lock = threading.Lock()
_edge_protocol_waiters = {}  # session_id -> {"event": Event, "result": dict}


def _await_fwd_control(identity, timeout):
    with _fwd_control_lock:
        entry = _fwd_control_waiters.get(identity)
    if entry is None:
        return {"status": "failed", "message": "no waiter"}
    got = entry["event"].wait(timeout)
    with _fwd_control_lock:
        entry = _fwd_control_waiters.pop(identity, None)
    if not got:
        return {"status": "timeout", "message": "no response from peer"}
    return (entry or {}).get("result") or {"status": "failed"}


def _register_fwd_waiter(identity):
    with _fwd_control_lock:
        _fwd_control_waiters[identity] = {"event": threading.Event(), "result": None}


def _cancel_fwd_waiter(identity):
    with _fwd_control_lock:
        _fwd_control_waiters.pop(identity, None)


def _deliver_fwd_control_result(identity, msg):
    with _fwd_control_lock:
        w = _fwd_control_waiters.get(identity)
        if w is not None:
            w["result"] = msg
            w["event"].set()


def _register_edge_waiter(session_id):
    with _edge_protocol_lock:
        _edge_protocol_waiters[str(session_id)] = {"event": threading.Event(), "result": None}


def _cancel_edge_waiter(session_id):
    with _edge_protocol_lock:
        _edge_protocol_waiters.pop(str(session_id), None)


def _deliver_edge_result(session_id, msg):
    with _edge_protocol_lock:
        w = _edge_protocol_waiters.get(str(session_id))
        if w is not None:
            w["result"] = msg
            w["event"].set()


def _await_edge_result(session_id, timeout):
    with _edge_protocol_lock:
        entry = _edge_protocol_waiters.get(str(session_id))
    if entry is None:
        return {"status": "failed", "message": "no edge waiter"}
    got = entry["event"].wait(timeout)
    with _edge_protocol_lock:
        entry = _edge_protocol_waiters.pop(str(session_id), None)
    if not got:
        return {"status": "timeout", "message": "no edge response from peer"}
    return (entry or {}).get("result") or {"status": "failed"}


def _reply_on_conn(identity, conn, msg):
    """Send a reply on a peer connection, through the writer of the slot owning it."""
    slot = _slot_for_conn(identity, conn)
    try:
        if slot is not None:
            _slot_send(slot, msg)
        else:
            send_msg(conn, msg)
    except Exception as e:
        log("DEBUG", f"reply send failed to {identity}: {e}")


def request_remote_deactivate(identity, reason="switch-direction", timeout=3.0):
    """Ask the peer to stop forwarding to us; wait for its fwd_control_result."""
    link = find_link_by_identity(identity)
    slot = _slot_for_send(link)
    if not slot:
        return {"status": "failed", "message": "no connection to peer"}
    # Register the waiter BEFORE sending so a fast reply is never missed (race).
    _register_fwd_waiter(identity)
    try:
        _slot_send(slot, {
            "type": "fwd_control",
            "action": "request_deactivate",
            "requested_by": istate.config.get("device_id", ""),
            "reason": reason,
        })
    except Exception as e:
        _cancel_fwd_waiter(identity)
        return {"status": "failed", "message": str(e)}
    log("INFO", f"fwd_control request_deactivate sent to {identity} ({reason})")
    res = _await_fwd_control(identity, timeout)
    log("INFO", f"fwd_control result from {identity}: {res.get('status')}")
    return res


def ensure_peer_connected(peer, timeout=3.0):
    if not isinstance(peer, dict):
        return False, "invalid peer"
    if is_self_peer(peer):
        return False, "peer points to the local device"

    identity = peer_identity(peer)
    deadline = time.monotonic() + max(0.0, float(timeout or 0.0))
    while time.monotonic() < deadline and not _shutdown_event.is_set():
        link = find_link_by_identity(identity)
        if _slot_for_send(link) is not None:
            return True, None
        _connector_wakeup.set()
        time.sleep(0.1)
    link = find_link_by_identity(identity)
    if _slot_for_send(link) is not None:
        return True, None
    return False, "connection timeout"


# ── Central forwarding activation / deactivation ────────────────────
def _activate_forward_peer_impl(peer, source="hotkey"):
    if is_self_peer(peer):
        log("WARN", f"refusing to activate local peer {peer_display_name(peer)}")
        return False, "peer points to the local device"
    ident = peer_identity(peer)
    blocked = _peer_switch_block(ident)
    if blocked:
        _tell_switch_blocked(ident, blocked)
        return False, blocked

    # Flying direction switch: decide the steps (never both directions at once).
    link = find_link_by_identity(ident)
    remote_fwd = bool(isinstance(link, dict) and link.get("remote_forwarding_active"))
    with istate.lock:
        plan = plan_activation(istate.active, istate.active_peer, ident, remote_fwd)
    if plan["already_active_here"]:
        return True, None

    # 1) If the target peer is forwarding TO us, ask it to stop first and WAIT.
    if plan["need_remote_deactivate"]:
        log("INFO", f"switching direction: {ident} is forwarding to us; requesting deactivate")
        res = request_remote_deactivate(ident, "switch-direction", timeout=3.0)
        if not fwd_switch_ok(res.get("status")):
            log("WARN", f"remote deactivate not confirmed ({res.get('status')}); NOT activating")
            return False, f"Gegenrichtung nicht deaktiviert: {res.get('status')}"
        with istate.lock:
            l2 = _find_link_locked({ident})
            if isinstance(l2, dict):
                l2["remote_forwarding_active"] = False
                l2["remote_forwarding_source"] = ""

    # 2) Stop our own forwarding to a different peer (clean cleanup) first.
    if plan["need_local_deactivate"]:
        deactivate_forward("switch-local")

    # 3) Drain any stale queued events so nothing from before the switch is sent.
    _drain_queue(istate.event_queue)

    with istate.lock:
        istate.active = True
        istate.active_peer = ident
        istate.active_peer_label = peer_display_name(peer)
        istate.active_mouse = resolve_mouse_settings(istate.config, peer)
        istate._mouse_last_pos = _current_cursor_pos()
        istate.set_clip(True)
    istate.sent_tracker.clear()
    _sent_moves.reset()   # by hotkey: where the other pointer starts is unknown
    _hook_mgr.start()
    log("INFO", f"forwarding activated -> {istate.active_peer_label} "
                f"({istate.active_peer}) via {source}")
    _notify_fwd_state(ident, True)
    # Clipboard: history sync with this peer (if enabled), paced in the background.
    _clip_sync_on_activate(ident)
    update_tray()
    web_api.publish_event({"type": "status_update"})
    return True, None


def _activate_forward_peer(peer, source="hotkey"):
    if not _begin_update_sensitive_work("profile_activation"):
        return False, "update maintenance is active"
    try:
        return _activate_forward_peer_impl(peer, source)
    finally:
        _end_update_sensitive_work("profile_activation")


def _drain_queue(q):
    try:
        while True:
            q.get_nowait()
    except queue.Empty:
        pass


def activate_forward_action(action, source="hotkey"):
    peer = resolve_peer_by_action(istate.config, action)
    if not peer:
        log("WARN", f"hotkey target unresolved, ignoring: {action}")
        return False, "unresolved hotkey target"
    return _activate_forward_peer(peer, source)


def activate_forward_action_async(action, source="hotkey"):
    """Activate from a hook/window thread WITHOUT blocking on the network switch."""
    def worker():
        try:
            activate_forward_action(action, source)
        except Exception as e:
            log("ERROR", f"async activate failed: {e!r}")
    threading.Thread(target=worker, name="activate-switch", daemon=True).start()


def deactivate_forward(reason="return_local"):
    session = _edge_session_active()
    with istate.lock:
        was_active = istate.active
        prev_identity = istate.active_peer
        prev_label = istate.active_peer_label
        istate.active = False
        istate.active_peer = None
        istate.active_peer_label = None
        istate._mouse_last_pos = None
        istate.set_clip(False)
    if was_active and prev_identity:
        release = istate.sent_tracker.release_events()
        if release:
            _send_events_to_identity(prev_identity, release)
        _notify_fwd_state(prev_identity, False)
    _preview_stop(reason)
    istate.sent_tracker.clear()
    _hook_mgr.stop()
    if was_active:
        seen = _input_origin_stats.take_summary()
        log("INFO", f"forwarding deactivated ({reason})"
                    + (f"; hook input while forwarding: {seen}" if seen else ""))
        if reason not in _HOME_REASONS:
            # Hotkey, cancel, lost link: the local pointer is still where it
            # left (frozen while forwarding), often right at the exit edge.
            exit_edge = session.get("source_exit_edge") if session and session.get("role") == "source" else None
            _hold_edges_after_return([exit_edge], reason, prev_label or prev_identity, move_cursor=True)
    # Only this PC's own edge session ends with its forwarding. A session as
    # target (the other PC controls this one, e.g. it just came in over an
    # edge) is not ours to cancel: cancelling it here left both PCs without
    # a session while the other one started forwarding (Viktor 30.11.).
    if session and session.get("role") == "source" and reason not in _HOME_REASONS:
        _cancel_active_edge_session(reason, notify_remote=True)
    update_tray()
    web_api.publish_event({"type": "status_update"})
    return True, None


def forwarding_ready():
    """True only when forwarding is active AND a connected peer slot exists.

    Gates input suppression: if forwarding is nominally active but the peer is
    not actually connected (or cannot be sent to), local input must NOT be
    swallowed. This is the fail-safe that keeps the local machine usable.
    """
    if update_maintenance_snapshot()["reserved"]:
        return False
    with istate.lock:
        if not istate.active or not istate.active_peer:
            return False
        identity = istate.active_peer
    # If the forward_loop worker is dead, we must NOT swallow input (it would be
    # captured but never sent -> local machine becomes unusable).
    if not forward_loop_healthy():
        log_rate_limited("fwd-loop-dead", "ERROR",
                         "CRITICAL: forward_loop is not running; forwarding disabled, "
                         "keeping input local", interval=2.0)
        return False
    link = find_link_by_identity(identity)
    return rm.should_suppress_input(True, _slot_for_send(link) is not None)


HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, WPARAM, LPARAM)
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
user32.SetWindowsHookExW.restype = HHOOK
user32.UnhookWindowsHookEx.argtypes = [HHOOK]
user32.UnhookWindowsHookEx.restype = ctypes.c_int
user32.CallNextHookEx.argtypes = [HHOOK, ctypes.c_int, WPARAM, LPARAM]
user32.CallNextHookEx.restype = LRESULT

KILL_MODS = MOD_CTRL | MOD_ALT | MOD_SHIFT | MOD_WIN
KILL_VK = 0x7B  # F12

def is_kill_combo(mods, vk):
    return mods == KILL_MODS and vk == KILL_VK  # Ctrl+Alt+Shift+Win+F12

@HOOKPROC
def keyboard_proc(code, wparam, lparam):
    global _emergency_stop
    try:
        if code >= 0:
            kb = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
            vk = kb.vkCode
            down = wparam in (WM_KEYDOWN, WM_SYSKEYDOWN)
            # Only FlowShift's own injection stays out. Keys a remapper or a
            # driver helper re-sends (injected flag) are the user's keys and
            # go over too (Ctrl did not arrive, Viktor 30.11.).
            origin = eh.hook_origin("key", kb.flags, kb.dwExtraInfo, INJECTED_EXTRA_INFO)
            if origin == eh.ORIGIN_OWN:
                log("DEBUG", f"keyboard ignored own injected vk={vk} flags=0x{int(kb.flags):X}")
                return user32.CallNextHookEx(None, code, wparam, lparam)
            if down and is_kill_combo(istate.current_mods(), vk):
                log("WARN", f"kill switch pressed mods=0x{istate.current_mods():X} vk={vk}")
                _emergency_stop = True
                istate.active = False
                istate.active_peer = None
                istate.active_peer_label = None
                try:
                    with open(KILL_FILE, "w") as _f:
                        _f.write("1")
                except Exception:
                    pass
                log("INFO", "kill switch armed, forwarding stopped, quitting message loop")
                update_tray()
                signal_main_quit()
                return 1
        if _emergency_stop:
            return user32.CallNextHookEx(None, code, wparam, lparam)
        if code >= 0:
            kb = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
            vk = kb.vkCode
            down = wparam in (WM_KEYDOWN, WM_SYSKEYDOWN)

            with istate.lock:
                if not istate.enabled:
                    return user32.CallNextHookEx(None, code, wparam, lparam)
                istate.update_mods(vk, down)
                mods = istate.current_mods()
                active = istate.active
                hk = istate.find_hotkey(mods, vk) if down else None

            # Hotkey handling runs OUTSIDE the lock so network I/O never blocks
            # the low-level hook callback while holding istate.lock.
            if down and hk is not None:
                if is_return_action(hk.action) and active:
                    deactivate_forward("hotkey")
                    return 1
                if is_forward_action(hk.action) and not active:
                    # Resolve synchronously (cheap); do the (possibly network-
                    # blocking) switch on a worker thread so the hook never stalls.
                    if resolve_peer_by_action(istate.config, hk.action):
                        activate_forward_action_async(hk.action, "hotkey")
                        return 1
                    # unresolved target: fall through, do not swallow the key

            with istate.lock:
                active = istate.active
            if active and not forwarding_ready():
                # Forwarding is on but the peer is not connected: never swallow
                # local input in this state.
                log_rate_limited("kb-not-ready", "WARN",
                                 "forwarding active but peer not connected; keeping keyboard local",
                                 interval=1.0)
                return user32.CallNextHookEx(None, code, wparam, lparam)
            if active:
                pass_through = istate.find_hotkey(istate.current_mods(), vk) if down else None
                if not pass_through:
                    ev = {"type": "key" if down else "key_up", "code": vk}
                    log_rate_limited(
                        f"kb-{ev['type']}", "DEBUG",
                        f"keyboard queued {ev['type']} vk={vk} -> {istate.active_peer_label}",
                        interval=0.25,
                    )
                    if not _begin_update_sensitive_work("forward_input"):
                        return user32.CallNextHookEx(None, code, wparam, lparam)
                    try:
                        istate.event_queue.put_cleanup(ev)
                        pipe_inc("events_queued")
                        _input_origin_stats.note("key", origin)
                        return 1
                    finally:
                        _end_update_sensitive_work("forward_input")
    except Exception:
        pass
    return user32.CallNextHookEx(None, code, wparam, lparam)


@HOOKPROC
def mouse_proc(code, wparam, lparam):
    try:
        if _emergency_stop:
            return user32.CallNextHookEx(None, code, wparam, lparam)
        if code >= 0:
            with istate.lock:
                if not istate.enabled or not istate.active:
                    return user32.CallNextHookEx(None, code, wparam, lparam)
            # Fail-safe: only suppress the mouse when the peer is truly connected.
            if not forwarding_ready():
                log_rate_limited("mouse-not-ready", "WARN",
                                 "forwarding active but peer not connected; keeping mouse local",
                                 interval=1.0)
                return user32.CallNextHookEx(None, code, wparam, lparam)

            ms = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
            # Own injection and touch screen/pen stay local; a touchpad whose
            # driver helper re-sends its input (injected flag) goes over.
            origin = eh.hook_origin("mouse", ms.flags, ms.dwExtraInfo, INJECTED_EXTRA_INFO)
            if origin in (eh.ORIGIN_OWN, eh.ORIGIN_TOUCH):
                log_rate_limited(f"mouse-{origin}", "DEBUG",
                                 f"mouse left local ({origin}) msg={wparam} flags=0x{int(ms.flags):X}",
                                 interval=1.0)
                return user32.CallNextHookEx(None, code, wparam, lparam)
            if wparam != WM_MOUSEMOVE:
                # A mouse hotkey (return to local) or the release of a press
                # that started a hotkey never goes to the peer.
                decision, target, button = mouse_trigger_decide(wparam, ms.mouseData, False, True)
                if decision != "pass":
                    run_mouse_trigger(decision, target, button)
                    return 1
            ev = None
            if wparam == WM_MOUSEMOVE:
                pos = (int(ms.pt.x), int(ms.pt.y))
                with istate.lock:
                    prev = istate._mouse_last_pos
                # IMPORTANT: do NOT update _mouse_last_pos here.
                # The cursor is suppressed → stays at the activation anchor.
                # ms.pt = actual_cursor_pos + hardware_delta, so
                # dx = ms.pt - anchor  =  true hardware delta for this event.
                if prev is None:
                    # Anchor not set yet; prime it with the real cursor position.
                    with istate.lock:
                        istate._mouse_last_pos = _current_cursor_pos() or pos
                    return 1
                dx = pos[0] - prev[0]
                dy = pos[1] - prev[1]
                if dx or dy:
                    ev = {"type": "mousemove", "mode": "relative", "dx": dx, "dy": dy}
            elif wparam == WM_LBUTTONDOWN:
                ev = {"type": "mousedown", "button": 0}
            elif wparam == WM_LBUTTONUP:
                ev = {"type": "mouseup", "button": 0}
            elif wparam == WM_RBUTTONDOWN:
                ev = {"type": "mousedown", "button": 1}
            elif wparam == WM_RBUTTONUP:
                ev = {"type": "mouseup", "button": 1}
            elif wparam == WM_MBUTTONDOWN:
                ev = {"type": "mousedown", "button": 2}
            elif wparam == WM_MBUTTONUP:
                ev = {"type": "mouseup", "button": 2}
            elif wparam == WM_MOUSEWHEEL:
                ev = {"type": "wheel", "delta": ctypes.c_short(ms.mouseData >> 16).value}
            elif wparam in (WM_XBUTTONDOWN, WM_XBUTTONUP, WM_MOUSEHWHEEL):
                # Side buttons and horizontal scrolling (touchpad): only to a
                # PC that injects them, else swallowed (no Back on this PC).
                if not _peer_supports(istate.active_peer, caps.INPUT_EXTRA_BUTTONS):
                    return 1
                if wparam == WM_MOUSEHWHEEL:
                    ev = {"type": "hwheel", "delta": ctypes.c_short(ms.mouseData >> 16).value}
                else:
                    xbutton = (int(ms.mouseData) >> 16) & 0xFFFF
                    if xbutton not in (1, 2):
                        return 1
                    ev = {"type": "mousedown" if wparam == WM_XBUTTONDOWN else "mouseup",
                          "button": 2 + xbutton}

            if ev:
                if ev["type"] == "mousemove":
                    log_rate_limited(
                        "mouse-queued-move",
                        "DEBUG",
                        f"mouse queued {ev['type']} active_peer={istate.active_peer}",
                        interval=0.25,
                    )
                else:
                    log("DEBUG", f"mouse queued {ev['type']} active_peer={istate.active_peer}")
                if not _begin_update_sensitive_work("forward_input"):
                    return user32.CallNextHookEx(None, code, wparam, lparam)
                try:
                    istate.event_queue.put_cleanup(ev)
                    pipe_inc("events_queued")
                    _input_origin_stats.note(ev["type"], origin)
                    return 1
                finally:
                    _end_update_sensitive_work("forward_input")
    except Exception:
        pass
    return user32.CallNextHookEx(None, code, wparam, lparam)


def _send_input(inp, desc):
    """Call SendInput for one INPUT and check the result (+GetLastError)."""
    sent = user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
    if sent != 1:
        err = kernel32.GetLastError()
        log("ERROR", f"SendInput failed for {desc}: inserted={sent} err={err}")
        return False
    return True


def _inject_vk_tap(vk):
    """Inject a single virtual-key tap (down + up)."""
    extended = KEYEVENTF_EXTENDEDKEY if is_extended_key(vk) else 0
    for up in (0, KEYEVENTF_KEYUP):
        inp = INPUT()
        inp.type = INPUT_KEYBOARD
        ki = KEYBDINPUT()
        ki.wVk = vk
        ki.dwFlags = up | extended
        ki.dwExtraInfo = INJECTED_EXTRA_INFO
        inp.u.ki = ki
        _send_input(inp, f"vk 0x{vk:02X} up={bool(up)}")


def _inject_unicode_char(ch):
    """Inject one Unicode character via KEYEVENTF_UNICODE (down + up)."""
    for up in (0, KEYEVENTF_KEYUP):
        inp = INPUT()
        inp.type = INPUT_KEYBOARD
        ki = KEYBDINPUT()
        ki.wVk = 0
        ki.wScan = ord(ch)
        ki.dwFlags = KEYEVENTF_UNICODE | up
        ki.dwExtraInfo = INJECTED_EXTRA_INFO
        inp.u.ki = ki
        _send_input(inp, f"unicode {ch!r} up={bool(up)}")


def inject(ev):
    try:
        inp = INPUT()
        t = ev.get("type", "")
        if t == "type_text":
            text = str(ev.get("text", ""))
            log("INFO", f"inject type_text len={len(text)}")
            for ch in text:
                if ch == "\n":
                    _inject_vk_tap(0x0D)        # Enter (reliable newline)
                elif ch == "\r":
                    continue
                elif ch == "\t":
                    _inject_vk_tap(0x09)        # Tab
                else:
                    _inject_unicode_char(ch)
            return
        if t in ("key", "key_up"):
            inp.type = INPUT_KEYBOARD
            ki = KEYBDINPUT()
            ki.wVk = ev["code"]
            flags = 0 if t == "key" else KEYEVENTF_KEYUP
            # Extended keys (arrows, Home/End, Insert/Delete, PageUp/Down, right
            # Ctrl/Alt, ...) MUST carry KEYEVENTF_EXTENDEDKEY or Shift+Arrow style
            # selection breaks (Windows treats them as numpad keys otherwise).
            if is_extended_key(ev["code"]):
                flags |= KEYEVENTF_EXTENDEDKEY
            ki.dwFlags = flags
            ki.dwExtraInfo = INJECTED_EXTRA_INFO
            inp.u.ki = ki
            log("DEBUG", f"inject key {t} vk={ev['code']} ext={bool(flags & KEYEVENTF_EXTENDEDKEY)}")
            _send_input(inp, f"key {t} vk={ev['code']}")
        elif t == "mousemove":
            inp.type = INPUT_MOUSE
            mi = MOUSEINPUT()
            if ev.get("mode") == "relative" or "dx" in ev or "dy" in ev:
                rdx, rdy = int(ev.get("dx", 0)), int(ev.get("dy", 0))
                _received_moves.add(rdx, rdy)
                # Absolute, not MOUSEEVENTF_MOVE: a relative move would get this
                # PC's pointer acceleration on top of the controlling PC's own.
                point = _abs_move.target(rdx, rdy, _current_cursor_pos(), _clamp_to_monitor)
                if point is None:
                    mi.dx, mi.dy = rdx, rdy
                    mi.dwFlags = MOUSEEVENTF_MOVE
                else:
                    spec = get_virtual_screen_spec()
                    mi.dx = rm.absolute_from_pixel(point[0], spec["left"], spec["width"])
                    mi.dy = rm.absolute_from_pixel(point[1], spec["top"], spec["height"])
                    mi.dwFlags = MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_MOVE | MOUSEEVENTF_VIRTUALDESK
            else:
                target_screen = ev.get("target_screen") or get_virtual_screen_spec()
                source_screen = ev.get("source_screen")
                x, y = _scale_mouse_point(ev["x"], ev["y"], source_screen, target_screen)
                mi.dx = normalize_absolute(x, int(target_screen.get("left", 0)), int(target_screen.get("width", 1)))
                mi.dy = normalize_absolute(y, int(target_screen.get("top", 0)), int(target_screen.get("height", 1)))
                mi.dwFlags = MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_MOVE | MOUSEEVENTF_VIRTUALDESK
            mi.dwExtraInfo = INJECTED_EXTRA_INFO
            inp.u.mi = mi
            ok = _send_input(inp, "mousemove")
            log_rate_limited(
                "inject-mousemove", "DEBUG",
                f"inject mousemove src=({ev.get('x')},{ev.get('y')}) "
                f"mode={ev.get('mode', 'absolute')} "
                f"src_screen={format_screen_spec(ev.get('source_screen'))} "
                f"tgt_screen={format_screen_spec(ev.get('target_screen') or get_virtual_screen_spec())} "
                f"delta=({mi.dx},{mi.dy}) injected_absolute={bool(mi.dwFlags & MOUSEEVENTF_ABSOLUTE)} ok={ok}",
                interval=0.25,
            )
        elif t in ("mousedown", "mouseup"):
            button = ev.get("button")
            flags_data = rm.mouse_button_input(t, button)
            if flags_data is None:
                log_rate_limited("inject-bad-button", "WARN", f"inject: unknown mouse button {button!r}",
                                 interval=5.0)
                return
            inp.type = INPUT_MOUSE
            mi = MOUSEINPUT()
            mi.dwFlags, mi.mouseData = flags_data
            mi.dwExtraInfo = INJECTED_EXTRA_INFO
            inp.u.mi = mi
            log("DEBUG", f"inject {t} button={button}")
            _send_input(inp, f"{t} button={button}")
        elif t == "wheel":
            inp.type = INPUT_MOUSE
            mi = MOUSEINPUT()
            mi.mouseData = ev["delta"] & 0xFFFFFFFF
            mi.dwFlags = MOUSEEVENTF_WHEEL
            mi.dwExtraInfo = INJECTED_EXTRA_INFO
            inp.u.mi = mi
            log("DEBUG", f"inject wheel delta={ev['delta']}")
            _send_input(inp, f"wheel delta={ev['delta']}")
        elif t == "hwheel":
            inp.type = INPUT_MOUSE
            mi = MOUSEINPUT()
            mi.mouseData = int(ev["delta"]) & 0xFFFFFFFF
            mi.dwFlags = MOUSEEVENTF_HWHEEL
            mi.dwExtraInfo = INJECTED_EXTRA_INFO
            inp.u.mi = mi
            log_rate_limited("inject-hwheel", "DEBUG", f"inject hwheel delta={ev['delta']}", interval=0.5)
            _send_input(inp, f"hwheel delta={ev['delta']}")
        # Track pressed keys/buttons so we can release them if the peer vanishes.
        istate.inject_tracker.apply(ev)
    except Exception:
        log("ERROR", f"inject failed for event {ev.get('type', '?')}")
        pass


# recv_exact / send_msg / recv_msg are imported from runtime_model.


def _connection_identity(device_id, display_name, dial_host, dial_port, is_server):
    """Primary stable identity for a peer connection."""
    device_id = (device_id or "").strip().lower()
    if device_id:
        return f"device:{device_id}"
    if not is_server and dial_host:
        return f"endpoint:{dial_host}:{dial_port}"
    return f"name:{display_name}"


def _connection_aliases(device_id, display_name, dial_host, dial_port):
    aliases = set()
    device_id = (device_id or "").strip().lower()
    if device_id:
        aliases.add(f"device:{device_id}")
    if dial_host:
        aliases.add(f"endpoint:{dial_host}:{dial_port}")
    if display_name:
        aliases.add(f"name:{display_name}")
    return aliases


def _learn_peer_device(host, port, device_id, display_name="", screen=None):
    """A peer typed in by address answered: store its device ID and screen.

    Edges and hotkeys move from ``endpoint:<host>:<port>`` to the device
    identity, so the other PC recognises itself in an edge switch. The
    connector restarts once under the new identity.
    """
    if not host or not device_id:
        return None
    with istate.lock:
        cfg = copy.deepcopy(istate.config)
        changed = rm.learn_peer_device(cfg, host, port, device_id, display_name, screen)
        if changed:
            istate.config = cfg
            istate.hotkeys = load_hotkeys(cfg)
    if changed and _hwnd:
        try:
            user32.PostMessageW(_hwnd, WM_RELOAD_HOTKEYS, 0, 0)
        except Exception:
            pass
    if not changed:
        return None
    try:
        save_config(cfg)
    except Exception as e:
        log("WARN", f"could not save learned device id for {host}:{port}: {e}")
    log("INFO", f"peer {host}:{port} learned device id: {changed[0]} -> {changed[1]}")
    _connector_wakeup.set()
    web_api.publish_event({"type": "status_update"})
    return changed


def peer_handler(conn, addr, is_server, dial_host=None, dial_port=None, stop_event=None,
                 entry_address=None):
    """Handle one peer connection: handshake, then a shutdown-aware read loop.

    ``stop_event`` (set by the connector when the peer's host/port changed) makes
    the read loop exit so a fresh connector can dial the new address.
    ``entry_address`` is ``(host, port)`` of the peer entry when the connector
    dialed another known address of it (Tailscale, a remembered one): the
    link is also known by the entry's endpoint, and a device ID is learned
    for the entry.
    """
    name = str(addr)
    remote_device_id = ""
    remote_screen = None
    reader = FramedReader(conn)
    installed = False
    handed_off = False
    try:
        local_screen = get_virtual_screen_spec()

        # First message: may be a one-shot ping (from ping_peer), a stream_v2
        # data-channel hello (dedicated socket, never a peer link) or a hello.
        first = reader.read_message(0.3)

        if first and first.get("type") == ctv2.T_CHANNEL_HELLO:
            accept_channel = getattr(_clip_mgr, "accept_stream_v2_channel", None)
            if is_server and callable(accept_channel):
                handed_off = bool(accept_channel(conn, first, leftover=bytes(reader._buf)))
            else:
                log("DEBUG", f"stream_v2 channel hello refused from {addr[0]}:{addr[1]}")
            return

        if first and first.get("type") == peer_update.T_CHANNEL_HELLO:
            # Package request of a paired PC with an older version.
            if is_server:
                peer_update.serve_socket(conn, first, _peer_package_cache, _configured_peers(),
                                         _own_device_id(), log=log)
            return

        if first and first.get("type") == "ping":
            sender_name = first.get("display_name", str(addr))
            sender_device_id = first.get("device_id", "") or ""
            log("INFO", f"ping received from {sender_name} {addr[0]}:{addr[1]} "
                        f"device_id={sender_device_id or '-'}")
            send_msg(conn, build_local_hello("pong"))
            log("INFO", f"pong sent to {sender_name} {addr[0]}:{addr[1]}")
            return

        # Normal peer link: the socket timeout limits one written frame
        # (link_sender), the read loop waits with select and leaves it alone.
        # Before, its 1 s read poll also cut large frames off (Viktor 29.11.).
        conn.settimeout(lsend.SEND_TIMEOUT)
        reader.keep_timeout = True
        # Normal peer: exchange hellos.
        send_msg(conn, build_local_hello("hello"))
        log("DEBUG", f"hello sent to {addr[0]}:{addr[1]} server={is_server}")

        if first is None:
            # Wait for their hello, but stay responsive to shutdown.
            deadline = time.monotonic() + 5.0
            while first is None and not _shutdown_event.is_set() and \
                    not (stop_event and stop_event.is_set()) and time.monotonic() < deadline:
                first = reader.read_message(1.0)

        if not (first and first.get("type") == "hello"):
            log("DEBUG", f"no hello from {addr[0]}:{addr[1]}, dropping")
            return

        name = first.get("display_name", str(addr))
        remote_device_id = first.get("device_id", "") or ""
        remote_screen = first.get("screen")
        remote_meta = caps.parse_hello(first)
        remote_version = {
            "app_version": first.get("app_version", "unknown"),
            "git_commit": first.get("git_commit", "unknown"),
            "git_branch": first.get("git_branch", "unknown"),
            "protocol_version": remote_meta.get("protocol_version", 0),
        }

        # Reject self-connections (same device_id or our own endpoint).
        if remote_device_id and remote_device_id.strip().lower() == \
                str(istate.config.get("device_id", "")).strip().lower():
            log("WARN", f"refusing self-connection to {name} ({addr[0]}:{addr[1]})")
            return

        log("INFO", f"peer hello from {name} {addr[0]}:{addr[1]} "
                    f"device_id={remote_device_id or '-'} os={remote_meta.get('os')} "
                    f"app={remote_version['app_version']} commit={remote_version['git_commit'][:12]}")

        identity = _connection_identity(remote_device_id, name, dial_host, dial_port, is_server)
        aliases = _connection_aliases(remote_device_id, name, dial_host, dial_port)
        if entry_address and entry_address[0]:
            aliases.add(f"endpoint:{entry_address[0]}:{entry_address[1]}")
        learn_host, learn_dial_port = (entry_address if entry_address and entry_address[0]
                                       else (dial_host, dial_port))
        direction = "inbound" if is_server else "outbound"
        # Another link protocol never drops the link: hello and update still
        # work, only forwarding waits until both run the same protocol.
        link_mode = peer_update.link_mode(caps.PROTOCOL_VERSION, remote_meta.get("protocol_version"))
        if link_mode != peer_update.LINK_FULL:
            log("WARN", f"peer {name} speaks link protocol {remote_meta.get('protocol_version')} "
                        f"(this PC {caps.PROTOCOL_VERSION}): only hello and update until it is updated")
        install_peer_connection(identity, aliases, direction, conn, {
            "device_id": remote_device_id,
            "display_name": name,
            "host": dial_host or addr[0],
            "port": dial_port or addr[1],
            "screen": remote_screen,
            "os": remote_meta.get("os"),
            "capabilities": remote_meta.get("capabilities"),
            "version": remote_version,
            "link_mode": link_mode,
            "listen_port": first.get("port") if isinstance(first.get("port"), int) else None,
            # Its arrangement (None: older FlowShift, no arrangement check).
            "display_edges": eh.parse_wire_edges(first.get("display_edges")),
        })
        installed = True
        log("INFO", f"peer linked {name} {addr[0]}:{addr[1]} screen={format_screen_spec(remote_screen)}")
        # Typed in by address: from now on known by its device ID. Inbound,
        # the address is the caller's and the port its announced listen port.
        learn_port = learn_dial_port if learn_host else first.get("port")
        if isinstance(learn_port, int):
            _learn_peer_device(learn_host or addr[0], learn_port, remote_device_id, name, remote_screen)
        if remote_device_id:
            # Outbound: the address dialled (or the entry's); inbound: its address
            # and listen port. Also covers extra ports and an announced name the
            # step above leaves.
            learn_ports = {learn_dial_port} if learn_dial_port else (
                {first["port"]} if isinstance(first.get("port"), int) else set())
            _learn_peer_device_id(learn_host or addr[0], learn_ports, remote_device_id, name)
        if is_server and remote_device_id and isinstance(first.get("port"), int):
            # The other PC called in: its address is another way back to it
            # (e.g. its Tailscale address while the entry has its LAN address).
            _remember_peer_address(f"device:{remote_device_id}",
                                   {"host": addr[0], "port": first["port"]})
        if is_server:
            listen_port = first.get("port") if isinstance(first.get("port"), int) else None
            request = _pair_requests.note(remote_device_id, name, addr[0], listen_port,
                                          _configured_peers())
            if request is not None:
                log("INFO", f"pair request from {request['name']} {request['host']}:{request['port']} "
                            f"device_id={request['device_id'] or '-'} (not in this PC's list)")
                web_api.publish_event({"type": "status_update"})
            if remote_device_id and peer_update.trusted_peer(
                    _configured_peers(), identity, _own_device_id()) is None:
                # Maybe the entry typed in by address: ask that address itself.
                _verify_address_entries(identity)
        # Versions are compared at the handshake, not at the screen edge.
        if _peer_update_monitor is not None:
            _peer_update_monitor.on_link(identity, name, remote_version["app_version"], link_mode)
        _offer_peer_update(identity, remote_version["app_version"], name)
        if _peer_update is not None:
            # After an update from that PC: tell it how it ended.
            _peer_update.on_peer_linked(identity, peer_update.trusted_peer(
                _configured_peers(), identity, _own_device_id()))
        if peer_update.trusted_peer(_configured_peers(), identity, _own_device_id()) is not None:
            # How this PC's own updates stand, for that PC's Software Update page.
            _send_update_diagnosis(identity)

        # Read loop: timeout-tolerant, checks shutdown regularly.
        while not _shutdown_event.is_set() and not (stop_event and stop_event.is_set()):
            msg = reader.read_message(1.0)
            if msg is None:
                continue
            with istate.lock:
                link = _find_link_locked({identity})
                if isinstance(link, dict):
                    link["last_seen"] = time.time()
            if msg.get("type") == "input":
                events = msg.get("events", [])
                admitted = _begin_update_sensitive_work("incoming_input")
                cleanup_only = bool(events) and all(
                    isinstance(event, dict) and event.get("type") in {"key_up", "mouseup"}
                    for event in events)
                if not admitted and not cleanup_only:
                    log_rate_limited("input-update-maintenance", "INFO",
                                     "incoming input rejected during update maintenance",
                                     interval=1.0)
                    continue
                pipe_inc("input_batches_received")
                try:
                    log_rate_limited(f"in-{identity}", "DEBUG",
                                     f"input batch from {name}: {len(events)} events", interval=0.5)
                    target_screen = get_virtual_screen_spec()
                    for ev in events:
                        payload = dict(ev)
                        if remote_screen and not payload.get("source_screen"):
                            payload["source_screen"] = remote_screen
                        payload["target_screen"] = target_screen
                        if admitted:
                            istate.inject_queue.put_cleanup(payload)
                        else:
                            istate.inject_queue.put_cleanup(payload)
                finally:
                    if admitted:
                        _end_update_sensitive_work("incoming_input")
            elif msg.get("type") == "fwd_state":
                with istate.lock:
                    link = _find_link_locked({identity})
                    was_controlled = bool(isinstance(link, dict) and link.get("remote_forwarding_active"))
                    if isinstance(link, dict):
                        link["remote_forwarding_active"] = bool(msg.get("active"))
                        link["remote_forwarding_source"] = str(msg.get("source_name", ""))
                log("INFO", f"fwd_state from {name}: active={msg.get('active')} "
                            f"src={msg.get('source_name', '')!r}")
                if not msg.get("active"):
                    # Control went back: no more pictures, even if preview_stop got lost.
                    _preview_out_stop("control-returned", identity=identity)
                    if was_controlled:
                        # A key the other PC held (Ctrl of Ctrl+C) never stays down here.
                        release_injected_inputs(f"{name} ended control")
                if was_controlled and not msg.get("active"):
                    # The other PC took its mouse back (also by hotkey): a pointer
                    # it left at one of our edges must not switch on its own.
                    _hold_edges_after_return([], "remote-return", str(msg.get("source_name", "")) or name)
            elif msg.get("type") == "fwd_control":
                # The peer wants to switch direction and asks us to stop forwarding.
                if msg.get("action") == "request_deactivate":
                    with istate.lock:
                        we_forward_to_them = istate.active and istate.active_peer == identity
                    if we_forward_to_them:
                        deactivate_forward("remote-switch")
                        status, note = "ok", "deactivated"
                    else:
                        status, note = "ok", "was-not-forwarding-to-you"
                    _reply_on_conn(identity, conn, {
                        "type": "fwd_control_result",
                        "action": "request_deactivate",
                        "status": status,
                        "message": note,
                    })
                    log("INFO", f"fwd_control request_deactivate from {name}: {status} ({note})")
            elif msg.get("type") == "fwd_control_result":
                _deliver_fwd_control_result(identity, msg)
                log("INFO", f"fwd_control_result from {name}: {msg.get('status')}")
            elif msg.get("type") == "edge_enter":
                _enter_target_edge_session(msg, local_host=_socket_local_host(conn), identity=identity)
            elif msg.get("type") in {"edge_enter_ack", "edge_enter_reject"}:
                _deliver_edge_result(str(msg.get("session_id", "")), msg)
                log("INFO", f"{msg.get('type')} from {name}: {msg.get('ok')} {msg.get('error', '')}")
            elif msg.get("type") == "edge_return":
                _handle_edge_return(msg)
            elif msg.get("type") == "edge_cancel":
                _handle_edge_cancel(msg)
            elif msg.get("type") == eh.MSG_EDGE_HOME:
                _handle_edge_home(identity, msg)
            elif msg.get("type") == eh.MSG_LAYOUT_INFO:
                _handle_layout_info(identity, msg)
            elif msg.get("type") == peer_update.T_OFFER:
                if _peer_update is not None:
                    _peer_update.on_offer(identity, peer_update.trusted_peer(
                        _configured_peers(), identity, _own_device_id()), msg)
            elif msg.get("type") == peer_update.T_INSTALL_REQUEST:
                # "Install now" from the PC that offered the update; obeyed
                # only when updates from that device are allowed here.
                if _peer_update is not None:
                    _peer_update.on_install_request(identity, peer_update.trusted_peer(
                        _configured_peers(), identity, _own_device_id()), msg)
            elif msg.get("type") == peer_update.T_STATUS:
                # Step of the update this PC offered; only from paired devices,
                # except the plain "declined" answer (code only, display only):
                # it says which click is missing on the other PC.
                if _peer_update_monitor is not None and (peer_update.trusted_peer(
                        _configured_peers(), identity, _own_device_id()) is not None
                        or peer_update.is_decline_only(msg)):
                    _peer_update_monitor.on_status(identity, name, msg)
            elif msg.get("type") == update_diagnosis.T_DIAGNOSIS:
                # That PC's own update state (display only); only from paired devices.
                if peer_update.trusted_peer(
                        _configured_peers(), identity, _own_device_id()) is not None:
                    if _remote_update_diagnoses.on_message(identity, msg):
                        log("INFO", f"update state of {name}: "
                                    f"{update_diagnosis.describe(update_diagnosis.validate(msg)) or 'no problem'}")
                        web_api.publish_event({"type": "status_update"})
            elif msg.get("type") in rprev.MESSAGE_TYPES or msg.get("type") in pstream.MESSAGE_TYPES:
                _handle_preview_message(identity, conn, name, msg, {
                    "identity": identity,
                    "device_id": remote_device_id,
                    "host": addr[0],
                })
            elif str(msg.get("type", "")).startswith("clipboard_"):
                try:
                    _clip_mgr.handle(identity, msg)
                except Exception as e:
                    log("ERROR", f"clipboard handle error from {name}: {e!r}")
            elif msg.get("type") == "hello":
                _refresh_remote_preview_capability(identity, msg)
                if "display_edges" in msg:
                    _handle_layout_info(identity, {"edges": msg.get("display_edges")})
                log("DEBUG", f"duplicate hello from {name}")
    except Exception as e:
        log("DEBUG", f"peer handler ended for {name} {addr[0]}:{addr[1]}: {e!r}")
        if installed and not (type(e) is ConnectionError and str(e) == "connection closed"):
            # Reset, timeout, broken frame: the way failed, not a clean end.
            _note_link_fault(conn, repr(e))
    finally:
        if not handed_off:
            _safe_close(conn)
        if is_server:
            _take_link_fault(conn)   # only the dialing side changes the way
        if installed:
            removed = remove_peer_connection(conn)
            _preview_stop("peer-disconnected", notify=False, conn=conn)
            _preview_out_stop("peer-disconnected", conn=conn)
            log("INFO", f"peer disconnected {name} {addr[0]}:{addr[1]}")
            # If this was the last link and it was an input source, release stuck inputs.
            if removed is not None:
                release_injected_inputs(f"peer {name} disconnected")
                if _peer_update_monitor is not None:
                    _peer_update_monitor.on_unlink(identity)


class HookManager:
    """Manages hook thread lifecycle. Hooks only run while active=True."""

    def __init__(self):
        self._thread = None
        self._tid = None
        self._ready = threading.Event()

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self):
        if self.running:
            return
        self._tid = None
        self._ready.clear()
        log("DEBUG", "hook thread starting")
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout=5):
            log("WARN", "hook thread did not report ready in time")

    def stop(self):
        tid = self._tid
        self._tid = None
        self._thread = None
        log("DEBUG", "hook thread stopping")
        if tid is not None:
            user32.PostThreadMessageW(tid, 0x0012, 0, 0)  # WM_QUIT

    def _run(self):
        try:
            msg = MSG()
            user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1)  # ensure queue
            self._tid = kernel32.GetCurrentThreadId()
            self._ready.set()
            # The hook was off: modifiers released meanwhile must not count
            # (a stale Ctrl+Alt turned digits into hotkeys on the other PC).
            istate.reset_mods(async_mods())
            hmod = kernel32.GetModuleHandleW(None)
            kb = user32.SetWindowsHookExW(WH_KEYBOARD_LL, keyboard_proc, hmod, 0)
            ms = user32.SetWindowsHookExW(WH_MOUSE_LL, mouse_proc, hmod, 0)
            if not kb or not ms:
                log("ERROR", f"hook installation failed kb={bool(kb)} ms={bool(ms)} err={kernel32.GetLastError()}")
                return
            log("INFO", "hook installation succeeded")
            msg = MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            log("DEBUG", "hook message loop exited")
            user32.UnhookWindowsHookEx(kb)
            user32.UnhookWindowsHookEx(ms)
        except Exception as e:
            log("ERROR", f"hook thread crashed: {e!r}")


_hook_mgr = HookManager()


# ── Mouse hotkeys (always-on low-level mouse hook) ──────────────────
# A dedicated always-on WH_MOUSE_LL hook (independent from the forwarding hooks,
# which only run while forwarding is active). Every configured hotkey that is a
# mouse button with modifiers (command wheel, default Ctrl+right click;
# clipboard overlay; switch to a peer) is decided by
# ``input_trigger.MouseTriggerMatcher``: only a matching press and its release
# (or one wheel notch) are swallowed, everything else is passed on at once, so
# an unassigned side button keeps back/forward. While forwarding, the
# forwarding mouse hook asks the same matcher for "return to local".
_mouse_triggers = it.MouseTriggerMatcher()
_MOUSE_BUTTON_MSGS = {
    WM_LBUTTONDOWN: ("down", "left"), WM_LBUTTONUP: ("up", "left"),
    WM_RBUTTONDOWN: ("down", "right"), WM_RBUTTONUP: ("up", "right"),
    WM_MBUTTONDOWN: ("down", "middle"), WM_MBUTTONUP: ("up", "middle"),
    WM_XBUTTONDOWN: ("down", None), WM_XBUTTONUP: ("up", None),
}
_MOD_KEY_GROUPS = ((MOD_CTRL, (0x11,)), (MOD_SHIFT, (0x10,)), (MOD_ALT, (0x12,)),
                   (MOD_WIN, (0x5B, 0x5C)))


def async_mods():
    """Modifier bits held right now (local input, no forwarding hook running)."""
    mods = 0
    for bit, vks in _MOD_KEY_GROUPS:
        if any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in vks):
            mods |= bit
    return mods


def mouse_trigger_event(wparam, mouse_data):
    """``(kind, button)`` of a low-level mouse message, ``(None, None)`` if not a trigger."""
    if wparam == WM_MOUSEWHEEL:
        delta = ctypes.c_short((int(mouse_data) >> 16) & 0xFFFF).value
        if delta == 0:
            return None, None
        return "wheel", ("wheel_up" if delta > 0 else "wheel_down")
    kind_button = _MOUSE_BUTTON_MSGS.get(wparam)
    if kind_button is None:
        return None, None
    kind, button = kind_button
    if button is None:
        button = {1: "x1", 2: "x2"}.get((int(mouse_data) >> 16) & 0xFFFF)
        if button is None:
            return None, None
    return kind, button


def run_mouse_trigger(decision, target, button):
    """Effect of a matched mouse hotkey; never blocks the hook thread."""
    if not target or decision == "swallow":
        return
    kind = target[0]
    source = f"mouse_{button}"
    if kind == "wheel":
        if decision == "press":
            begin_wheel_hold(source)
        elif decision == "release":
            end_wheel_hold(source)
        elif decision == "fire":
            # A wheel notch has no release: open the wheel for clicking.
            show_command_wheel(source=source)
    elif decision in ("press", "fire"):
        if kind == "clipboard":
            show_clipboard_overlay(source=source)
        elif kind == "forward":
            activate_forward_action_async(target[1], "hotkey")
        elif kind == "return":
            deactivate_forward("hotkey")


def mouse_trigger_decide(wparam, mouse_data, injected, forwarding_active):
    """Matcher decision for one hook message: ``(decision, target, button)``."""
    kind, button = mouse_trigger_event(wparam, mouse_data)
    if kind is None or not _mouse_triggers.interested(button):
        return "pass", None, button
    if forwarding_active:
        # The forwarding keyboard hook swallows keys, so GetAsyncKeyState does
        # not see them; it tracks the modifiers itself (an int, read without
        # the lock so the hook never waits).
        mods = istate.current_mods()
    else:
        mods = async_mods()
    return _mouse_triggers.decide(kind, button, mods, injected=injected,
                                  forwarding_active=forwarding_active)


@HOOKPROC
def wheel_trigger_mouse_proc(code, wparam, lparam):
    try:
        if code >= 0 and not _emergency_stop and wparam == WM_MOUSEMOVE:
            ms = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
            if int(ms.dwExtraInfo) != INJECTED_EXTRA_INFO:
                # Someone moves this PC's own mouse (not the other PC's
                # forwarding): an edge reached now is a switch from here.
                _input_times["local_mouse"] = time.monotonic()
        elif (code >= 0 and not _emergency_stop
                and (wparam in _MOUSE_BUTTON_MSGS or wparam == WM_MOUSEWHEEL)):
            ms = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
            injected = int(ms.dwExtraInfo) == INJECTED_EXTRA_INFO
            # No lock here: a click must never wait for another thread
            # (moves passed, clicks hung, Viktor 30.11.).
            forwarding_active = bool(istate.active)
            decision, target, button = mouse_trigger_decide(
                wparam, ms.mouseData, injected, forwarding_active)
            if decision != "pass":
                # Non-blocking: shows are queued to the overlay controller,
                # switching runs on a worker thread.
                run_mouse_trigger(decision, target, button)
                return 1
    except Exception:
        pass
    return user32.CallNextHookEx(None, code, wparam, lparam)


class WheelTriggerHook:
    """Always-on mouse-only hook thread for the mouse hotkeys (default Ctrl+RightClick)."""

    def __init__(self):
        self._thread = None
        self._tid = None
        self._ready = threading.Event()
        self.installed = False
        self.error = None

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self):
        if self.running:
            return
        self._tid = None
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="wheel-trigger-hook")
        self._thread.start()
        if not self._ready.wait(timeout=5):
            log("WARN", "wheel trigger hook thread did not report ready in time")

    def stop(self):
        tid = self._tid
        self._tid = None
        self._thread = None
        if tid is not None:
            user32.PostThreadMessageW(tid, 0x0012, 0, 0)  # WM_QUIT

    def _run(self):
        try:
            msg = MSG()
            user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1)
            self._tid = kernel32.GetCurrentThreadId()
            hmod = kernel32.GetModuleHandleW(None)
            hook = user32.SetWindowsHookExW(WH_MOUSE_LL, wheel_trigger_mouse_proc, hmod, 0)
            if not hook:
                self.error = int(kernel32.GetLastError() or 0)
                self.installed = False
                self._ready.set()
                log("ERROR", f"mouse hotkey hook installation failed err={self.error}")
                return
            self.installed = True
            self.error = None
            self._ready.set()
            log("INFO", "mouse hotkey hook installed (mouse hotkeys are matched here, "
                        "default Ctrl+RightClick opens the command wheel)")
            msg = MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            user32.UnhookWindowsHookEx(hook)
            self.installed = False
        except Exception as e:
            self.installed = False
            self._ready.set()
            log("ERROR", f"wheel trigger hook thread crashed: {e!r}")


_wheel_hook = WheelTriggerHook()


def _set_tcp_nodelay(sock):
    """Disable Nagle's algorithm so small input frames are sent immediately.

    Nagle batches tiny writes to reduce packet count, which adds tens of ms of
    latency to a stream of small mouse/key frames and is a major jitter source.
    """
    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except OSError:
        pass


def network_thread():
    port = istate.config.get("port", 45781)
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    _exclusive_listen_option(srv)
    try:
        srv.bind(("0.0.0.0", port))
        srv.listen(5)
        srv.settimeout(1.0)
        log("INFO", f"tcp listener started on 0.0.0.0:{port}")
        while not _shutdown_event.is_set():
            try:
                c, a = srv.accept()
                _set_tcp_nodelay(c)
                log("DEBUG", f"tcp accept from {a[0]}:{a[1]}")
                threading.Thread(target=peer_handler, args=(c, a, True), daemon=True).start()
            except socket.timeout:
                continue
    except OSError:
        log("ERROR", f"tcp listener failed on port {port}")
    finally:
        srv.close()



def _exclusive_listen_option(sock):
    """Windows: a second process must not bind the FlowShift port (SO_REUSEADDR allows it)."""
    exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
    if os.name == "nt" and exclusive is not None:
        sock.setsockopt(socket.SOL_SOCKET, exclusive, 1)
    else:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)


def discovery_thread():
    port = istate.config.get("port", 45781)
    srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        srv.bind(("", port))
        srv.settimeout(1.0)
        log("INFO", f"discovery listener started on udp :{port}")
        while not _shutdown_event.is_set():
            try:
                data, addr = srv.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break

            try:
                req = json.loads(data.decode("utf-8"))
            except Exception:
                continue

            if req.get("type") == "discover_reply":
                # Answer to a scan of this PC, sent to the FlowShift port
                # (lan_scan: passes the firewall rule for UDP 45781).
                lan_scan.INBOX.deliver(req, addr)
                continue
            if req.get("type") != "discover":
                continue

            if addr[0] in set(get_local_ipv4s()):
                # This PC's own scan call coming back over its adapters.
                log("DEBUG", f"discovery probe from {addr[0]}:{addr[1]} (this PC)")
            else:
                log_rate_limited(
                    f"discovery-probe-{addr[0]}", "INFO",
                    f"discovery probe from {addr[0]}:{addr[1]} "
                    f"({peer_reach.via_label(peer_reach.classify_via(addr[0]))}): answering",
                    interval=60.0)

            reply = {
                "type": "discover_reply",
                "device_id": istate.config.get("device_id", ""),
                "display_name": istate.config.get("device_name", ""),
                "port": port,
                "screen": get_virtual_screen_spec(),
                # The search list shows what runs here without a connection.
                "version": version.APP_VERSION,
                "variant": install_variant(),
            }
            payload = json.dumps(reply).encode("utf-8")
            for target in lan_scan.reply_targets(addr, req):
                try:
                    srv.sendto(payload, target)
                    log("DEBUG", f"discovery reply sent to {target[0]}:{target[1]}")
                except Exception:
                    pass
    except OSError:
        log("ERROR", f"discovery listener failed on port {port}")
    finally:
        srv.close()


_install_variant_cache = []


def install_variant():
    """``source`` (not the official install folder), ``usb`` or ``installed``.

    ``usb``: the last install or update came from a USB package
    (``install_source`` in ``install_state.json``, written by the installer
    since ``0.7.8-dev.1``).
    """
    if _install_variant_cache:
        return _install_variant_cache[0]
    variant = "installed"
    try:
        runtime_root = _update_runtime_root()
        if is_development_mode(runtime_root):
            variant = "source"
        else:
            path = _resolve_update_data_dir() / "install_state.json"
            with open(path, "r", encoding="utf-8-sig") as f:
                state = json.load(f)
            if isinstance(state, dict) and str(state.get("install_source") or "").lower() == "usb":
                variant = "usb"
    except Exception:
        pass
    _install_variant_cache.append(variant)
    return variant


_firewall_check = firewall_rules.FirewallCheck(
    port=lambda: int(istate.config.get("port", 45781) or 45781))


def _startup_firewall_check():
    """Once after start: say in the log (and on the Peers page) when the port is closed."""
    if os.name != "nt":
        return
    time.sleep(5.0)
    try:
        state = _firewall_check.check()
    except Exception as e:
        log("WARN", f"firewall check failed: {e!r}")
        return
    if not state.get("checked"):
        log("WARN", f"firewall check: {state.get('text') or state.get('reason')}")
    elif state.get("ok"):
        log("INFO", f"firewall check: {state.get('text')}")
    else:
        log("WARN", f"firewall check: {state.get('text')}")
    try:
        web_api.publish_event({"type": "status_update"})
    except Exception:
        pass


def peer_token(peer):
    """Stable connector token = peer identity string."""
    return peer_identity(peer)


def peer_token_active(peer):
    if not isinstance(peer, dict):
        return False
    return not is_self_peer(peer)


def find_config_peer(peer_ref):
    if not peer_ref:
        return None
    with istate.lock:
        for p in istate.config.get("peers", []):
            if (p.get("name") == peer_ref or p.get("host") == peer_ref
                    or p.get("device_id") == peer_ref or peer_identity(p) == peer_ref):
                return dict(p)
    return None


def config_has_peer_token(token):
    with istate.lock:
        for p in istate.config.get("peers", []):
            if peer_identity(p) == token:
                return True
    return False


def find_config_peer_by_token(token):
    """Return a fresh copy of the current config peer for a connector token."""
    with istate.lock:
        for p in istate.config.get("peers", []):
            if peer_identity(p) == token:
                return dict(p)
    return None


_peer_reach = peer_reach.ReachTracker()
# Own address the search answer of each PC came in on (peer_route, Viktor 28.11.).
_scan_answers = peer_route.ScanAnswers()
_tailscale_cache = {"at": 0.0, "status": None}
_tailscale_cache_lock = threading.Lock()
TAILSCALE_CACHE_SECONDS = 60.0


def _tailscale_status_cached():
    """``tailscale status --json`` at most once a minute; None without Tailscale."""
    now = time.monotonic()
    with _tailscale_cache_lock:
        if _tailscale_cache["at"] and now - _tailscale_cache["at"] < TAILSCALE_CACHE_SECONDS:
            return _tailscale_cache["status"]
    status = None
    diag = {}
    try:
        status = pdisc.read_tailscale_status(diag=diag)
    except Exception as e:
        diag["reason"] = f"error {e!r}"[:120]
    with _tailscale_cache_lock:
        changed = _tailscale_cache.get("reason") != diag.get("reason")
        _tailscale_cache.update(at=now, status=status, reason=diag.get("reason"))
    if changed:
        # Once per change: whether the connector can also look for peers in Tailscale.
        log("INFO", "peer connect: Tailscale "
                    + (f"{diag.get('reason') or 'running'}, peers are also looked up by name there"
                       if status is not None else f"not used: {diag.get('reason') or 'not available'}"))
    return status


def _peer_connect_candidates(peer):
    """Addresses to try for one peer, in order; the Tailscale one only after the others."""
    entry = (str(peer.get("host") or "").strip(), int(peer.get("port", 45781) or 45781))

    def tagged(row):
        if (row["host"].lower(), row["port"]) != (entry[0].lower(), entry[1]):
            row["entry"] = entry
        return row

    rows = peer_reach.candidate_addresses(peer)
    for row in rows:
        yield tagged(row)
    status = _tailscale_status_cached()
    if status is None:
        return
    known = {(r["host"].lower(), r["port"]) for r in rows}
    for row in peer_reach.candidate_addresses(peer, status):
        if (row["host"].lower(), row["port"]) not in known:
            yield tagged(row)


# Own address a connection to a host worked from, in memory only; covers
# peers without a stored ``route`` (typed-in address). _peer_bind_order.
_source_hints = {}
_source_hints_lock = threading.Lock()
# Ways whose running link broke: the connector tries the other way first.
_way_trouble = peer_route.WayTrouble()
# Sockets of links that ended by a fault (write failed, reset), not a clean close.
_link_faults = {}
_link_faults_lock = threading.Lock()
# Forwarding that a broken link ended: offered again once the PC is back.
_control_lost = {}
CONTROL_OFFER_SECONDS = 600.0


def _note_link_fault(conn, reason):
    with _link_faults_lock:
        _link_faults[id(conn)] = str(reason)[:200]


def _take_link_fault(conn):
    with _link_faults_lock:
        return _link_faults.pop(id(conn), "")


def _note_control_lost(identity, label, reason):
    """Forwarding ended because the link failed: say so, offer it again on reconnect."""
    with _link_faults_lock:
        _control_lost[identity] = {"label": label, "at": time.monotonic(), "reason": reason}
    notify_user(f"FlowShift: control of {label} ended",
                "The connection broke, all keys were released. FlowShift connects again by "
                "itself, over another network adapter if needed.", key=f"control-lost-{identity}",
                interval=30.0)


def _offer_control_again(identity, aliases, label, way):
    """The PC whose control a broken link ended is connected again: offer it (no auto-switch)."""
    keys = {identity} | set(aliases or ())
    with _link_faults_lock:
        hit = next((k for k in keys if k in _control_lost), None)
        lost = _control_lost.pop(hit, None) if hit else None
    if not lost or time.monotonic() - lost["at"] > CONTROL_OFFER_SECONDS:
        return False
    over = f" over {way}" if way else ""
    log("INFO", f"control of {label} can be taken again: connected{over} "
                f"{time.monotonic() - lost['at']:.0f} s after the link broke ({lost['reason']})")
    notify_user(f"FlowShift: {label} connected again",
                f"Connected again{over}. Move the mouse to the screen edge or press the "
                "hotkey to control it again.", key=f"control-back-{identity}", interval=30.0)
    return True


def _note_source_hint(row):
    if row.get("bind"):
        with _source_hints_lock:
            _source_hints[row["host"].lower()] = row["bind"]


def _open_peer_socket(host, port, timeout, bind=""):
    """TCP connection to ``host``:``port``, from the own address ``bind`` when given."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.settimeout(timeout)
        if bind:
            # Windows sends from the adapter that owns the bound address.
            s.bind((bind, 0))
        s.connect((host, port))
    except Exception:
        _safe_close(s)
        raise
    return s


def _route_adapters():
    """Own IPv4 adapters for choosing the way to a peer (cached by get_local_ipv4_networks)."""
    try:
        return peer_route.own_adapters(get_local_ipv4_networks())
    except Exception:
        return []


def note_scan_answers(found):
    """The Web API hands every scan result here: own address per found PC."""
    _scan_answers.note(found)


def _peer_scan_answer(peer):
    """Newest search answer of ``peer``: own store (``answered_on``) or the
    one of the blocked-connection text (``peer_discovery.SCAN_ANSWERS``)."""
    if not isinstance(peer, dict):
        return None
    hits = [_scan_answers.lookup(peer.get("device_id"), peer.get("host")),
            pdisc.SCAN_ANSWERS.lookup(host=peer.get("host"), device_id=peer.get("device_id"))]
    hits = [h for h in hits if h]
    return max(hits, key=lambda h: h.get("at", 0)) if hits else None


def _peer_bind_order(peer, host, adapters, first=""):
    """Own addresses to dial ``host`` of ``peer`` from (``""`` = Windows chooses).

    ``first`` (the local address of a running link to that PC), then the
    newer of the way that worked last and the adapter the search answer came
    in on, then the older one, then the other adapters into that network.
    Rebuilt for every connection, so a way this PC no longer has is skipped.
    """
    way = peer_route.remembered_way(peer) if isinstance(peer, dict) else None
    answer = _peer_scan_answer(peer)
    remembered = [way["local_address"]] if way and way["local_address"] else []
    searched = []
    if answer:
        searched = [answer.get("local_address")] + [a.get("address") for a in answer.get("answered_on") or ()]
    if answer and way and answer.get("at", 0) > way.get("at", 0):
        preferred = searched + remembered
    else:
        preferred = remembered + searched
    with _source_hints_lock:
        hint = _source_hints.get(str(host).lower(), "")
    return peer_route.bind_order(host, adapters, preferred + [hint], first=first)


def _peer_connect_ways(peer, adapters):
    """Every candidate address once per own address to bind it to (``row["bind"]``, ``row["way"]``).

    A way whose running link just broke goes last (``_way_trouble``).
    """
    token = peer_token(peer) if isinstance(peer, dict) else ""
    for row in _peer_connect_candidates(peer):
        for bind in _way_trouble.demote(token, _peer_bind_order(peer, row["host"], adapters)):
            item = dict(row)
            if bind:
                item["bind"] = bind
                item["way"] = peer_route.adapter_label(bind, adapters)
            yield item


def _dial_peer(peer, host, port, timeout, first=""):
    """TCP connection to ``host`` over the way of the peer (bound socket), trying each way.

    Used by ping, the update from a connected PC and the clipboard data
    channel, so they take the same adapter as the link (Viktor 28.11.).
    Returns ``(sock, bind, tried)``; raises the last error with ``tried``
    (``{"host", "port", "bind", "way", "reason"}``) on ``exc.peer_tried``.
    """
    adapters = _route_adapters()
    tried = []
    last = None
    for bind in _peer_bind_order(peer, host, adapters, first=first):
        try:
            sock = _open_peer_socket(host, port, timeout, bind)
            if bind:
                _note_source_hint({"host": host, "bind": bind})
            return sock, bind, tried
        except Exception as e:
            last = e
            tried.append({"host": host, "port": port, "via": peer_reach.classify_via(host),
                          "bind": bind, "way": peer_route.adapter_label(bind, adapters) if bind else "",
                          "reason": peer_reach.reason_code(e)})
    if last is None:
        last = OSError(f"no way to {host}")
    try:
        last.peer_tried = tried
    except Exception:
        pass
    raise last


def _link_local_address(identity):
    """Own address of the running link to ``identity`` (``""`` without a link)."""
    try:
        slot = _slot_for_send(find_link_by_identity(identity))
        conn = slot.get("conn") if isinstance(slot, dict) else None
        address = conn.getsockname()[0] if conn is not None else ""
        return address if address and address != "0.0.0.0" else ""
    except Exception:
        return ""


def _remember_peer_address(token, row):
    """Store the address and own adapter a connection worked over in the peer entry (saved on change)."""
    try:
        with istate.lock:
            for peer in istate.config.get("peers", []) or []:
                if isinstance(peer, dict) and peer_identity(peer) == token:
                    changed = peer_reach.remember_address(peer, row["host"], row["port"],
                                                          row.get("via"))
                    way_changed = peer_route.remember_way(peer, row.get("bind") or "",
                                                          row.get("way") or "", row["host"],
                                                          row["port"])
                    break
            else:
                return False
            if changed or way_changed:
                save_config(istate.config)
        if changed:
            log("INFO", f"peer {token}: address {row['host']}:{row['port']} "
                        f"({peer_reach.via_label(row.get('via') or peer_reach.classify_via(row['host']))}) "
                        "remembered for the next connection")
        if way_changed and row.get("bind"):
            log("INFO", f"peer {token}: way over {row.get('way') or row['bind']} remembered, "
                        "checked again on every connection")
        return changed or way_changed
    except Exception as e:
        log("WARN", f"peer address {row.get('host')} not stored: {e!r}")
        return False


def _connect_peer_address(token, name, row, stop_event):
    """One outbound try to one address; runs the link until it ends.

    Returns ``None`` when it did not connect, else the row of the way used
    with ``fault`` (why the link ended by a fault, ``""`` for a clean end).
    """
    host, port = row["host"], row["port"]
    s = None
    try:
        # Out of the adapter the search answer came in on (or the one that
        # worked last), not the one Windows prefers (BOOK-Viktor 28.11.).
        s = _open_peer_socket(host, port, 3.0, row.get("bind") or "")
        _set_tcp_nodelay(s)
    except Exception as e:
        # First failure of a streak and a summary every few minutes, not one
        # line per attempt (BOOK-Viktor: 7597 equal lines in one night).
        for level, text in _peer_reach.attempt_failed(token, name, row, e):
            log(level, text)
        if s is not None:
            _safe_close(s)
        return None
    if not row.get("bind"):
        # Windows chose the adapter: name it on the Peers page and try it first next time.
        try:
            local = s.getsockname()[0]
            if local and local != "0.0.0.0":
                row = dict(row, bind=local, way=peer_route.adapter_label(local, _route_adapters()))
        except Exception:
            pass
    try:
        for level, text in _peer_reach.connected(token, name, row):
            log(level, text)
        _note_source_hint(row)
        _remember_peer_address(token, row)
        web_api.publish_event({"type": "status_update"})
        peer_handler(s, (host, port), False, dial_host=host, dial_port=port,
                     stop_event=stop_event, entry_address=row.get("entry"))
    except Exception as e:
        log("DEBUG", f"outbound link to {name} {host}:{port} ended: {e!r}")
    finally:
        _safe_close(s)
        _peer_reach.disconnected(token)
    return dict(row, fault=_take_link_fault(s))


def _peer_way_view(identity, peer, connected):
    """``{"local_address", "adapter", "remembered"}`` for the Peers page (never raises)."""
    try:
        adapters = _route_adapters()
        local = _link_local_address(identity) if connected else ""
        way = peer_route.remembered_way(peer)
        return {"local_address": local,
                "adapter": peer_route.adapter_label(local, adapters) if local else "",
                "remembered": way}
    except Exception:
        return None


def peer_reach_snapshot(token):
    """Last working address and why the peer is not connected now (Peers page)."""
    snap = _peer_reach.snapshot(token)
    snap["text"] = _peer_reach.sentence(token)
    peer = find_config_peer_by_token(token) or {}
    answered = pdisc.SCAN_ANSWERS.lookup(host=peer.get("host"), device_id=peer.get("device_id"))
    if answered:
        snap["search"] = answered
        failure = snap.get("failure") or {}
        blocked = pdisc.reach_blocked_text(failure.get("tried"), peer.get("name") or answered.get("name"),
                                           answered.get("host") or peer.get("host"),
                                           peer.get("port") or answered.get("port"), answered)
        if blocked:
            # Search answered, connection gets no answer: not "the PC is off".
            snap["text"] = (f"Not connected since "
                            f"{time.strftime('%H:%M:%S', time.localtime(snap.get('failing_since') or failure.get('at') or time.time()))}: "
                            f"{blocked}")
            snap["blocked"] = True
    return snap


def connect_one(token, stop_event):
    """Outbound connector for one peer token.

    The current host/port are re-read from the config on every loop iteration
    (so a same-identity address edit is picked up), and ``stop_event`` lets the
    connector manager tear this connector down when the address changed or the
    peer was removed.
    """
    peer = find_config_peer_by_token(token)
    name = peer.get("name", peer.get("host", "peer")) if peer else token
    log("INFO", f"connector thread started for {name} ({token})")
    while not _shutdown_event.is_set() and not stop_event.is_set():
        peer = find_config_peer_by_token(token)
        if not peer:
            log("INFO", f"connector exiting for {name} because peer was removed")
            _peer_reach.forget(token)
            return
        name = peer.get("name", peer.get("host", "peer"))
        # Every known address of this PC in turn (last working, typed in,
        # remembered, Tailscale device of the same name), each from every own
        # adapter into its network (the way that worked or the search answer
        # came in on first, peer_route); one try each.
        tried = []
        adapters = _route_adapters()
        backoff = 5.0
        for row in _peer_connect_ways(peer, adapters):
            if _shutdown_event.is_set() or stop_event.is_set():
                break
            tried.append(row)
            used = _connect_peer_address(token, name, row, stop_event)
            if used is not None:
                tried = []
                if used.get("fault") and not (_shutdown_event.is_set() or stop_event.is_set()):
                    # The running link broke on this way: at once again, the
                    # other way first (Viktor 29.11.: no click needed).
                    _way_trouble.note(token, used.get("bind") or "")
                    log("INFO", f"link to {name} over {used.get('way') or used.get('bind') or 'the automatic way'} "
                                f"broke ({used['fault']}); connecting again, the other ways first")
                    backoff = 0.5
                break
        if tried:
            answer = _peer_scan_answer(peer)
            port = int(peer.get("port", 45781) or 45781)
            _peer_reach.round_failed(token, name, tried, text=lambda parts: peer_route.failure_text(
                parts, adapters, answer, port))
        # Backoff, but stay responsive to shutdown and stop.
        end = time.monotonic() + backoff
        while time.monotonic() < end:
            if _shutdown_event.is_set() or stop_event.is_set():
                break
            time.sleep(0.2)
    log("DEBUG", f"connector thread ended for {name} ({token})")


def connect_to_peers():
    log("INFO", "peer connector manager started")
    while not _shutdown_event.is_set():
        reload_config_if_changed()
        peers = list(istate.config.get("peers", []))
        with _connector_lock:
            # Desired token -> (host, port) from the live config.
            desired = {}
            for peer in peers:
                if not peer_token_active(peer):
                    continue
                try:
                    port = int(peer.get("port", 45781) or 45781)
                except (TypeError, ValueError):
                    port = 45781
                desired[peer_token(peer)] = (peer.get("host"), port)

            # Current running connectors -> their (host, port).
            current = {tok: (info["host"], info["port"])
                       for tok, info in _connector_threads.items()}

            to_stop, to_start = diff_connectors(current, desired)

            # Stop connectors that are gone or whose address changed.
            for token in to_stop:
                info = _connector_threads.pop(token, None)
                if info is not None:
                    info["stop"].set()
                    old = f"{info['host']}:{info['port']}"
                    if token in desired:
                        new = f"{desired[token][0]}:{desired[token][1]}"
                        log("INFO", f"peer {token} address changed {old} -> {new}, restarting connector")
                    else:
                        log("INFO", f"peer {token} removed, stopping connector ({old})")

            # (Re)start connectors that are new, changed, or died.
            for token in set(to_start) | set(desired):
                info = _connector_threads.get(token)
                if info is not None and info["thread"].is_alive():
                    continue
                host, port = desired[token]
                stop_event = threading.Event()
                thread = threading.Thread(target=connect_one, args=(token, stop_event), daemon=True)
                _connector_threads[token] = {"thread": thread, "host": host,
                                             "port": port, "stop": stop_event}
                log("INFO", f"starting connector thread for {token} -> {host}:{port}")
                thread.start()
        _connector_wakeup.wait(2)
        _connector_wakeup.clear()
        if _shutdown_event.is_set():
            break


def ping_peer(peer_ref, quiet=False):
    """``quiet``: a background check (``_verify_address_entries``) logs a
    failure as INFO instead of ERROR."""
    reload_config_if_changed()
    peer = find_config_peer(peer_ref)
    if not peer:
        raise ValueError(f"unknown peer: {peer_ref}")
    if is_self_peer(peer):
        raise ValueError("peer points to the local device")

    host = peer.get("host")
    port = int(peer.get("port", 45781))
    local_name = (istate.config.get("device_name", "") or os.environ.get("COMPUTERNAME", "")).strip() or "Unbekannt"
    local_device_id = istate.config.get("device_id", "")
    local_screen = get_virtual_screen_spec()

    log("INFO", f"ping start {local_name} -> {peer.get('name', host)} {host}:{port}")
    sock = None
    started = time.monotonic()
    bind = ""
    try:
        # Same way as the link: the adapter the search answer came in on or
        # that worked last first, then the other adapters (Viktor 28.11.).
        sock, bind, _tried = _dial_peer(peer, host, port, 4.0, first=_link_local_address(peer_identity(peer)))
        if not bind:
            try:
                bind = sock.getsockname()[0]
            except Exception:
                bind = ""
        way = peer_route.adapter_label(bind, _route_adapters()) if bind else ""
        log("DEBUG", f"ping tcp connect ok -> {peer.get('name', host)} {host}:{port}"
                     + (f" over {way}" if way else ""))
        send_msg(sock, build_local_hello("ping"))
        log("DEBUG", f"ping sent -> {peer.get('name', host)} {host}:{port} screen={format_screen_spec(local_screen)}")
        reply = recv_msg(sock)
        if reply.get("type") != "pong":
            log("WARN", f"ping unexpected reply from {peer.get('name', host)} {host}:{port}: {reply.get('type', '?')}")
            raise ValueError(f"unexpected reply: {reply.get('type', '?')}")

        rtt_ms = round((time.monotonic() - started) * 1000)
        remote_name = reply.get("display_name", peer.get("name", host))
        remote_id = reply.get("device_id", "") or ""
        log("INFO", f"pong received from {remote_name} {host}:{port} device_id={remote_id or '-'} rtt_ms={rtt_ms}")
        if not peer.get("device_id"):
            _learn_peer_device(host, port, remote_id, remote_name, reply.get("screen"))
        _learn_peer_device_id(host, {port}, remote_id, remote_name)
        return {
            "peer": peer.get("name", host),
            "host": host,
            "port": port,
            "rtt_ms": rtt_ms,
            "reply": reply,
            # Own adapter the ping went out of (Peers page: "over WLAN (192.168.8.127)").
            "local_address": bind,
            "adapter": way,
        }
    except Exception as e:
        tried = getattr(e, "peer_tried", None) or []
        log("INFO" if quiet else "ERROR", f"ping failed -> {peer.get('name', host)} {host}:{port}: {e}"
                     + (f" (tried over {len(tried)} adapter(s))" if len(tried) > 1 else ""))
        try:
            # The Web API names the likely cause (peer_discovery.ping_failure_hint);
            # with a search answer or several adapters per adapter and without a
            # firewall guess unless no adapter got any answer (peer_route).
            e.ping_target = (host, port)
            # Answered the network search lately: the hint says "blocked", not "off".
            e.ping_answered = pdisc.SCAN_ANSWERS.lookup(host=host, device_id=peer.get("device_id"))
            answer = _peer_scan_answer(peer)
            if tried and (len(tried) > 1 or answer or any(t.get("bind") for t in tried)):
                e.ping_hint = (f"No connection to {host} on port {port}: "
                               + peer_route.failure_text(tried, _route_adapters(), answer, port))
        except Exception:
            pass
        raise
    finally:
        try:
            if sock is not None:
                sock.close()
        except Exception:
            pass


def _forward_send_event(ev, identity, label):
    """Send one event to the active peer; deactivate (fail-safe) on failure.

    Returns True on success, False if forwarding was deactivated.
    """
    link = find_link_by_identity(identity)
    slot = _slot_for_send(link)
    if not slot:
        log("WARN", f"no connection for active peer {label}; deactivating forwarding (fail-safe)")
        deactivate_forward("peer-not-connected")
        _note_control_lost(identity, label, "peer-not-connected")
        return False
    if _send_events_via_slot(slot, [ev]):
        istate.sent_tracker.apply(ev)
        pipe_inc("events_forwarded")
        if ev.get("type") == "mousemove":
            # The pointer over there is driven from here (edge_enter from it = home).
            _input_times["forwarded_move"] = time.monotonic()
        return True
    log("WARN", f"forward send failed -> {label}; deactivating forwarding (fail-safe)")
    pipe_inc("events_send_failed")
    deactivate_forward("send-failed")
    _note_control_lost(identity, label, "send-failed")
    return False


def forward_loop():
    """Coalescing sender thread.

    The hooks never touch the network; they only enqueue events here. Mouse-move
    events are accumulated and flushed at a fixed interval (coalescing) so a flood
    of tiny hardware deltas becomes a small number of network sends + SendInput
    calls -> much smoother remote motion. Keyboard, mouse buttons and wheel are
    sent immediately and in order; a pending movement is always flushed BEFORE
    such an event so clicks land at the correct position. No key/click is ever
    coalesced or dropped.
    """
    coalescer = None
    flush_interval = DEFAULT_MOUSE_SETTINGS["flush_interval_ms"] / 1000.0
    max_batch = DEFAULT_MOUSE_SETTINGS["max_batch_ms"] / 1000.0
    first_accum = None

    def flush_move(identity, label):
        nonlocal first_accum
        if coalescer is None or not coalescer.pending:
            return True
        d = coalescer.flush()
        first_accum = None
        if d is None:
            return True
        ok = _forward_send_event(
            {"type": "mousemove", "mode": "relative", "dx": d[0], "dy": d[1]},
            identity, label)
        if ok:
            _sent_moves.add(d[0], d[1])
            log_rate_limited("fwd-move", "DEBUG",
                             f"forward mousemove dx={d[0]} dy={d[1]} -> {label}", interval=0.5)
        return ok

    while not _shutdown_event.is_set():
        with istate.lock:
            identity = istate.active_peer
            active = istate.active
            label = istate.active_peer_label
            cfg = istate.config

        if not active or not identity:
            # Not forwarding: drop any queued events and reset the coalescer so no
            # stale movement is replayed when forwarding is re-activated.
            try:
                while True:
                    istate.event_queue.get_nowait()
            except queue.Empty:
                pass
            coalescer = None
            first_accum = None
            time.sleep(0.02)
            continue

        if coalescer is None:
            s = mouse_settings(cfg)
            with istate.lock:
                if istate.active_mouse:
                    s = dict(istate.active_mouse)   # per-profile mouse settings
            coalescer = MouseCoalescer(s["sensitivity"], s["accumulate_subpixel"])
            flush_interval = s["flush_interval_ms"] / 1000.0
            max_batch = s["max_batch_ms"] / 1000.0
            first_accum = None

        try:
            ev = istate.event_queue.get(timeout=flush_interval)
        except queue.Empty:
            ev = None

        now = time.monotonic()

        if ev is not None:
            etype = ev.get("type")
            is_rel_move = (etype == "mousemove" and
                           (ev.get("mode") == "relative" or "dx" in ev or "dy" in ev))
            if is_rel_move:
                coalescer.add(int(ev.get("dx", 0)), int(ev.get("dy", 0)))
                if first_accum is None:
                    first_accum = now
            else:
                # Flush pending movement first (ordering), then send immediately.
                if not flush_move(identity, label):
                    continue
                if _forward_send_event(ev, identity, label):
                    log_rate_limited("fwd-ok", "DEBUG",
                                     f"forward {etype} -> {label}", interval=0.5)
                continue

        # Time-based flush: bound movement latency to flush_interval (and never
        # exceed max_batch even under a continuous event flood).
        if coalescer.pending and first_accum is not None:
            elapsed = now - first_accum
            if elapsed >= flush_interval or elapsed >= max_batch:
                flush_move(identity, label)


def _menu_summary():
    return ["keyboard", "mouse move", "mouse buttons", "mouse wheel"]


def resolve_peer_connection(peer_ref):
    """Resolve a config peer reference (identity/name/host/device_id) to a link.

    Returns (display_name, link) or (None, None).
    """
    if not peer_ref:
        return None, None

    # Direct identity match first.
    link = find_link_by_identity(peer_ref)
    if isinstance(link, dict):
        return link.get("display_name"), link

    # Otherwise map a config peer reference onto a live link via its identity.
    with istate.lock:
        cfg_peer = next(
            (
                p
                for p in istate.config.get("peers", [])
                if peer_identity(p) == peer_ref
                or p.get("name") == peer_ref
                or p.get("host") == peer_ref
                or p.get("device_id") == peer_ref
            ),
            None,
        )
    if not cfg_peer or is_local_host(cfg_peer.get("host", "")):
        return None, None
    link = find_link_by_identity(peer_identity(cfg_peer))
    if isinstance(link, dict):
        return link.get("display_name"), link
    return None, None


def _slot_display_name(slot, fallback="-"):
    if not isinstance(slot, dict):
        return fallback
    return (slot.get("display_name") or slot.get("host") or fallback).strip() or fallback


def build_connection_summary(preferred_peer=None):
    local_name = (istate.config.get("device_name", "") or os.environ.get("COMPUTERNAME", "")).strip() or "Unbekannt"

    peer_ref = preferred_peer or istate.active_peer
    peer_label = istate.active_peer_label
    peer_info = None
    if peer_ref:
        name, peer_info = resolve_peer_connection(peer_ref)
        if name:
            peer_label = name

    if peer_info is None:
        for link in istate.peers.values():
            if isinstance(link, dict):
                peer_label = link.get("display_name")
                peer_info = link
                break

    if isinstance(peer_info, dict):
        inbound = peer_info.get("inbound")
        outbound = peer_info.get("outbound")
        if istate.active and outbound:
            remote = _slot_display_name(outbound)
            return {"label": f"{local_name} -> {remote}", "role": "Quelle", "peer": remote, "connected": True}
        if inbound:
            remote = _slot_display_name(inbound)
            return {"label": f"{remote} -> {local_name}", "role": "Ziel", "peer": remote, "connected": True}
        if outbound:
            remote = _slot_display_name(outbound)
            return {"label": f"{local_name} -> {remote}", "role": "Quelle", "peer": remote, "connected": True}

    if istate.active and peer_label:
        return {"label": f"{local_name} -> {peer_label}", "role": "Quelle", "peer": peer_label, "connected": False}

    return {"label": "-", "role": "-", "peer": "-", "connected": False}


def build_status_snapshot():
    manager = _update_manager
    update_snapshot = (manager.snapshot() if manager is not None else {
        "state": "uninitialized",
        "current_version": version.APP_VERSION,
        "development_mode": is_development_mode(_update_runtime_root()),
        "can_install": False,
    })
    install_safety_full = _runtime_install_safety()
    install_safety = {
        "safe": install_safety_full["safe"],
        "reason": install_safety_full["reason"],
        "blockers": install_safety_full["blockers"],
    }
    maintenance = update_maintenance_snapshot()
    with istate.lock:
        summary = build_connection_summary()
        peers_cfg = [normalize_peer(p) for p in list(istate.config.get("peers", []))]
        local_device = (istate.config.get("device_name", "") or
                        os.environ.get("COMPUTERNAME", "")).strip() or "Unbekannt"
        layout, layout_warnings = normalize_display_layout(istate.config.get("display_layout"), peers_cfg)
        own_edges = eh.wire_edges(layout, peers_cfg)
        own_device_id = str(istate.config.get("device_id", "")).strip().lower()
        peer_rows = []
        for p in peers_cfg:
            ident = peer_identity(p)
            _, conn = resolve_peer_connection(ident)
            inbound = conn.get("inbound") if isinstance(conn, dict) else None
            outbound = conn.get("outbound") if isinstance(conn, dict) else None
            selected_slot = outbound or inbound
            connected = bool(inbound or outbound)
            remote_fwd = conn.get("remote_forwarding_active", False) if isinstance(conn, dict) else False
            remote_fwd_src = conn.get("remote_forwarding_source", "") if isinstance(conn, dict) else ""
            # Direction label: only show when forwarding is actually active.
            if istate.active and istate.active_peer == ident:
                link_label = f"{local_device} \u2192 {p['name']}"
                direction = "Quelle"
            elif remote_fwd and remote_fwd_src:
                link_label = f"{remote_fwd_src} \u2192 {local_device}"
                direction = "Ziel"
            elif connected:
                link_label = ""
                direction = ""
            else:
                link_label = ""
                direction = ""
            peer_rows.append({
                "name": p.get("name", p.get("display_name", "")),
                "display_name": p.get("display_name", p.get("name", "")),
                "host": p.get("host", ""),
                "port": p.get("port", 45781),
                "identity": ident,
                "device_id": p.get("device_id", ""),
                "selected": ident == istate.active_peer,
                "connected": connected,
                "connected_in": bool(inbound),
                "connected_out": bool(outbound),
                "direction": direction,
                "link_label": link_label,
                "peer_label": p["name"],
                "remote_forwarding_active": remote_fwd,
                "remote_forwarding_source": remote_fwd_src,
                # That PC's arrangement does not mirror this one (hint with
                # "Mirror arrangement"), None when mirrored or unknown.
                "arrangement": _arrangement_view(p, conn, own_edges, own_device_id, local_device),
                "remote_os": conn.get("os") if isinstance(conn, dict) else None,
                "remote_version": conn.get("version", {}).get("app_version", "") if isinstance(conn, dict) else None,
                "link_mode": conn.get("link_mode") if isinstance(conn, dict) and connected else None,
                # Update of this peer from this PC: older version, transfer %,
                # installing, restarting, back with version Y, or failed.
                "update": _peer_update_monitor.view(ident) if _peer_update_monitor is not None else None,
                # That PC's own update state (version, channel, last check and
                # problem) as it reported it, or why it reports none.
                "update_diagnosis": _remote_update_diagnoses.view(
                    ident, conn.get("version", {}).get("app_version", "") if isinstance(conn, dict) else None,
                    connected),
                "capabilities": selected_slot.get("capabilities") if selected_slot else None,
                # Remote preview of that PC: sends its picture, too old, or off there.
                "remote_preview": (_peer_preview_view(selected_slot.get("capabilities"))
                                   if selected_slot else None),
                "clipboard_transfer_strategy": selected_slot.get("clipboard_transfer_strategy") if selected_slot else None,
                # Last working address and why it is not connected now (Peers page).
                "reach": peer_reach_snapshot(ident),
                "addresses": peer_reach.known_addresses(p),
                # Own adapter of the running link, and the way remembered for the next one.
                "way": _peer_way_view(ident, p, connected),
                "connected_at": conn.get("connected_at") if isinstance(conn, dict) else None,
                "last_seen": conn.get("last_seen") if isinstance(conn, dict) else None,
                "remote": [
                    (outbound or inbound)["host"],
                    (outbound or inbound)["port"],
                ] if (inbound or outbound) else None,
            })
        capture = istate.config.get("capture_region")
        if capture:
            capture = {
                "x": capture["x"],
                "y": capture["y"],
                "width": capture["width"],
                "height": capture["height"],
            }
        # Any live peer connection (network-level), independent of forwarding.
        any_connected = any(r["connected"] for r in peer_rows)
        network_peer = next((r["peer_label"] for r in peer_rows if r["connected"]), "-")
        workers = worker_health()
        down = critical_workers_down()
        sess = session_info()
        return {
            "device_name": istate.config.get("device_name", ""),
            "device_id": istate.config.get("device_id", ""),
            "device": {
                "identity": canonical_peer_identity(istate.config),
                "device_id": istate.config.get("device_id", ""),
                "display_name": istate.config.get("device_name", ""),
            },
            "os": _backend.os_name,
            "capabilities": _backend.get_capabilities(),
            "app_version": _local_version["app_version"],
            "git_commit": _local_version["git_commit"],
            "git_branch": _local_version["git_branch"],
            "protocol_version": _local_version["protocol_version"],
            "runtime_started_at": _runtime_started_at,
            "running": not _shutdown_event.is_set(),
            "shutting_down": _shutdown_requested,
            "enabled": istate.enabled,
            "active": istate.active,
            "active_peer": istate.active_peer_label,
            "active_peer_identity": istate.active_peer,
            "hook_running": _hook_mgr.running,
            "mode": "forwarding" if istate.active else ("paused" if not istate.enabled else "standby"),
            # Worker health + runtime health (a dead critical worker is an error).
            "workers": workers,
            "critical_workers_down": down,
            "runtime_healthy": (len(down) == 0),
            "update": update_snapshot,
            "update_install_safety": install_safety,
            "update_maintenance": maintenance,
            # Event pipeline diagnostics (where do events get stuck?).
            "pipeline": pipeline_snapshot(),
            # Session context: Session 0 (service) cannot do interactive input.
            "session": sess,
            # Clearly SEPARATED state: network vs forwarding vs capture.
            "network_connected": any_connected,
            "network_peer": network_peer,
            "forwarding_active": istate.active,
            "forwarding_target": istate.active_peer_label if istate.active else None,
            "interaction_target": current_interaction_target(),
            # Remote screen preview: state, reason in words, pictures received/sent.
            **preview_status_snapshot(),
            "overlay": overlay_status_snapshot(),
            # Overlay hotkey registration (busy combinations, alternatives).
            "overlay_hotkeys": hotkey_status_snapshot(),
            "webgui": _webgui_health_snapshot(),
            "clipboard_capture": clipboard_capture_snapshot(),
            # History sync on connect: running, paused why, items/bytes still pending.
            "clipboard_history_sync": _clip_mgr.history_sync_snapshot(),
            "capture_active": bool(istate.active and _hook_mgr.running),
            "connection_label": summary["label"],
            "connection_role": summary["role"],
            "connection_peer": summary["peer"],
            "connection_active": summary["connected"],
            "capture_region": capture,
            "forwarding": _menu_summary(),
            "peers": peer_rows,
            "edge_switching": {
                "enabled": bool(layout.get("enabled", True)),
                "layout": layout,
                "active_session": edge_session_to_dict(istate.edge_session),
                "warnings": layout_warnings,
                # Last switch the other PC refused (Dashboard hint), None after a success.
                "last_rejection": edge_rejection_snapshot(),
                # Last switch that was triggered but dropped (shown as a notice).
                "last_failure": _edge_failure_snapshot(),
                # Edges held back after a return until the mouse left them once.
                "held_edges": _edge_rearm.held_edges(),
                # Peers whose arrangement does not mirror this PC's.
                "arrangement_mismatches": [row["arrangement"] for row in peer_rows
                                           if row.get("arrangement")],
            },
            "hotkeys": [
                dict({
                    "label": hk.label,
                    "display": it.display(hk.trigger()),
                    "action": hk.action,
                    "valid": rm.hotkey_is_valid(istate.config, {"action": hk.action}),
                    "mouse": hk.mouse,
                }, **_peer_hotkey_state.get(i, {"active": None, "error": None}))
                for i, hk in enumerate(istate.hotkeys)
            ],
            "display_layout": layout,
        }


def apply_profile(name, activate=True):
    if not activate:
        return deactivate_forward("control")
    peers = istate.config.get("peers", [])
    match = next(
        (p for p in peers
         if p.get("name") == name or p.get("host") == name
         or p.get("device_id") == name or peer_identity(p) == name),
        None,
    )
    if not match:
        log("WARN", f"unknown profile requested: {name}")
        return False, f"Unknown profile: {name}"
    if is_self_peer(match):
        return False, "peer points to the local device"
    return _activate_forward_peer(match, source="control")


def local_control_thread():
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        srv.bind((LOCAL_CTRL_HOST, LOCAL_CTRL_PORT))
        srv.listen(5)
        srv.settimeout(1.0)
        log("INFO", f"control socket started on {LOCAL_CTRL_HOST}:{LOCAL_CTRL_PORT}")
        while not _shutdown_event.is_set():
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            threading.Thread(target=local_control_handler, args=(conn,), daemon=True).start()
    except Exception:
        log("ERROR", f"control socket failed on {LOCAL_CTRL_HOST}:{LOCAL_CTRL_PORT}")
    finally:
        srv.close()


def local_control_handler(conn):
    try:
        req = recv_msg(conn)
        typ = req.get("type")
        if typ == "status":
            log_rate_limited("local-status", "DEBUG", "local control request: status", interval=2.0)
        else:
            log("DEBUG", f"local control request: {typ}")
        if typ == "status":
            reload_config_if_changed()
            send_msg(conn, {"type": "status", "status": build_status_snapshot()})
        elif typ == "diagnostics":
            reload_config_if_changed()
            runtime_state = {
                "status": build_status_snapshot(),
                "clipboard_progress": _clip_mgr.progress_snapshot(),
                "control_socket_reachable": True,
                "source": "runtime",
            }
            snapshot = diag.collect_environment_snapshot(config=istate.config, runtime_state=runtime_state)
            ok, problems = diag.diagnostics_ok(snapshot)
            send_msg(
                conn,
                {
                    "type": "diagnostics",
                    "ok": ok,
                    "diagnostics": snapshot,
                    "snapshot": snapshot,
                    "report": diag.format_diagnostics_report(snapshot),
                    "problems": problems,
                },
            )
        elif typ == "activate":
            reload_config_if_changed()
            ok, err = apply_profile(req.get("profile", ""), True)
            if ok:
                send_msg(conn, {"type": "ok", "status": build_status_snapshot()})
            else:
                send_msg(conn, {"type": "error", "error": err})
        elif typ == "deactivate":
            reload_config_if_changed()
            apply_profile("", False)
            send_msg(conn, {"type": "ok", "status": build_status_snapshot()})
        elif typ == "ping_peer":
            reload_config_if_changed()
            peer_ref = req.get("profile", "")
            log("INFO", f"local control request: ping_peer {peer_ref}")
            result = ping_peer(peer_ref)
            send_msg(conn, {"type": "ok", "ping": result})
        elif typ == "overlay_show":
            cursor = None
            if "x" in req or "y" in req:
                cursor = {"x": req.get("x"), "y": req.get("y")}
            result = request_overlay(
                req.get("mode", "clipboard"),
                interaction_target=current_interaction_target(),
                cursor_position=cursor,
                payload=req.get("payload", {}),
                wait=True,
            )
            status = overlay_status_snapshot()
            if isinstance(result, dict) and result.get("type") == "overlay_visible":
                send_msg(conn, {"type": "ok", "result": result, "status": status})
            else:
                reason = result.get("reason") if isinstance(result, dict) else None
                send_msg(conn, {"type": "error", "error": reason or "overlay unavailable",
                                "result": result, "status": status})
        elif typ == "overlay_hide":
            result = hide_overlay()
            status = overlay_status_snapshot()
            if isinstance(result, dict) and result.get("type") == "overlay_hidden":
                send_msg(conn, {"type": "ok", "result": result, "status": status})
            else:
                reason = result.get("reason") if isinstance(result, dict) else None
                send_msg(conn, {"type": "error", "error": reason or "overlay unavailable",
                                "result": result, "status": status})
        elif typ == "overlay_ping":
            result = ping_overlay()
            status = overlay_status_snapshot()
            if result is True:
                send_msg(conn, {"type": "ok", "result": True, "status": status})
            else:
                send_msg(conn, {"type": "error", "error": "overlay host unavailable",
                                "result": result, "status": status})
        elif typ == "shutdown":
            log("INFO", "local control request: shutdown")
            send_msg(conn, {"type": "ok"})
            threading.Thread(target=request_shutdown, args=("local-control",), daemon=True).start()
        elif typ == "toggle":
            reload_config_if_changed()
            with istate.lock:
                active = istate.active
            if active:
                apply_profile("", False)
            else:
                ok, err = apply_profile(req.get("profile", ""), True)
                if not ok:
                    send_msg(conn, {"type": "error", "error": err})
                    return
            send_msg(conn, {"type": "ok", "status": build_status_snapshot()})
        elif typ == "send_synthetic":
            # Live-test helper: push synthetic input into the forward pipeline so
            # it is really sent to the peer and injected there (proves forwarding,
            # not a remote file-write command). Requires forwarding to be active.
            events = req.get("events", [])
            with istate.lock:
                active = istate.active
            admitted = _begin_update_sensitive_work("synthetic_input")
            if not admitted:
                send_msg(conn, {"type": "error", "error": "update maintenance is active"})
            elif not active:
                send_msg(conn, {"type": "error", "error": "forwarding not active"})
            else:
                try:
                    for ev in events:
                        istate.event_queue.put_cleanup(ev)
                    log("INFO", f"live-test: queued {len(events)} synthetic event(s)")
                    send_msg(conn, {"type": "ok", "queued": len(events)})
                finally:
                    _end_update_sensitive_work("synthetic_input")
            if admitted and not active:
                _end_update_sensitive_work("synthetic_input")
        elif typ == "type_text":
            text = str(req.get("text", ""))
            with istate.lock:
                active = istate.active
            admitted = _begin_update_sensitive_work("synthetic_input")
            if not admitted:
                send_msg(conn, {"type": "error", "error": "update maintenance is active"})
            elif not active:
                send_msg(conn, {"type": "error", "error": "forwarding not active"})
            else:
                try:
                    istate.event_queue.put_cleanup({"type": "type_text", "text": text})
                    log("INFO", f"live-test: queued type_text len={len(text)}")
                    send_msg(conn, {"type": "ok", "queued": len(text)})
                finally:
                    _end_update_sensitive_work("synthetic_input")
            if admitted and not active:
                _end_update_sensitive_work("synthetic_input")
        elif typ == "clip_list":
            ident = req.get("profile", "")
            items = _clip_mgr.list_items(ident) if ident else []
            send_msg(conn, {"type": "ok", "items": items,
                            "total_size": _clip_mgr.store(ident).total_size() if ident else 0})
        elif typ == "clip_capture":
            # Manual add / test hook: capture a text into a peer's store.
            ident = req.get("profile", "")
            text = str(req.get("text", ""))
            it = _clip_mgr.capture_text(ident, text) if ident else None
            send_msg(conn, {"type": "ok", "item": it})
        elif typ == "clip_capture_files":
            ident = req.get("profile", "")
            paths = req.get("paths", [])
            it = _clip_mgr.capture_files(ident, paths) if ident and paths else None
            send_msg(conn, {"type": "ok", "item": it})
        elif typ == "clip_capture_image":
            ident = req.get("profile", "")
            b64 = req.get("bmp_b64", "")
            it = None
            if ident and b64:
                try:
                    it = _clip_mgr.capture_image(ident, base64.b64decode(b64))
                except Exception as e:
                    send_msg(conn, {"type": "error", "error": f"bad image: {e}"})
                    return
            send_msg(conn, {"type": "ok", "item": it})
        elif typ == "clip_capture_html":
            ident = req.get("profile", "")
            b64 = req.get("cf_html_b64", "")
            it = None
            if ident and b64:
                try:
                    it = _clip_mgr.capture_html(ident, base64.b64decode(b64))
                except Exception as e:
                    send_msg(conn, {"type": "error", "error": f"bad html: {e}"})
                    return
            send_msg(conn, {"type": "ok", "item": it})
        elif typ == "clip_thumbnail":
            ident = req.get("profile", "")
            item_id = req.get("item_id", "")
            max_px = int(req.get("max_px", 96) or 96)
            ppm = _clip_mgr.thumbnail_ppm(ident, item_id, max_px) if ident else None
            if ppm:
                send_msg(conn, {"type": "ok", "ppm_b64": base64.b64encode(ppm).decode("ascii")})
            else:
                send_msg(conn, {"type": "error", "error": "no thumbnail"})
        elif typ == "clip_preview_frames":
            ident = req.get("profile", "")
            item_id = req.get("item_id", "")
            max_px = int(req.get("max_px", 96) or 96)
            max_frames = int(req.get("max_frames", 60) or 60)
            pkg = _clip_mgr.preview_frames(ident, item_id, max_px=max_px, max_frames=max_frames) if ident else None
            frames = (pkg or {}).get("frames") or []
            if frames:
                send_msg(conn, {
                    "type": "ok",
                    "frames": [{"ppm_b64": base64.b64encode(fr["ppm"]).decode("ascii"),
                                "duration_ms": int(fr.get("duration_ms", 100) or 100)} for fr in frames],
                    "truncated": bool((pkg or {}).get("truncated")),
                })
            else:
                send_msg(conn, {"type": "error", "error": "no animated preview"})
        elif typ == "clip_get":
            ident = req.get("profile", "")
            item_id = req.get("item_id", "")
            kind = _clip_mgr.item_kind(ident, item_id) if ident else None
            if kind in (cbm.KIND_FILE, cbm.KIND_FILE_BATCH):
                dest_root = os.path.join(CLIPBOARD_ROOT, "temp", "incoming")
                result = _clip_mgr.materialize_files_result(ident, item_id, dest_root)
                paths = result.get("paths") if result.get("ok") else None
                if paths:
                    ok_set = _clip_mgr.perform_windows_write(
                        ident, item_id, {"files"}, "files", _clip_mgr.file_list_digest(paths),
                        lambda: clipboard_win.set_files(paths, return_sequence=True),
                        clipboard_win.get_sequence_number)
                    if not ok_set:
                        log("WARN", f"failed to set file clipboard for {item_id}")
                        send_msg(conn, {"type": "error", "error": "failed to set file clipboard"})
                    else:
                        send_msg(conn, {"type": "ok", "set": True, "kind": kind,
                                        "count": len(paths)})
                else:
                    send_msg(conn, {"type": "error",
                                    "error": result.get("error") or "file data not present (download/retry)"})
            elif kind in (cbm.KIND_IMAGE, cbm.KIND_GIF):
                data = _clip_mgr.store(ident).get_data(item_id) if ident else None
                if data is not None:
                    ok_set = _clip_mgr.perform_windows_write(
                        ident, item_id, {"image"}, "image", _clip_mgr.bytes_digest(data),
                        lambda: clipboard_win.set_image(data, return_sequence=True),
                        clipboard_win.get_sequence_number)
                    send_msg(conn, {"type": "ok", "set": bool(ok_set), "kind": kind})
                else:
                    send_msg(conn, {"type": "error", "error": "image not present (download/retry)"})
            elif kind == cbm.KIND_HTML:
                data = _clip_mgr.get_html(ident, item_id) if ident else None
                if data is not None:
                    item = _clip_mgr.store(ident).get_item(item_id) if ident else None
                    preview_text = (item.get("preview_text") if item else "") or ""
                    if not preview_text:
                        parsed = chtml.parse_cf_html(data)
                        if parsed:
                            preview_text = chtml.html_to_preview_text(
                                parsed.get("fragment") or parsed.get("html") or "",
                                cbm.PREVIEW_TEXT_MAX)
                    formats = {"html", "text"} if preview_text else {"html"}
                    ok_set = _clip_mgr.perform_windows_write(
                        ident, item_id, formats, "html", _clip_mgr.bytes_digest(data),
                        lambda: clipboard_win.set_html(
                            data, preview_text or None, return_sequence=True),
                        clipboard_win.get_sequence_number)
                    if not ok_set:
                        log("WARN", f"failed to set html clipboard for {item_id}")
                    send_msg(conn, {"type": "ok", "set": bool(ok_set), "kind": "html"})
                else:
                    send_msg(conn, {"type": "error", "error": "html not present (download/retry)"})
            else:
                text = _clip_mgr.get_text(ident, item_id) if ident else None
                if text is not None:
                    ok_set = _clip_mgr.perform_windows_write(
                        ident, item_id, {"text"}, "text", _clip_mgr.text_digest(text),
                        lambda: clipboard_win.set_text(text, return_sequence=True),
                        clipboard_win.get_sequence_number)
                    send_msg(conn, {"type": "ok", "set": bool(ok_set), "kind": "text"})
                else:
                    send_msg(conn, {"type": "error", "error": "no data (may need download)"})
        elif typ == "clip_delete":
            ident = req.get("profile", "")
            ok_del = _clip_mgr.delete_item(ident, req.get("item_id", "")) if ident else False
            send_msg(conn, {"type": "ok", "deleted": bool(ok_del)})
            web_api.publish_event({"type": "clipboard_update", "profiles": [ident]})
        elif typ == "clip_pin":
            ident = req.get("profile", "")
            ok_pin = _clip_mgr.set_pinned(ident, req.get("item_id", ""), bool(req.get("pinned", True))) if ident else False
            send_msg(conn, {"type": "ok", "pinned": bool(ok_pin)})
            web_api.publish_event({"type": "clipboard_update", "profiles": [ident]})
        elif typ == "clip_clear":
            ident = req.get("profile", "")
            if ident:
                _clip_mgr.clear(ident)
            send_msg(conn, {"type": "ok"})
            web_api.publish_event({"type": "clipboard_update", "profiles": [ident]})
        elif typ == "clip_request":
            ident = req.get("profile", "")
            ids = req.get("item_ids", [])
            if ident and ids:
                _clip_mgr.request_items(ident, ids, reason="manual_retry")
            send_msg(conn, {"type": "ok", "requested": len(ids)})
        elif typ == "clip_sync":
            ident = req.get("profile", "")
            if ident:
                _clip_mgr.send_manifest(ident)
            send_msg(conn, {"type": "ok"})
            web_api.publish_event({"type": "clipboard_update", "profiles": [ident]})
        elif typ == "clip_progress":
            send_msg(conn, {"type": "ok", "progress": _clip_mgr.progress_snapshot()})
        else:
            log("WARN", f"unknown local control command: {typ}")
            send_msg(conn, {"type": "error", "error": f"unknown command: {typ}"})
    except Exception as e:
        log("ERROR", f"local control error: {e}")
        try:
            send_msg(conn, {"type": "error", "error": str(e)})
        except Exception:
            pass
    finally:
        try:
            conn.close()
        except Exception:
            pass


def inject_loop():
    while not _shutdown_event.is_set():
        try:
            ev = istate.inject_queue.get(timeout=0.5)
        except queue.Empty:
            continue
        try:
            inject(ev)
            pipe_inc("events_injected")
        except Exception as e:
            pipe_inc("inject_failed")
            log("ERROR", f"inject failed in inject_loop: {e!r}")


_hwnd = None
_tray_nid = None
_orig_wndproc = None


def create_tray(hwnd):
    global _tray_nid
    nid = NOTIFYICONDATAW()
    nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
    nid.hwnd = hwnd
    nid.uID = 1
    nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
    nid.uCallbackMessage = WM_TRAYICON
    ico_path = os.path.join(BASE, "flowshift.ico")
    # Load small icon (16x16) for tray with LR_LOADFROMFILE
    hIcon = user32.LoadImageW(None, ico_path, 1, 16, 16, 0x00000010)
    if not hIcon:
        hIcon = user32.LoadImageW(None, ico_path, 1, 32, 32, 0x00000010)
    if not hIcon:
        hIcon = user32.LoadIconW(None, ctypes.c_void_p(0x7F00))
    nid.hIcon = hIcon
    nid.szTip = "FlowShift"
    shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))
    _tray_nid = nid
    update_tray()


def update_tray():
    global _tray_nid
    if _tray_nid is None:
        return
    with istate.lock:
        active = istate.active
        label = istate.active_peer_label
        local = (istate.config.get("device_name", "") or os.environ.get("COMPUTERNAME", "")).strip() or "FlowShift"
        first_peer = next(
            (v.get("display_name") or v.get("host", "") for v in istate.peers.values() if isinstance(v, dict)),
            None,
        )
    if active and label:
        tip = f"FlowShift | {local} \u2192 {label}"
    else:
        tip = "FlowShift"
    if not _hotkey_report.get("ok", True):
        tip += " | hotkey taken (see Web GUI)"
    _tray_nid.szTip = tip[:127]
    _tray_nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
    shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(_tray_nid))


def show_tray_notification(title, text):
    """Show a Windows tray balloon/toast with a warning icon (best effort)."""
    if _tray_nid is None or not text:
        log("WARN", f"tray notification not shown (no tray icon): {title}: {text}")
        return False
    _tray_nid.uFlags = NIF_INFO
    _tray_nid.szInfoTitle = str(title)[:63]
    _tray_nid.szInfo = str(text)[:255]
    _tray_nid.dwInfoFlags = NIIF_WARNING
    ok = bool(shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(_tray_nid)))
    if not ok:
        log("WARN", f"tray notification failed err={kernel32.GetLastError()}")
    _tray_nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
    return ok


def remove_tray():
    global _tray_nid
    if _tray_nid is not None:
        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(_tray_nid))
        _tray_nid = None


MF_SEPARATOR = 0x0800
MF_STRING = 0x0000
MF_ENABLED = 0x0000
TPM_RETURNCMD = 0x0100
TPM_LEFTALIGN = 0x0000
TPM_BOTTOMALIGN = 0x0020


class MENUITEMINFOW(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_uint),
        ("fMask", ctypes.c_uint),
        ("fType", ctypes.c_uint),
        ("fState", ctypes.c_uint),
        ("wID", ctypes.c_uint),
        ("hSubMenu", ctypes.c_void_p),
        ("hbmpChecked", ctypes.c_void_p),
        ("hbmpUnchecked", ctypes.c_void_p),
        ("dwItemData", ctypes.c_size_t),
        ("dwTypeData", ctypes.c_wchar_p),
        ("cch", ctypes.c_uint),
        ("hbmpItem", ctypes.c_void_p),
    ]

MIIM_STRING = 0x00000040
MIIM_ID = 0x00000002
MFT_STRING = 0
MFT_SEPARATOR = 0x0800


def tray_menu_items(autostart_enabled, web_url):
    """Entries of the tray menu as (id, text); (0, None) is a separator.

    Viktor 26.11.: no "Start forwarding" (forwarding starts at the screen edge,
    by hotkey or in the WebGUI) and no "Settings" (the legacy Tk window); all
    settings are in the WebGUI.
    """
    return [
        (ID_WEB_CLIPBOARD, "Clipboard"),
        (ID_WEB_GUI, f"Web GUI ({web_url})"),
        (ID_WEB_DIR, "Open FlowShift Directory"),
        (ID_DATA_DIR, "Open Data Directory"),
        (ID_STARTUP, f"{'v' if autostart_enabled else ' '} Auto-start with Windows"),
        (0, None),
        (ID_EXIT, "Exit"),
    ]


def program_dir():
    """Program folder (installed: C:/Program Files/FlowShift)."""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def data_dir():
    """Data folder with config.json and logs/ (installed: C:/ProgramData/FlowShift)."""
    return os.path.dirname(os.path.abspath(CONFIG_FILE))


def _open_folder(path):
    try:
        os.startfile(path)
    except Exception:
        subprocess.Popen(["explorer", path])


def toggle_autostart():
    """Tray tick: switch the same Windows autostart the WebGUI switch uses."""
    want = not autostart.is_enabled()
    try:
        result = autostart.set_enabled(want)
        log("INFO", f"auto-start with Windows switched {'on' if want else 'off'} in the tray menu "
                    f"({result.get('mechanism')})")
    except autostart.AutoStartError as exc:
        log("WARN", f"auto-start with Windows: {exc}")
        notify_user("FlowShift", str(exc))
    return autostart.is_enabled()


def show_menu(hwnd):
    global _menu_text_by_id
    hmenu = user32.CreatePopupMenu()
    if not hmenu:
        return 0
    # Read from Windows at every opening: a switch in the WebGUI shows here.
    items = tray_menu_items(autostart.is_enabled(), _read_webgui_url())
    _menu_text_by_id = {uid: text for uid, text in items if text is not None}
    user32.AppendMenuW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_wchar_p]
    user32.AppendMenuW.restype = ctypes.c_int
    for uid, text in items:
        if text is None:
            user32.AppendMenuW(hmenu, MFT_SEPARATOR, 0, None)
        else:
            user32.AppendMenuW(hmenu, MF_OWNERDRAW, uid, None)

    pt = POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    user32.SetForegroundWindow(hwnd)
    user32.PostMessageW(hwnd, 0, 0, 0)
    cmd = user32.TrackPopupMenu(hmenu, TPM_RETURNCMD | TPM_LEFTALIGN | TPM_BOTTOMALIGN,
                                 pt.x, pt.y, 0, hwnd, None)
    user32.DestroyMenu(hmenu)
    return cmd


WNDPROC = ctypes.WINFUNCTYPE(LRESULT, HWND, ctypes.c_uint, WPARAM, LPARAM)


def handle_tray_right_click(hwnd):
    """Tray icon right click: Ctrl held -> command wheel, otherwise the tray menu."""
    if ctrl_key_down():
        show_command_wheel(source="tray_ctrl_click")
        return "command_wheel"
    cmd = show_menu(hwnd)
    _handle_menu(cmd)
    return "menu"


@WNDPROC
def wnd_proc(hwnd, msg, wparam, lparam):
    global _orig_wndproc
    if msg == WM_TRAYICON:
        if lparam == WM_LBUTTONDBLCLK:
            open_webgui()
        elif lparam == WM_RBUTTONUP:
            handle_tray_right_click(hwnd)
        return 0
    elif msg == WM_RELOAD_HOTKEYS:
        register_runtime_hotkeys(hwnd)
        update_tray()
        return 0
    elif msg == WM_APP_QUIT:
        # Runs on the main thread -> actually stops the GetMessageW loop.
        user32.PostQuitMessage(0)
        return 0
    elif msg == WM_MEASUREITEM:
        try:
            mis = ctypes.cast(lparam, ctypes.POINTER(MEASUREITEMSTRUCT)).contents
            if mis.CtlType == ODT_MENU:
                text = _menu_text_by_id.get(mis.itemID, "")
                w, h = measure_menu_text(text)
                mis.itemWidth = w
                mis.itemHeight = h
                return 1
        except Exception:
            pass
        return 0
    elif msg == WM_DRAWITEM:
        try:
            dis = ctypes.cast(lparam, ctypes.POINTER(DRAWITEMSTRUCT)).contents
            if dis.CtlType == ODT_MENU:
                draw_menu_item(dis)
                return 1
        except Exception:
            pass
        return 0
    elif msg == WM_HOTKEY:
        hk_id = wparam
        if hk_id in (ID_HK_CLIP_ALT, ID_HK_CLIP_CWV, ID_HK_CLIP_WINV):
            # Only enqueue: the overlay controller does process/IPC work off-thread.
            show_clipboard_overlay(source="hotkey")
            return 0
        if hk_id == ID_HK_WHEEL:
            on_wheel_hotkey(hk_id)
            return 0
        if hk_id == ID_HK_KILL:
            log("WARN", "WM_HOTKEY kill switch received")
            _emergency_stop = True
            istate.active = False
            istate.active_peer = None
            istate.active_peer_label = None
            try:
                with open(KILL_FILE, "w") as _f:
                    _f.write("1")
            except Exception:
                pass
            request_shutdown("kill-hotkey")
            return 0
        with istate.lock:
            enabled = istate.enabled
            hk = _registered_hotkeys.get(hk_id)
            active = istate.active
        if not enabled or hk is None:
            return 0
        if is_return_action(hk.action) and active:
            deactivate_forward("hotkey")
        elif is_forward_action(hk.action) and not active:
            activate_forward_action_async(hk.action, "hotkey")
        return 0
    elif msg == WM_DESTROY:
        request_shutdown("destroy")
        return 0
    elif msg == WM_COMMAND:
        _handle_menu(wparam)
        return 0
    elif msg == WM_WINDOWPOSCHANGING:
        return 0
    # Forward all other messages to default dialog proc
    try:
        if _orig_wndproc:
            user32.CallWindowProcW.argtypes = [ctypes.c_void_p, HWND, ctypes.c_uint, WPARAM, LPARAM]
            user32.CallWindowProcW.restype = LRESULT
            return user32.CallWindowProcW(_orig_wndproc, hwnd, msg, wparam, lparam)
    except Exception:
        pass
    return 0


def _handle_menu(cmd):
    if cmd == ID_WEB_CLIPBOARD:
        open_webgui("clipboard")
    elif cmd == ID_WEB_GUI:
        open_webgui()
    elif cmd == ID_WEB_DIR:
        _open_folder(program_dir())
    elif cmd == ID_DATA_DIR:
        _open_folder(data_dir())
    elif cmd == ID_STARTUP:
        # PowerShell needs a second or two; keep the tray message loop free.
        threading.Thread(target=toggle_autostart, name="autostart-toggle", daemon=True).start()
    elif cmd == ID_EXIT:
        request_shutdown("tray-exit")


def watchdog():
    global _emergency_stop
    while not _shutdown_event.is_set():
        if os.path.exists(KILL_FILE):
            try:
                os.remove(KILL_FILE)
            except Exception:
                pass
            _emergency_stop = True
            signal_main_quit()
            break
        if _shutdown_event.wait(1.0):
            break


_registered_hotkeys = {}  # hotkey_id -> HotkeyBinding (kill switch id maps to None)


def _mouse_hook_problem():
    """Reason text when mouse hotkeys cannot work, else ``None``."""
    if _wheel_hook.installed:
        return None
    err = f" (Windows error {_wheel_hook.error})" if _wheel_hook.error else ""
    return f"could not be set up: the mouse hook of FlowShift is not running{err}"


_peer_hotkey_state = {}  # index in istate.hotkeys -> {"active": bool|None, "error": str|None}


def register_runtime_hotkeys(hwnd):
    """(Re)register all hotkeys from the current config. Window thread only.

    Keyboard hotkeys go to ``RegisterHotKey``; mouse hotkeys (a mouse button
    with modifiers) become bindings of the always-on mouse hook. Cleared
    hotkeys are skipped without a report entry.
    """
    unregister_runtime_hotkeys(hwnd)
    mouse_bindings = []
    mouse_problem = _mouse_hook_problem()
    peer_state = {}
    for i, hk in enumerate(istate.hotkeys):
        hid = ID_HK_BASE + i
        trigger = hk.trigger()
        if trigger is None:
            peer_state[i] = {"active": None, "error": None}  # deliberately empty
            continue
        # Never register an invalid hotkey (unresolved forward target).
        reason = rm.hotkey_registration_error(
            istate.config, {"action": hk.action, "key": hk.key, "mouse": hk.mouse}
        )
        if reason:
            log("WARN", f"skipping invalid hotkey label={hk.label!r} "
                        f"hotkey={hk.display()} action={hk.action} reason={reason}")
            peer_state[i] = {"active": False, "error": reason}
            continue
        if hk.mouse:
            if is_return_action(hk.action):
                mouse_bindings.append((trigger, ("return", hk.action), "forwarding"))
            else:
                mouse_bindings.append((trigger, ("forward", hk.action), "local"))
            peer_state[i] = {"active": mouse_problem is None,
                             "error": None if mouse_problem is None
                             else f"{hk.display()} {mouse_problem}"}
            log("INFO", f"mouse hotkey {hk.display()} action={hk.action}")
            continue
        rhk_mods = tray_mods_to_rhk(hk.mods)
        ok = user32.RegisterHotKey(hwnd, hid, rhk_mods, hk.key)
        if ok:
            _registered_hotkeys[hid] = hk
            peer_state[i] = {"active": True, "error": None}
            log("INFO", f"registered hotkey id={hid} {hk.display()} action={hk.action}")
        else:
            err = kernel32.GetLastError()
            peer_state[i] = {"active": False, "error": f"{hk.display()} " + (
                "is already taken by Windows or another program"
                if err == hks.ERROR_HOTKEY_ALREADY_REGISTERED
                else f"could not be registered (Windows error {err})")}
            log("ERROR", f"RegisterHotKey failed id={hid} {hk.display()} "
                         f"action={hk.action} err={err}")
    _peer_hotkey_state.clear()
    _peer_hotkey_state.update(peer_state)
    # Kill switch hotkey (Ctrl+Alt+Shift+Win+F12)
    if user32.RegisterHotKey(hwnd, ID_HK_KILL, RHK_CTRL | RHK_ALT | RHK_SHIFT | RHK_WIN, KILL_VK):
        _registered_hotkeys[ID_HK_KILL] = None
    else:
        log("ERROR", f"RegisterHotKey failed for kill switch err={kernel32.GetLastError()}")

    # Overlay hotkeys (clipboard overlay, command wheel): every attempt is
    # recorded so a busy combination (err 1409) is visible in tray and WebGUI.
    entries = []

    def _try(hk_id, slot, hotkey, extra_flags=0, target=None):
        if it.is_mouse(hotkey):
            mouse_bindings.append((hotkey, target, "local"))
            entries.append(hks.make_entry(slot, hotkey, mouse_problem is None,
                                          reason=mouse_problem))
            log("INFO" if mouse_problem is None else "WARN",
                f"{slot} mouse hotkey {hks.display(hotkey)}"
                + ("" if mouse_problem is None else f" {mouse_problem}"))
            return
        if user32.RegisterHotKey(hwnd, hk_id, tray_mods_to_rhk(hotkey["mods"]) | extra_flags,
                                 hotkey["vk"]):
            _registered_hotkeys[hk_id] = None
            entries.append(hks.make_entry(slot, hotkey, True))
            log("INFO", f"registered {slot} hotkey {hks.display(hotkey)}")
            return True
        err = kernel32.GetLastError()
        entries.append(hks.make_entry(slot, hotkey, False, err))
        log("WARN", f"RegisterHotKey {slot} {hks.display(hotkey)} failed err={err}"
                    + (" (already taken by Windows or another program)"
                       if err == hks.ERROR_HOTKEY_ALREADY_REGISTERED else ""))
        return False

    # Clipboard overlay hotkeys (only when clipboard is enabled).
    try:
        with istate.lock:
            cs = cbm.clipboard_settings(istate.config)
        if cs.get("enabled"):
            # Configured overlay hotkey (default Ctrl+Alt+V, WebGUI Settings > Clipboard);
            # a cleared one is simply not registered.
            clip_hotkey = hks.clipboard_overlay_hotkey(cs)
            if clip_hotkey is not None:
                _try(ID_HK_CLIP_ALT, hks.SLOT_CLIPBOARD, clip_hotkey, target=("clipboard",))
            # Ctrl+Win+V: always-on extra hotkey that does not replace the OS
            # clipboard history (Win+V).
            if not hks.same_hotkey(clip_hotkey, hks.CTRL_WIN_V):
                _try(ID_HK_CLIP_CWV, hks.SLOT_CLIPBOARD_CTRL_WIN_V, hks.CTRL_WIN_V)
            # Win+V interception (opt-in). Windows usually reserves Win+V for
            # its own clipboard history, then this fails with err 1409.
            if cs.get("intercept_win_v") and not hks.same_hotkey(clip_hotkey, hks.WIN_V):
                _try(ID_HK_CLIP_WINV, hks.SLOT_CLIPBOARD_WIN_V, hks.WIN_V)
    except Exception as e:
        log("DEBUG", f"clipboard hotkey registration error: {e}")

    # Command wheel: its one hotkey (default Ctrl+right click), none when cleared.
    try:
        with istate.lock:
            wheel = oact.wheel_config_from(istate.config)
        for hk_id, slot, hotkey in _wheel_hotkey_ids(wheel):
            # No autorepeat: holding the hotkey is a single press (hold-and-swipe).
            if _try(hk_id, slot, hotkey, RHK_NOREPEAT, target=("wheel", slot)):
                _wheel_key_vks[hk_id] = hotkey["vk"]
    except Exception as e:
        log("DEBUG", f"command wheel hotkey registration error: {e}")

    _mouse_triggers.set_bindings(mouse_bindings)
    _publish_hotkey_report(hks.build_report(entries))


def _wheel_hotkey_ids(wheel):
    """``(RegisterHotKey id, report slot, trigger)`` of the wheel hotkey, if set."""
    if wheel["hotkey"] is None:
        return []
    return [(ID_HK_WHEEL, hks.SLOT_WHEEL, wheel["hotkey"])]


_hotkey_report = hks.empty_report()
_hotkey_notified_conflicts = ()


def hotkey_status_snapshot():
    return _hotkey_report


def _publish_hotkey_report(report):
    """Store the overlay hotkey report; notify the tray once per new conflict set."""
    global _hotkey_report, _hotkey_notified_conflicts
    # Sequence number: a WebGUI save waits for the report of its own reload.
    report = dict(report, seq=int(_hotkey_report.get("seq", 0)) + 1)
    _hotkey_report = report
    conflicts = tuple(sorted(f"{e['slot']}={e['hotkey']}"
                             for e in report["entries"] if not e["active"]))
    if conflicts != _hotkey_notified_conflicts:
        if not conflicts or show_tray_notification("FlowShift: hotkey taken",
                                                    hks.notification_text(report)):
            _hotkey_notified_conflicts = conflicts
    update_tray()
    try:
        web_api.publish_event({"type": "status_update"})
    except Exception:
        pass


def unregister_runtime_hotkeys(hwnd):
    _wheel_key_vks.clear()
    for hid in list(_registered_hotkeys.keys()):
        try:
            user32.UnregisterHotKey(hwnd, hid)
        except Exception:
            pass
        _registered_hotkeys.pop(hid, None)


# ── Edge-watch auto-switch ──────────────────────────────────────────
EDGE_THRESHOLD = 3  # pixels from virtual-screen edge to trigger

def edge_watcher():
    """Poll cursor position and manage edge-enter / edge-return sessions."""
    while not _shutdown_event.is_set():
        try:
            delay = _edge_watch_once()
        except Exception as e:
            log("WARN", f"edge_watcher error: {e}")
            delay = 0.04
        if _shutdown_event.wait(delay):
            return


def _edge_watch_once(pos=None, now=None):
    """One look at the pointer; returns the pause before the next one.

    ``pos``/``now`` are given by the tests (no desktop here)."""
    with istate.lock:
        peers_cfg = [normalize_peer(p) for p in list(istate.config.get("peers", []))]
        layout, _warnings = normalize_display_layout(istate.config.get("display_layout"), peers_cfg)
        session = dict(istate.edge_session) if isinstance(istate.edge_session, dict) else None
        active = bool(istate.active)
        active_peer = istate.active_peer
        source_cd = istate.edge_cooldown_until
        target_cd = istate.edge_return_cooldown_until
    now = time.monotonic() if now is None else now
    # Who controls whom must never stay unclear, also with edges switched off.
    _watchdog_tick(now, session)
    _broadcast_layout_if_changed(layout, peers_cfg)

    if not layout.get("enabled", True):
        return 0.5

    if pos is None:
        pt = POINT()
        if not user32.GetCursorPos(ctypes.byref(pt)):
            return 0.1
        pos = (int(pt.x), int(pt.y))
    x, y = int(pos[0]), int(pos[1])
    spec = get_virtual_screen_spec()
    threshold = int(layout.get("threshold_px", EDGE_THRESHOLD))
    _edge_rearm.update(x, y, spec, layout.get("rearm_distance_px", rm.EDGE_REARM_DISTANCE_PX),
                       layout.get("rearm_ms", rm.EDGE_REARM_MS), now)

    controller = _controlling_identity()
    # Controlled side: the pointer here may be driven by the other PC.
    if (session and session.get("role") == "target") or (controller and not active):
        _controlled_edge_step(x, y, spec, now, layout, peers_cfg, session, controller,
                              threshold, target_cd)
        return 0.04

    # Source side: do not retrigger while a source session is already active.
    if session and session.get("role") == "source":
        return 0.04

    if active and active_peer:
        # Forwarding can remain active from hotkey/manual activation, but
        # edge switching should only trigger from the idle local cursor.
        # The active session already owns input routing.
        return 0.04

    if now < source_cd:
        return 0.04

    # Prefer horizontal over vertical when the cursor is in a corner.
    edge = None
    for candidate in ("west", "east", "north", "south"):
        if _cursor_at_edge(candidate, x, y, spec, threshold):
            edge = candidate
            break
    if not edge:
        return 0.04
    _start_edge_switch(edge, x, y, spec, layout, peers_cfg)
    return 0.04


def _start_edge_switch(edge, x, y, spec, layout, peers_cfg):
    """This PC's own switch over ``edge`` to the peer assigned there."""
    edge_cfg = layout.get("edges", {}).get(edge)
    peer_ident = (edge_cfg or {}).get("peer_identity") if isinstance(edge_cfg, dict) else None
    target_entry_edge = (edge_cfg or {}).get("target_entry_edge") if isinstance(edge_cfg, dict) else None
    if not peer_ident:
        return False
    if _edge_held_back(edge, "switch"):
        return False
    peer = find_peer_by_identity(peer_ident, peers_cfg)
    if not peer:
        log_rate_limited(f"edge-missing-{edge}", "WARN",
                         f"edge trigger ignored: no peer for {edge} -> {peer_ident}",
                         interval=5.0)
        _note_edge_failure(rm.EDGE_FAILURE_NO_PEER, edge, detail=peer_ident)
        return False
    orth = point_to_edge_position(edge, x, y, spec)
    log("INFO", f"edge-watch trigger {edge} -> {peer_display_name(peer)}")
    _set_edge_session_cooldown("source", int(layout.get("cooldown_ms", 600)))
    return _start_source_edge_session(edge, peer, orth, target_entry_edge=target_entry_edge,
                                      source_screen=spec)


def _controlled_edge_step(x, y, spec, now, layout, peers_cfg, session, controller,
                          threshold, target_cd):
    """Pointer at an edge of a PC that the other PC controls (edge_handover).

    The entry edge of the session returns as before. Another edge that leads
    to the controlling PC brings the mouse home there (edge_home). A person at
    this PC (its own mouse moved just now) switches as usual. Anything else
    stays put: a pointer the other PC drives never starts a switch from here.
    """
    entry = session.get("target_entry_edge") if session and session.get("role") == "target" else None
    source = (session.get("source_identity") if entry else "") or controller
    edge = None
    for candidate in ((entry,) if entry else ()) + ("west", "east", "north", "south"):
        if _cursor_at_edge(candidate, x, y, spec, threshold):
            edge = candidate
            break
    if not edge or now < target_cd:
        return None
    edge_cfg = layout.get("edges", {}).get(edge)
    peer_ident = (edge_cfg or {}).get("peer_identity") if isinstance(edge_cfg, dict) else None
    local_recent = now - _input_times["local_mouse"] < eh.LOCAL_INPUT_WINDOW_S
    decision = eh.controlled_edge_decision(
        edge, bool(peer_ident and source and _same_peer(peer_ident, source)), local_recent, entry)
    if decision == eh.EDGE_RETURN:
        if _edge_held_back(edge, "return"):
            return None
        _send_edge_return(session, x, y, spec, layout)
    elif decision == eh.EDGE_HOME:
        if _edge_held_back(edge, "return"):
            return None
        _send_edge_home(source, edge, x, y, spec, session, layout, now)
    elif decision == eh.EDGE_TAKEOVER:
        if not _start_edge_switch(edge, x, y, spec, layout, peers_cfg):
            return None
    else:
        if peer_ident:
            log_rate_limited(f"edge-controlled-{edge}", "DEBUG",
                             f"edge {edge} ignored: the pointer here is driven by {source or 'the other PC'}",
                             interval=5.0)
        return None
    return decision


def _send_edge_return(session, x, y, spec, layout):
    """Classic return over the session's entry edge (edge_return)."""
    orth = point_to_edge_position(session.get("target_entry_edge"), x, y, spec)
    moves = _received_moves.snapshot()
    # The decision uses the real pointer here (GetCursorPos);
    # the sum of the received moves is only the comparison.
    log("INFO", f"edge return {session.get('target_entry_edge')} at the real pointer: "
                + rm.edge_return_diagnosis((x, y), moves["estimate"], moves))
    payload = {
        "type": "edge_return",
        "session_id": session.get("session_id"),
        "source_identity": session.get("source_identity"),
        "target_identity": session.get("target_identity"),
        "return_edge": session.get("return_edge") or session.get("target_entry_edge"),
        "orthogonal_position": orth,
        "pointer": [x, y],
        "target_screen": spec,
    }
    sent = _send_edge_message(session.get("source_identity"), payload)
    if not sent:
        time.sleep(0.2)
        sent = _send_edge_message(session.get("source_identity"), payload)
    if sent:
        _clear_edge_session()
        _set_edge_session_cooldown("target", int(layout.get("cooldown_ms", 600)))
        log("INFO", f"edge session return sent to {session.get('source_identity')}")
    else:
        log("WARN", f"edge_return send failed to {session.get('source_identity')}; cancelling local target session")
        _clear_edge_session()
        _set_edge_session_cooldown("target", int(layout.get("cooldown_ms", 600)))
    # The pointer here rests on the entry edge: this PC's own
    # switch there (e.g. South -> the source) must not fire.
    _hold_edges_after_return([session.get("target_entry_edge")], "edge-return",
                             session.get("source_display_name") or session.get("source_identity"))
    web_api.publish_event({"type": "status_update"})
    return sent


def run():
    hInst = kernel32.GetModuleHandleW(None)

    # Set DPI awareness to avoid scaling issues with menus
    try:
        shcore = ctypes.windll.shcore
        shcore.SetProcessDpiAwareness.argtypes = [ctypes.c_int]
        shcore.SetProcessDpiAwareness.restype = ctypes.c_int
        # PROCESS_PER_MONITOR_DPI_AWARE = 2
        shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass

    # Singleton: a lock file in the data folder (all sessions) and the session
    # mutex, read with the saved last error. Two runtimes wrote every log line
    # twice on BOOK-Viktor (runtime_singleton).
    global _runtime_guard
    ok, _runtime_guard, reason = runtime_singleton.acquire(DATA_DIR, RUNTIME_MUTEX_NAME)
    if not ok:
        log("WARN", f"FlowShift not started a second time (pid {os.getpid()}): {reason}")
        return  # another instance is already running
    log("INFO", f"FlowShift runtime pid {os.getpid()} started (single instance)")

    global _shutdown_requested, _overlay_controller
    _shutdown_requested = False
    _shutdown_event.clear()

    global _hwnd, _orig_wndproc
    # Use #32770 dialog class + WS_POPUP (top-level, can SetForegroundWindow)
    _hwnd = user32.CreateWindowExW(0, "#32770", "FlowShift", 0x80000000,
                                    -32000, -32000, 1, 1, None, None, hInst, None)
    if not _hwnd:
        raise RuntimeError("Failed to create hidden window")
    # Apply dark mode for proper menu rendering on dark theme
    try:
        dwm = ctypes.windll.dwmapi
        dwm.DwmSetWindowAttribute.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
        dwm.DwmSetWindowAttribute.restype = ctypes.c_int
        val = ctypes.c_int(1)
        dwm.DwmSetWindowAttribute(_hwnd, 20, ctypes.byref(val), ctypes.sizeof(val))
    except Exception:
        pass
    _orig_wndproc = user32.SetWindowLongPtrW(_hwnd, -4, ctypes.cast(wnd_proc, ctypes.c_void_p))
    create_tray(_hwnd)

    # Warn loudly if we are in Session 0 (a service): interactive input hooks and
    # SendInput will not reach the user's desktop there.
    sess = session_info()
    if sess.get("is_service_session"):
        log("ERROR", "CRITICAL: FlowShift is running in Session 0 (service session); "
                     "interactive input capture/injection will NOT work. "
                     "Run the runtime in the interactive user session instead.")
    else:
        log("INFO", f"session_id={sess.get('session_id')} interactive={sess.get('interactive')} "
                    f"user={sess.get('username')}")

    _overlay_controller = OverlayController(
        overlay_url=f"http://127.0.0.1:{web_api.API_PORT}/overlay.html",
        headless=os.environ.get("FLOWSHIFT_OVERLAY_HEADLESS") == "1",
        log=log,
        on_give_up=_overlay_gave_up,
    )

    # Before the first peer links: offers are sent and read right after the hello.
    peer_updates = _init_peer_update()

    # Supervised workers: a crash is logged (with traceback) and marked failed.
    start_worker("discovery_thread", discovery_thread)
    start_worker("network_thread", network_thread)
    start_worker("connect_to_peers", connect_to_peers)
    start_worker("local_control_thread", local_control_thread)
    start_worker("forward_loop", forward_loop)
    start_worker("inject_loop", inject_loop)
    start_worker("watchdog", watchdog)
    start_worker("clipboard_watcher", clipboard_watcher)

    manager = _init_update_manager()
    if os.environ.get("FLOWSHIFT_DISABLE_AUTOMATIC_UPDATES") == "1":
        log("INFO", "automatic update policy disabled by runtime test hook")
    else:
        manager.start_automatic_updates(
            settings_getter=lambda: config_store.normalize_updates(
                istate.config.get("updates")),
            readiness_predicate=_critical_update_readiness,
            startup_delay=5.0,
            poll_interval=5.0,
        )

    preview = _remote_preview_settings()
    can_send, send_text = _preview_can_send()
    log("INFO", f"remote_preview setting enabled={preview['enabled']} fps={preview['fps']} "
                f"max_width={preview['max_width']} monitor={preview['monitor']} "
                f"cursor_crop={preview['cursor_crop']}; sending pictures "
                + ("possible" if can_send else f"not possible: {send_text}"))
    event_log.set_device_source(_event_log_devices)
    # Start localhost HTTP/SSE API for the React web GUI.
    web_api.init(
        build_status=build_status_snapshot,
        update_manager=manager,
        peer_update=peer_updates,
        update_credentials=_update_credentials,
        update_install_safety=_runtime_install_safety,
        clip_mgr=_clip_mgr,
        file_previews=_file_previews,
        istate=istate,
        apply_profile=apply_profile,
        deactivate_forward=deactivate_forward,
        mirror_arrangement=mirror_arrangement,
        load_config=load_config,
        save_config=save_config,
        clipboard_root=CLIPBOARD_ROOT,
        log=log,
        log_buffer=event_log.BUFFER,
        log_dir=DATA_DIR,
        open_log_folder=_open_log_folder,
        request_shutdown=request_shutdown,
        get_local_ipv4s=get_local_ipv4s,
        get_local_ipv4_networks=get_local_ipv4_networks,
        ping_peer=ping_peer,
        request_peer_install=request_peer_install,
        note_scan_answers=note_scan_answers,
        pair_requests=_pair_requests,
        request_overlay=request_overlay,
        hide_overlay=hide_overlay,
        ping_overlay=ping_overlay,
        probe_overlay=probe_overlay,
        # The tray binds the channel here; the API route never reads it.
        execute_action=functools.partial(execute_action,
                                         channel=action_handlers.CHANNEL_WEB_API),
        reload_hotkeys=reload_hotkeys,
        hotkey_report=hotkey_status_snapshot,
        write_clipboard_text=write_clipboard_text,
        remote_preview_changed=announce_remote_preview_capability,
        remote_preview_self_test=preview_self_test,
        # Settings > Software Update: ZIP of this installation for a USB stick.
        usb_package_job=usb_package.UsbPackageJob(
            _update_runtime_root(), _resolve_update_data_dir() / "updates" / "usb-build",
            log=lambda level, text: log(level, text), log_path=LOG_FILE),
        # Peers page: is the FlowShift port open in Windows Firewall here.
        firewall_check=_firewall_check,
    )
    start_worker("web_api_server", lambda: web_api.start_api_server())
    threading.Thread(target=_startup_firewall_check, name="firewall_check", daemon=True).start()
    start_worker("edge_watcher", edge_watcher)
    report_webgui_problem(_webgui_health_snapshot(), context="startup")

    # Mouse hotkey hook first, so the hotkey report knows whether mouse
    # hotkeys work; then RegisterHotKey for the keyboard ones (window thread).
    _wheel_hook.start()
    register_runtime_hotkeys(_hwnd)

    msg = MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))

    # Unregister all hotkeys
    unregister_runtime_hotkeys(_hwnd)
    _wheel_hook.stop()
    _hook_mgr.stop()
    remove_tray()


def nssm_install_cmd():
    script = os.path.abspath(__file__)
    pw = _pythonw_exe()
    lines = [
        f'nssm install FlowShift "{pw}" "{script} --tray"',
        f'nssm set FlowShift AppDirectory "{BASE}"',
        'nssm set FlowShift Description "FlowShift - Tastatur/Maus Sharing"',
        'nssm set FlowShift Start SERVICE_AUTO_START',
        "nssm start FlowShift",
    ]
    return lines


def nssm_remove_cmd():
    return [
        "nssm stop FlowShift",
        "nssm remove FlowShift confirm",
    ]


if __name__ == "__main__":
    istate.config = load_config()
    istate.hotkeys = load_hotkeys(istate.config)

    if "--install-nssm" in sys.argv:
        print("=== NSSM Installationsbefehle (als Admin ausführen) ===")
        print()
        for line in nssm_install_cmd():
            print(line)
        print()
        print("Lade nssm herunter von: https://nssm.cc/download")
        print("Lege nssm.exe in %PATH% oder ins flowshift Verzeichnis")
        sys.exit(0)

    if "--remove-nssm" in sys.argv:
        print("=== NSSM Deinstallationsbefehle ===")
        print()
        for line in nssm_remove_cmd():
            print(line)
        sys.exit(0)

    # Without --tray as well: the legacy settings window (gui.py) is gone,
    # settings are in the WebGUI (tray menu "Web GUI").
    run()
