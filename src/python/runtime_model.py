"""FlowShift shared runtime logic (platform independent).

This module contains the pure, Windows-API-free logic that is shared between
the productive runtime (`tray.py`) and the WebGUI API (`web_api.py`):

* peer identity + hotkey action model (stable identity, no list index)
* hotkey migration from the legacy ``forward_<index>`` format
* protocol framing (4-byte big-endian length + JSON payload)
* mouse coordinate scaling between source and target screens
* pressed key / button tracking for clean release on stop/disconnect

Nothing in here may import ``ctypes`` / Windows APIs so it can be imported and
unit tested on any operating system.
"""
from __future__ import annotations

import json
import re
import select
import socket
import struct
import threading
import time
from dataclasses import dataclass, asdict

# ── Modifier bit layout (tray internal) ─────────────────────────────
MOD_CTRL = 1
MOD_SHIFT = 2
MOD_ALT = 4
MOD_WIN = 8

MOD_NAMES = {MOD_CTRL: "Ctrl", MOD_SHIFT: "Shift", MOD_ALT: "Alt", MOD_WIN: "Win"}

# Virtual-key codes that are pure modifiers (never forwarded as content keys)
MODIFIER_VKS = {0x10, 0x11, 0x12, 0x5B, 0x5C, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5}

# Virtual-key codes that MUST be injected with KEYEVENTF_EXTENDEDKEY on Windows.
# Without the extended flag, SendInput maps arrow/nav keys to their numpad scan
# codes; with Shift held this makes Windows toggle NumLock behaviour instead of
# extending the selection, which is exactly why Shift+Arrow selection failed.
EXTENDED_KEY_VKS = {
    0x21,  # VK_PRIOR  (Page Up)
    0x22,  # VK_NEXT   (Page Down)
    0x23,  # VK_END
    0x24,  # VK_HOME
    0x25,  # VK_LEFT
    0x26,  # VK_UP
    0x27,  # VK_RIGHT
    0x28,  # VK_DOWN
    0x2C,  # VK_SNAPSHOT (Print Screen)
    0x2D,  # VK_INSERT
    0x2E,  # VK_DELETE
    0x5B,  # VK_LWIN
    0x5C,  # VK_RWIN
    0x6F,  # VK_DIVIDE (numpad /)
    0x90,  # VK_NUMLOCK
    0xA3,  # VK_RCONTROL
    0xA5,  # VK_RMENU (right Alt)
}


# SendInput flags per wire mouse button (0 left, 1 right, 2 middle, 3 X1, 4 X2).
_MOUSE_BUTTON_FLAGS = {
    0: (0x0002, 0x0004),   # MOUSEEVENTF_LEFTDOWN / LEFTUP
    1: (0x0008, 0x0010),   # RIGHTDOWN / RIGHTUP
    2: (0x0020, 0x0040),   # MIDDLEDOWN / MIDDLEUP
    3: (0x0080, 0x0100),   # XDOWN / XUP, mouseData XBUTTON1
    4: (0x0080, 0x0100),   # XDOWN / XUP, mouseData XBUTTON2
}


def mouse_button_input(kind, button):
    """``(dwFlags, mouseData)`` for an injected ``mousedown``/``mouseup``, else None.

    The button comes from the other PC: anything but 0..4 is refused."""
    if kind not in ("mousedown", "mouseup") or isinstance(button, bool):
        return None
    try:
        button = int(button)
    except (TypeError, ValueError):
        return None
    flags = _MOUSE_BUTTON_FLAGS.get(button)
    if flags is None:
        return None
    data = button - 2 if button >= 3 else 0
    return (flags[0] if kind == "mousedown" else flags[1]), data


def is_extended_key(vk):
    """True if this virtual-key must carry KEYEVENTF_EXTENDEDKEY when injected."""
    try:
        return int(vk) in EXTENDED_KEY_VKS
    except (TypeError, ValueError):
        return False


# ── Flying forwarding-direction switch planning (pure) ──────────────
def plan_activation(active, active_peer, target_identity, target_remote_forwarding):
    """Decide the steps to switch forwarding to ``target_identity``.

    Never allow both directions at once: if the target peer is currently
    forwarding TO us (``target_remote_forwarding``), it must be asked to stop
    first. If we are forwarding to a DIFFERENT peer, deactivate that locally.

    Returns a dict describing the required steps.
    """
    already = bool(active and active_peer == target_identity)
    return {
        "already_active_here": already,
        # Ask the remote to stop forwarding to us before we forward to it.
        "need_remote_deactivate": (not already) and bool(target_remote_forwarding),
        # Stop our own forwarding to a different peer first.
        "need_local_deactivate": (not already) and bool(active and active_peer
                                                        and active_peer != target_identity),
    }


def fwd_switch_ok(result_status):
    """A remote deactivate request only permits activation on an explicit ok."""
    return result_status == "ok"

VK_NAMES = {
    0x08: "Backspace", 0x09: "Tab", 0x0D: "Enter", 0x1B: "Escape",
    0x20: "Space", 0x2D: "Insert", 0x2E: "Delete", 0x24: "Home",
    0x23: "End", 0x21: "PageUp", 0x22: "PageDown",
    0x25: "Left", 0x26: "Up", 0x27: "Right", 0x28: "Down",
    0x2C: "PrintScreen", 0x13: "Pause", 0x91: "ScrollLock",
    0x70: "F1", 0x71: "F2", 0x72: "F3", 0x73: "F4",
    0x74: "F5", 0x75: "F6", 0x76: "F7", 0x77: "F8",
    0x78: "F9", 0x79: "F10", 0x7A: "F11", 0x7B: "F12",
    0x7C: "F13", 0x7D: "F14", 0x7E: "F15", 0x7F: "F16",
    0x80: "F17", 0x81: "F18", 0x82: "F19", 0x83: "F20",
    0x5B: "Win", 0x5C: "Win",
    0xA0: "LShift", 0xA1: "RShift",
    0xA2: "LCtrl", 0xA3: "RCtrl",
    0xA4: "LAlt", 0xA5: "RAlt",
}

DEFAULT_PORT = 45781

# Hard upper bound for a single protocol frame (defence against a peer announcing
# a huge length and forcing unbounded memory allocation). 28 MiB leaves head-room
# for a future clipboard item cap of ~20 MiB plus JSON/base64 overhead.
MAX_FRAME_SIZE = 28 * 1024 * 1024


# ── Hotkey text helpers ─────────────────────────────────────────────
def vk_name(vk):
    if 0x30 <= vk <= 0x39:
        return chr(vk)
    if 0x41 <= vk <= 0x5A:
        return chr(vk)
    return VK_NAMES.get(vk, f"VK_0x{vk:02X}")


def mods_name(mods):
    parts = [name for bit, name in sorted(MOD_NAMES.items()) if mods & bit]
    return "+".join(parts) if parts else ""


def format_hotkey(mods, vk):
    prefix = mods_name(mods)
    key = vk_name(vk)
    return f"{prefix}+{key}" if prefix else key


# ── Peer identity + hotkey action model ─────────────────────────────
# Actions:
#   "return_local"                     -> return input to local machine
#   "forward_peer:<peer_identity>"     -> forward input to a specific peer
#
# peer_identity is a STABLE string, never the list index:
#   "device:<device_id>"     preferred, uses the remote device_id
#   "endpoint:<host>:<port>" fallback when no device_id is known yet
FORWARD_PREFIX = "forward_peer:"
RETURN_ACTION = "return_local"
UNRESOLVED_IDENTITY = "__unresolved__"
UNRESOLVED_ACTION = FORWARD_PREFIX + UNRESOLVED_IDENTITY

_LEGACY_FORWARD_RE = re.compile(r"^forward_(\d+)$")
# The WebGUI up to 0.7.5-dev.1 stored ``forward_<identity>`` (``forward_endpoint:
# 192.168.8.18:45781``) instead of ``forward_peer:<identity>``; the runtime did not
# know that action (BOOK-Viktor 27.11. 03:54:49 "unknown action").
_IDENTITY_FORWARD_RE = re.compile(r"^forward_((?:device|endpoint|name):\S.*)$")


def normalize_forward_action(action):
    """``forward_<identity>`` of older WebGUI pages -> ``forward_peer:<identity>``."""
    if not isinstance(action, str):
        return action
    m = _IDENTITY_FORWARD_RE.match(action.strip())
    if m and not action.startswith(FORWARD_PREFIX):
        return FORWARD_PREFIX + m.group(1)
    return action


def peer_identity(peer):
    """Stable identity for a peer config/connection dict."""
    device_id = str(peer.get("device_id", "")).strip().lower()
    if device_id:
        return f"device:{device_id}"
    host = str(peer.get("host", "")).strip()
    try:
        port = int(peer.get("port", DEFAULT_PORT) or DEFAULT_PORT)
    except (TypeError, ValueError):
        port = DEFAULT_PORT
    return f"endpoint:{host}:{port}"


def make_forward_action(peer):
    return FORWARD_PREFIX + peer_identity(peer)


def is_forward_action(action):
    return isinstance(action, str) and action.startswith(FORWARD_PREFIX)


def is_return_action(action):
    return action == RETURN_ACTION


def parse_forward_action(action):
    """Return the peer identity string of a forward action, else None."""
    if not isinstance(action, str) or not action.startswith(FORWARD_PREFIX):
        return None
    ident = action[len(FORWARD_PREFIX):].strip()
    if not ident or ident == UNRESOLVED_IDENTITY:
        return None
    return ident


def peer_display_name(peer):
    return str(peer.get("name") or peer.get("display_name") or peer.get("host") or "peer")


def canonical_peer_identity(peer):
    if not isinstance(peer, dict):
        return ""
    identity = str(peer.get("identity", "")).strip()
    if identity:
        return identity
    return peer_identity(peer)


def find_peer_by_identity(identity, peers):
    ident = str(identity or "").strip()
    if not ident:
        return None
    ident_l = ident.lower()
    for peer in peers or []:
        if not isinstance(peer, dict):
            continue
        if canonical_peer_identity(peer) == ident:
            return peer
        if peer_identity(peer) == ident:
            return peer
        did = str(peer.get("device_id", "")).strip().lower()
        if did and ident_l in {did, f"device:{did}"}:
            return peer
        for key in ("identity", "display_name", "name", "host"):
            val = str(peer.get(key, "")).strip()
            if val and val == ident:
                return peer
        try:
            port = int(peer.get("port", DEFAULT_PORT) or DEFAULT_PORT)
        except (TypeError, ValueError):
            port = DEFAULT_PORT
        host = str(peer.get("host", "")).strip()
        if host and ident_l == f"endpoint:{host}:{port}".lower():
            return peer
    return None


def identity_is_self(identity, config, local_hosts=()):
    """True when a peer identity sent by another PC names this PC.

    A peer typed in by address has no device ID yet, so the other PC calls
    this PC ``endpoint:<address>:<port>``; that is this PC when the address
    is one of ``local_hosts`` and the port is the configured one.
    """
    ident = str(identity or "").strip()
    if not ident:
        return True
    if ident == canonical_peer_identity(config):
        return True
    ident_l = ident.lower()
    own_id = str((config or {}).get("device_id", "")).strip().lower()
    if own_id and ident_l == f"device:{own_id}":
        return True
    if not ident_l.startswith("endpoint:"):
        return False
    host, _, port = ident_l[len("endpoint:"):].rpartition(":")
    try:
        own_port = int((config or {}).get("port", DEFAULT_PORT) or DEFAULT_PORT)
        port = int(port)
    except (TypeError, ValueError):
        return False
    hosts = {str(item).strip().lower() for item in (local_hosts or ()) if str(item).strip()}
    return port == own_port and host in hosts


def learn_peer_device(config, host, port, device_id, display_name="", screen=None):
    """Give a peer typed in by address the device ID it answered with.

    Called after the first successful ping or connection. Changes ``config``
    in place: the peer gets ``device_id`` (and ``screen``, a name when it had
    none), edges and hotkeys that pointed to ``endpoint:<host>:<port>`` point
    to ``device:<id>``. Returns ``(old_identity, new_identity)`` or None when
    nothing changed (peer already has an ID, another peer owns that ID, no
    matching peer).
    """
    did = str(device_id or "").strip().lower()
    host = str(host or "").strip().lower()
    if not did or not host or not isinstance(config, dict):
        return None
    try:
        port = int(port or DEFAULT_PORT)
    except (TypeError, ValueError):
        return None
    peers = [p for p in (config.get("peers") or []) if isinstance(p, dict)]
    if did == str(config.get("device_id", "")).strip().lower():
        return None
    if any(str(p.get("device_id", "")).strip().lower() == did for p in peers):
        return None
    match = None
    for peer in peers:
        if str(peer.get("device_id", "")).strip():
            continue
        try:
            peer_port = int(peer.get("port", DEFAULT_PORT) or DEFAULT_PORT)
        except (TypeError, ValueError):
            peer_port = DEFAULT_PORT
        if str(peer.get("host", "")).strip().lower() == host and peer_port == port:
            match = peer
            break
    if match is None:
        return None
    old = peer_identity(match)
    old_refs = {old.lower(), str(match.get("identity", "")).strip().lower(), host}
    old_refs.discard("")
    match["device_id"] = did
    match.pop("identity", None)
    new = peer_identity(match)
    match["identity"] = new
    if isinstance(screen, dict):
        match["screen"] = dict(screen)
    name = str(display_name or "").strip()
    current = str(match.get("name") or match.get("display_name") or "").strip()
    if name and (not current or current.lower() == host):
        match["name"] = name
        match["display_name"] = name

    layout = config.get("display_layout")
    edges = layout.get("edges") if isinstance(layout, dict) else None
    if isinstance(edges, dict):
        for edge, raw in list(edges.items()):
            if isinstance(raw, str) and raw.strip().lower() in old_refs:
                edges[edge] = new
            elif isinstance(raw, dict):
                ref = str(raw.get("peer_identity") or "").strip().lower()
                if ref in old_refs:
                    raw["peer_identity"] = new
    for hk in config.get("hotkeys") or []:
        if not isinstance(hk, dict):
            continue
        target = parse_forward_action(hk.get("action"))
        if target and target.lower() in old_refs:
            hk["action"] = FORWARD_PREFIX + new
    return old, new


def normalize_peer(peer):
    out = dict(peer or {})
    if "listen_port" in out and not out.get("port"):
        out["port"] = out.get("listen_port")
    if "port" in out and not out.get("listen_port"):
        out["listen_port"] = out.get("port")
    did = str(out.get("device_id", "")).strip().lower()
    if did:
        out["device_id"] = did
    display_name = str(out.get("display_name") or out.get("name") or out.get("host") or "").strip()
    if display_name:
        out["display_name"] = display_name
        out.setdefault("name", display_name)
    else:
        out.setdefault("display_name", "")
        out.setdefault("name", "")
    out.setdefault("host", "")
    try:
        out["port"] = int(out.get("port", DEFAULT_PORT) or DEFAULT_PORT)
    except (TypeError, ValueError):
        out["port"] = DEFAULT_PORT
    out["identity"] = canonical_peer_identity(out)
    return out


# ── Hand-entered peers: device ID learned from the link ─────────────
# A peer typed in by address (Scan Network found nothing) has no device_id, so
# its identity, its edge and its hotkeys say ``endpoint:<host>:<port>``. The
# other PC names its device ID in every hello and pong; from then on the entry
# is stored like a scanned one (``device:<id>``), which the screen edge, the
# update from a connected PC and the preview pairing all require.
def _peer_ports(peer):
    ports = set()
    for key in ("port", "listen_port"):
        try:
            value = int(peer.get(key) or 0)
        except (TypeError, ValueError):
            continue
        if 0 < value < 65536:
            ports.add(value)
    return ports or {DEFAULT_PORT}


def peer_endpoint_identities(peer):
    """Every ``endpoint:<host>:<port>`` form a config entry may be known by."""
    host = str(peer.get("host", "")).strip() if isinstance(peer, dict) else ""
    if not host:
        return set()
    return {f"endpoint:{host}:{port}" for port in _peer_ports(peer)}


def rename_peer_references(config, old_identities, new_identity):
    """Point edge assignments and hotkey actions from old identities to the new one.

    Compares case-insensitively (the host part may differ in case). Returns True
    when something changed.
    """
    old = {str(item).strip().lower() for item in old_identities or () if str(item).strip()}
    old.discard(str(new_identity).strip().lower())
    if not old or not new_identity:
        return False
    changed = False
    layout = config.get("display_layout")
    edges = layout.get("edges") if isinstance(layout, dict) else None
    if isinstance(edges, dict):
        for edge, entry in edges.items():
            if isinstance(entry, dict):
                ref = str(entry.get("peer_identity") or "").strip()
                if ref.lower() in old:
                    entry["peer_identity"] = new_identity
                    changed = True
            elif isinstance(entry, str) and entry.strip().lower() in old:
                edges[edge] = {"peer_identity": new_identity,
                               "target_entry_edge": opposite_edge(edge)}
                changed = True
    for hk in config.get("hotkeys") or []:
        if not isinstance(hk, dict):
            continue
        ident = parse_forward_action(hk.get("action", ""))
        if ident and ident.lower() in old:
            hk["action"] = FORWARD_PREFIX + new_identity
            changed = True
    return changed


def adopt_peer_device_id(config, host, ports, device_id, display_name=""):
    """A configured peer at ``host``:``ports`` answered with ``device_id``.

    Stores the device ID (and the announced name as ``display_name``; the
    user's own ``name`` stays the label) in the entry, makes ``device:<id>``
    its identity and moves its edge and hotkey references there. An entry
    with another device ID is never touched (another PC now has that address),
    and nothing happens when a second entry already holds that device ID.
    Returns the new identity when something changed, else ``None``.
    """
    did = str(device_id or "").strip().lower()
    host_l = str(host or "").strip().lower()
    if not did or not host_l or not isinstance(config, dict):
        return None
    try:
        port_set = {int(p) for p in (ports or ()) if p}
    except (TypeError, ValueError):
        port_set = set()
    peers = [p for p in config.get("peers") or [] if isinstance(p, dict)]
    if any(str(p.get("device_id", "")).strip().lower() == did
           and str(p.get("host", "")).strip().lower() != host_l for p in peers):
        return None
    for peer in peers:
        if str(peer.get("host", "")).strip().lower() != host_l:
            continue
        if port_set and not (port_set & _peer_ports(peer)):
            continue
        own = str(peer.get("device_id", "")).strip().lower()
        if own and own != did:
            continue
        new_identity = f"device:{did}"
        old_identities = {canonical_peer_identity(peer)} | peer_endpoint_identities(peer)
        changed = own != did or canonical_peer_identity(peer) != new_identity
        peer["device_id"] = did
        peer["identity"] = new_identity
        name = str(display_name or "").strip()
        if name and peer.get("display_name") != name:
            if not str(peer.get("name") or "").strip():
                peer["name"] = str(peer.get("display_name") or "").strip() or name
            peer["display_name"] = name
            changed = True
        changed |= rename_peer_references(config, old_identities, new_identity)
        return new_identity if changed else None
    return None


def migrate_peer_identities(config):
    """Start-up pass: an entry with a device ID is known as ``device:<id>``.

    Earlier versions kept ``endpoint:<host>:<port>`` as identity even after the
    device ID was added; the edge and the hotkeys followed it. Returns True when
    something changed.
    """
    changed = False
    for peer in config.get("peers") or []:
        if not isinstance(peer, dict):
            continue
        did = str(peer.get("device_id", "")).strip().lower()
        if not did:
            continue
        new_identity = f"device:{did}"
        old_identities = {canonical_peer_identity(peer)} | peer_endpoint_identities(peer)
        if canonical_peer_identity(peer) != new_identity:
            peer["identity"] = new_identity
            changed = True
        changed |= rename_peer_references(config, old_identities, new_identity)
    return changed


def edge_target_matches(target_identity, own_identity, own_device_id="", own_port=None,
                        own_hosts=None):
    """Whether an ``edge_enter`` names this PC as its target.

    Accepted: the own identity, ``device:<own id>`` and, for sources that still
    know this PC only by the address typed in there, ``endpoint:<host>:<port>``
    when the port is this PC's listen port and the host one of its addresses
    (``own_hosts``, e.g. the local address of the link the message came on).
    """
    target = str(target_identity or "").strip().lower()
    if not target:
        return False
    if target == str(own_identity or "").strip().lower():
        return True
    did = str(own_device_id or "").strip().lower()
    if did and target == f"device:{did}":
        return True
    if not target.startswith("endpoint:"):
        return False
    host, _, port = target[len("endpoint:"):].rpartition(":")
    try:
        if own_port is None or int(port) != int(own_port):
            return False
    except (TypeError, ValueError):
        return False
    hosts = {str(h).strip().lower() for h in own_hosts or () if str(h).strip()}
    return bool(host) and (host in hosts or is_local_host_value(host))


# ── Log file size limit ─────────────────────────────────────────────
LOG_MAX_BYTES = 5 * 1024 * 1024
LOG_BACKUPS = 3


def rotate_log_file(path, max_bytes=LOG_MAX_BYTES, backups=LOG_BACKUPS):
    """Move ``path`` to ``path.1`` (``.1`` to ``.2`` ...) once it reached ``max_bytes``.

    The oldest backup beyond ``backups`` is dropped, so the log takes at most
    about ``(backups + 1) * max_bytes``. Returns True when it rotated; never
    raises (a file held open elsewhere just stays and is tried again later).
    """
    import os
    try:
        if os.path.getsize(path) < max_bytes:
            return False
    except OSError:
        return False
    try:
        if backups <= 0:
            with open(path, "w", encoding="utf-8"):
                pass
            return True
        for n in range(backups - 1, 0, -1):
            older = f"{path}.{n}"
            if os.path.exists(older):
                os.replace(older, f"{path}.{n + 1}")
        os.replace(path, f"{path}.1")
        return True
    except OSError:
        return False


def is_local_host_value(host, local_hosts=None, local_names=None):
    value = str(host or "").strip().lower()
    if not value:
        return False
    if value in {"localhost", "::1", "127.0.0.1", "0.0.0.0"}:
        return True
    if value.startswith("127."):
        return True
    local_hosts = {str(item).strip().lower() for item in (local_hosts or []) if str(item).strip()}
    if value in local_hosts:
        return True
    local_names = {str(item).strip().lower() for item in (local_names or []) if str(item).strip()}
    return value in local_names


def is_self_peer(peer, local_device_id="", local_hosts=None, local_names=None):
    if not isinstance(peer, dict):
        return False
    remote_device_id = str(peer.get("device_id", "")).strip().lower()
    local_device_id = str(local_device_id or "").strip().lower()
    if local_device_id and remote_device_id and remote_device_id == local_device_id:
        return True
    if is_local_host_value(peer.get("host", ""), local_hosts=local_hosts, local_names=local_names):
        return True
    remote_name = str(peer.get("name") or peer.get("display_name") or "").strip().lower()
    return bool(remote_name and remote_name in {str(item).strip().lower() for item in (local_names or []) if str(item).strip()})


DISPLAY_EDGES = ("north", "south", "east", "west")


def opposite_edge(edge):
    return {"north": "south", "south": "north", "east": "west", "west": "east"}.get(str(edge).strip().lower())


def clamp01(value):
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return 0.0


def edge_position_to_point(edge, orthogonal_position, screen, inset_px=24):
    if not isinstance(screen, dict):
        return 0, 0
    edge = str(edge).strip().lower()
    left = int(screen.get("left", 0))
    top = int(screen.get("top", 0))
    width = max(1, int(screen.get("width", 1)))
    height = max(1, int(screen.get("height", 1)))
    inset = max(0, int(inset_px))
    pos = clamp01(orthogonal_position)
    if edge in ("west", "east"):
        y = top + round(pos * (height - 1))
        x = left + inset if edge == "west" else left + width - 1 - inset
    else:
        x = left + round(pos * (width - 1))
        y = top + inset if edge == "north" else top + height - 1 - inset
    return int(x), int(y)


def point_to_edge_position(edge, x, y, screen):
    if not isinstance(screen, dict):
        return 0.0
    edge = str(edge).strip().lower()
    left = int(screen.get("left", 0))
    top = int(screen.get("top", 0))
    width = max(1, int(screen.get("width", 1)))
    height = max(1, int(screen.get("height", 1)))
    if edge in ("west", "east"):
        return clamp01((float(y) - top) / max(1, height - 1))
    return clamp01((float(x) - left) / max(1, width - 1))


def default_display_layout():
    return {
        "enabled": True,
        "threshold_px": 3,
        "inset_px": 24,
        "cooldown_ms": 600,
        "return_cooldown_ms": 400,
        "rearm_distance_px": EDGE_REARM_DISTANCE_PX,
        "rearm_ms": EDGE_REARM_MS,
        "edges": {edge: None for edge in DISPLAY_EDGES},
    }


# Re-arming an edge after a return (Viktor 27.11.): the edge the mouse came
# back at stays quiet until the mouse was this far away from it once and at
# least ``rearm_ms`` have passed. A pure time lock would fire again for a mouse
# that rests at the edge (and on the other PC, whose pointer stays where it
# left, without anyone touching it). ``rearm_distance_px`` 0 = time lock only.
EDGE_REARM_DISTANCE_PX = 40
EDGE_REARM_MS = 400
_LAYOUT_NUMBER_DEFAULTS = (("threshold_px", 3), ("inset_px", 24), ("cooldown_ms", 600),
                           ("return_cooldown_ms", 400),
                           ("rearm_distance_px", EDGE_REARM_DISTANCE_PX),
                           ("rearm_ms", EDGE_REARM_MS))


def edge_distance(edge, x, y, screen):
    """Pixels between (x, y) and ``edge`` of ``screen``, counted inwards (0 = on it)."""
    left = int(screen.get("left", 0))
    top = int(screen.get("top", 0))
    right = left + max(1, int(screen.get("width", 1))) - 1
    bottom = top + max(1, int(screen.get("height", 1))) - 1
    edge = str(edge).strip().lower()
    if edge == "west":
        return int(x) - left
    if edge == "east":
        return right - int(x)
    if edge == "north":
        return int(y) - top
    if edge == "south":
        return bottom - int(y)
    return 0


def edges_at_point(x, y, screen, threshold_px):
    """Edges of ``screen`` whose trigger band (``threshold_px``) holds (x, y)."""
    if not isinstance(screen, dict):
        return []
    band = max(0, int(threshold_px))
    return [edge for edge in DISPLAY_EDGES if edge_distance(edge, x, y, screen) <= band]


def point_moved_inward(x, y, edges, distance_px, screen, monitor=None):
    """(x, y) moved away from ``edges`` until it is ``distance_px`` inside ``screen``.

    ``screen`` is the virtual screen the edges belong to; ``monitor`` the
    monitor the point is on (with three monitors the pointer stays on the one
    it left from). The result never leaves that monitor.
    """
    x, y = int(x), int(y)
    left = int(screen.get("left", 0))
    top = int(screen.get("top", 0))
    right = left + max(1, int(screen.get("width", 1))) - 1
    bottom = top + max(1, int(screen.get("height", 1))) - 1
    d = max(0, int(distance_px))
    for edge in edges or ():
        edge = str(edge).strip().lower()
        if edge == "west":
            x = max(x, left + d)
        elif edge == "east":
            x = min(x, right - d)
        elif edge == "north":
            y = max(y, top + d)
        elif edge == "south":
            y = min(y, bottom - d)
    area = monitor if isinstance(monitor, dict) else screen
    m_left = int(area.get("left", left))
    m_top = int(area.get("top", top))
    m_right = m_left + max(1, int(area.get("width", 1))) - 1
    m_bottom = m_top + max(1, int(area.get("height", 1))) - 1
    return max(m_left, min(m_right, x)), max(m_top, min(m_bottom, y))


class EdgeRearmGuard:
    """Edges held back after a return until the mouse left them once.

    ``hold`` after every return (hotkey, edge, cancel, lost connection) on
    both PCs; ``update`` with every cursor poll; ``check`` before an edge
    would switch. ``check`` answers ``"armed"``, ``"held"`` or
    ``"held_first"`` (the first time a held edge would have switched; the
    caller logs that one line, not one per poll).
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._held = {}

    def hold(self, edges, now, reason="", peer=""):
        with self._lock:
            for edge in edges or ():
                edge = str(edge).strip().lower()
                if edge in DISPLAY_EDGES:
                    self._held[edge] = {"since": float(now), "left": False, "noted": False,
                                        "reason": str(reason or ""), "peer": str(peer or "")}

    def update(self, x, y, screen, distance_px, rearm_ms, now):
        """Re-arm the held edges the mouse has left far enough and long enough."""
        if not isinstance(screen, dict):
            return []
        released = []
        with self._lock:
            for edge, entry in list(self._held.items()):
                if edge_distance(edge, x, y, screen) >= max(0, int(distance_px)):
                    entry["left"] = True
                if entry["left"] and float(now) >= entry["since"] + max(0, int(rearm_ms)) / 1000.0:
                    del self._held[edge]
                    released.append(edge)
        return released

    def check(self, edge):
        edge = str(edge).strip().lower()
        with self._lock:
            entry = self._held.get(edge)
            if entry is None:
                return "armed"
            if entry["noted"]:
                return "held"
            entry["noted"] = True
            return "held_first"

    def detail(self, edge):
        with self._lock:
            entry = self._held.get(str(edge).strip().lower())
            return dict(entry) if entry else None

    def held_edges(self):
        with self._lock:
            return sorted(self._held)

    def clear(self):
        with self._lock:
            self._held.clear()


def edge_held_back_message(edge, kind, peer, distance_px, rearm_ms):
    """Event Log line for an edge switch the re-arm guard did not let through."""
    what = "edge return" if kind == "return" else "edge switch"
    came = f" from {peer}" if peer else ""
    if int(distance_px) > 0:
        how = (f"it is armed again once the mouse was {int(distance_px)} px away from "
               f"the edge (and after {int(rearm_ms)} ms)")
    else:
        how = f"it is armed again after {int(rearm_ms)} ms"
    return (f"{what} {edge} held back: the mouse came back{came} at this edge just now; {how}")


def normalize_display_layout(layout, peers=None):
    warnings = []
    peers = list(peers or [])
    if not isinstance(layout, dict):
        return default_display_layout(), warnings

    base = default_display_layout()
    normalized = dict(base)
    normalized["enabled"] = bool(layout.get("enabled", base["enabled"]))
    for key, default in _LAYOUT_NUMBER_DEFAULTS:
        try:
            normalized[key] = max(0, int(layout.get(key, default)))
        except (TypeError, ValueError):
            normalized[key] = default

    raw_edges = layout.get("edges") if isinstance(layout.get("edges"), dict) else {}
    edges = {}
    for edge in DISPLAY_EDGES:
        raw = raw_edges.get(edge, layout.get(edge))
        if raw in (None, "", {}):
            edges[edge] = None
            continue
        if isinstance(raw, str):
            peer_ref = raw.strip()
            target_entry_edge = opposite_edge(edge)
        elif isinstance(raw, dict):
            peer_ref = str(raw.get("peer_identity") or raw.get("identity") or raw.get("peer") or raw.get("name") or raw.get("host") or "").strip()
            target_entry_edge = str(raw.get("target_entry_edge") or raw.get("entry_edge") or opposite_edge(edge)).strip().lower() or opposite_edge(edge)
        else:
            edges[edge] = None
            continue

        resolved = find_peer_by_identity(peer_ref, peers)
        if resolved is not None:
            peer_ref = canonical_peer_identity(resolved)
        elif peer_ref:
            warnings.append(f"unknown peer identity for {edge}: {peer_ref}")
        if target_entry_edge not in DISPLAY_EDGES:
            target_entry_edge = opposite_edge(edge)
        edges[edge] = {
            "peer_identity": peer_ref,
            "target_entry_edge": target_entry_edge,
        }

    normalized["edges"] = {edge: edges.get(edge) for edge in DISPLAY_EDGES}
    return normalized, warnings


# Edge switch triggered but dropped: shown in the WebGUI, not only in the log.
EDGE_FAILURE_NO_PEER = "no_peer"
EDGE_FAILURE_CONNECTION = "connection_failed"
EDGE_FAILURE_SEND = "send_failed"
EDGE_FAILURE_REJECTED = "rejected"

_EDGE_REJECT_HINTS = {
    "invalid_target": "it did not recognise itself as the target. Update FlowShift on both PCs, "
                      "then Ping the peer once under Peers",
    "busy": "it is already in another switch",
    "update_maintenance": "an update or installation is running there",
    "set_cursor_failed": "it could not place the mouse pointer",
    "invalid_edge": "the edge assignment is invalid",
    "timeout": "it did not answer within 3 seconds",
    "controlled_by_you": "it was controlling this PC itself, so its mouse went back there "
                         "instead (nobody moved this PC's own mouse)",
}


def edge_failure_notice(reason, edge, peer_label="", detail="", at=None):
    """Plain notice for an edge switch that was triggered but dropped."""
    edge = str(edge or "").strip().lower()
    peer = str(peer_label or "").strip() or "the other PC"
    detail = str(detail or "").strip()
    if reason == EDGE_FAILURE_NO_PEER:
        text = (f"Edge {edge}: the PC assigned to this edge ({detail or 'unknown'}) is not in the "
                "peer list any more. Assign the edge again under Display.")
    elif reason == EDGE_FAILURE_CONNECTION:
        text = (f"Edge {edge}: no connection to {peer}" + (f" ({detail})" if detail else "") +
                ". Check that FlowShift runs there and Ping works under Peers.")
    elif reason == EDGE_FAILURE_SEND:
        text = f"Edge {edge}: the switch request could not be sent to {peer}; the connection dropped."
    else:
        hint = _EDGE_REJECT_HINTS.get(detail, detail or "no reason given")
        text = f"Edge {edge}: {peer} refused the switch: {hint}."
    return {
        "reason": str(reason or ""),
        "edge": edge,
        "peer": peer,
        "detail": detail,
        "message": text,
        "at": time.time() if at is None else at,
    }


@dataclass
class EdgeSession:
    session_id: str
    role: str
    source_identity: str
    target_identity: str
    source_exit_edge: str
    target_entry_edge: str
    orthogonal_position: float
    started_at: float
    last_activity: float
    active: bool = True
    source_screen: dict | None = None
    target_screen: dict | None = None
    source_display_name: str = ""
    target_display_name: str = ""
    return_edge: str = ""


def edge_session_touches_remote(session, remote_identity):
    if not isinstance(session, dict):
        return False
    remote = str(remote_identity or "").strip()
    if not remote:
        return False
    return remote in {
        str(session.get("source_identity", "")).strip(),
        str(session.get("target_identity", "")).strip(),
    }


def edge_session_to_dict(session):
    if session is None:
        return None
    if isinstance(session, dict):
        return dict(session)
    return asdict(session)


def resolve_peer_by_action(config, action):
    """Resolve a forward action to a concrete peer dict, or None."""
    ident = parse_forward_action(action)
    if not ident:
        return None
    peers = config.get("peers", []) if isinstance(config, dict) else list(config or [])

    for p in peers:
        if peer_identity(p) == ident:
            return p

    if ident.startswith("device:"):
        did = ident.split(":", 1)[1]
        for p in peers:
            if str(p.get("device_id", "")).strip().lower() == did:
                return p
    elif ident.startswith("endpoint:"):
        rest = ident.split(":", 1)[1]
        host, _, port = rest.rpartition(":")
        for p in peers:
            try:
                p_port = str(int(p.get("port", DEFAULT_PORT) or DEFAULT_PORT))
            except (TypeError, ValueError):
                p_port = str(DEFAULT_PORT)
            if str(p.get("host", "")) == host and p_port == port:
                return p
    return None


# ── Hotkey list construction / migration ────────────────────────────
def default_hotkeys(peers):
    hk = []
    for i, p in enumerate(peers):
        if i < 9:
            hk.append({
                "action": make_forward_action(p),
                "mods": MOD_CTRL | MOD_ALT,
                "key": 0x31 + i,
                "label": f"Forward to {peer_display_name(p)}",
            })
    hk.append({
        "action": RETURN_ACTION,
        "mods": MOD_CTRL | MOD_ALT,
        "key": 0x30,
        "label": "Return to local",
    })
    return hk


def migrate_hotkeys(config):
    """Convert legacy ``forward_<index>`` actions to stable identities.

    Returns True if anything changed.
    """
    changed = False
    peers = config.get("peers", [])
    for hk in config.get("hotkeys", []) or []:
        action = hk.get("action", "")
        fixed = normalize_forward_action(action)
        if fixed != action:
            hk["action"] = action = fixed
            changed = True
        m = _LEGACY_FORWARD_RE.match(action or "")
        if not m:
            continue
        idx = int(m.group(1))
        if idx < len(peers):
            hk["action"] = make_forward_action(peers[idx])
            hk["label"] = f"Forward to {peer_display_name(peers[idx])}"
        else:
            hk["action"] = UNRESOLVED_ACTION
            base = hk.get("label", "Forward")
            hk["label"] = base if "ungültig" in base else f"{base} (ungültig)"
        changed = True
    return changed


def ensure_return_local(config):
    hotkeys = config.setdefault("hotkeys", [])
    if any(is_return_action(hk.get("action")) for hk in hotkeys):
        return False
    hotkeys.append({
        "action": RETURN_ACTION,
        "mods": MOD_CTRL | MOD_ALT,
        "key": 0x30,
        "label": "Return to local",
    })
    return True


def add_missing_peer_hotkeys(config):
    """Give every peer without a forward hotkey a fresh one on a free number key."""
    changed = False
    peers = config.get("peers", [])
    hotkeys = config.setdefault("hotkeys", [])

    existing = set()
    used_keys = set()
    for hk in hotkeys:
        ident = parse_forward_action(hk.get("action", ""))
        if ident:
            existing.add(ident)
        if isinstance(hk.get("key"), int):
            used_keys.add(hk["key"])

    for p in peers:
        ident = peer_identity(p)
        if ident in existing:
            continue
        free = next((k for k in range(0x31, 0x3A) if k not in used_keys), None)
        hotkeys.append({
            "action": make_forward_action(p),
            "mods": MOD_CTRL | MOD_ALT,
            "key": free if free is not None else 0,
            "label": f"Forward to {peer_display_name(p)}",
        })
        existing.add(ident)
        if free is not None:
            used_keys.add(free)
        changed = True
    return changed


def refresh_hotkey_labels(config):
    """Keep labels in sync with the resolved peer (rename support).

    A resolved hotkey also keeps the peer's name in ``target_name``, so it can
    be bound to the same PC again after its identity changed
    (``rebind_orphaned_forward_hotkeys``).
    """
    changed = False
    for hk in config.get("hotkeys", []) or []:
        action = hk.get("action", "")
        if not is_forward_action(action):
            continue
        peer = resolve_peer_by_action(config, action)
        if peer is not None:
            new_label = f"Forward to {peer_display_name(peer)}"
            if hk.get("target_name") != peer_display_name(peer):
                hk["target_name"] = peer_display_name(peer)
                changed = True
        else:
            new_label = "Forward (ungültiges Ziel)"
        if hk.get("label") != new_label:
            hk["label"] = new_label
            changed = True
    return changed


_FORWARD_LABEL_RE = re.compile(r"^Forward to (.+)$")


def _hotkey_target_name(hk):
    name = str(hk.get("target_name") or "").strip()
    if not name:
        m = _FORWARD_LABEL_RE.match(str(hk.get("label") or "").strip())
        name = m.group(1).strip() if m else ""
    return name.lower()


def rebind_orphaned_forward_hotkeys(config):
    """Point forward hotkeys whose target vanished at the same PC under its new identity.

    BOOK-Viktor 27.11.: the peer entry lost its device ID (removed and typed in
    again by address, now ``endpoint:192.168.8.18:45781``) while Ctrl+Alt+1
    still said ``forward_peer:device:98194f67`` and was skipped as invalid. A
    hotkey without a target is bound to a peer that has no forward hotkey of
    its own when the stored name (``target_name`` or the label ``Forward to
    <name>``) names exactly that peer, or, without a usable name, when exactly
    one such hotkey and exactly one such peer are left. Returns True when
    something changed.
    """
    peers = [p for p in config.get("peers") or [] if isinstance(p, dict)]
    hotkeys = [hk for hk in config.get("hotkeys") or [] if isinstance(hk, dict)]
    bound, orphans = set(), []
    for hk in hotkeys:
        action = hk.get("action", "")
        if not is_forward_action(action):
            continue
        peer = resolve_peer_by_action(config, action)
        if peer is None:
            orphans.append(hk)
        else:
            bound.add(id(peer))
    free = [p for p in peers if id(p) not in bound]
    if not orphans or not free:
        return False

    def names(peer):
        return {str(peer.get(k) or "").strip().lower()
                for k in ("name", "display_name", "host")} - {""}

    changed = False
    unnamed = []
    for hk in orphans:
        wanted = _hotkey_target_name(hk)
        if not wanted:
            unnamed.append(hk)
            continue
        matches = [p for p in free if wanted in names(p)]
        if len(matches) != 1:
            continue
        hk["action"] = make_forward_action(matches[0])
        hk["target_name"] = peer_display_name(matches[0])
        free.remove(matches[0])
        changed = True
    if len(unnamed) == 1 and len(free) == 1 and len(orphans) == 1:
        unnamed[0]["action"] = make_forward_action(free[0])
        unnamed[0]["target_name"] = peer_display_name(free[0])
        changed = True
    return changed


def sync_hotkeys(config):
    """Full normalisation pass. Returns True if the config was modified."""
    if not isinstance(config.get("hotkeys"), list) or not config.get("hotkeys"):
        config["hotkeys"] = default_hotkeys(config.get("peers", []))
        return True
    changed = False
    changed |= migrate_hotkeys(config)
    changed |= rebind_orphaned_forward_hotkeys(config)
    changed |= add_missing_peer_hotkeys(config)
    changed |= ensure_return_local(config)
    changed |= refresh_hotkey_labels(config)
    return changed


def hotkey_is_valid(config, hk):
    action = hk.get("action", "")
    if is_return_action(action):
        return True
    if is_forward_action(action):
        return resolve_peer_by_action(config, action) is not None
    return False


def hotkey_registration_error(config, hk):
    """Return ``None`` if a hotkey may be registered at OS level, else a reason.

    A hotkey is only registrable when it has a real key AND its action resolves:
    ``return_local`` is always valid; ``forward_peer:<id>`` is valid only when the
    identity resolves to a current peer; ``key == 0`` (or non-int) is never valid.
    """
    key = hk.get("key", 0)
    mouse = hk.get("mouse")
    if mouse is None and (not isinstance(key, int) or key == 0):
        return "no key assigned"
    action = hk.get("action", "")
    if is_return_action(action):
        return None
    if is_forward_action(action):
        if resolve_peer_by_action(config, action) is None:
            return unresolved_forward_reason(action)
        return None
    if _IDENTITY_FORWARD_RE.match(str(action or "")):
        return unresolved_forward_reason(normalize_forward_action(action))
    return f"unknown action: {action!r}"


def unresolved_forward_reason(action):
    """Plain sentence for a forward hotkey whose PC is not in the peer list (WebGUI, red)."""
    ident = parse_forward_action(action) or "?"
    return (f"forward target does not resolve to a peer: the PC ({ident}) is no longer in "
            "the peer list. Choose the PC again for this hotkey in Settings and save.")


# ── Connector reconciliation (host/port change detection) ───────────
def diff_connectors(current, desired):
    """Reconcile running connectors against the desired peer set.

    ``current`` and ``desired`` map a stable connector token (peer identity) to
    an ``(host, port)`` tuple. A token whose address changed must be stopped and
    restarted so the connector never keeps dialing a stale host/port.

    Returns ``(to_stop, to_start)`` sets of tokens.
    """
    to_stop = set()
    to_start = set()
    for token, addr in current.items():
        if token not in desired:
            to_stop.add(token)          # peer removed
        elif tuple(desired[token]) != tuple(addr):
            to_stop.add(token)          # host/port changed -> restart
            to_start.add(token)
    for token in desired:
        if token not in current:
            to_start.add(token)         # new peer
    return to_stop, to_start


def index_by_identity(rows):
    """Index runtime peer-status rows by their stable ``identity`` field.
    Rows without an identity are skipped. Used by the GUI so profile rows map to
    live connections by identity, never by (possibly duplicated) display name.
    """
    out = {}
    for row in rows or []:
        ident = row.get("identity") if isinstance(row, dict) else None
        if ident:
            out[ident] = row
    return out


def should_suppress_input(forwarding_active, peer_connected):
    """Whether a local input event may be suppressed (swallowed).

    Fail-safe rule: local input may only be swallowed when forwarding is active
    AND a peer is actually connected. In every other case (no profile active,
    peer disconnected, or a send failure that deactivates forwarding) the event
    must stay local so the machine never becomes unusable.
    """
    return bool(forwarding_active and peer_connected)


def get_interaction_target(forwarding_active, active_peer_identity):
    """Return the JSON-ready local or active remote overlay interaction target."""
    identity = (active_peer_identity.strip()
                if isinstance(active_peer_identity, str) else "")
    if forwarding_active and identity:
        return {"kind": "remote", "identity": identity}
    return {"kind": "local", "identity": "local"}


# ── HotkeyBinding ───────────────────────────────────────────────────
class HotkeyBinding:
    """One peer hotkey: a key (``key``) or a mouse button (``mouse``, key 0)."""
    __slots__ = ("action", "mods", "key", "label", "mouse")

    def __init__(self, action, mods, key, label="", mouse=None):
        self.action = action
        self.mods = mods
        self.key = key
        self.label = label
        self.mouse = mouse

    def matches(self, mods, vk):
        return self.mouse is None and bool(self.key) and self.mods == mods and self.key == vk

    def trigger(self):
        """``input_trigger`` form, ``None`` when no key or button is assigned."""
        if self.mouse:
            return {"mods": self.mods, "mouse": self.mouse}
        if isinstance(self.key, int) and self.key:
            return {"mods": self.mods, "vk": self.key}
        return None

    def display(self):
        if self.mouse:
            import input_trigger  # local: input_trigger imports this module
            return input_trigger.display(self.trigger())
        return format_hotkey(self.mods, self.key)

    def __repr__(self):
        return f"HotkeyBinding(action={self.action!r}, hotkey={self.display()!r})"


def load_hotkeys(cfg):
    raw = cfg.get("hotkeys")
    if not raw:
        raw = default_hotkeys(cfg.get("peers", []))
        cfg["hotkeys"] = raw
    return [
        HotkeyBinding(
            h["action"],
            h.get("mods", MOD_CTRL | MOD_ALT),
            h["key"],
            h.get("label", h["action"]),
            h.get("mouse") or None,
        )
        for h in raw
    ]


# ── Mouse scaling ───────────────────────────────────────────────────
def scale_mouse_point(x, y, source_spec, target_spec):
    """Map an absolute source-screen point onto the target screen.

    Both specs are dicts with left/top/width/height. When either is missing the
    original coordinates are returned unchanged.
    """
    if not isinstance(source_spec, dict) or not isinstance(target_spec, dict):
        return x, y

    src_left = int(source_spec.get("left", 0))
    src_top = int(source_spec.get("top", 0))
    src_width = max(1, int(source_spec.get("width", 1)))
    src_height = max(1, int(source_spec.get("height", 1)))

    tgt_left = int(target_spec.get("left", 0))
    tgt_top = int(target_spec.get("top", 0))
    tgt_width = max(1, int(target_spec.get("width", 1)))
    tgt_height = max(1, int(target_spec.get("height", 1)))

    rel_x = (x - src_left) / max(1, src_width - 1)
    rel_y = (y - src_top) / max(1, src_height - 1)
    # Clamp into the [0, 1] range so events can never leave the target screen.
    rel_x = min(1.0, max(0.0, rel_x))
    rel_y = min(1.0, max(0.0, rel_y))
    return (
        tgt_left + rel_x * max(1, tgt_width - 1),
        tgt_top + rel_y * max(1, tgt_height - 1),
    )


def normalize_absolute(value, origin, size):
    """Normalise an absolute coordinate to the 0..65535 SendInput range."""
    span = max(1, int(size) - 1)
    norm = round((value - origin) * 65535 / span)
    return int(max(0, min(65535, norm)))


# ── Relative moves of the controlling PC as real positions here ─────
# Viktor 30.11.: on the controlled PC the pointer ended lower than the preview
# showed. A relative SendInput move goes through this PC's own pointer speed
# and "Enhance pointer precision" once more, after the controlling PC's mouse
# already applied its own: fast moves went further than the hand. The target
# therefore turns every received move into an absolute position (its real
# pointer + dx/dy) and injects that, so the pointer moves 1:1 like on the
# controlling PC.
ABSOLUTE_TRUST_SECONDS = 0.1


def absolute_from_pixel(value, origin, size):
    """0..65535 SendInput coordinate that lands exactly on pixel ``value``.

    Aims at the pixel's centre, so Windows' mapping (``n * size / 65536``)
    gives back the same pixel; ``normalize_absolute`` can land one pixel off,
    which a chain of moves would add up.
    """
    size = max(1, int(size))
    norm = ((2 * (int(value) - int(origin)) + 1) * 65536) // (2 * size)
    return int(max(0, min(65535, norm)))


def pixel_from_absolute(norm, origin, size):
    """Pixel Windows moves to for the 0..65535 coordinate ``norm`` (for tests and checks)."""
    return int(origin) + (int(norm) * max(1, int(size))) // 65536


def clamp_to_rect(x, y, rect):
    """``(x, y)`` pushed inside ``rect`` (``left/top/width/height``); unchanged without a rect."""
    if not isinstance(rect, dict):
        return int(x), int(y)
    left, top = int(rect.get("left", 0)), int(rect.get("top", 0))
    right = left + max(1, int(rect.get("width", 1))) - 1
    bottom = top + max(1, int(rect.get("height", 1))) - 1
    return int(min(max(int(x), left), right)), int(min(max(int(y), top), bottom))


class AbsoluteMoveTracker:
    """Where a received relative move puts the pointer of this PC.

    ``target(dx, dy, real, clamp)`` starts from the position this tracker
    injected last when that was less than ``trust_seconds`` ago (Windows may
    not have moved the pointer there yet, so ``real`` can still be the older
    point), else from ``real`` (``GetCursorPos``: a local mouse, an
    application or a ``SetCursorPos`` moved it in between). ``clamp(x, y)``
    keeps the point on a monitor, like Windows does with a real mouse.
    Returns ``(x, y)`` or ``None`` when no start point is known.
    """

    def __init__(self, trust_seconds=ABSOLUTE_TRUST_SECONDS, clock=time.monotonic):
        self.trust_seconds = float(trust_seconds)
        self.clock = clock
        self._lock = threading.Lock()
        self._expected = None
        self._at = 0.0

    def reset(self):
        with self._lock:
            self._expected = None

    def target(self, dx, dy, real, clamp=None):
        now = self.clock()
        with self._lock:
            base = self._expected if (self._expected is not None
                                      and now - self._at < self.trust_seconds) else real
            if base is None:
                return None
            x, y = int(base[0]) + int(dx), int(base[1]) + int(dy)
            if clamp is not None:
                x, y = clamp(x, y)
            self._expected = (int(x), int(y))
            self._at = now
            return self._expected


class MoveTally:
    """Sum of the relative moves of one control session (diagnosis at the edge switch).

    ``reset(start, screen)`` at the entry: ``start`` is where the pointer of
    the controlled PC was put, ``screen`` that PC's virtual screen. ``add``
    counts every move; ``estimate()`` is where the moves alone put the
    pointer (start + sum, held inside the screen step by step as a real
    pointer is), ``None`` without a known start.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self.reset()

    def reset(self, start=None, screen=None):
        with self._lock:
            self.start = point_or_none(start)
            self.screen = screen_or_none(screen)
            self.dx = self.dy = self.moves = 0
            self._pos = self.start

    def add(self, dx, dy):
        with self._lock:
            self.dx += int(dx)
            self.dy += int(dy)
            self.moves += 1
            if self._pos is not None:
                self._pos = clamp_to_rect(self._pos[0] + int(dx), self._pos[1] + int(dy), self.screen)

    def estimate(self):
        with self._lock:
            return self._pos

    def snapshot(self):
        with self._lock:
            return {"start": list(self.start) if self.start else None,
                    "estimate": list(self._pos) if self._pos else None,
                    "dx": self.dx, "dy": self.dy, "moves": self.moves}


def point_or_none(value):
    """``(x, y)`` of a two-integer list/tuple from a peer, else ``None``."""
    if isinstance(value, (list, tuple)) and len(value) == 2 and all(
            isinstance(v, int) and not isinstance(v, bool) and abs(v) <= 1 << 20 for v in value):
        return int(value[0]), int(value[1])
    return None


def screen_or_none(value):
    """A screen rectangle from a peer (``left/top/width/height`` integers), else ``None``."""
    if not isinstance(value, dict):
        return None
    out = {}
    for key in ("left", "top", "width", "height"):
        v = value.get(key)
        if not isinstance(v, int) or isinstance(v, bool) or abs(v) > 1 << 20:
            return None
        out[key] = v
    return out if out["width"] >= 1 and out["height"] >= 1 else None


def edge_return_diagnosis(reported, estimate, tally=None):
    """One log sentence: estimated against reported pointer position at an edge switch.

    ``reported`` is the real position the controlled PC measured,
    ``estimate`` what the sum of the moves gives; ``tally`` a
    ``MoveTally.snapshot()`` for the counts.
    """
    reported = point_or_none(list(reported) if reported else None)
    estimate = point_or_none(list(estimate) if estimate else None)
    parts = [f"reported {reported[0]},{reported[1]}" if reported else "reported position unknown"]
    if estimate:
        parts.append(f"estimated {estimate[0]},{estimate[1]}")
    else:
        parts.append("no estimate (start point unknown)")
    if isinstance(tally, dict):
        parts.append(f"from {tally.get('moves', 0)} move(s) sum dx={tally.get('dx', 0)} dy={tally.get('dy', 0)}")
    if reported and estimate:
        parts.append(f"difference {reported[0] - estimate[0]},{reported[1] - estimate[1]} px")
    return ", ".join(parts)


# ── Mouse smoothing / coalescing ────────────────────────────────────
DEFAULT_MOUSE_SETTINGS = {
    "flush_interval_ms": 6,      # how often accumulated moves are flushed
    "max_batch_ms": 12,          # hard upper bound on move latency under load
    "sensitivity": 1.0,          # multiplier on raw hardware deltas
    "accumulate_subpixel": True, # keep fractional remainders so slow moves survive
}


def mouse_settings(config):
    """Return normalised mouse settings merged with defaults.

    Reads the optional ``"mouse"`` block from the config and clamps values into
    sane ranges so a bad config can never make the sender spin or stall.
    """
    raw = {}
    if isinstance(config, dict):
        raw = config.get("mouse") or {}
    out = dict(DEFAULT_MOUSE_SETTINGS)
    if isinstance(raw, dict):
        for k in out:
            if k in raw and raw[k] is not None:
                out[k] = raw[k]
    # Clamp.
    try:
        out["flush_interval_ms"] = max(1, min(100, int(out["flush_interval_ms"])))
    except (TypeError, ValueError):
        out["flush_interval_ms"] = DEFAULT_MOUSE_SETTINGS["flush_interval_ms"]
    try:
        out["max_batch_ms"] = max(out["flush_interval_ms"], min(200, int(out["max_batch_ms"])))
    except (TypeError, ValueError):
        out["max_batch_ms"] = DEFAULT_MOUSE_SETTINGS["max_batch_ms"]
    try:
        out["sensitivity"] = max(0.1, min(10.0, float(out["sensitivity"])))
    except (TypeError, ValueError):
        out["sensitivity"] = DEFAULT_MOUSE_SETTINGS["sensitivity"]
    out["accumulate_subpixel"] = bool(out["accumulate_subpixel"])
    return out


def resolve_mouse_settings(config, peer):
    """Per-profile mouse settings: peer['mouse'] overlaid on the global 'mouse'.

    Order of precedence (lowest to highest): DEFAULT_MOUSE_SETTINGS < config['mouse']
    < peer['mouse']. So a peer can be tuned (e.g. slower / smoother) independently.
    """
    merged = mouse_settings(config)  # defaults + global, already clamped
    peer_mouse = {}
    if isinstance(peer, dict):
        peer_mouse = peer.get("mouse") or {}
    if isinstance(peer_mouse, dict) and peer_mouse:
        for k in DEFAULT_MOUSE_SETTINGS:
            if k in peer_mouse and peer_mouse[k] is not None:
                merged[k] = peer_mouse[k]
        # Re-clamp after overlaying the peer values.
        merged = mouse_settings({"mouse": merged})
    return merged


class MouseCoalescer:
    """Accumulates relative mouse deltas and flushes integer (dx, dy) batches.

    Many small hardware moves within one flush interval are merged into a single
    ``mousemove`` event, drastically reducing the number of network sends and
    SendInput calls (the main jitter source) while preserving the total travel.
    Sub-pixel remainders are carried over so slow / high-sensitivity-scaled moves
    never silently vanish.
    """

    def __init__(self, sensitivity=1.0, accumulate_subpixel=True):
        self.sensitivity = float(sensitivity)
        self.accumulate_subpixel = bool(accumulate_subpixel)
        self._ax = 0.0   # accumulated (scaled) delta not yet emitted
        self._ay = 0.0
        self._rx = 0.0   # sub-pixel remainder carried across flushes
        self._ry = 0.0
        self.pending = False

    def add(self, dx, dy):
        self._ax += dx * self.sensitivity
        self._ay += dy * self.sensitivity
        self.pending = True

    def flush(self):
        """Return (dx, dy) integer delta to send, or None if nothing to move."""
        if not self.pending:
            return None
        fx = self._ax + self._rx
        fy = self._ay + self._ry
        idx = int(fx)   # truncation toward zero (keeps sign correct)
        idy = int(fy)
        if self.accumulate_subpixel:
            self._rx = fx - idx
            self._ry = fy - idy
        else:
            self._rx = 0.0
            self._ry = 0.0
        self._ax = 0.0
        self._ay = 0.0
        self.pending = False
        if idx == 0 and idy == 0:
            return None
        return (idx, idy)

    def clear(self):
        self._ax = self._ay = 0.0
        self._rx = self._ry = 0.0
        self.pending = False


# ── Protocol framing (4-byte BE length + JSON) ──────────────────────
def pack_frame(msg):
    data = json.dumps(msg).encode("utf-8")
    if len(data) > MAX_FRAME_SIZE:
        raise ValueError(f"frame too large to send: {len(data)} > {MAX_FRAME_SIZE} bytes")
    return struct.pack("!I", len(data)) + data


def recv_exact(sock, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("connection closed")
        buf.extend(chunk)
    return bytes(buf)


def send_msg(sock, msg):
    sock.sendall(pack_frame(msg))


def recv_msg(sock):
    n = struct.unpack("!I", recv_exact(sock, 4))[0]
    if n > MAX_FRAME_SIZE:
        raise ValueError(f"frame too large to receive: {n} > {MAX_FRAME_SIZE} bytes")
    return json.loads(recv_exact(sock, n).decode("utf-8"))


class FramedReader:
    """Timeout-tolerant framed message reader.

    ``read_message(timeout)`` returns a decoded message, ``None`` on timeout
    (partial data is preserved across calls so the framing never desyncs), and
    raises ``ConnectionError`` when the socket is closed.

    ``keep_timeout=True`` (peer links) waits with ``select`` and leaves the
    socket's own timeout alone: Python's socket timeout also limits
    ``sendall``, and a 1 s read poll cut large frames off in the middle on a
    busy line (``link_sender``, Viktor 29.11.).
    """

    def __init__(self, sock, keep_timeout=False):
        self.sock = sock
        self.keep_timeout = bool(keep_timeout)
        self._buf = bytearray()

    def _try_parse(self):
        if len(self._buf) < 4:
            return None
        n = struct.unpack("!I", bytes(self._buf[:4]))[0]
        if n > MAX_FRAME_SIZE:
            raise ValueError(f"frame too large: {n} > {MAX_FRAME_SIZE} bytes")
        if len(self._buf) < 4 + n:
            return None
        payload = bytes(self._buf[4:4 + n])
        del self._buf[:4 + n]
        return json.loads(payload.decode("utf-8"))

    def read_message(self, timeout):
        msg = self._try_parse()
        if msg is not None:
            return msg
        if not self.keep_timeout:
            self.sock.settimeout(timeout)
        deadline = None if timeout is None else time.monotonic() + float(timeout)
        while True:
            if self.keep_timeout:
                remaining = None if deadline is None else max(0.0, deadline - time.monotonic())
                try:
                    ready, _w, _x = select.select([self.sock], [], [], remaining)
                except (OSError, ValueError) as exc:
                    raise ConnectionError(f"connection closed: {exc}") from exc
                if not ready:
                    return None
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                return None
            if not chunk:
                raise ConnectionError("connection closed")
            self._buf.extend(chunk)
            msg = self._try_parse()
            if msg is not None:
                return msg


# ── Pressed key / button tracking for clean release ─────────────────
class PressTracker:
    """Tracks currently-pressed keys and mouse buttons so they can be released.

    Used on the source side (release events are *sent* to the peer) and on the
    target side (release events are *injected* locally) to guarantee that no key
    or button stays stuck after stop / disconnect / shutdown.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self.keys = set()
        self.buttons = set()

    def apply(self, ev):
        t = ev.get("type")
        with self._lock:
            if t == "key":
                self.keys.add(ev["code"])
            elif t == "key_up":
                self.keys.discard(ev["code"])
            elif t == "mousedown":
                self.buttons.add(ev["button"])
            elif t == "mouseup":
                self.buttons.discard(ev["button"])

    def release_events(self):
        """Return synthetic release events and clear the tracked state."""
        with self._lock:
            evs = [{"type": "key_up", "code": c} for c in sorted(self.keys)]
            evs += [{"type": "mouseup", "button": b} for b in sorted(self.buttons)]
            self.keys.clear()
            self.buttons.clear()
        return evs

    def snapshot(self):
        """Return pressed state without releasing or otherwise mutating it."""
        with self._lock:
            return {
                "keys": sorted(self.keys),
                "buttons": sorted(self.buttons),
                "active": bool(self.keys or self.buttons),
            }

    def has_active(self):
        with self._lock:
            return bool(self.keys or self.buttons)

    def clear(self):
        with self._lock:
            self.keys.clear()
            self.buttons.clear()
