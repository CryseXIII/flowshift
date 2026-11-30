"""Remote preview window: placement in the chosen corner and the caption.

The window itself needs Windows (layered, click-through, never activated);
off Windows only its pure helpers run, and creating it says why it cannot.
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import preview_window as pw

AREA = {"left": 0, "top": 0, "width": 1920, "height": 1040}   # work area without taskbar


class PlacementTests(unittest.TestCase):
    def test_every_corner_keeps_the_margin(self):
        h = round(480 * 540 / 960) + pw.CAPTION_PX
        expected = {
            "top_left": (16, 16, 480, h),
            "top_right": (1920 - 16 - 480, 16, 480, h),
            "bottom_left": (16, 1040 - 16 - h, 480, h),
            "bottom_right": (1920 - 16 - 480, 1040 - 16 - h, 480, h),
        }
        for corner, box in expected.items():
            self.assertEqual(pw.placement(corner, 480, 960, 540, AREA), box, corner)

    def test_second_monitor_and_too_wide_setting(self):
        left_monitor = {"left": -1280, "top": 100, "width": 1280, "height": 1000}
        x, y, w, h = pw.placement("top_left", 1200, 1920, 1080, left_monitor)
        self.assertEqual((x, y, w), (-1264, 116, 1200))
        x, y, w, h = pw.placement("bottom_right", 5000, 1920, 1080, left_monitor)
        self.assertEqual(w, 1280 - 32)
        self.assertLessEqual(y + h, 100 + 1000 - 16)

    def test_caption(self):
        self.assertEqual(pw.caption("PC-2", fps=14.0), "PC-2 - 14 fps")
        self.assertEqual(pw.caption("PC-2", notice="screen locked"), "PC-2 - screen locked")
        self.assertEqual(pw.caption(""), "other PC")


class PointerTests(unittest.TestCase):
    """The other PC's mouse laid over the picture (``preview_cursor``)."""

    LAPTOP = {"left": 0, "top": 0, "width": 1920, "height": 1080}

    def test_mouse_lands_where_it_is_on_the_other_screen(self):
        # Window 480 wide: 270 picture rows under the caption strip.
        h = 270 + pw.CAPTION_PX
        self.assertEqual(pw.cursor_point((960, 540), self.LAPTOP, 480, h), (240, pw.CAPTION_PX + 135))
        self.assertEqual(pw.cursor_point((0, 0), self.LAPTOP, 480, h), (0, pw.CAPTION_PX))
        # Bottom row of the laptop = bottom row of the picture, not the middle.
        self.assertEqual(pw.cursor_point((24, 1079), self.LAPTOP, 480, h), (6, h - 1))
        # Area of a left monitor with negative coordinates.
        left = {"left": -1920, "top": 0, "width": 1920, "height": 1080}
        self.assertEqual(pw.cursor_point((-960, 540), left, 480, h), (240, pw.CAPTION_PX + 135))

    def test_no_mouse_outside_the_picture_or_without_area(self):
        h = 270 + pw.CAPTION_PX
        self.assertIsNone(pw.cursor_point((1920, 10), self.LAPTOP, 480, h))
        self.assertIsNone(pw.cursor_point((-1, 10), self.LAPTOP, 480, h))
        self.assertIsNone(pw.cursor_point((10, 10), None, 480, h))     # older PC: arrow in the picture
        self.assertIsNone(pw.cursor_point(None, self.LAPTOP, 480, h))

    def test_arrow_is_painted_over_the_picture(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow not installed")
        canvas = Image.new("RGB", (480, 290), (24, 28, 36))
        plain = pw.finish(canvas)
        with_arrow = pw.finish(canvas, (100, 100))
        self.assertEqual(len(plain), 480 * 290 * 4)
        self.assertNotEqual(plain, with_arrow)
        self.assertEqual(pw.finish(canvas), plain)    # the cached picture stays without the arrow
        # Inside the arrow, away from its black edge: white.
        offset = (108 * 480 + 103) * 4
        self.assertEqual(with_arrow[offset:offset + 3], b"\xff\xff\xff")


@unittest.skipIf(sys.platform == "win32", "checks the refusal off Windows")
class OffWindowsTests(unittest.TestCase):
    def test_creating_the_window_names_the_reason(self):
        with self.assertRaises(OSError) as caught:
            pw.PreviewWindow(lambda level, text: None)
        self.assertIn("needs Windows", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
