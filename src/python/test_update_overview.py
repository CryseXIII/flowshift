"""Overview of Settings > Software Update (update_overview.py, Viktor 30.11.)."""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import update_overview as ov  # noqa: E402


def update(**overrides):
    value = {
        "state": "up_to_date",
        "current_version": "0.7.8-dev.5",
        "latest_version": "0.7.8-dev.5",
        "channel": "development",
        "checked_channel": "development",
        "policy": "install",
        "last_check_at": "2026-11-30T05:40:00Z",
        "last_successful_check_at": "2026-11-30T05:40:00Z",
        "last_error": None,
    }
    value.update(overrides)
    return value


def peer(**overrides):
    value = {"state": "idle", "policy": "notify", "allow_development": False, "channel": "development",
             "offer": None, "declined_offer": None, "unpaired_offer": None, "error": None}
    value.update(overrides)
    return value


OFFER = {"version": "0.7.8", "size": 1, "peer_name": "LAPTOP-K85O4NIN", "development": False,
         "received_at": "2026-11-30T05:45:00Z", "peer_device_id": "aa11", "trusted": False}


class ExplainVersionTests(unittest.TestCase):
    def test_development_state_and_release_in_plain_words(self):
        self.assertEqual(ov.explain_version("0.7.8-dev.5")["text"], "Development state 5 on the way to 0.7.8")
        self.assertEqual(ov.explain_version("0.7.8-dev.5")["kind"], "development")
        self.assertEqual(ov.explain_version("0.7.8")["text"], "Release 0.7.8")
        self.assertEqual(ov.explain_version("0.7.8")["kind"], "release")
        self.assertEqual(ov.explain_version("garbage")["kind"], "unknown")
        self.assertEqual(ov.explain_version(None)["text"], "Unknown version")


class CompareTests(unittest.TestCase):
    def test_release_is_newer_than_its_development_states(self):
        result = ov.compare_versions("0.7.8-dev.5", "0.7.8")
        self.assertEqual(result["result"], ov.NEWER)
        self.assertIn("finished release", result["text"])
        self.assertIn("on the way to it", result["text"])

    def test_development_state_of_an_installed_release_is_older(self):
        result = ov.compare_versions("0.7.8", "0.7.8-dev.5")
        self.assertEqual(result["result"], ov.OLDER)
        self.assertIn("release 0.7.8 is already installed", result["text"])

    def test_next_development_state_after_a_release_is_newer(self):
        result = ov.compare_versions("0.7.8", "0.7.9-dev.1")
        self.assertEqual(result["result"], ov.NEWER)
        self.assertIn("0.7.9 comes after 0.7.8", result["text"])

    def test_development_states_count_up(self):
        self.assertEqual(ov.compare_versions("0.7.8-dev.5", "0.7.8-dev.6")["text"],
                         "Newer: development state 6 comes after state 5 on the way to 0.7.8.")
        self.assertEqual(ov.compare_versions("0.7.8-dev.10", "0.7.8-dev.9")["result"], ov.OLDER)
        self.assertEqual(ov.compare_versions("0.7.8", "0.7.8")["result"], ov.SAME)
        self.assertEqual(ov.compare_versions("x", "0.7.8")["result"], ov.UNKNOWN)


class ChannelAfterTests(unittest.TestCase):
    def test_development_pc_stays_on_development_after_a_release(self):
        text = ov.channel_after("development", "0.7.8")
        self.assertIn("stays on Development", text)
        self.assertIn("0.7.9-dev.1", text)

    def test_stable_pc_stays_on_stable_after_a_development_state(self):
        text = ov.channel_after("stable", "0.7.9-dev.3")
        self.assertIn("stays on Stable", text)
        self.assertIn("0.7.9 or later", text)


class OverviewTests(unittest.TestCase):
    def test_book_viktor_case_offer_of_the_laptop_is_best_and_explained(self):
        """BOOK-Viktor on 0.7.8-dev.5 (Development), laptop on 0.7.8 offers it."""
        overview = ov.build_overview(update(), peer(state="available", offer=OFFER))
        self.assertEqual(overview["installed"]["text"], "Development state 5 on the way to 0.7.8")
        self.assertIn("follows Development", overview["installed"]["follows_text"])
        ids = [entry["id"] for entry in overview["sources"]]
        # The followed channel first, then the other one, then connected PCs.
        self.assertEqual(ids, ["forgejo", "github", "peer"])
        forgejo, github, laptop = overview["sources"]
        self.assertEqual(forgejo["status"], "up_to_date")
        self.assertTrue(forgejo["followed"])
        self.assertEqual(forgejo["last_check_at"], "2026-11-30T05:40:00Z")
        self.assertEqual(github["status"], "not_followed")
        self.assertIsNone(github["last_check_at"])
        self.assertEqual(laptop["label"], "LAPTOP-K85O4NIN (connected PC)")
        self.assertEqual(laptop["offered_version"], "0.7.8")
        self.assertEqual(laptop["offered"]["text"], "Release 0.7.8")
        self.assertEqual(laptop["comparison"]["result"], ov.NEWER)
        self.assertIn("stays on Development", laptop["channel_after"])
        self.assertTrue(laptop["selectable"])
        self.assertEqual(overview["best"], "peer")
        self.assertEqual([entry["best"] for entry in overview["sources"]], [False, False, True])

    def test_followed_channel_wins_a_tie_with_a_connected_pc(self):
        overview = ov.build_overview(
            update(state="update_available", latest_version="0.7.8"), peer(state="available", offer=OFFER))
        self.assertEqual(overview["best"], "forgejo")

    def test_higher_version_wins_regardless_of_the_source(self):
        overview = ov.build_overview(
            update(state="update_available", latest_version="0.7.8-dev.6"), peer(state="available", offer=OFFER))
        self.assertEqual(overview["best"], "peer")

    def test_stable_pc_shows_github_first_with_its_error_and_no_best(self):
        error = {"code": "offline", "message": "raw", "operation": "check", "at": "2026-11-30T06:00:00Z"}
        overview = ov.build_overview(update(
            channel="stable", checked_channel="stable", state="error", current_version="0.7.8",
            latest_version=None, last_error=error, policy="notify"), peer(channel="stable"))
        github, forgejo, connected = overview["sources"]
        self.assertEqual((github["id"], forgejo["id"]), ("github", "forgejo"))
        self.assertEqual(github["status"], "error")
        self.assertEqual(github["last_error"]["code"], "offline")
        self.assertEqual(github["policy"], "notify")
        self.assertIsNone(forgejo["policy"])
        self.assertEqual(connected["status"], "no_offer")
        self.assertIsNone(overview["best"])
        self.assertEqual(overview["installed"]["text"], "Release 0.7.8")

    def test_result_of_the_other_channel_is_not_shown_as_an_offer(self):
        overview = ov.build_overview(update(checked_channel="stable", latest_version="0.6.3",
                                            state="up_to_date"))
        forgejo = overview["sources"][0]
        self.assertIsNone(forgejo["offered_version"])
        self.assertEqual(forgejo["status"], "not_checked")

    def test_declined_development_state_and_missing_controller(self):
        declined = {"peer_name": "BOOK-Viktor", "version": "0.7.9-dev.2", "peer_device_id": "bb22"}
        overview = ov.build_overview(update(channel="stable", current_version="0.7.8", latest_version="0.7.8",
                                            checked_channel="stable"),
                                     peer(channel="stable", declined_offer=declined))
        connected = overview["sources"][2]
        self.assertEqual(connected["status"], "declined")
        self.assertFalse(connected["selectable"])
        self.assertIn("takes development states only with the tick", connected["status_text"])
        self.assertIsNone(overview["best"])
        self.assertEqual(ov.build_overview(update())["sources"][2]["status"], "unavailable")


if __name__ == "__main__":
    unittest.main()
