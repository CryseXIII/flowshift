"""Controlled pointer: real position, 1:1 moves and the edge-switch diagnosis.

Viktor 30.11.: while controlling LAPTOP-K85O4NIN from BOOK-Viktor the switch
back came "too early": the pointer on the laptop was already at the edge while
the preview still showed it in the middle. Two causes are checked here
without a second PC:

- Relative ``SendInput`` moves go through the target's pointer acceleration
  ("Enhance pointer precision") on top of the source's own: an
  ``AcceleratedPointer`` stand-in for Windows shows the pointer running ahead
  of the moves, and the productive ``tray.inject`` (absolute positions from
  the real pointer + dx/dy) keeping it exactly where the moves say, also when
  ``GetCursorPos`` lags one move behind.
- The diagnosis line at the edge switch: estimated (sum of the moves) against
  reported (real) position.

The preview's separate mouse is tested in ``test_preview_stream``,
``test_preview_window`` and ``test_tray_remote_preview``.
"""
from __future__ import annotations

import ctypes
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import runtime_model as rm

_MISSING = object()
LAPTOP = {"left": 0, "top": 0, "width": 1920, "height": 1080}
BOOK = {"left": -1920, "top": 0, "width": 7680, "height": 2160}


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


class AcceleratedPointer:
    """Windows stand-in for the controlled PC's pointer.

    Relative moves get pointer acceleration like "Enhance pointer precision"
    (faster hand, more pixels per count); absolute moves land on the pixel
    Windows maps the 0..65535 coordinate to. The pointer stays on the screen.
    ``lag``: ``GetCursorPos`` still answers the position before the last move
    (Windows had not processed it yet).
    """

    def __init__(self, start, screen=LAPTOP, lag=False):
        self.pos = tuple(start)
        self.before = self.pos
        self.screen = screen
        self.lag = lag

    @staticmethod
    def accelerate(d):
        speed = abs(d)
        factor = 1.0 if speed <= 2 else 1.6 if speed <= 6 else 2.4
        return int(round(d * factor))

    def move_relative(self, dx, dy):
        self._go(self.pos[0] + self.accelerate(dx), self.pos[1] + self.accelerate(dy))

    def move_absolute(self, nx, ny):
        s = self.screen
        self._go(rm.pixel_from_absolute(nx, s["left"], s["width"]),
                 rm.pixel_from_absolute(ny, s["top"], s["height"]))

    def _go(self, x, y):
        self.before = self.pos
        self.pos = rm.clamp_to_rect(x, y, self.screen)

    def cursor(self):
        return self.before if self.lag else self.pos


# Viktor's slow and fast moves towards the bottom edge (dx, dy per batch).
MOVES = [(0, 9)] * 40 + [(1, 3)] * 30 + [(0, 1)] * 25 + [(-12, 20)] * 6


class AbsolutePixelTests(unittest.TestCase):
    def test_every_pixel_round_trips(self):
        for origin, size in ((0, 1920), (0, 1080), (-1920, 7680), (0, 2160), (0, 1366), (-1280, 1)):
            for value in range(origin, origin + size):
                norm = rm.absolute_from_pixel(value, origin, size)
                self.assertTrue(0 <= norm <= 65535)
                self.assertEqual(rm.pixel_from_absolute(norm, origin, size), value, (origin, size, value))

    def test_old_normalisation_lands_one_pixel_off(self):
        # Why the injection does not use normalize_absolute: x=1 of 1920 lands on 0.
        self.assertEqual(rm.pixel_from_absolute(rm.normalize_absolute(1, 0, 1920), 0, 1920), 0)

    def test_clamp_to_rect(self):
        self.assertEqual(rm.clamp_to_rect(-5, 2000, LAPTOP), (0, 1079))
        self.assertEqual(rm.clamp_to_rect(10, 20, None), (10, 20))


class AbsoluteMoveTrackerTests(unittest.TestCase):
    def setUp(self):
        self.now = 10.0
        self.tracker = rm.AbsoluteMoveTracker(trust_seconds=0.1, clock=lambda: self.now)

    def test_trusts_its_own_last_point_while_windows_lags(self):
        self.assertEqual(self.tracker.target(5, 5, (100, 100)), (105, 105))
        # GetCursorPos still says (100, 100): the move goes on from (105, 105).
        self.assertEqual(self.tracker.target(5, 5, (100, 100)), (110, 110))

    def test_takes_the_real_pointer_after_a_pause_or_reset(self):
        self.tracker.target(5, 5, (100, 100))
        self.now += 0.5                       # a local mouse moved it meanwhile
        self.assertEqual(self.tracker.target(1, 0, (700, 300)), (701, 300))
        self.tracker.reset()                  # SetCursorPos (edge entry)
        self.assertEqual(self.tracker.target(0, 1, (20, 30)), (20, 31))

    def test_clamp_and_unknown_start(self):
        self.assertIsNone(self.tracker.target(1, 1, None))
        clamp = lambda x, y: rm.clamp_to_rect(x, y, LAPTOP)  # noqa: E731
        self.assertEqual(self.tracker.target(0, 50, (10, 1070), clamp), (10, 1079))
        # Up again from the edge right away: no "dead" pixels collected beyond it.
        self.assertEqual(self.tracker.target(0, -10, (10, 1079), clamp), (10, 1069))


class MoveTallyAndDiagnosisTests(unittest.TestCase):
    def test_estimate_is_start_plus_moves_inside_the_screen(self):
        tally = rm.MoveTally()
        tally.reset([960, 24], LAPTOP)
        for dx, dy in [(0, 500), (0, 700), (0, -100)]:
            tally.add(dx, dy)
        # Held at the bottom (1079) like a real pointer, then 100 up.
        self.assertEqual(tally.estimate(), (960, 979))
        self.assertEqual(tally.snapshot(), {"start": [960, 24], "estimate": [960, 979],
                                            "dx": 0, "dy": 1100, "moves": 3})

    def test_bad_values_from_a_peer_give_no_estimate(self):
        tally = rm.MoveTally()
        for start, screen in (("960,24", LAPTOP), ([1.5, 2], LAPTOP), ([1, True], LAPTOP),
                              (None, LAPTOP)):
            tally.reset(start, screen)
            tally.add(1, 1)
            self.assertIsNone(tally.estimate(), start)
        tally.reset([1, 1], {"left": 0, "top": 0, "width": "x", "height": 1})
        self.assertIsNone(tally.screen)
        tally.add(5, 5)
        self.assertEqual(tally.estimate(), (6, 6))

    def test_diagnosis_line(self):
        tally = {"moves": 101, "dx": -48, "dy": 615}
        line = rm.edge_return_diagnosis((24, 1079), (24, 1040), tally)
        self.assertEqual(line, "reported 24,1079, estimated 24,1040, from 101 move(s) sum dx=-48 dy=615, "
                               "difference 0,39 px")
        self.assertIn("no estimate (start point unknown)", rm.edge_return_diagnosis((1, 2), None))
        self.assertIn("reported position unknown", rm.edge_return_diagnosis(None, (1, 2)))


class InjectTests(unittest.TestCase):
    """The productive ``tray.inject`` with an accelerating pointer stand-in."""

    tray = None

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="fs-pointer-", ignore_cleanup_errors=True)
        cls.old_env = {k: os.environ.get(k) for k in ("FLOWSHIFT_LOG_DIR", "FLOWSHIFT_CONFIG")}
        os.environ["FLOWSHIFT_LOG_DIR"] = cls.tmp.name
        os.environ["FLOWSHIFT_CONFIG"] = os.path.join(cls.tmp.name, "config.json")
        cls.tray = _import_tray()

    @classmethod
    def tearDownClass(cls):
        for key, value in cls.old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        cls.tmp.cleanup()

    def run_moves(self, pointer, moves, start):
        tray = self.tray
        flags = []

        def send_input(inp, desc):
            mi = inp.u.mi
            flags.append(int(mi.dwFlags))
            if mi.dwFlags & tray.MOUSEEVENTF_ABSOLUTE:
                pointer.move_absolute(mi.dx, mi.dy)
            else:
                pointer.move_relative(mi.dx, mi.dy)
            return True

        with mock.patch.object(tray, "_send_input", send_input), \
                mock.patch.object(tray, "_current_cursor_pos", pointer.cursor), \
                mock.patch.object(tray, "get_virtual_screen_spec", lambda: dict(pointer.screen)), \
                mock.patch.object(tray, "_monitor_rect_at", lambda x, y, work=False: dict(pointer.screen)), \
                mock.patch.object(tray, "_abs_move", rm.AbsoluteMoveTracker()), \
                mock.patch.object(tray, "_received_moves", rm.MoveTally()):
            tray._received_moves.reset(start, pointer.screen)
            for dx, dy in moves:
                tray.inject({"type": "mousemove", "mode": "relative", "dx": dx, "dy": dy})
            return flags, tray._received_moves.snapshot()

    def test_relative_sendinput_runs_ahead_of_the_moves(self):
        # The old way: every batch accelerated once more on the laptop.
        start = (960, 24)
        pointer = AcceleratedPointer(start)
        tally = rm.MoveTally()
        tally.reset(start, LAPTOP)
        for dx, dy in MOVES:
            pointer.move_relative(dx, dy)
            tally.add(dx, dy)
        self.assertGreater(pointer.pos[1] - tally.estimate()[1], 300)

    def test_inject_moves_the_pointer_exactly_by_the_moves(self):
        for lag in (False, True):
            start = (960, 24)
            pointer = AcceleratedPointer(start, lag=lag)
            flags, moves = self.run_moves(pointer, MOVES, start)
            self.assertTrue(all(f & self.tray.MOUSEEVENTF_ABSOLUTE for f in flags), lag)
            self.assertEqual(pointer.pos, tuple(moves["estimate"]), lag)
            self.assertEqual(rm.edge_return_diagnosis(pointer.pos, moves["estimate"], moves)
                             .rsplit(", ", 1)[1], "difference 0,0 px")

    def test_pointer_reaches_the_bottom_only_when_the_moves_do(self):
        start = (960, 24)
        pointer = AcceleratedPointer(start)
        # 1000 px down in small steps: still 55 px above the bottom row.
        self.run_moves(pointer, [(0, 10)] * 100, start)
        self.assertEqual(pointer.pos, (960, 1024))
        self.assertFalse(rm.edges_at_point(pointer.pos[0], pointer.pos[1], LAPTOP, 3))
        pointer = AcceleratedPointer(pointer.pos)
        self.run_moves(pointer, [(0, 10)] * 6, pointer.pos)
        self.assertEqual(pointer.pos, (960, 1079))
        self.assertIn("south", rm.edges_at_point(pointer.pos[0], pointer.pos[1], LAPTOP, 3))

    def test_without_a_pointer_position_the_move_stays_relative(self):
        pointer = AcceleratedPointer((10, 10))
        pointer.cursor = lambda: None
        flags, _moves = self.run_moves(pointer, [(1, 1)], None)
        self.assertFalse(flags[0] & self.tray.MOUSEEVENTF_ABSOLUTE)


if __name__ == "__main__":
    unittest.main()
