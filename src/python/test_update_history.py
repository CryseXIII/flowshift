"""Update history and the automatic re-check after a network failure (Viktor 30.11.).

LAPTOP-K85O4NIN went from ``0.7.1-dev.6`` to ``0.7.8`` after four manual runs
of the install script; it was not clear whether the connection had installed
something as well, and its GitHub check failed once with "The connection to
GitHub failed". These tests pin what each PC records and that a failed check
on the network is repeated by itself.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import install_lock  # noqa: E402
import update_history as uh  # noqa: E402
from update_manager import RESULT_QUEUED, UpdateManager  # noqa: E402
from update_model import (  # noqa: E402
    ERROR_DNS,
    ERROR_MISSING_ASSET,
    STATUS_ERROR,
    STATUS_UP_TO_DATE,
    UpdateResult,
)


class Clock:
    def __init__(self):
        self.now = datetime(2026, 11, 29, 10, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.root = Path(self.work.name)
        self.clock = Clock()

    def tearDown(self):
        self.work.cleanup()

    def history(self):
        return uh.UpdateHistory(self.root, clock=self.clock)

    def test_first_start_then_unexplained_version_change_is_recorded(self):
        history = self.history()
        self.assertEqual([e["event"] for e in history.reconcile_start("0.7.1-dev.6")], ["first_seen"])
        self.assertIsNone(history.last_installed())
        # Same version again: nothing new.
        self.assertEqual(self.history().reconcile_start("0.7.1-dev.6"), [])
        # 0.7.8 starts without a marker or an update step: never silent.
        later = self.history()
        added = later.reconcile_start("0.7.8")
        self.assertEqual([(e["event"], e["source"], e["from_version"]) for e in added],
                         [("installed", "unknown", "0.7.1-dev.6")])
        self.assertIn("no update or installation step of FlowShift recorded it",
                      later.last_installed()["text"])

    def test_every_manual_run_is_an_entry_with_how_it_was_started(self):
        self.history().reconcile_start("0.7.1-dev.6")
        stamp = "2026-11-29T11:50:00Z"
        for run in range(2):
            history = self.history()
            added = history.reconcile_start("0.7.8", manual={
                "version": "0.7.8", "finished_at": stamp, "installed_by": "usb"})
            self.assertEqual([e["event"] for e in added], ["installed"])
        entries = self.history().entries()
        self.assertEqual([(e["event"], e["from_version"]) for e in entries[:2]],
                         [("installed", "0.7.8"), ("installed", "0.7.1-dev.6")])
        self.assertIn("again (same version)", entries[0]["text"])
        last = self.history().last_installed()
        self.assertEqual((last["version"], last["at"], last["source"]), ("0.7.8", stamp, "manual"))
        self.assertEqual(last["source_label"], "by hand (install_flowshift.bat of a USB package)")

    def test_update_from_github_and_failed_install_from_peer(self):
        history = self.history()
        history.reconcile_start("0.7.8")
        history.record("install_started", version="0.7.9", from_version="0.7.8", source="github")
        added = self.history().reconcile_start("0.7.9", result={
            "to_version": "0.7.9", "result": "success", "finished_at": "2026-11-29T12:00:00Z"})
        self.assertEqual([(e["event"], e["source"], e["at"]) for e in added],
                         [("installed", "github", "2026-11-29T12:00:00Z")])
        self.assertEqual(self.history().last_installed()["source_label"], "GitHub (Stable)")
        # A peer install that was rolled back: the same version runs again.
        history = self.history()
        history.record("install_started", version="0.7.10", source="peer", peer="BOOK-Viktor")
        added = self.history().reconcile_start("0.7.9", result={
            "to_version": "0.7.10", "result": "rolled_back", "error": r"C:\Users\v\x is denied"},
            failure_cause="program_folder_in_use")
        self.assertEqual([(e["event"], e["peer"], e["code"]) for e in added],
                         [("install_failed", "BOOK-Viktor", "program_folder_in_use")])
        self.assertNotIn("Users", added[0]["reason"])
        self.assertIn("kept the program folder open", added[0]["reason"])
        # Recorded once: the next start does not repeat it.
        self.assertEqual(self.history().reconcile_start("0.7.9"), [])

    def test_repeats_are_merged_and_the_file_stays_bounded_and_clean(self):
        history = self.history()
        for _ in range(5):
            history.record("offered", version="0.7.9", source="peer", peer="LAPTOP")
        self.assertEqual(len(history.entries()), 1)
        self.clock.now += timedelta(hours=7)
        history.record("offered", version="0.7.9", source="peer", peer="LAPTOP")
        self.assertEqual(len(history.entries()), 2)
        for index in range(uh.MAX_ENTRIES + 20):
            history.record("installed", version=f"0.8.{index}", source="github")
        self.assertEqual(len(self.history().entries(1000)), uh.MAX_ENTRIES)
        self.assertIsNone(history.record("made_up", version="1.0.0"))
        # A damaged file does not stop FlowShift.
        history.path.write_text("{broken", encoding="utf-8")
        self.assertEqual(self.history().entries(), [])
        stored = {"entries": [{"event": "installed", "at": "2026-11-29T10:00:00Z", "version": "../x y",
                               "peer": "A\x00B", "source": "evil"}, {"event": "installed"}]}
        history.path.write_text(json.dumps(stored), encoding="utf-8")
        entries = self.history().entries()
        self.assertEqual(len(entries), 1)
        self.assertEqual((entries[0]["version"], entries[0]["peer"], entries[0]["source"]),
                         (None, "A B", None))


def startup_now(shutdown, delay):
    return False


class ManagerHistoryAndRetryTests(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.root = Path(self.work.name)

    def tearDown(self):
        self.work.cleanup()

    def manager(self, discovery, **kwargs):
        return UpdateManager(data_dir=self.root, current_version="0.7.9", updater_version="0.7.9",
                             discovery=discovery, runtime_root=self.root / "checkout", **kwargs)

    def test_manual_install_marker_becomes_last_installed_in_the_status(self):
        path = install_lock.manual_install_path(self.root)
        path.parent.mkdir(parents=True, exist_ok=True)
        finished = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        path.write_text(json.dumps({"schema_version": 1, "version": "0.7.9", "finished_at": finished,
                                    "installed_by": "setup"}), encoding="utf-8")
        manager = self.manager(lambda **kwargs: UpdateResult(STATUS_UP_TO_DATE))
        try:
            snapshot = manager.snapshot()
            self.assertEqual((snapshot["last_installed"]["version"], snapshot["last_installed"]["source"],
                              snapshot["last_installed"]["at"]), ("0.7.9", "manual", finished))
            self.assertIn("FlowShift-Setup.exe started by hand", snapshot["last_installed"]["text"])
            self.assertEqual(snapshot["history"][0]["event"], "installed")
        finally:
            manager.shutdown()

    def test_network_failure_is_checked_again_by_itself_and_host_is_kept(self):
        calls = []

        def discovery(**kwargs):
            calls.append(time.monotonic())
            if len(calls) == 1:
                return UpdateResult(STATUS_ERROR, error_code=ERROR_DNS, host="api.github.com",
                                    message="DNS: the DNS server did not answer for api.github.com")
            return UpdateResult(STATUS_UP_TO_DATE)

        manager = self.manager(discovery, stable_check_interval=3600, network_retry_delays=(0.3, 0.6))
        settings = {"enabled": True, "check_on_start": True, "channel": "stable", "policy": "install"}
        try:
            manager.start_automatic_updates(lambda: settings, lambda: True, poll_interval=0.05,
                                            startup_wait=startup_now)
            deadline = time.monotonic() + 5
            while len(calls) < 1 and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(manager.wait_for_quiescence())
            snapshot = manager.snapshot()
            self.assertEqual(snapshot["state"], "error")
            self.assertEqual((snapshot["last_error"]["code"], snapshot["last_error"]["host"]),
                             (ERROR_DNS, "api.github.com"))
            self.assertIsNotNone(snapshot["network_retry_seconds"])
            while len(calls) < 2 and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(len(calls), 2, "no automatic re-check after the DNS failure")
            self.assertGreaterEqual(calls[1] - calls[0], 0.25)
            self.assertTrue(manager.wait_for_quiescence())
            self.assertEqual(manager.snapshot()["state"], "up_to_date")
            self.assertIsNone(manager.snapshot()["network_retry_seconds"])
        finally:
            manager.shutdown()

    def test_release_problem_is_not_retried_before_the_regular_interval(self):
        calls = []

        def discovery(**kwargs):
            calls.append(1)
            return UpdateResult(STATUS_ERROR, error_code=ERROR_MISSING_ASSET, message="incomplete")

        manager = self.manager(discovery, stable_check_interval=3600, network_retry_delays=(0.1,))
        settings = {"enabled": True, "check_on_start": True, "channel": "stable", "policy": "notify"}
        try:
            manager.start_automatic_updates(lambda: settings, lambda: True, poll_interval=0.05,
                                            startup_wait=startup_now)
            time.sleep(0.8)
            self.assertEqual(len(calls), 1)
            self.assertIsNone(manager.snapshot()["network_retry_seconds"])
        finally:
            manager.shutdown()

    def test_check_result_carries_no_host_when_none_is_known(self):
        manager = self.manager(lambda **kwargs: UpdateResult(STATUS_ERROR, error_code="invalid_release"))
        try:
            self.assertEqual(manager.check_for_updates().status, RESULT_QUEUED)
            self.assertTrue(manager.wait_for_quiescence())
            self.assertNotIn("host", manager.snapshot()["last_error"])
        finally:
            manager.shutdown()


class DownloadFailureNamesHostTests(unittest.TestCase):
    def test_download_failure_has_the_kind_and_the_file_host(self):
        import socket
        from urllib.error import URLError
        import update_download

        class Failing:
            def request(self, request):
                raise URLError(socket.gaierror(11002, "getaddrinfo failed"))

        request = update_download.DownloadRequest(
            "https://release-assets.githubusercontent.com/github-production-release-asset/1", {}, 30)
        with self.assertRaises(update_download.DownloadError) as caught:
            update_download._request(Failing(), request)
        self.assertEqual(caught.exception.code, update_download.ERROR_TRANSPORT)
        self.assertEqual(caught.exception.host, "release-assets.githubusercontent.com")
        self.assertIn("DNS server did not answer", str(caught.exception))

        class Slow:
            def request(self, request):
                raise URLError(socket.timeout("timed out"))

        with self.assertRaises(update_download.DownloadError) as caught:
            update_download._request(Slow(), request)
        self.assertEqual(caught.exception.code, update_download.ERROR_TIMEOUT)
        self.assertIn("within 30 s", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
