"""Faster screen pictures for the remote preview (Viktor 29.11.).

BOOK-Viktor's self-test: ``capture_ms=335`` for 1920x1080, so at most 2.7
pictures per second although 24 were set. Pillow's ``ImageGrab.grab(bbox,
all_screens=True)`` copies the whole virtual desktop (every monitor) and only
then cuts the box out, and the scaling ran afterwards on the full picture.

``grab(rect, size)`` copies only ``rect`` (the monitor under the mouse, or the
area around it) with GDI ``BitBlt``, or ``StretchBlt`` straight to ``size``
(the target width) so the small picture is made during the copy. It needs no
new dependency (ctypes, Pillow only builds the image from the bytes). If any
step fails it falls back to Pillow once per call and says so in
``last_method``; a GDI failure is remembered for ``RETRY_SECONDS`` so a
broken GDI path does not cost time on every picture.

Desktop Duplication (DXGI) would be faster still on a busy GPU, but needs a
COM/D3D11 binding; left for later if GDI is not fast enough on the PCs.

Windows only at run time; the choice logic is testable on any OS with
injected functions.
"""
from __future__ import annotations

import ctypes
import sys
import time

RETRY_SECONDS = 60.0

SRCCOPY = 0x00CC0020
HALFTONE = 4
DIB_RGB_COLORS = 0
BI_RGB = 0


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_int32), ("biHeight", ctypes.c_int32),
                ("biPlanes", ctypes.c_uint16), ("biBitCount", ctypes.c_uint16),
                ("biCompression", ctypes.c_uint32), ("biSizeImage", ctypes.c_uint32),
                ("biXPelsPerMeter", ctypes.c_int32), ("biYPelsPerMeter", ctypes.c_int32),
                ("biClrUsed", ctypes.c_uint32), ("biClrImportant", ctypes.c_uint32)]


_gdi = None


def _gdi_functions():
    """Own WinDLL instances, so these prototypes never change those of the tray."""
    global _gdi
    if _gdi is None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        hdc, hobj = ctypes.c_void_p, ctypes.c_void_p
        user32.GetDC.argtypes, user32.GetDC.restype = [ctypes.c_void_p], hdc
        user32.ReleaseDC.argtypes, user32.ReleaseDC.restype = [ctypes.c_void_p, hdc], ctypes.c_int
        gdi32.CreateCompatibleDC.argtypes, gdi32.CreateCompatibleDC.restype = [hdc], hdc
        gdi32.CreateCompatibleBitmap.argtypes = [hdc, ctypes.c_int, ctypes.c_int]
        gdi32.CreateCompatibleBitmap.restype = hobj
        gdi32.SelectObject.argtypes, gdi32.SelectObject.restype = [hdc, hobj], hobj
        gdi32.DeleteObject.argtypes, gdi32.DeleteObject.restype = [hobj], ctypes.c_int
        gdi32.DeleteDC.argtypes, gdi32.DeleteDC.restype = [hdc], ctypes.c_int
        gdi32.BitBlt.argtypes = [hdc, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                 hdc, ctypes.c_int, ctypes.c_int, ctypes.c_uint32]
        gdi32.BitBlt.restype = ctypes.c_int
        gdi32.StretchBlt.argtypes = [hdc, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                     hdc, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                     ctypes.c_uint32]
        gdi32.StretchBlt.restype = ctypes.c_int
        gdi32.SetStretchBltMode.argtypes, gdi32.SetStretchBltMode.restype = [hdc, ctypes.c_int], ctypes.c_int
        gdi32.SetBrushOrgEx.argtypes = [hdc, ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
        gdi32.SetBrushOrgEx.restype = ctypes.c_int
        gdi32.GetDIBits.argtypes = [hdc, hobj, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p,
                                    ctypes.c_void_p, ctypes.c_uint]
        gdi32.GetDIBits.restype = ctypes.c_int
        _gdi = (user32, gdi32)
    return _gdi


def gdi_grab(rect, size=None):
    """``rect`` of the screen with GDI, scaled to ``size`` during the copy; a Pillow RGB image."""
    from PIL import Image  # noqa: PLC0415 - Pillow, runtime dependency
    user32, gdi32 = _gdi_functions()
    left, top, width, height = rect["left"], rect["top"], rect["width"], rect["height"]
    out_w, out_h = size if size else (width, height)
    screen = user32.GetDC(None)
    if not screen:
        raise OSError("GetDC failed")
    memdc = bitmap = old = None
    try:
        memdc = gdi32.CreateCompatibleDC(screen)
        bitmap = gdi32.CreateCompatibleBitmap(screen, out_w, out_h)
        if not memdc or not bitmap:
            raise OSError("no memory picture for the screen copy")
        old = gdi32.SelectObject(memdc, bitmap)
        if (out_w, out_h) == (width, height):
            ok = gdi32.BitBlt(memdc, 0, 0, width, height, screen, left, top, SRCCOPY)
        else:
            gdi32.SetStretchBltMode(memdc, HALFTONE)
            gdi32.SetBrushOrgEx(memdc, 0, 0, None)
            ok = gdi32.StretchBlt(memdc, 0, 0, out_w, out_h, screen, left, top, width, height, SRCCOPY)
        if not ok:
            raise OSError(f"screen copy failed (error {ctypes.get_last_error()})")
        header = _BITMAPINFOHEADER(ctypes.sizeof(_BITMAPINFOHEADER), out_w, -out_h, 1, 32, BI_RGB,
                                   0, 0, 0, 0, 0)
        buf = ctypes.create_string_buffer(out_w * out_h * 4)
        if gdi32.GetDIBits(memdc, bitmap, 0, out_h, buf, ctypes.byref(header), DIB_RGB_COLORS) != out_h:
            raise OSError("reading the screen copy failed")
        return Image.frombuffer("RGB", (out_w, out_h), buf.raw, "raw", "BGRX", 0, 1)
    finally:
        if memdc and old:
            gdi32.SelectObject(memdc, old)
        if bitmap:
            gdi32.DeleteObject(bitmap)
        if memdc:
            gdi32.DeleteDC(memdc)
        user32.ReleaseDC(None, screen)


def pillow_grab(rect, size=None):
    """The former way: Pillow copies all screens and cuts ``rect`` out (``size`` ignored)."""
    from PIL import ImageGrab  # noqa: PLC0415 - Windows runtime only
    box = (rect["left"], rect["top"], rect["left"] + rect["width"], rect["top"] + rect["height"])
    return ImageGrab.grab(bbox=box, all_screens=True)


class Grabber:
    """Picture source of ``preview_capture``: GDI of only ``rect``, Pillow when that fails.

    ``scales = True`` tells ``preview_capture`` that ``grab(rect, size)``
    already returns the picture in the target size.
    """

    scales = True

    def __init__(self, fast=None, fallback=pillow_grab, log=None, clock=time.monotonic):
        if fast is None:
            fast = gdi_grab if sys.platform == "win32" else None
        self.fast = fast
        self.fallback = fallback
        self.log = log or (lambda level, text: None)
        self.clock = clock
        self.fast_failed_at = None
        self.last_method = ""
        self.last_error = ""

    def __call__(self, rect, size=None):
        if self.fast is not None and (self.fast_failed_at is None
                                      or self.clock() - self.fast_failed_at > RETRY_SECONDS):
            try:
                image = self.fast(rect, size)
                if self.fast_failed_at is not None:
                    self.log("INFO", "remote_preview GDI screen copy works again")
                self.fast_failed_at = None
                self.last_method = "gdi"
                return image
            except Exception as exc:
                self.fast_failed_at = self.clock()
                self.last_error = f"{exc.__class__.__name__}: {str(exc)[:160]}"
                self.log("WARN", f"remote_preview GDI screen copy failed ({self.last_error}); "
                                 f"using Pillow for {RETRY_SECONDS:g} s")
        self.last_method = "pillow"
        return self.fallback(rect, size)
