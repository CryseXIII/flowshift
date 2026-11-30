"""Starter for the live check 'smoke: unit-tests tests/test_update_overview.py'.

The autopilot check only accepts test files under tests/ and runs them with
``python3 tests/<datei>.py`` from the repository root. The real tests live
next to the code in src/python/test_update_overview.py (plain-words version,
version comparison with its reason, channel after the install, one overview
of GitHub, Forgejo and connected PCs); this file loads and runs exactly those,
by path and under another module name, so there is one copy of the tests and
no clash with src/python/test_update_overview.py.
"""
from __future__ import annotations

import importlib.util
import os
import sys
import unittest

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src", "python")
sys.path.insert(0, SRC)


def _load():
    spec = importlib.util.spec_from_file_location("src_test_update_overview", os.path.join(SRC, "test_update_overview.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_tests(loader, tests, pattern):
    return loader.loadTestsFromModule(_load())


if __name__ == "__main__":
    result = unittest.TextTestRunner(verbosity=1).run(unittest.defaultTestLoader.loadTestsFromModule(_load()))
    sys.exit(0 if result.wasSuccessful() and result.testsRun > 0 else 1)
