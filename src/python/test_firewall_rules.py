"""Firewall check, search answers with version, "blocked" texts (Viktor 28.11.).

BOOK-Viktor found LAPTOP-K85O4NIN with the network search, but ping and
connection timed out and the Peers page said the PC may be off. Tested here
without Windows and without a second PC:

- ``firewall_rules.evaluate``: which profile lacks the FlowShift port, which
  block rule wins; the repair script and the administrator prompt command.
- ``FirewallCheck`` with a fake PowerShell runner (check, repair, cancelled).
- ``peer_discovery``: scan rows marked as already added, the search answers
  registry, the "answered the search, connection blocked" texts.
- ``peer_route.bind_order``: two own adapters into the same /24.
- The scan and ping API routes with fakes.
"""
from __future__ import annotations

import base64
import json
import os
import socket
import sys
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import firewall_rules as fw
import peer_discovery as pd
import peer_reach as pr
import peer_route as route

PY = r"C:\Program Files\Python315\pythonw.exe"


def rule(display, action="Allow", profile="Any", protocol="TCP", port="45781", program="Any", name=None):
    return {"name": name or "{" + display + "}", "display": display, "action": action, "profile": profile,
            "protocol": protocol, "local_port": port, "program": program}


INSTALLER_RULES = [rule("FlowShift (TCP)"), rule("FlowShift (UDP)", protocol="UDP")]


class EvaluateTests(unittest.TestCase):
    def test_installer_rules_open_both_protocols_in_all_profiles(self):
        result = fw.evaluate({"rules": INSTALLER_RULES}, 45781, [PY])
        self.assertTrue(result["ok"])
        self.assertEqual(result["missing"], [])
        self.assertIn("open for TCP and UDP in all network profiles", result["text"])

    def test_no_rules_lists_every_profile_and_names_the_button(self):
        result = fw.evaluate({"rules": []}, 45781, [PY])
        self.assertFalse(result["ok"])
        self.assertEqual([m["protocol"] for m in result["missing"]], ["TCP", "UDP"])
        self.assertEqual(result["missing"][0]["profiles"], ["Domain", "Private", "Public"])
        self.assertIn("Set up firewall", result["text"])

    def test_windows_prompt_allowed_private_only_leaves_public_closed(self):
        # The Windows "allow access" prompt: program rule, Private ticked only.
        rules = [rule("python", profile="Private", protocol="TCP", port="Any", program=PY),
                 rule("python", profile="Private", protocol="UDP", port="Any", program=PY, name="u")]
        result = fw.evaluate({"rules": rules}, 45781, [PY])
        self.assertFalse(result["ok"])
        self.assertEqual(result["missing"][0]["profiles"], ["Domain", "Public"])
        self.assertIn("Public", result["text"])

    def test_block_rule_for_flowshift_python_wins_over_the_port_rules(self):
        rules = INSTALLER_RULES + [rule("python", action="Block", profile="Public", port="Any",
                                        program=PY.lower(), name="TCP Query User{1}")]
        result = fw.evaluate({"rules": rules}, 45781, [PY])
        self.assertFalse(result["ok"])
        self.assertEqual(result["missing"], [])
        self.assertEqual(result["blocking"], [{"name": "TCP Query User{1}", "display": "python",
                                               "protocol": "TCP", "profiles": ["Public"]}])
        self.assertIn("a blocking rule stops it (python)", result["text"])

    def test_block_rule_for_another_program_or_port_does_not_count(self):
        rules = INSTALLER_RULES + [
            rule("other", action="Block", port="Any", program=r"C:\Other\python.exe"),
            rule("ssh", action="Block", port="22")]
        self.assertTrue(fw.evaluate({"rules": rules}, 45781, [PY])["ok"])

    def test_port_ranges_lists_and_switched_off_profiles(self):
        rules = [rule("range", port="45000-46000", protocol="Any", profile="Domain, Private")]
        profiles = [{"name": "Public", "enabled": "False", "allow_inbound_rules": "True"}]
        self.assertTrue(fw.evaluate({"rules": rules, "profiles": profiles}, 45781, [PY])["ok"])
        closed = [{"name": "Private", "enabled": "True", "allow_inbound_rules": "False"}]
        result = fw.evaluate({"rules": INSTALLER_RULES, "profiles": closed}, 45781, [PY])
        self.assertFalse(result["ok"])
        self.assertEqual(result["inbound_off"], ["Private"])

    def test_own_programs_names_both_python_launchers(self):
        names = [p.lower() for p in fw.own_programs(r"C:\FS\venv\Scripts\pythonw.exe", PY)]
        self.assertIn(r"c:\fs\venv\scripts\python.exe", [n.replace("/", "\\") for n in names])
        self.assertIn(PY.lower(), names)

    def test_parse_query_accepts_single_objects_and_rejects_junk(self):
        data = fw.parse_query(json.dumps({"rules": rule("FlowShift (TCP)"), "profiles": []}))
        self.assertEqual(len(data["rules"]), 1)
        self.assertIsNone(fw.parse_query("not json"))
        self.assertIn("Get-NetFirewallPortFilter -All", fw.query_script(45781))
        self.assertIn(",45781,", fw.query_script(45781))


class RepairTests(unittest.TestCase):
    def test_repair_script_adds_both_rules_for_all_profiles_and_disables_blocks(self):
        script = fw.repair_script(45781, ["TCP Query User{1}C:\\x's\\python.exe"])
        self.assertIn("-DisplayName 'FlowShift (TCP)' -Direction Inbound -Protocol TCP -LocalPort 45781 "
                      "-Action Allow -Profile Any", script)
        self.assertIn("-Protocol UDP -LocalPort 45781", script)
        self.assertIn("Disable-NetFirewallRule -Name 'TCP Query User{1}C:\\x''s\\python.exe'", script)
        self.assertNotIn("Remove-NetFirewallRule -Name", script)  # block rules are switched off only

    def test_not_elevated_goes_through_the_administrator_prompt(self):
        command = fw.repair_command("exit 0", elevated=False)
        self.assertEqual(command[:4], ["powershell", "-NoProfile", "-NonInteractive", "-Command"])
        self.assertIn("-Verb RunAs -Wait -PassThru", command[4])
        encoded = command[4].split("'-EncodedCommand','")[1].split("'")[0]
        self.assertEqual(base64.b64decode(encoded).decode("utf-16-le"), "exit 0")
        self.assertEqual(fw.repair_command("exit 0", elevated=True)[0], "powershell")
        self.assertNotIn("RunAs", " ".join(fw.repair_command("exit 0", elevated=True)))

    def test_outcomes(self):
        self.assertEqual(fw.repair_outcome(0)[0], fw.STATUS_DONE)
        self.assertEqual(fw.repair_outcome(2, "UAC: The operation was canceled by the user.")[0],
                         fw.STATUS_CANCELLED)
        self.assertEqual(fw.repair_outcome(1)[0], fw.STATUS_FAILED)


class FirewallCheckTests(unittest.TestCase):
    def make(self, answers, elevated=False):
        calls = []

        def run(args, timeout):
            calls.append(args)
            code, out = answers.pop(0)
            return SimpleNamespace(returncode=code, stdout=out, stderr="")

        check = fw.FirewallCheck(port=lambda: 45781, run=run, platform="nt", programs=[PY],
                                 elevated=lambda: elevated, clock=lambda: 1000.0)
        return check, calls

    def test_check_then_repair_then_ok(self):
        blocked = json.dumps({"rules": [rule("python", action="Block", port="Any", program=PY, name="blk")],
                              "profiles": []})
        fixed = json.dumps({"rules": INSTALLER_RULES, "profiles": []})
        check, calls = self.make([(0, blocked), (0, blocked), (0, ""), (0, fixed)])
        first = check.check()
        self.assertFalse(first["ok"])
        self.assertTrue(first["supported"])
        state = check.repair()
        self.assertTrue(state["ok"])
        self.assertEqual(state["repair"]["status"], "done")
        self.assertIn("1 blocking rule(s)", state["repair"]["message"])
        repair_args = calls[2]
        self.assertIn("RunAs", repair_args[-1])
        script = base64.b64decode(repair_args[-1].split("'-EncodedCommand','")[1].split("'")[0]).decode("utf-16-le")
        self.assertIn("Disable-NetFirewallRule -Name 'blk'", script)

    def test_cancelled_prompt_changes_nothing_and_says_so(self):
        closed = json.dumps({"rules": [], "profiles": []})
        check, _ = self.make([(0, closed), (2, "UAC: The operation was canceled by the user."), (0, closed)])
        state = check.repair()
        self.assertFalse(state["ok"])
        self.assertEqual(state["repair"]["status"], "cancelled")

    def test_unreadable_output_and_other_os(self):
        check, _ = self.make([(1, "")])
        self.assertFalse(check.check()["checked"])
        other = fw.FirewallCheck(platform="posix", programs=[])
        state = other.check()
        self.assertFalse(state["checked"])
        self.assertFalse(state["supported"])


class ScanAnswerTests(unittest.TestCase):
    def test_mark_known_by_device_id_or_host(self):
        peers = [{"name": "Laptop", "host": "192.168.8.18", "device_id": "abc"}]
        found = pd.mark_known([{"host": "10.0.0.5", "device_id": "ABC"},
                               {"host": "192.168.8.18", "device_id": ""},
                               {"host": "192.168.8.30", "device_id": "new"}], peers)
        self.assertEqual([(r["known"], r.get("known_as")) for r in found],
                         [(True, "Laptop"), (True, "Laptop"), (False, None)])

    def test_registry_lookup_expiry_and_hints(self):
        now = [100.0]
        answers = pd.ScanAnswers(clock=lambda: now[0], max_age=60)
        answers.note([{"host": "192.168.8.18", "device_id": "Abc", "local_address": "192.168.8.127",
                       "version": "0.7.8-dev.1", "variant": "usb"}, {"host": "bad host"}])
        self.assertEqual(answers.lookup(device_id="abc")["version"], "0.7.8-dev.1")
        self.assertEqual(answers.lookup(host="192.168.8.18")["local_address"], "192.168.8.127")
        self.assertEqual(answers.hints(), {"192.168.8.18": "192.168.8.127"})
        now[0] = 200.0
        self.assertIsNone(answers.lookup(host="192.168.8.18"))
        self.assertEqual(answers.hints(), {})

    def test_version_text(self):
        self.assertEqual(pd.version_text({"version": "0.7.8-dev.1", "variant": "usb"}),
                         "FlowShift 0.7.8-dev.1 (installed from a USB package)")
        self.assertIn("unknown FlowShift version", pd.version_text({}))

    def test_ping_hint_after_an_answered_search_says_blocked_not_off(self):
        answered = {"name": "LAPTOP-K85O4NIN", "version": "", "at": 0}
        text = pd.ping_failure_hint(socket.timeout("timed out"), "192.168.8.18", 45781, answered)
        self.assertIn("LAPTOP-K85O4NIN (192.168.8.18) answered the network search", text)
        self.assertIn("does not accept the connection on TCP port 45781", text)
        self.assertIn("Set up firewall", text)
        self.assertIn("older versions do not have the button", text)
        self.assertNotIn("PC is on and FlowShift runs", text.replace("so it is on and FlowShift runs", ""))
        # Without an answered search the old text stays.
        self.assertIn("No answer from", pd.ping_failure_hint(socket.timeout(), "192.168.8.18", 45781))

    def test_reach_blocked_only_when_every_try_got_no_answer(self):
        answered = {"name": "L", "version": "0.7.8", "variant": "installed", "at": 0}
        tried = [{"host": "192.168.8.18", "reason": "timeout"}]
        self.assertIn("answered the network search", pd.reach_blocked_text(tried, "L", "192.168.8.18", 45781, answered))
        self.assertIsNone(pd.reach_blocked_text([{"reason": "refused"}], "L", "h", 45781, answered))
        self.assertIsNone(pd.reach_blocked_text(tried, "L", "h", 45781, None))

    def test_scan_log_line_names_version_way_and_known(self):
        lines = pd.scan_log_lines([{"name": "LAPTOP", "host": "192.168.8.18", "port": 45781, "via": "broadcast",
                                    "local_address": "192.168.8.127", "version": "", "known": True,
                                    "known_as": "Laptop"}], {}, [])
        text = lines[-1][1]
        self.assertIn("answer came in on 192.168.8.127", text)
        self.assertIn("version unknown", text)
        self.assertIn("already added as Laptop", text)


class SourceAddressTests(unittest.TestCase):
    WLAN = {"name": "WLAN", "address": "192.168.8.127", "prefix": 24}
    WG = {"name": "WireGuard Tunnel", "address": "192.168.8.201", "prefix": 24}

    # Merged with peer_route (one implementation for the way to a PC): one
    # adapter into the network binds to it, then lets Windows choose.
    def test_one_adapter_lets_windows_choose(self):
        self.assertEqual(route.bind_order("192.168.8.18", [self.WLAN]), ["192.168.8.127", ""])
        self.assertEqual(route.bind_order("100.101.7.9", [self.WLAN, self.WG]), [""])
        self.assertEqual(route.bind_order("laptop.local", [self.WLAN, self.WG]), [""])

    def test_two_adapters_into_the_same_network_lan_first_then_vpn(self):
        self.assertEqual(route.bind_order("192.168.8.18", [self.WG, self.WLAN]),
                         ["192.168.8.127", "192.168.8.201"])

    def test_real_adapter_before_the_vpn_of_the_search_answer(self):
        # Viktor 29.11.: the VPN only when there is no direct way.
        self.assertEqual(route.bind_order("192.168.8.18", [self.WLAN, self.WG], ["192.168.8.201"]),
                         ["192.168.8.127", "192.168.8.201"])
        # A preferred address that is not (any longer) an own one is ignored.
        self.assertEqual(route.bind_order("192.168.8.18", [self.WLAN, self.WG], ["10.0.0.1"]),
                         ["192.168.8.127", "192.168.8.201"])

    def test_wireguard_with_a_slash_32_address_in_the_same_24_counts(self):
        wg32 = dict(self.WG, prefix=32)
        self.assertEqual(route.bind_order("192.168.8.18", [self.WLAN, wg32]),
                         ["192.168.8.127", "192.168.8.201"])

    def test_bound_rows_are_labelled(self):
        rows = [{"host": "192.168.8.18", "port": 45781, "via": "lan", "bind": bind}
                for bind in route.bind_order("192.168.8.18", [self.WLAN, self.WG])]
        text = pr.failure_sentence([dict(rows[0], reason="timeout")])
        self.assertIn("192.168.8.18 (LAN, from 192.168.8.127)", text)
        text = pr.failure_sentence([dict(rows[0], reason="timeout", way="WLAN (192.168.8.127)")])
        self.assertIn("192.168.8.18 (LAN) over WLAN (192.168.8.127)", text)


class ApiTests(unittest.TestCase):
    """The scan and ping routes with fakes (no network, no second PC)."""

    @classmethod
    def setUpClass(cls):
        import web_api
        cls.web_api = web_api

    def call(self, method, path, body=None, refs=None):
        web_api = self.web_api
        saved = web_api._refs
        web_api._refs = dict(refs or {})
        web_api._refs.setdefault("log", lambda *a: None)
        server = ThreadingHTTPServer(("127.0.0.1", 0), web_api.make_api_handler())
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]
            connection = HTTPConnection("127.0.0.1", port, timeout=10)
            connection.request(method, path, body=json.dumps(body) if body is not None else None,
                               headers={"Content-Type": "application/json",
                                        "Origin": f"http://127.0.0.1:{port}"})
            response = connection.getresponse()
            data = json.loads(response.read().decode("utf-8"))
            connection.close()
            return response.status, data
        finally:
            server.shutdown()
            server.server_close()
            thread.join(2)
            web_api._refs = saved

    def istate(self, peers):
        return SimpleNamespace(config={"port": 45781, "device_id": "book", "peers": peers},
                               lock=mock.MagicMock())

    def test_scan_marks_added_pcs_and_notes_the_answers(self):
        found = [{"name": "LAPTOP-K85O4NIN", "host": "192.168.8.18", "port": 45781, "device_id": "lap",
                  "adapter": "WLAN", "via": "broadcast", "local_address": "192.168.8.127",
                  "version": "", "variant": ""},
                 {"name": "NEW", "host": "192.168.8.30", "port": 45781, "device_id": "new",
                  "adapter": "WLAN", "via": "broadcast", "local_address": "192.168.8.127",
                  "version": "0.7.8-dev.1", "variant": "usb"}]
        answers = pd.ScanAnswers()
        with mock.patch.object(self.web_api, "_scan_broadcast", lambda *a, **k: [dict(r) for r in found]), \
                mock.patch.object(self.web_api, "_unicast_targets", lambda: ([], {})), \
                mock.patch.object(pd, "SCAN_ANSWERS", answers):
            status, data = self.call("POST", "/api/peers/scan", {"timeout": 0.1},
                                     {"istate": self.istate([{"name": "Laptop", "host": "192.168.8.18",
                                                              "device_id": "lap"}])})
        self.assertEqual(status, 200)
        self.assertEqual([(p["known"], p.get("known_as")) for p in data["peers"]],
                         [(True, "Laptop"), (False, None)])
        self.assertEqual(data["peers"][1]["version"], "0.7.8-dev.1")
        self.assertEqual(answers.lookup(device_id="lap")["local_address"], "192.168.8.127")

    def test_add_of_an_already_added_device_is_refused(self):
        status, data = self.call("POST", "/api/peers/add",
                                 {"host": "10.0.0.5", "device_id": "lap"},
                                 {"istate": self.istate([{"name": "Laptop", "host": "192.168.8.18",
                                                          "device_id": "lap"}]),
                                  "save_config": lambda cfg: None})
        self.assertEqual(status, 409)
        self.assertIn("already added as Laptop", data["error"])

    def test_ping_after_answered_search_reports_blocked(self):
        def ping(_ref):
            exc = socket.timeout("timed out")
            exc.ping_target = ("192.168.8.18", 45781)
            exc.ping_answered = {"name": "LAPTOP-K85O4NIN", "version": "", "at": 0}
            raise exc

        status, data = self.call("POST", "/api/peers/ping", {"peer": "Laptop"}, {"ping_peer": ping})
        self.assertEqual(status, 502)
        self.assertTrue(data["search_answered"])
        self.assertIn("answered the network search", data["message"])

    def test_firewall_routes(self):
        class Fake:
            def state(self):
                return {"checked": True, "ok": False, "text": "closed", "supported": True}

            def check(self):
                return self.state()

            def repair(self):
                return {"checked": True, "ok": True, "text": "open", "repair": {"status": "done", "message": "ok"}}

        status, data = self.call("POST", "/api/firewall/repair", {}, {"firewall_check": Fake()})
        self.assertEqual((status, data["ok"], data["repair"]["status"]), (200, True, "done"))
        status, data = self.call("GET", "/api/firewall", None, {"firewall_check": Fake()})
        self.assertEqual((status, data["ok"]), (200, False))
        status, _ = self.call("POST", "/api/firewall/check", {}, {})
        self.assertEqual(status, 503)


if __name__ == "__main__":
    unittest.main()
