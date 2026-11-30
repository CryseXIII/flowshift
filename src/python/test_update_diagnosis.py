"""Update state of a PC for the paired PCs (update_diagnosis.py, Viktor 28.11.)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import update_diagnosis as diag  # noqa: E402
from update_manager import UpdateManager  # noqa: E402
from update_model import STATUS_UP_TO_DATE, UpdateResult  # noqa: E402


def laptop_snapshot(**overrides):
    """Snapshot of the laptop after an automatic install that could not start."""
    value = {
        "state": "error",
        "channel": "stable",
        "current_version": "0.7.8",
        "latest_version": "0.7.9",
        "last_check_at": "2026-11-28T18:55:00Z",
        "last_successful_check_at": "2026-11-28T18:55:00Z",
        "last_error": {"code": "not_elevated", "operation": "install",
                       "at": "2026-11-28T18:55:10Z",
                       "message": "FlowShift is running without administrator rights"},
        "last_install": None,
        "elevated": False,
        "runtime_layout": "installed",
    }
    value.update(overrides)
    return value


SETTINGS = {"enabled": True, "check_on_start": True, "channel": "stable", "policy": "install"}


class BuildAndShowTests(unittest.TestCase):
    def _roundtrip(self, msg, remote_version=None):
        store = diag.RemoteDiagnoses(clock=lambda: 1000.0)
        # Through JSON like over the link.
        self.assertTrue(store.on_message("device:aa", json.loads(json.dumps(msg))))
        return store.view("device:aa", remote_version or msg["version"], connected=True)

    def test_failed_install_reaches_the_other_pc_in_plain_words(self):
        msg = diag.build(laptop_snapshot(), app_version="0.7.8", variant="usb", settings=SETTINGS)
        self.assertEqual(msg["type"], "peer_update_diagnosis")
        view = self._roundtrip(msg)
        self.assertTrue(view["available"])
        self.assertTrue(view["connected"])
        self.assertEqual((view["version"], view["variant"], view["channel"], view["policy"]),
                         ("0.7.8", "usb", "stable", "install"))
        self.assertEqual(view["last_check_at"], "2026-11-28T18:55:00Z")
        self.assertEqual(view["error"]["code"], "not_elevated")
        self.assertEqual(view["error"]["at"], "2026-11-28T18:55:10Z")
        self.assertTrue(view["text"].startswith("The last install failed: FlowShift runs there "
                                                "without administrator rights"))
        self.assertEqual(view["problem"], view["text"])
        self.assertNotIn("sender_text", view)
        self.assertNotIn("type", view)

    def test_failed_check_names_the_cause(self):
        snap = laptop_snapshot(last_error={"code": "transport_error", "operation": "check",
                                           "at": "2026-11-28T18:50:00Z"}, elevated=True)
        view = self._roundtrip(diag.build(snap, app_version="0.7.8", variant="usb", settings=SETTINGS))
        self.assertTrue(view["text"].startswith("The last check failed: The connection to GitHub was cut off"))
        self.assertNotIn("Address:", view["text"])

    def test_failed_check_names_kind_and_host(self):
        """Viktor 30.11.: the other PC shows which address failed and how
        (DNS with the Pi-hole of the home network, DNS filter, TLS)."""
        for code, host, words in (
                ("dns_error", "api.github.com", "Pi-hole"),
                ("dns_blocked", "release-assets.githubusercontent.com", "0.0.0.0"),
                ("tls_error", "github.com", "inspects HTTPS")):
            snap = laptop_snapshot(last_error={"code": code, "operation": "check", "host": host,
                                               "at": "2026-11-29T11:55:16Z"}, elevated=True)
            view = self._roundtrip(diag.build(snap, app_version="0.7.9", variant="usb", settings=SETTINGS))
            self.assertEqual(view["error"]["host"], host)
            self.assertIn(words, view["text"])
            self.assertTrue(view["text"].endswith(f"Address: {host}."), view["text"])
        bad = diag.validate({"type": diag.T_DIAGNOSIS, "version": "0.7.9", "error": {
            "code": "dns_error", "host": "evil host/../x"}})
        self.assertIsNone(bad["error"]["host"])

    def test_last_installed_crosses_the_link(self):
        snap = laptop_snapshot(state="up_to_date", last_error=None, elevated=True, latest_version="0.7.9",
                               last_installed={"version": "0.7.9", "at": "2026-11-29T11:54:00Z",
                                               "source": "peer", "peer": "BOOK-Viktor", "text": "x"})
        view = self._roundtrip(diag.build(snap, app_version="0.7.9", variant="usb", settings=SETTINGS))
        self.assertEqual(view["last_installed"], {"version": "0.7.9", "at": "2026-11-29T11:54:00Z",
                                                  "source": "peer", "peer": "BOOK-Viktor"})

    def test_failed_install_run_without_current_error(self):
        snap = laptop_snapshot(state="update_available", last_error=None, elevated=True, last_install={
            "from_version": "0.7.8", "to_version": "0.7.9", "result": "rolled_back",
            "finished_at": "2026-11-28T19:00:00Z", "installed": False, "cause": "installer_failed"})
        view = self._roundtrip(diag.build(snap, app_version="0.7.8", variant="installed", settings=SETTINGS))
        self.assertEqual(view["last_install"]["cause"], "installer_failed")
        self.assertTrue(view["text"].startswith("Installing 0.7.9 failed: The new version could not be set up"))

    def test_no_rights_is_reported_before_any_install_failed(self):
        snap = laptop_snapshot(state="up_to_date", last_error=None, latest_version="0.7.8")
        view = self._roundtrip(diag.build(snap, app_version="0.7.8", variant="usb", settings=SETTINGS))
        self.assertIn("without administrator rights", view["text"])

    def test_healthy_pc_reads_up_to_date(self):
        snap = laptop_snapshot(state="up_to_date", last_error=None, elevated=True, latest_version="0.7.8")
        view = self._roundtrip(diag.build(snap, app_version="0.7.8", variant="installed", settings=SETTINGS))
        self.assertEqual((view["text"], view["problem"]), ("Up to date.", ""))
        off = self._roundtrip(diag.build(snap, app_version="0.7.8", variant="installed",
                                         settings=dict(SETTINGS, enabled=False)))
        self.assertEqual(off["text"], "Automatic updates are switched off on that PC.")

    def test_unpacked_package_says_what_to_do(self):
        snap = laptop_snapshot(state="downloaded", last_error=None, elevated=True,
                               runtime_layout="unpacked_package")
        msg = diag.build(snap, app_version="0.7.8", variant="source", settings=SETTINGS,
                         layout="unpacked_package")
        view = self._roundtrip(msg)
        self.assertIn("double-click install_flowshift.bat once", view["text"])

    def test_unknown_code_of_a_newer_sender_uses_its_own_line(self):
        msg = diag.build(laptop_snapshot(last_error={"code": "future_problem", "operation": "check"}),
                         app_version="0.7.9", variant="installed", settings=SETTINGS)
        msg["text"] = "Something new went wrong; do X."
        view = self._roundtrip(msg)
        self.assertEqual(view["text"], "Something new went wrong; do X.")

    def test_old_peer_without_diagnosis_is_named(self):
        store = diag.RemoteDiagnoses()
        view = store.view("device:aa", "0.7.1-dev.6", connected=True)
        self.assertEqual(view["available"], False)
        self.assertEqual(view["version"], "0.7.1-dev.6")
        self.assertIn("FlowShift 0.7.1-dev.6 on that PC does not report its update state", view["text"])
        self.assertIn(diag.FIRST_SENDING_VERSION, view["text"])
        self.assertIsNone(store.view("device:aa", None, connected=False))

    def test_last_report_stays_after_the_link_ends(self):
        store = diag.RemoteDiagnoses()
        store.on_message("device:aa", diag.build(laptop_snapshot(), app_version="0.7.8",
                                                 variant="usb", settings=SETTINGS))
        view = store.view("device:aa", None, connected=False)
        self.assertTrue(view["available"])
        self.assertFalse(view["connected"])
        # Updated in between: the report of the old version is not shown as current.
        waiting = store.view("device:aa", "0.7.9", connected=True)
        self.assertFalse(waiting["available"])
        self.assertIn("has not reported its update state yet", waiting["text"])


class HostileInputTests(unittest.TestCase):
    def test_rejects_wrong_type_and_missing_version(self):
        self.assertIsNone(diag.validate({"type": "peer_update_status", "version": "1.0.0"}))
        self.assertIsNone(diag.validate({"type": diag.T_DIAGNOSIS}))
        self.assertIsNone(diag.validate({"type": diag.T_DIAGNOSIS, "version": "1.0.0; rm -rf"}))
        self.assertIsNone(diag.validate(["not", "a", "dict"]))
        self.assertFalse(diag.RemoteDiagnoses().on_message("device:aa", {"type": "x"}))

    def test_fields_are_bounded_and_unknown_values_dropped(self):
        clean = diag.validate({
            "type": diag.T_DIAGNOSIS, "version": "0.7.8", "channel": "evil", "variant": "x" * 500,
            "policy": "install", "state": "<script>", "last_check_at": "2026-11-28T18:55:00Z\nX",
            "elevated": "yes", "automatic": 1, "layout": "C:\\Users",
            "error": {"code": "not_elevated", "operation": "rm", "message": "a\x00b" + "c" * 900},
            "last_install": {"to_version": "../../x"},
            "text": "line\r\nbreak " + "z" * 5000,
        })
        self.assertIsNone(clean["channel"])
        self.assertIsNone(clean["variant"])
        self.assertEqual(clean["policy"], "install")
        self.assertIsNone(clean["state"])
        self.assertIsNone(clean["last_check_at"])
        self.assertIsNone(clean["elevated"])
        self.assertIsNone(clean["automatic"])
        self.assertIsNone(clean["layout"])
        self.assertIsNone(clean["error"]["operation"])
        self.assertEqual(len(clean["error"]["message"]), 200)
        self.assertNotIn("\x00", clean["error"]["message"])
        self.assertIsNone(clean["last_install"])
        self.assertLessEqual(len(clean["sender_text"]), diag.MAX_TEXT)
        self.assertNotIn("\n", clean["sender_text"])


class LayoutAndBroadcastTests(unittest.TestCase):
    def test_runtime_layout(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(diag.runtime_layout(root, False), "installed")
            (root / "install_flowshift.ps1").write_text("#", encoding="utf-8")
            self.assertEqual(diag.runtime_layout(root, True), "unpacked_package")
            (root / ".git").mkdir()
            self.assertEqual(diag.runtime_layout(root, True), "source_checkout")

    def test_broadcaster_sends_only_changes(self):
        sender = diag.Broadcaster()
        first = diag.build(laptop_snapshot(), app_version="0.7.8", variant="usb", settings=SETTINGS)
        self.assertTrue(sender.changed(first))
        # Download progress and other snapshot noise do not change the message.
        again = diag.build(laptop_snapshot(download_progress={"percentage": 40}),
                           app_version="0.7.8", variant="usb", settings=SETTINGS)
        self.assertFalse(sender.changed(again))
        fixed = diag.build(laptop_snapshot(last_error=None, state="up_to_date", elevated=True),
                           app_version="0.7.8", variant="usb", settings=SETTINGS)
        self.assertTrue(sender.changed(fixed))


class ManagerSnapshotTests(unittest.TestCase):
    def _manager(self, tmp, runtime_root, official, elevation_check):
        return UpdateManager(
            data_dir=Path(tmp) / "data", current_version="0.7.8",
            discovery=lambda **_k: UpdateResult(status=STATUS_UP_TO_DATE),
            runtime_root=runtime_root, official_install_dir=official, program_files=str(tmp),
            elevation_check=elevation_check, install_lock_check=lambda: False)

    def test_snapshot_carries_rights_and_layout(self):
        with tempfile.TemporaryDirectory() as tmp:
            official = Path(tmp) / "FlowShift"
            official.mkdir()
            manager = self._manager(tmp, official, official, lambda: False)
            try:
                snap = manager.snapshot()
                self.assertIs(snap["elevated"], False)
                self.assertEqual(snap["runtime_layout"], "installed")
                msg = diag.build(snap, app_version="0.7.8", variant="installed", settings=SETTINGS,
                                 layout=snap["runtime_layout"])
                self.assertIn("without administrator rights", msg["text"])
            finally:
                manager.shutdown()

    def test_unpacked_usb_folder_is_named(self):
        with tempfile.TemporaryDirectory() as tmp:
            official = Path(tmp) / "FlowShift"
            official.mkdir()
            unpacked = Path(tmp) / "FlowShift-0.7.8-usb"
            unpacked.mkdir()
            (unpacked / "install_flowshift.ps1").write_text("#", encoding="utf-8")
            manager = self._manager(tmp, unpacked, official, None)
            try:
                snap = manager.snapshot()
                self.assertTrue(snap["development_mode"])
                self.assertEqual(snap["runtime_layout"], "unpacked_package")
                self.assertIsNone(snap["elevated"])
            finally:
                manager.shutdown()


if __name__ == "__main__":
    unittest.main()
