"""Edge handover through the productive tray wiring (Viktor 30.11.).

The real ``tray.peer_handler`` runs on one end of a socket pair, the test
plays the other PC. The arrangement is the one from Viktor's log: BOOK has
LAPTOP in the north, LAPTOP has BOOK in the east (not mirrored).

* Tray as BOOK (it controls the peer): ``edge_home`` and an ``edge_enter``
  from the PC it drives bring the mouse home (fwd_state active=False first,
  ``controlled_by_you`` for an older peer); an idle BOOK lets a person at the
  peer take over; ``deactivate_forward`` leaves a target session alone; the
  watchdog ends forwarding when both PCs say they control.
* Tray as LAPTOP (the peer controls it): its east edge sends ``edge_home``
  instead of starting its own switch, asks an older peer to stop instead,
  a person at the laptop asks the peer to stop before ``edge_enter``; an
  ``edge_cancel`` that comes before the start never leads to forwarding.
* Arrangement: the hint in the status and "Mirror arrangement".
"""
from __future__ import annotations

import ctypes
import os
import queue
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import edge_handover as eh
import platform_capabilities as pc
import runtime_model as rm

TRAY_ID = "aaaa1111"
PEER_ID = "bbbb2222"
TRAY_IDENTITY = f"device:{TRAY_ID}"
PEER_IDENTITY = f"device:{PEER_ID}"
PEER = {"name": "LAPTOP", "host": "192.0.2.10", "port": 40001, "device_id": PEER_ID}
SCREEN = {"left": 0, "top": 0, "width": 1920, "height": 1080}
_MISSING = object()


def _import_tray():
    if "tray" in sys.modules or sys.platform == "win32":
        import tray
        return tray
    saved = {name: getattr(ctypes, name, _MISSING) for name in ("windll", "WINFUNCTYPE")}
    ctypes.windll = mock.MagicMock(name="windll")
    ctypes.WINFUNCTYPE = ctypes.CFUNCTYPE
    try:
        import tray
    finally:
        for name, value in saved.items():
            if value is _MISSING:
                delattr(ctypes, name)
            else:
                setattr(ctypes, name, value)
    return tray


def wait_until(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.01)
    return predicate()


def layout(**edges):
    return {"enabled": True, "edges": {
        e: ({"peer_identity": edges[e], "target_entry_edge": rm.opposite_edge(e)} if e in edges else None)
        for e in rm.DISPLAY_EDGES}}


class _FakePeer:
    """The other PC: hello with its arrangement, then a framed read loop."""

    def __init__(self, sock, display_edges=None, edge_home=True, cancel_before_ack=False):
        self.sock = sock
        self.display_edges = display_edges
        self.edge_home = edge_home
        self.cancel_before_ack = cancel_before_ack
        self.log = []
        self.lock = threading.Lock()
        self.thread = None
        self.received = queue.Queue()

    def hello(self):
        capabilities = pc.default_capabilities("windows")
        capabilities[pc.EDGE_HOME] = self.edge_home
        msg = pc.build_hello(PEER_ID, "LAPTOP", SCREEN, "windows", "win32", "win32", capabilities,
                             port=PEER["port"])
        msg.update(app_version="test", git_commit="test", git_branch="test")
        if self.display_edges is not None:
            msg["display_edges"] = self.display_edges
        return msg

    def start(self):
        rm.send_msg(self.sock, self.hello())
        self.thread = threading.Thread(target=self._loop, name="fake-peer", daemon=True)
        self.thread.start()

    def send(self, msg):
        with self.lock:
            rm.send_msg(self.sock, msg)

    def _loop(self):
        reader = rm.FramedReader(self.sock)
        try:
            while True:
                msg = reader.read_message(0.2)
                if msg is None:
                    continue
                self.log.append(msg)
                self.received.put(msg)
                kind = msg.get("type")
                if kind == "edge_enter":
                    if self.cancel_before_ack:
                        self.send({"type": "edge_cancel", "session_id": msg["session_id"],
                                   "reason": "remote-switch"})
                    self.send({"type": "edge_enter_ack", "session_id": msg["session_id"], "ok": True})
                elif kind == "fwd_control" and msg.get("action") == "request_deactivate":
                    # It stops controlling the tray PC, then answers.
                    self.send({"type": "fwd_state", "active": False, "source_name": "LAPTOP"})
                    self.send({"type": "fwd_control_result", "action": "request_deactivate",
                               "status": "ok", "message": "deactivated"})
        except Exception:
            return

    def types(self):
        return [m.get("type") for m in list(self.log)]

    def messages(self, kind):
        return [m for m in list(self.log) if m.get("type") == kind]

    def close(self):
        for op in (lambda: self.sock.shutdown(socket.SHUT_RDWR), self.sock.close):
            try:
                op()
            except OSError:
                pass
        if self.thread:
            self.thread.join(3)


class TrayEdgeHandoverTests(unittest.TestCase):
    tray = None

    @classmethod
    def setUpClass(cls):
        cls.class_tmp = tempfile.TemporaryDirectory(prefix="fs-tray-edge-", ignore_cleanup_errors=True)
        cls.old_env = {k: os.environ.get(k) for k in ("FLOWSHIFT_LOG_DIR", "FLOWSHIFT_CONFIG")}
        os.environ["FLOWSHIFT_LOG_DIR"] = cls.class_tmp.name
        os.environ["FLOWSHIFT_CONFIG"] = os.path.join(cls.class_tmp.name, "config.json")
        cls.tray = _import_tray()

    @classmethod
    def tearDownClass(cls):
        for key, value in cls.old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        cls.class_tmp.cleanup()

    def setUp(self):
        tray = self.tray
        self.saved = {"peers": tray.istate.peers, "config": tray.istate.config,
                      "active": tray.istate.active, "active_peer": tray.istate.active_peer,
                      "edge_session": tray.istate.edge_session}
        self.addCleanup(self._restore)
        self.logs = []
        self.cursor = []
        self.saved_configs = []
        self.injected = []
        for target, value in (("_hook_mgr", mock.MagicMock(running=False)),
                              ("_clip_mgr", mock.MagicMock()),
                              ("_set_cursor_pos", lambda x, y: self.cursor.append((x, y)) or True),
                              ("_current_cursor_pos", lambda: None),
                              ("_preview_request", lambda identity: None),
                              ("get_virtual_screen_spec", lambda: dict(SCREEN)),
                              ("_monitor_rect_at", lambda x, y, work=False: dict(SCREEN)),
                              ("forward_loop_healthy", lambda: True),
                              ("save_config", lambda cfg: self.saved_configs.append(cfg)),
                              ("inject", lambda ev: self.injected.append(dict(ev))),
                              ("log", lambda level, msg: self.logs.append((level, msg)))):
            patcher = mock.patch.object(tray, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        if sys.platform != "win32":
            # A hook event handed on returns 0 here (1 means swallowed).
            patcher = mock.patch.object(tray.user32, "CallNextHookEx", mock.MagicMock(return_value=0))
            patcher.start()
            self.addCleanup(patcher.stop)
        tray.istate.peers = {}
        tray.istate.active = False
        tray.istate.active_peer = None
        tray.istate.edge_session = None
        tray.istate.edge_cooldown_until = 0.0
        tray.istate.edge_return_cooldown_until = 0.0
        tray.istate.inject_tracker.release_events()
        tray._edge_cancelled_ids.clear()
        patcher = mock.patch.object(tray, "_edge_rearm", rm.EdgeRearmGuard())
        patcher.start()
        self.addCleanup(patcher.stop)
        tray._input_times.update(local_mouse=0.0, forwarded_move=0.0)
        tray._layout_broadcast["edges"] = None
        tray._control_watchdog.__init__()
        tray.istate.config = dict(self.saved["config"])
        tray.istate.config.update({"device_id": TRAY_ID, "device_name": "BOOK",
                                   "peers": [dict(PEER)], "remote_preview": {"enabled": False}})
        self.handlers = []
        self.peers = []

    def _restore(self):
        tray = self.tray
        for peer in self.peers:
            peer.close()
        for thread in self.handlers:
            thread.join(5)
        stuck = [t.name for t in self.handlers if t.is_alive()]
        tray._clear_edge_session()
        tray.istate.peers = self.saved["peers"]
        tray.istate.config = self.saved["config"]
        tray.istate.active = self.saved["active"]
        tray.istate.active_peer = self.saved["active_peer"]
        tray.istate.edge_session = self.saved["edge_session"]
        self.assertEqual(stuck, [], "peer_handler did not end")

    # ── fixture helpers ─────────────────────────────────────────────
    def set_layout(self, **edges):
        self.tray.istate.config["display_layout"] = layout(**edges)

    def connect(self, **peer_kwargs):
        tray_end, peer_end = socket.socketpair()
        peer = _FakePeer(peer_end, **peer_kwargs)
        self.peers.append(peer)
        peer.start()
        thread = threading.Thread(target=self.tray.peer_handler,
                                  args=(tray_end, ("127.0.0.1", PEER["port"]), True),
                                  name="tray-peer-handler", daemon=True)
        thread.start()
        self.handlers.append(thread)
        self.assertTrue(wait_until(lambda: self.tray._slot_for_send(
            self.tray.find_link_by_identity(PEER_IDENTITY))), "tray never linked the peer")
        self.assertEqual(peer.received.get(timeout=5)["type"], "hello")
        return peer

    def link(self):
        return self.tray.find_link_by_identity(PEER_IDENTITY)

    def peer_address_stored(self):
        with self.tray.istate.lock:
            return any(isinstance(p, dict) and p.get("addresses")
                       for p in self.tray.istate.config.get("peers", []) or [])

    def control_tray(self, peer):
        """The peer starts controlling the tray PC (fwd_state active=True)."""
        peer.send({"type": "fwd_state", "active": True, "source_name": "LAPTOP"})
        self.assertTrue(wait_until(lambda: self.link().get("remote_forwarding_active")))

    def forward_to_peer(self):
        ok, err = self.tray._activate_forward_peer_impl(dict(PEER), "hotkey")
        self.assertTrue(ok, err)
        self.assertTrue(self.tray.istate.active)

    def edge_enter(self, peer, session_id="s-old-laptop"):
        peer.send({"type": "edge_enter", "session_id": session_id, "source_identity": PEER_IDENTITY,
                   "target_identity": TRAY_IDENTITY, "source_display_name": "LAPTOP",
                   "target_display_name": "BOOK", "source_exit_edge": "east",
                   "target_entry_edge": "west", "orthogonal_position": 0.25,
                   "source_screen": dict(SCREEN)})

    def warn_lines(self, text):
        return [m for level, m in self.logs if level == "WARN" and text in m]

    # ── tray as BOOK: it controls the peer ──────────────────────────
    def test_edge_home_from_driven_pc_ends_control_and_places_pointer(self):
        self.set_layout(north=PEER_IDENTITY)
        peer = self.connect(display_edges={"east": TRAY_ID})
        self.forward_to_peer()
        peer.send(eh.home_message("east", 0.75, "", PEER_IDENTITY))
        self.assertTrue(wait_until(lambda: not self.tray.istate.active))
        self.assertTrue(wait_until(lambda: [m for m in peer.messages("fwd_state") if m["active"] is False]))
        # Pointer at BOOK's west edge (out east over there, in west here), same height.
        self.assertEqual(self.cursor[-1], rm.edge_position_to_point("west", 0.75, SCREEN, 24))
        self.assertIn("west", self.tray._edge_rearm.held_edges())
        self.assertEqual(peer.messages("edge_cancel"), [])
        self.assertIsNone(self.tray._edge_session_active())
        self.assertTrue(any("edge home" in m for _l, m in self.logs))

    def test_edge_home_from_pc_not_controlled_is_ignored(self):
        peer = self.connect()
        peer.send(eh.home_message("east", 0.5))
        self.assertTrue(wait_until(lambda: any("edge_home from" in m for _l, m in self.logs)))
        self.assertEqual(self.cursor, [])

    def test_edge_enter_from_driven_older_pc_is_refused_after_fwd_state(self):
        self.set_layout(north=PEER_IDENTITY)
        peer = self.connect()
        self.forward_to_peer()
        self.tray._input_times["forwarded_move"] = time.monotonic()
        self.edge_enter(peer)
        reject = wait_until(lambda: peer.messages("edge_enter_reject"))
        self.assertEqual(reject[0]["error"], eh.REJECT_CONTROLLED_BY_YOU)
        types = peer.types()
        stop = [i for i, m in enumerate(peer.log) if m.get("type") == "fwd_state" and m["active"] is False]
        self.assertTrue(stop and stop[0] < types.index("edge_enter_reject"),
                        "fwd_state active=False must come before the refusal")
        self.assertFalse(self.tray.istate.active)
        self.assertIsNone(self.tray._edge_session_active())
        self.assertEqual(self.cursor[-1], rm.edge_position_to_point("west", 0.25, SCREEN, 24))

    def test_edge_enter_with_idle_controller_is_a_takeover(self):
        peer = self.connect()
        self.forward_to_peer()
        self.edge_enter(peer, "s-person-at-laptop")
        self.assertTrue(wait_until(lambda: peer.messages("edge_enter_ack")))
        types = peer.types()
        stop = [i for i, m in enumerate(peer.log) if m.get("type") == "fwd_state" and m["active"] is False]
        self.assertTrue(stop and stop[0] < types.index("edge_enter_ack"))
        session = self.tray._edge_session_active()
        self.assertEqual((session["role"], session["session_id"]), ("target", "s-person-at-laptop"))
        self.assertFalse(self.tray.istate.active)

    def test_request_deactivate_keeps_the_target_session(self):
        peer = self.connect()
        self.forward_to_peer()
        with self.tray.istate.lock:
            self.tray.istate.edge_session = {"session_id": "s-in", "role": "target",
                                             "source_identity": PEER_IDENTITY,
                                             "target_identity": TRAY_IDENTITY,
                                             "target_entry_edge": "west", "active": True}
        peer.send({"type": "fwd_control", "action": "request_deactivate", "reason": "switch-direction"})
        self.assertTrue(wait_until(lambda: peer.messages("fwd_control_result")))
        self.assertFalse(self.tray.istate.active)
        self.assertEqual(self.tray._edge_session_active()["session_id"], "s-in")
        self.assertEqual(peer.messages("edge_cancel"), [])

    def test_watchdog_ends_forwarding_when_both_control(self):
        peer = self.connect()
        self.forward_to_peer()
        self.control_tray(peer)
        now = time.monotonic()
        self.tray._edge_watch_once(pos=(900, 500), now=now)
        self.assertTrue(self.tray.istate.active)
        self.tray._edge_watch_once(pos=(900, 500), now=now + eh.WATCHDOG_BOTH_ACTIVE_S + 0.1)
        self.assertFalse(self.tray.istate.active)
        self.assertEqual(len(self.warn_lines("both controlling each other")), 1)

    def test_control_ended_releases_keys_injected_here(self):
        peer = self.connect()
        self.control_tray(peer)
        self.tray.istate.inject_tracker.apply({"type": "key", "code": 162})
        peer.send({"type": "fwd_state", "active": False, "source_name": "LAPTOP"})
        self.assertTrue(wait_until(lambda: self.injected))
        self.assertEqual(self.injected, [{"type": "key_up", "code": 162}])

    # ── tray as LAPTOP: the peer controls it ───────────────────────
    def test_driven_pointer_at_edge_to_controller_sends_edge_home(self):
        self.set_layout(east=PEER_IDENTITY)
        peer = self.connect()
        self.control_tray(peer)
        now = time.monotonic()
        self.assertEqual(self.tray._edge_watch_once(pos=(1919, 540), now=now), 0.04)
        home = wait_until(lambda: peer.messages(eh.MSG_EDGE_HOME))
        self.assertEqual(eh.parse_home_message(home[0])[:1], ("east",))
        self.assertEqual(peer.messages("edge_enter"), [])
        self.assertEqual(peer.messages("fwd_state"), [])   # never "active" from here
        self.assertFalse(self.tray.istate.active)
        # The other PC does not answer: after the limit it is asked to stop.
        self.tray._edge_watch_once(pos=(900, 540), now=now + eh.WATCHDOG_HOME_S + 0.1)
        self.assertTrue(wait_until(lambda: peer.messages("fwd_control")))
        self.assertEqual(peer.messages("fwd_control")[0]["reason"], "watchdog-home")
        self.assertEqual(len(self.warn_lines("did not end control")), 1)

    def test_driven_pointer_asks_older_controller_to_stop(self):
        self.set_layout(east=PEER_IDENTITY)
        peer = self.connect(edge_home=False)
        self.control_tray(peer)
        self.tray._edge_watch_once(pos=(1919, 540), now=time.monotonic())
        request = wait_until(lambda: peer.messages("fwd_control"))
        self.assertEqual((request[0]["action"], request[0]["reason"]), ("request_deactivate", "edge-home"))
        self.assertEqual(peer.messages(eh.MSG_EDGE_HOME), [])
        self.assertEqual(peer.messages("edge_enter"), [])
        self.assertFalse(self.tray.istate.active)

    def test_driven_pointer_at_unassigned_edge_does_nothing(self):
        self.set_layout(east=PEER_IDENTITY)
        peer = self.connect()
        self.control_tray(peer)
        for pos in ((0, 540), (900, 0), (900, 1079)):
            self.tray._edge_watch_once(pos=pos, now=time.monotonic())
        time.sleep(0.2)
        self.assertEqual([t for t in peer.types() if t not in ("hello",)], [])

    def test_person_at_controlled_pc_stops_the_other_first_then_switches(self):
        self.set_layout(east=PEER_IDENTITY)
        peer = self.connect()
        self.control_tray(peer)
        now = time.monotonic()
        self.tray._input_times["local_mouse"] = now
        self.tray._edge_watch_once(pos=(1919, 540), now=now)
        self.assertTrue(self.tray.istate.active)
        types = peer.types()
        self.assertLess(types.index("fwd_control"), types.index("edge_enter"))
        self.assertEqual(peer.messages(eh.MSG_EDGE_HOME), [])

    def test_cancel_before_the_start_never_forwards(self):
        peer = self.connect(cancel_before_ack=True)
        ok = self.tray._start_source_edge_session_impl("east", dict(PEER), 0.5, source_screen=dict(SCREEN))
        self.assertFalse(ok)
        self.assertFalse(self.tray.istate.active)
        self.assertIsNone(self.tray._edge_session_active())
        self.assertEqual([m for m in peer.messages("fwd_state") if m["active"]], [])

    # ── hooks while forwarding (Ctrl, touchpad) ─────────────────────
    def queued(self):
        events = []
        while True:
            try:
                events.append(self.tray.istate.event_queue.get_nowait())
            except queue.Empty:
                return events

    def key(self, vk, flags=0, extra=0, up=False):
        tray = self.tray
        kb = tray.KBDLLHOOKSTRUCT()
        kb.vkCode, kb.flags, kb.dwExtraInfo = vk, flags, extra
        return tray.keyboard_proc(0, tray.WM_KEYUP if up else tray.WM_KEYDOWN, ctypes.addressof(kb))

    def mouse(self, msg, data=0, flags=0, extra=0, x=0, y=0):
        tray = self.tray
        ms = tray.MSLLHOOKSTRUCT()
        ms.pt.x, ms.pt.y = x, y
        ms.mouseData, ms.flags, ms.dwExtraInfo = data, flags, extra
        return tray.mouse_proc(0, msg, ctypes.addressof(ms))

    def test_ctrl_from_a_key_remapper_is_forwarded_own_injection_is_not(self):
        self.connect()
        self.forward_to_peer()
        self.queued()
        self.assertEqual(self.key(162, flags=0x10), 1)            # LLKHF_INJECTED, other program
        self.assertEqual(self.key(0x43), 1)                        # C
        self.assertEqual(self.key(163, flags=0x01), 1)            # right Ctrl: extended bit only
        self.key(162, flags=0x10 | 0x80, up=True)
        self.assertNotEqual(self.key(0x44, flags=0x10, extra=self.tray.INJECTED_EXTRA_INFO), 1)
        self.assertEqual(self.queued(), [{"type": "key", "code": 162}, {"type": "key", "code": 0x43},
                                         {"type": "key", "code": 163}, {"type": "key_up", "code": 162}])

    def test_touchpad_input_injected_by_a_driver_helper_is_forwarded(self):
        self.connect()
        self.forward_to_peer()
        with self.tray.istate.lock:
            self.tray.istate._mouse_last_pos = (100, 100)
        self.queued()
        tray = self.tray
        self.assertEqual(self.mouse(tray.WM_MOUSEMOVE, flags=0x01, x=105, y=97), 1)
        self.assertEqual(self.mouse(tray.WM_LBUTTONDOWN, flags=0x01), 1)
        self.assertEqual(self.mouse(tray.WM_LBUTTONUP, flags=0x01), 1)
        # Touch screen promoted to mouse stays on this PC.
        self.assertNotEqual(self.mouse(tray.WM_LBUTTONDOWN, extra=0xFF515780), 1)
        self.assertEqual(self.queued(), [{"type": "mousemove", "mode": "relative", "dx": 5, "dy": -3},
                                         {"type": "mousedown", "button": 0},
                                         {"type": "mouseup", "button": 0}])

    def test_side_buttons_and_horizontal_scroll_go_to_a_pc_that_injects_them(self):
        self.connect()
        self.forward_to_peer()
        self.queued()
        tray = self.tray
        slot = tray._slot_for_send(self.link())
        slot["capabilities"] = dict(slot["capabilities"], **{pc.INPUT_EXTRA_BUTTONS: False})
        self.assertEqual(self.mouse(tray.WM_MOUSEHWHEEL, data=(120 << 16)), 1)   # swallowed
        self.assertEqual(self.queued(), [])
        slot["capabilities"][pc.INPUT_EXTRA_BUTTONS] = True
        self.assertEqual(self.mouse(tray.WM_MOUSEHWHEEL, data=((-40) & 0xFFFF) << 16), 1)
        self.assertEqual(self.mouse(tray.WM_XBUTTONDOWN, data=(1 << 16)), 1)
        self.assertEqual(self.mouse(tray.WM_XBUTTONUP, data=(2 << 16)), 1)
        self.assertEqual(self.queued(), [{"type": "hwheel", "delta": -40},
                                         {"type": "mousedown", "button": 3},
                                         {"type": "mouseup", "button": 4}])

    def test_stale_modifiers_are_reset_when_the_hooks_start(self):
        self.tray.istate.update_mods(0xA2, True)
        self.tray.istate.update_mods(0xA4, True)
        self.tray.istate.reset_mods(0)
        self.assertEqual(self.tray.istate.current_mods(), 0)

    # ── arrangement ─────────────────────────────────────────────────
    def test_unmirrored_arrangement_is_shown_and_mirrored(self):
        self.set_layout(north=PEER_IDENTITY)
        peer = self.connect(display_edges={"east": TRAY_ID})
        self.assertTrue(wait_until(lambda: self.link().get("display_edges") == {"east": TRAY_ID}))
        self.tray._edge_watch_once(pos=(900, 500), now=time.monotonic())   # baseline
        status = self.tray.build_status_snapshot()
        row = status["peers"][0]["arrangement"]
        self.assertEqual((row["kind"], row["own_edges"], row["remote_edges"], row["mirror_edges"]),
                         ("different", ["north"], ["east"], ["west"]))
        self.assertEqual(status["edge_switching"]["arrangement_mismatches"][0]["peer_identity"], PEER_IDENTITY)
        # The inbound link stores the peer's address (one save under istate.lock)
        # on its own thread; count the saves only once that one is through.
        self.assertTrue(wait_until(self.peer_address_stored), "peer address never stored")
        saves = len(self.saved_configs)
        result = self.tray.mirror_arrangement(PEER_IDENTITY)
        self.assertTrue(result["ok"], result)
        edges = self.tray.istate.config["display_layout"]["edges"]
        self.assertIsNone(edges["north"])
        self.assertEqual(edges["west"]["peer_identity"], PEER_IDENTITY)
        self.assertEqual(len(self.saved_configs), saves + 1)
        self.assertIsNone(self.tray.build_status_snapshot()["peers"][0]["arrangement"])
        # The peer learns the new arrangement.
        self.tray._edge_watch_once(pos=(900, 500), now=time.monotonic())
        self.assertTrue(wait_until(lambda: any(m["edges"] == {"west": PEER_ID}
                                               for m in peer.messages(eh.MSG_LAYOUT_INFO))))

    def test_layout_info_from_peer_updates_the_hint(self):
        self.set_layout(north=PEER_IDENTITY)
        peer = self.connect()
        self.assertIsNone(self.tray.build_status_snapshot()["peers"][0]["arrangement"])
        peer.send({"type": eh.MSG_LAYOUT_INFO, "edges": {"south": TRAY_ID}})
        self.assertTrue(wait_until(lambda: self.link().get("display_edges") == {"south": TRAY_ID}))
        self.assertIsNone(self.tray.build_status_snapshot()["peers"][0]["arrangement"])
        peer.send({"type": eh.MSG_LAYOUT_INFO, "edges": {}})
        self.assertTrue(wait_until(lambda: self.link().get("display_edges") == {}))
        row = self.tray.build_status_snapshot()["peers"][0]["arrangement"]
        self.assertEqual((row["kind"], row["can_mirror"]), ("missing_there", False))
        self.assertFalse(self.tray.mirror_arrangement(PEER_IDENTITY)["ok"])


if __name__ == "__main__":
    unittest.main()
