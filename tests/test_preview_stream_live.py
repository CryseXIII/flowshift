"""Starter for the live check 'smoke: unit-tests tests/test_preview_stream_live.py'.

Runs the whole remote preview chain from src/python in one go: capture,
transfer (protocol, flow control, abort), preview window, the honest
Remote Preview state in tray and WebGUI API. Same mechanics as
tests/test_preview_stream.py: modules are loaded by path under their own
names, the tests themselves stay next to the code.
"""
from __future__ import annotations

import importlib.util
import os
import sys
import unittest

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src", "python")
sys.path.insert(0, SRC)

MODULES = (
    "test_preview_capture",
    "test_preview_stream",
    "test_preview_window",
    "test_remote_preview",
    "test_tray_remote_preview",
    "test_web_api_remote_preview",
)


def _suite(loader):
    suite = unittest.TestSuite()
    for name in MODULES:
        spec = importlib.util.spec_from_file_location("src_" + name, os.path.join(SRC, name + ".py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        suite.addTests(loader.loadTestsFromModule(module))
    return suite


def load_tests(loader, tests, pattern):
    return _suite(loader)


if __name__ == "__main__":
    result = unittest.TextTestRunner(verbosity=1).run(_suite(unittest.defaultTestLoader))
    sys.exit(0 if result.wasSuccessful() and result.testsRun > 0 else 1)
