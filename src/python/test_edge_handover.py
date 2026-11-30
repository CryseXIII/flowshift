"""edge_handover: decisions of both PCs with an unmirrored arrangement.

BOOK (device aaaa1111) has LAPTOP (bbbb2222) in the north; LAPTOP has BOOK in
the east, not in the south (Viktor 30.11.). The two small state models below
use only the module's decisions, the way tray wires them, so the whole
exchange runs without a second PC.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import edge_handover as eh

BOOK, LAPTOP = "aaaa1111", "bbbb2222"
OWN_SIGNATURE = 0x46535348


def layout(**edges):
    return {"enabled": True, "edges": {
        e: ({"peer_identity": f"device:{edges[e]}", "target_entry_edge": eh.opposite_edge(e)}
            if e in edges else None) for e in eh.DISPLAY_EDGES}}


class DecisionTests(unittest.TestCase):
    def test_remote_driven_pointer_at_edge_to_controller_goes_home(self):
        self.assertEqual(eh.controlled_edge_decision("east", True, False, None), eh.EDGE_HOME)
        # also inside an edge session that came in from the south
        self.assertEqual(eh.controlled_edge_decision("east", True, False, "south"), eh.EDGE_HOME)

    def test_entry_edge_returns_as_before(self):
        self.assertEqual(eh.controlled_edge_decision("south", False, False, "south"), eh.EDGE_RETURN)
        self.assertEqual(eh.controlled_edge_decision("south", True, True, "south"), eh.EDGE_RETURN)

    def test_person_at_controlled_pc_takes_over_only_towards_the_controller(self):
        self.assertEqual(eh.controlled_edge_decision("east", True, True, None), eh.EDGE_TAKEOVER)
        self.assertEqual(eh.controlled_edge_decision("west", False, True, None), eh.EDGE_IGNORE)

    def test_edge_to_third_pc_or_nothing_is_ignored_while_controlled(self):
        self.assertEqual(eh.controlled_edge_decision("west", False, False, None), eh.EDGE_IGNORE)
        self.assertEqual(eh.controlled_edge_decision("bogus", True, False, None), eh.EDGE_IGNORE)

    def test_incoming_enter_from_driven_pc(self):
        self.assertEqual(eh.incoming_enter_decision(False, True), "normal")
        self.assertEqual(eh.incoming_enter_decision(True, True), "home")
        self.assertEqual(eh.incoming_enter_decision(True, False), "takeover")

    def test_home_edge_continues_the_movement(self):
        self.assertEqual(eh.home_edge("east"), "west")
        self.assertEqual(eh.home_edge("north"), "south")
        self.assertEqual(eh.home_edge("nonsense"), "west")

    def test_home_message_round_trip_and_validation(self):
        msg = eh.home_message("east", 1.7, "s" * 100, "device:bbbb2222")
        self.assertEqual(msg["orthogonal_position"], 1.0)
        self.assertEqual(len(msg["session_id"]), 64)
        self.assertEqual(eh.parse_home_message(msg), ("east", 1.0, "s" * 64))
        self.assertIsNone(eh.parse_home_message({"type": "edge_home", "exit_edge": "up"}))
        self.assertIsNone(eh.parse_home_message({"type": "edge_return", "exit_edge": "east"}))
        self.assertEqual(eh.parse_home_message(
            {"type": "edge_home", "exit_edge": "WEST", "orthogonal_position": "x"}), ("west", 0.5, ""))


class WatchdogTests(unittest.TestCase):
    def test_both_active_falls_back_after_limit_once(self):
        dog = eh.ControlWatchdog()
        self.assertEqual(dog.observe(10.0, local_active=True, active_peer="LAPTOP",
                                     active_peer_controls_us=True), [])
        self.assertEqual(dog.observe(11.0, local_active=True, active_peer="LAPTOP",
                                     active_peer_controls_us=True), [])
        actions = dog.observe(11.6, local_active=True, active_peer="LAPTOP", active_peer_controls_us=True)
        self.assertEqual([a[:2] for a in actions], [("local", "watchdog-both-active")])
        self.assertIn("LAPTOP", actions[0][2])
        self.assertEqual(dog.observe(13.0, local_active=True, active_peer="LAPTOP",
                                     active_peer_controls_us=True), [])
        # gone and back: a new episode
        dog.observe(14.0)
        dog.observe(15.0, local_active=True, active_peer_controls_us=True)
        self.assertEqual(len(dog.observe(16.6, local_active=True, active_peer_controls_us=True)), 1)

    def test_short_overlap_does_not_fire(self):
        dog = eh.ControlWatchdog()
        dog.observe(1.0, local_active=True, active_peer_controls_us=True)
        dog.observe(2.0)
        self.assertEqual(dog.observe(2.6, local_active=True, active_peer_controls_us=True), [])

    def test_forwarding_without_link_and_leftover_hooks(self):
        dog = eh.ControlWatchdog()
        dog.observe(0.0, local_active=True, forwarding_ready=False)
        self.assertEqual([a[0] for a in dog.observe(2.0, local_active=True, forwarding_ready=False)],
                         ["local"])
        dog = eh.ControlWatchdog()
        dog.observe(0.0, hooks_running=True)
        self.assertEqual([a[0] for a in dog.observe(1.5, hooks_running=True)], ["stop_hooks"])

    def test_target_session_without_control_is_cleared(self):
        dog = eh.ControlWatchdog()
        dog.observe(0.0, target_session_source="BOOK", target_source_controls_us=True)
        self.assertEqual(dog.observe(5.0, target_session_source="BOOK", target_source_controls_us=True), [])
        dog.observe(5.1, target_session_source="BOOK")
        self.assertEqual(dog.observe(8.0, target_session_source="BOOK"), [])
        self.assertEqual([a[0] for a in dog.observe(9.2, target_session_source="BOOK")], ["clear_target"])

    def test_home_without_answer_asks_release_once(self):
        dog = eh.ControlWatchdog()
        dog.note_home_sent("device:aaaa1111", 100.0)
        self.assertEqual(dog.observe(101.0, controlled_by="device:aaaa1111"), [])
        actions = dog.observe(101.5, controlled_by="device:aaaa1111")
        self.assertEqual([a[0] for a in actions], ["ask_release"])
        self.assertEqual(dog.observe(103.0, controlled_by="device:aaaa1111"), [])

    def test_home_answered_needs_nothing(self):
        dog = eh.ControlWatchdog()
        dog.note_home_sent("device:aaaa1111", 100.0)
        self.assertEqual(dog.observe(100.4, controlled_by=""), [])
        self.assertIsNone(dog.home_pending())
        self.assertEqual(dog.observe(105.0, controlled_by="device:aaaa1111"), [])


class ArrangementTests(unittest.TestCase):
    peers = [{"identity": f"device:{LAPTOP}", "device_id": LAPTOP, "name": "LAPTOP"},
             {"identity": "endpoint:192.0.2.9:45781", "device_id": "", "name": "Typed"}]

    def test_wire_edges_only_known_device_ids(self):
        lay = layout(north=LAPTOP)
        lay["edges"]["west"] = {"peer_identity": "endpoint:192.0.2.9:45781", "target_entry_edge": "east"}
        self.assertEqual(eh.wire_edges(lay, self.peers), {"north": LAPTOP})

    def test_parse_wire_edges_rejects_garbage(self):
        self.assertIsNone(eh.parse_wire_edges(None))
        self.assertEqual(eh.parse_wire_edges({"east": BOOK, "up": BOOK, "west": "../x", "north": 5}),
                         {"east": BOOK})

    def test_viktors_arrangement_is_reported_on_both_pcs(self):
        book_edges, laptop_edges = {"north": LAPTOP}, {"east": BOOK}
        on_book = eh.arrangement_mismatch(book_edges, BOOK, LAPTOP, laptop_edges)
        on_laptop = eh.arrangement_mismatch(laptop_edges, LAPTOP, BOOK, book_edges)
        self.assertEqual((on_book["kind"], on_book["mirror_edges"], on_book["can_mirror"]),
                         ("different", ["west"], True))
        self.assertEqual((on_laptop["kind"], on_laptop["mirror_edges"]), ("different", ["south"]))
        self.assertIn("Mirror arrangement", eh.mismatch_message(on_book, "LAPTOP", "BOOK"))

    def test_mirrored_unrelated_and_old_peer_give_no_hint(self):
        self.assertIsNone(eh.arrangement_mismatch({"north": LAPTOP}, BOOK, LAPTOP, {"south": BOOK}))
        self.assertIsNone(eh.arrangement_mismatch({}, BOOK, LAPTOP, {}))
        self.assertIsNone(eh.arrangement_mismatch({"north": LAPTOP}, BOOK, LAPTOP, None))

    def test_missing_on_one_side(self):
        there = eh.arrangement_mismatch({"north": LAPTOP}, BOOK, LAPTOP, {})
        self.assertEqual((there["kind"], there["can_mirror"]), ("missing_there", False))
        here = eh.arrangement_mismatch({}, LAPTOP, BOOK, {"north": LAPTOP})
        self.assertEqual((here["kind"], here["mirror_edges"], here["can_mirror"]),
                         ("missing_here", ["south"], True))

    def test_mirror_layout_moves_peer_and_reports_replaced(self):
        lay = layout(north=LAPTOP, west="cccc3333")
        new, placed, replaced = eh.mirror_layout(lay, f"device:{LAPTOP}", ["east"])
        self.assertEqual(placed, ["west"])
        self.assertEqual(replaced, [{"edge": "west", "peer_identity": "device:cccc3333"}])
        self.assertIsNone(new["edges"]["north"])
        self.assertEqual(new["edges"]["west"], {"peer_identity": f"device:{LAPTOP}",
                                                "target_entry_edge": "east"})
        self.assertEqual(lay["edges"]["north"]["peer_identity"], f"device:{LAPTOP}")  # input untouched
        mirrored = eh.wire_edges(new, self.peers)
        self.assertIsNone(eh.arrangement_mismatch(mirrored, BOOK, LAPTOP, {"east": BOOK}))


class HookOriginTests(unittest.TestCase):
    def test_own_signature_only_is_own(self):
        self.assertEqual(eh.hook_origin("key", 0x10, OWN_SIGNATURE, OWN_SIGNATURE), eh.ORIGIN_OWN)
        self.assertEqual(eh.hook_origin("mouse", 0x01, OWN_SIGNATURE, OWN_SIGNATURE), eh.ORIGIN_OWN)

    def test_keyboard_extended_bit_is_not_injected(self):
        # LLKHF_EXTENDED (0x01): right Ctrl, arrows; must count as physical.
        self.assertEqual(eh.hook_origin("key", 0x01, 0, OWN_SIGNATURE), eh.ORIGIN_PHYSICAL)
        self.assertEqual(eh.hook_origin("key", 0x10, 0, OWN_SIGNATURE), eh.ORIGIN_INJECTED)
        self.assertEqual(eh.hook_origin("key", 0x02, 0, OWN_SIGNATURE), eh.ORIGIN_INJECTED)

    def test_mouse_injected_by_driver_helper_and_touch(self):
        self.assertEqual(eh.hook_origin("mouse", 0x01, 0, OWN_SIGNATURE), eh.ORIGIN_INJECTED)
        self.assertEqual(eh.hook_origin("mouse", 0x02, 0x1234, OWN_SIGNATURE), eh.ORIGIN_INJECTED)
        self.assertEqual(eh.hook_origin("mouse", 0x00, 0, OWN_SIGNATURE), eh.ORIGIN_PHYSICAL)
        self.assertEqual(eh.hook_origin("mouse", 0x01, 0xFF515780, OWN_SIGNATURE), eh.ORIGIN_TOUCH)

    def test_stats_summary(self):
        stats = eh.InputOriginStats()
        self.assertEqual(stats.take_summary(), "")
        stats.note("key", eh.ORIGIN_INJECTED)
        stats.note("key", eh.ORIGIN_INJECTED)
        stats.note("mousemove", eh.ORIGIN_PHYSICAL)
        self.assertEqual(stats.take_summary(), "key:injected=2, mousemove:physical=1")
        self.assertEqual(stats.take_summary(), "")


class _Side:
    """One PC as tray drives it, reduced to who controls whom."""

    def __init__(self, device, layout_edges):
        self.device = device
        self.layout = layout_edges            # {edge: device id}
        self.forwarding_to = None             # device this PC controls
        self.controlled_by = None             # device that controls this PC
        self.pointer_edge = None              # where this PC's own pointer stands
        self.local_input = True

    def edge_target(self, edge):
        return self.layout.get(edge)


def _push_pointer(driver, driven, edge, outbox, local_recent=False):
    """The pointer of ``driven`` (moved by ``driver``) reaches ``edge``."""
    decision = eh.controlled_edge_decision(edge, driven.edge_target(edge) == driver.device, local_recent)
    if decision == eh.EDGE_HOME:
        outbox.append((driven.device, driver.device, eh.home_message(edge, 0.5)))
    elif decision == eh.EDGE_TAKEOVER:
        outbox.append((driven.device, driver.device, {"type": "fwd_control"}))
    return decision


def _deliver(sides, outbox, reports):
    while outbox:
        sender, receiver, msg = outbox.pop(0)
        side, other = sides[receiver], sides[sender]
        if msg["type"] == eh.MSG_EDGE_HOME:
            edge, _orth, _sid = eh.parse_home_message(msg)
            if side.forwarding_to == sender:
                side.forwarding_to = None
                side.local_input = True
                side.pointer_edge = eh.home_edge(edge)
                outbox.append((receiver, sender, {"type": "fwd_state", "active": False}))
        elif msg["type"] == "fwd_state":
            side.controlled_by = sender if msg["active"] else None
        reports.append((sides["a"].forwarding_to, sides["b"].forwarding_to))


class BothSidesTests(unittest.TestCase):
    """BOOK ("a") controls LAPTOP ("b"); LAPTOP has BOOK in the east."""

    def setUp(self):
        self.book = _Side("a", {"north": "b"})
        self.laptop = _Side("b", {"east": "a"})
        self.sides = {"a": self.book, "b": self.laptop}
        self.book.forwarding_to, self.book.local_input = "b", False
        self.laptop.controlled_by = "a"
        self.reports = []

    def test_east_edge_of_laptop_brings_book_home_cleanly(self):
        outbox = []
        self.assertEqual(_push_pointer(self.book, self.laptop, "east", outbox), eh.EDGE_HOME)
        _deliver(self.sides, outbox, self.reports)
        self.assertIsNone(self.book.forwarding_to)
        self.assertTrue(self.book.local_input)
        self.assertEqual(self.book.pointer_edge, "west")
        self.assertIsNone(self.laptop.controlled_by)
        self.assertIsNone(self.laptop.forwarding_to)     # nobody sits at LAPTOP
        # never both PCs forwarding at the same time
        self.assertNotIn(("b", "a"), self.reports)

    def test_other_edges_of_laptop_do_nothing(self):
        outbox = []
        for edge in ("north", "west", "south"):
            self.assertEqual(_push_pointer(self.book, self.laptop, edge, outbox), eh.EDGE_IGNORE)
        self.assertEqual(outbox, [])
        self.assertEqual(self.book.forwarding_to, "b")

    def test_mirroring_on_book_then_layouts_agree(self):
        book_wire = {"north": "b" * 8}
        laptop_wire = {"east": "a" * 8}
        mismatch = eh.arrangement_mismatch(book_wire, "a" * 8, "b" * 8, laptop_wire)
        new, placed, _ = eh.mirror_layout(layout(north="b" * 8), "device:" + "b" * 8,
                                          mismatch["remote_edges"])
        self.assertEqual(placed, ["west"])
        self.assertIsNone(eh.arrangement_mismatch(eh.wire_edges(new, []), "a" * 8, "b" * 8, laptop_wire))
        self.assertIsNone(eh.arrangement_mismatch(laptop_wire, "b" * 8, "a" * 8, eh.wire_edges(new, [])))


if __name__ == "__main__":
    unittest.main()
