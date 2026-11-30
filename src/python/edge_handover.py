"""Who controls whom at a screen edge, and back home without a dead state.

Pure module (no Windows calls): the tray runs it, the unit tests drive both
PCs with it (Viktor 30.11.).

The case it is built for: BOOK controls LAPTOP (LAPTOP is north of BOOK on
BOOK's Display page), and on LAPTOP's page BOOK sits in the east, not in the
south. The mouse of BOOK, driving LAPTOP's pointer, reaches LAPTOP's east
edge. Before, LAPTOP started its own switch to BOOK there although nobody sat
at LAPTOP; both PCs briefly reported "forwarding active", the edge session
of one side was cancelled before the other had set it up, and BOOK was left
with a pointer that moved but did not click.

Now:

* A PC that is being controlled never starts its own switch from a pointer
  the other PC drives. An edge that leads back to the controlling PC (by
  this PC's own layout) sends ``edge_home`` instead: the controlling PC ends
  forwarding, puts its own pointer at its edge that faces this PC and works
  locally at once. A person sitting at the controlled PC (its own mouse moved
  just now) still takes over as before, but the other side is asked to stop
  first, then the edge switch starts.
* A controlling PC that receives ``edge_enter`` from the PC it is driving
  (an older FlowShift there) treats it the same way and answers
  ``controlled_by_you`` so the other PC does not start forwarding.
* ``ControlWatchdog``: if for more than about 1.5 s it is unclear who controls
  (both sides forwarding, forwarding without a link, hooks left running, an
  edge session without control, an ``edge_home`` without an answer), the PC
  falls back to local and says so in the Event Log.
* Arrangement check: both PCs announce which peer sits at which of their
  edges (``display_edges``); a peer that is not mirrored gets a hint on the
  Peers and Display pages with a "Mirror arrangement" button.
"""

import re

DISPLAY_EDGES = ("north", "south", "east", "west")
_OPPOSITE = {"north": "south", "south": "north", "east": "west", "west": "east"}

MSG_EDGE_HOME = "edge_home"
MSG_LAYOUT_INFO = "layout_info"
# Reject code for an edge_enter that came from the PC this one is driving.
REJECT_CONTROLLED_BY_YOU = "controlled_by_you"

# A physical (not injected) mouse move this recent means a person sits here.
LOCAL_INPUT_WINDOW_S = 0.5
# Forwarded mouse movement this recent: the pointer over there is driven from here.
FORWARDED_INPUT_WINDOW_S = 0.5

# Watchdog limits (seconds): "unclear for longer than 1 to 2 s".
WATCHDOG_BOTH_ACTIVE_S = 1.5
WATCHDOG_NOT_READY_S = 2.0
WATCHDOG_HOOKS_S = 1.5
# An older source asks its target to stop for up to 3 s before fwd_state.
WATCHDOG_STALE_TARGET_S = 4.0
WATCHDOG_HOME_S = 1.5

# Decisions for a pointer at an edge of a PC that is being controlled.
EDGE_RETURN = "return"        # classic edge_return over the session's entry edge
EDGE_HOME = "home"            # edge leads to the controlling PC: send edge_home
EDGE_TAKEOVER = "takeover"    # a person here moved the mouse: normal switch
EDGE_IGNORE = "ignore"        # remote-driven pointer at an edge to a third PC / none

_DEVICE_ID = re.compile(r"^[0-9a-f]{4,64}$")


def opposite_edge(edge):
    return _OPPOSITE.get(str(edge or "").strip().lower())


def _edge(edge):
    edge = str(edge or "").strip().lower()
    return edge if edge in DISPLAY_EDGES else None


def device_id_of(identity):
    """``device:<id>`` -> ``<id>`` (lower case), else ``""``."""
    text = str(identity or "").strip().lower()
    if text.startswith("device:"):
        text = text[len("device:"):]
        return text if _DEVICE_ID.match(text) else ""
    return ""


# ── Decisions at the edge ───────────────────────────────────────────

def controlled_edge_decision(edge, edge_leads_to_controller, local_input_recent,
                             session_entry_edge=None):
    """What a controlled PC does when its pointer reaches ``edge``.

    ``edge_leads_to_controller``: by this PC's own layout the edge names the PC
    that is driving it. ``local_input_recent``: this PC's own mouse moved just now (a person sits
    here). ``session_entry_edge``: the entry edge of the running edge session
    (None after a hotkey switch).
    """
    edge = _edge(edge)
    if edge is None:
        return EDGE_IGNORE
    if session_entry_edge and edge == _edge(session_entry_edge):
        return EDGE_RETURN
    if not edge_leads_to_controller:
        # A third PC or nothing: no chain of switches from a controlled PC
        # (a person here uses the hotkey for a third PC).
        return EDGE_IGNORE
    return EDGE_TAKEOVER if local_input_recent else EDGE_HOME


def incoming_enter_decision(forwarding_to_sender, forwarded_input_recent):
    """``edge_enter`` from a peer while this PC may be driving that peer.

    Returns ``"home"`` (the pointer there is driven from here: end forwarding,
    come home, reject with ``controlled_by_you``), ``"takeover"`` (a person
    there moved its own mouse: stop forwarding first, then accept) or
    ``"normal"`` (this PC does not drive the sender).
    """
    if not forwarding_to_sender:
        return "normal"
    return "home" if forwarded_input_recent else "takeover"


def home_edge(controlled_exit_edge):
    """Edge of this (controlling) PC where its pointer comes home.

    The pointer enters as the other PC's layout shows it: out over its east
    edge, in over this PC's west edge, so the hand keeps moving the same way.
    With a mirrored arrangement that is also the edge this PC's own layout
    gives the other PC.
    """
    return opposite_edge(controlled_exit_edge) or "west"


def home_message(exit_edge, orthogonal_position, session_id="", source_identity=""):
    """``edge_home`` sent by the controlled PC to the PC driving it."""
    try:
        orth = max(0.0, min(1.0, float(orthogonal_position)))
    except (TypeError, ValueError):
        orth = 0.5
    return {
        "type": MSG_EDGE_HOME,
        "exit_edge": _edge(exit_edge) or "",
        "orthogonal_position": orth,
        "session_id": str(session_id or "")[:64],
        "source_identity": str(source_identity or "")[:128],
    }


def parse_home_message(msg):
    """Validated ``(exit_edge, orthogonal_position, session_id)`` or None."""
    if not isinstance(msg, dict) or msg.get("type") != MSG_EDGE_HOME:
        return None
    edge = _edge(msg.get("exit_edge"))
    if edge is None:
        return None
    try:
        orth = max(0.0, min(1.0, float(msg.get("orthogonal_position", 0.5))))
    except (TypeError, ValueError):
        orth = 0.5
    return edge, orth, str(msg.get("session_id") or "")[:64]


# ── Watchdog ────────────────────────────────────────────────────────

class ControlWatchdog:
    """Falls back to local when it stays unclear who controls.

    ``observe(now, **state)`` is called often (edge watcher, every 40 ms) and
    returns the actions due now, each ``(action, reason, message)``:

    * ``("local", ...)``: end forwarding here (``deactivate_forward``);
    * ``("stop_hooks", ...)``: forwarding is off but the hooks still run;
    * ``("clear_target", ...)``: an edge session as target although the other
      PC does not control this one;
    * ``("ask_release", ...)``: ``edge_home`` sent, still controlled: ask the
      other PC to stop (``fwd_control request_deactivate``, older PCs too).

    Every condition fires once per episode and re-arms when it is gone.
    """

    def __init__(self):
        self._since = {}
        self._fired = set()
        self._home = None   # (identity, sent_at)

    def note_home_sent(self, identity, now):
        self._home = (str(identity or ""), float(now))

    def home_pending(self):
        return self._home[0] if self._home else None

    def _check(self, key, condition, now, limit):
        if not condition:
            self._since.pop(key, None)
            self._fired.discard(key)
            return False
        start = self._since.setdefault(key, now)
        if key in self._fired or now - start < limit:
            return False
        self._fired.add(key)
        return True

    def observe(self, now, local_active=False, active_peer="", active_peer_controls_us=False,
                forwarding_ready=True, hooks_running=False, target_session_source="",
                target_source_controls_us=False, controlled_by=""):
        actions = []
        peer = str(active_peer or "")
        if self._check("both", bool(local_active and active_peer_controls_us), now,
                       WATCHDOG_BOTH_ACTIVE_S):
            actions.append(("local", "watchdog-both-active",
                            f"control watchdog: this PC and {peer} were both controlling "
                            "each other; back to local input here"))
        if self._check("not_ready", bool(local_active and not forwarding_ready), now,
                       WATCHDOG_NOT_READY_S):
            actions.append(("local", "watchdog-no-link",
                            f"control watchdog: forwarding to {peer} without a usable link; "
                            "back to local input here"))
        if self._check("hooks", bool(hooks_running and not local_active), now, WATCHDOG_HOOKS_S):
            actions.append(("stop_hooks", "watchdog-hooks",
                            "control watchdog: input hooks still ran after forwarding ended; stopped"))
        source = str(target_session_source or "")
        if self._check("stale_target", bool(source and not target_source_controls_us), now,
                       WATCHDOG_STALE_TARGET_S):
            actions.append(("clear_target", "watchdog-stale-target",
                            f"control watchdog: edge session from {source} without control "
                            "from there; session cleared"))
        if self._home is not None:
            identity, sent_at = self._home
            still = str(controlled_by or "") == identity and bool(identity)
            if not still:
                self._home = None
            elif now - sent_at >= WATCHDOG_HOME_S:
                self._home = None
                actions.append(("ask_release", "watchdog-home",
                                f"control watchdog: {identity} did not end control after the "
                                "mouse came back over the edge; asked it to stop"))
        return actions


# ── Arrangement of both PCs ─────────────────────────────────────────

def wire_edges(layout, peers):
    """``{edge: device_id}`` of this PC's layout for ``display_edges``.

    Only peers with a known device ID (an entry still typed in by address is
    left out); ``peers`` are normalized config peers.
    """
    out = {}
    edges = (layout or {}).get("edges") or {}
    for edge in DISPLAY_EDGES:
        cfg = edges.get(edge)
        if not isinstance(cfg, dict):
            continue
        ident = str(cfg.get("peer_identity") or "").strip()
        did = device_id_of(ident)
        if not did:
            for peer in peers or []:
                if not isinstance(peer, dict):
                    continue
                if ident and ident in (str(peer.get("identity") or ""), str(peer.get("name") or "")):
                    did = str(peer.get("device_id") or "").strip().lower()
                    break
        if did and _DEVICE_ID.match(did):
            out[edge] = did
    return out


def parse_wire_edges(value):
    """Validated ``{edge: device_id}`` from a peer, None when it sent none."""
    if not isinstance(value, dict):
        return None
    out = {}
    for edge, did in list(value.items())[:8]:
        edge = _edge(edge)
        did = str(did or "").strip().lower()
        if edge and _DEVICE_ID.match(did):
            out[edge] = did
    return out


def arrangement_mismatch(own_edges, own_device_id, peer_device_id, remote_edges):
    """Compare this PC's edges with the peer's for the pair.

    ``own_edges`` / ``remote_edges`` are ``{edge: device_id}``. Returns None
    when mirrored, not related at all, or the peer sent nothing (older
    FlowShift), else ``{"kind", "own_edges", "remote_edges", "mirror_edges",
    "can_mirror"}``: ``own_edges`` where this PC has the peer, ``remote_edges``
    where the peer has this PC, ``mirror_edges`` where this PC would put the
    peer to match it.
    """
    if remote_edges is None:
        return None
    own_device_id = str(own_device_id or "").strip().lower()
    peer_device_id = str(peer_device_id or "").strip().lower()
    if not own_device_id or not peer_device_id:
        return None
    here = sorted(e for e, d in (own_edges or {}).items() if d == peer_device_id)
    there = sorted(e for e, d in (remote_edges or {}).items() if d == own_device_id)
    if not here and not there:
        return None
    mirror = sorted(opposite_edge(e) for e in there)
    if here == mirror:
        return None
    if not there:
        kind = "missing_there"
    elif not here:
        kind = "missing_here"
    else:
        kind = "different"
    return {"kind": kind, "own_edges": here, "remote_edges": there,
            "mirror_edges": mirror, "can_mirror": bool(there)}


_EDGE_WORD = {"north": "north", "south": "south", "east": "east", "west": "west"}


def _edges_text(edges):
    return " and ".join(_EDGE_WORD.get(e, e) for e in edges) or "nowhere"


def mismatch_message(mismatch, peer_name, own_name="this PC"):
    """One sentence for the Peers and Display pages."""
    if not mismatch:
        return ""
    peer = str(peer_name or "").strip() or "the other PC"
    here = _edges_text(mismatch["own_edges"])
    there = _edges_text(mismatch["remote_edges"])
    if mismatch["kind"] == "missing_there":
        return (f"Here {peer} sits {here}, but {peer} has {own_name} at no edge. "
                f"Press \"Mirror arrangement\" on {peer}, or set it there. Switching stays safe "
                "meanwhile: the mouse only comes back over the edge you came in by.")
    mirror = _edges_text(mismatch["mirror_edges"])
    return (f"Here {peer} sits {here}, but {peer} has {own_name} {there} "
            f"(mirrored {peer} would sit {mirror} here). \"Mirror arrangement\" puts {peer} {mirror} "
            "here. Unmirrored it stays safe: an edge there that leads here brings the mouse home.")


def mirror_layout(layout, peer_identity, remote_edges_for_us):
    """Layout with ``peer_identity`` at the edges that mirror the peer's.

    The peer leaves all its other edges; an edge it moves to that named
    another peer is given to it (returned in ``replaced``). Returns
    ``(new_layout, placed_edges, replaced)``.
    """
    new = dict(layout or {})
    edges = dict((layout or {}).get("edges") or {})
    for edge in DISPLAY_EDGES:
        edges.setdefault(edge, None)
    for edge in DISPLAY_EDGES:
        cfg = edges.get(edge)
        if isinstance(cfg, dict) and cfg.get("peer_identity") == peer_identity:
            edges[edge] = None
    placed, replaced = [], []
    for remote_edge in sorted(set(remote_edges_for_us or [])):
        edge = opposite_edge(remote_edge)
        if edge is None:
            continue
        cfg = edges.get(edge)
        if isinstance(cfg, dict) and cfg.get("peer_identity") and cfg["peer_identity"] != peer_identity:
            replaced.append({"edge": edge, "peer_identity": cfg["peer_identity"]})
        edges[edge] = {"peer_identity": peer_identity, "target_entry_edge": remote_edge}
        placed.append(edge)
    new["edges"] = {edge: edges.get(edge) for edge in DISPLAY_EDGES}
    return new, placed, replaced


# ── Where a hook event comes from ───────────────────────────────────

# KBDLLHOOKSTRUCT.flags / MSLLHOOKSTRUCT.flags
LLKHF_LOWER_IL_INJECTED = 0x02
LLKHF_INJECTED = 0x10
LLMHF_INJECTED = 0x01
LLMHF_LOWER_IL_INJECTED = 0x02
# Mouse messages Windows promotes from touch or pen carry this signature.
MI_WP_SIGNATURE = 0xFF515700
_MI_WP_MASK = 0xFFFFFF00

ORIGIN_OWN = "own"            # FlowShift's own SendInput (signature): never forwarded
ORIGIN_PHYSICAL = "physical"  # keyboard, mouse, touchpad
ORIGIN_INJECTED = "injected"  # another program or driver injected it (touchpad
                              # helpers, key remappers): forwarded like physical
ORIGIN_TOUCH = "touch"        # touch screen / pen promoted to mouse: stays local


def hook_origin(kind, flags, extra_info, own_signature):
    """Origin of one low-level hook event (``kind`` ``"key"`` or ``"mouse"``).

    Only FlowShift's own signature marks an event as its own. Before, every
    event with an injected flag was left local: keys and touchpad input that a
    driver helper or key remapper re-sends never reached the other PC, and the
    keyboard check used the mouse bit values.
    """
    try:
        extra = int(extra_info) & 0xFFFFFFFFFFFFFFFF
        flags = int(flags)
    except (TypeError, ValueError):
        return ORIGIN_PHYSICAL
    if extra == int(own_signature):
        return ORIGIN_OWN
    if kind == "mouse" and (extra & _MI_WP_MASK) == MI_WP_SIGNATURE:
        return ORIGIN_TOUCH
    mask = (LLKHF_INJECTED | LLKHF_LOWER_IL_INJECTED) if kind == "key" else (
        LLMHF_INJECTED | LLMHF_LOWER_IL_INJECTED)
    return ORIGIN_INJECTED if flags & mask else ORIGIN_PHYSICAL


class InputOriginStats:
    """Counts per forwarding session what the hooks saw, for one log line."""

    def __init__(self):
        self.counts = {}

    def note(self, kind, origin):
        key = f"{kind}:{origin}"
        self.counts[key] = self.counts.get(key, 0) + 1

    def take_summary(self):
        counts, self.counts = self.counts, {}
        if not counts:
            return ""
        return ", ".join(f"{k}={counts[k]}" for k in sorted(counts))
