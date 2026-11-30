"""Search and connection on the same way into the network (peer_route, Viktor 28.11.).

BOOK-Viktor: home WLAN 192.168.8.127/24 and WireGuard 192.168.8.201/24 at
the same time; the laptop 192.168.8.18 answered the search, every TCP connect
timed out (Windows sent it out over WireGuard). No second PC needed: the
adapter choice is pure, the connector runs against socket stand-ins.
"""
import os
import socket
import tempfile
import threading
import unittest
from unittest import mock

import flowshift_diagnostics as diag
import peer_reach as pr
import peer_route as route

WLAN = {"name": "WLAN", "address": "192.168.8.127", "prefix": 24}
WIREGUARD = {"name": "WireGuard Tunnel", "address": "192.168.8.201", "prefix": 24}
TAILSCALE = {"name": "Tailscale", "address": "100.101.1.2", "prefix": 32}
ETHERNET_OTHER = {"name": "Ethernet", "address": "10.0.0.5", "prefix": 24}
LAPTOP = "192.168.8.18"


class AdapterChoiceTests(unittest.TestCase):
    def test_vpn_flag_from_name_or_tailscale_range(self):
        rows = route.own_adapters([WLAN, WIREGUARD, TAILSCALE, {"address": "127.0.0.1", "prefix": 8}])
        self.assertEqual([(a["name"], a["vpn"]) for a in rows],
                         [("WLAN", False), ("WireGuard Tunnel", True), ("Tailscale", True)])

    def test_two_adapters_into_the_laptop_network_search_answer_first(self):
        adapters = [WIREGUARD, WLAN, TAILSCALE]
        self.assertEqual(route.bind_order(LAPTOP, adapters, ["192.168.8.127"]),
                         ["192.168.8.127", "192.168.8.201"])
        # Without any hint: the non-VPN adapter first.
        self.assertEqual(route.bind_order(LAPTOP, adapters), ["192.168.8.127", "192.168.8.201"])
        # Viktor 29.11.: the real adapter first even when WireGuard worked last
        # or the search answer came in over it; the VPN only after it.
        self.assertEqual(route.bind_order(LAPTOP, adapters, ["192.168.8.201", "192.168.8.127"]),
                         ["192.168.8.127", "192.168.8.201"])
        self.assertEqual(route.bind_order(LAPTOP, adapters, ["192.168.8.201"]),
                         ["192.168.8.127", "192.168.8.201"])

    def test_running_link_way_stays_first_for_side_channels(self):
        # Ping, update and clipboard channel take the adapter of the running link.
        self.assertEqual(route.bind_order(LAPTOP, [WLAN, WIREGUARD], [], first="192.168.8.201"),
                         ["192.168.8.201", "192.168.8.127"])
        self.assertEqual(route.bind_order(LAPTOP, [WLAN, WIREGUARD], [], first="10.9.9.9"),
                         ["192.168.8.127", "192.168.8.201"])

    def test_two_real_adapters_keep_the_preferred_one_first(self):
        ethernet = {"name": "Ethernet", "address": "192.168.8.50", "prefix": 24}
        self.assertEqual(route.bind_order(LAPTOP, [WLAN, ethernet, WIREGUARD], ["192.168.8.50"]),
                         ["192.168.8.50", "192.168.8.127", "192.168.8.201"])

    def test_broken_way_goes_last_for_a_while(self):
        clock = [0.0]
        trouble = route.WayTrouble(ttl=120, clock=lambda: clock[0])
        order = route.bind_order(LAPTOP, [WLAN, WIREGUARD])
        self.assertEqual(trouble.demote("lap", order), ["192.168.8.127", "192.168.8.201"])
        trouble.note("lap", "192.168.8.127")
        self.assertEqual(trouble.demote("lap", order), ["192.168.8.201", "192.168.8.127"])
        self.assertEqual(trouble.demote("other", order), ["192.168.8.127", "192.168.8.201"])
        clock[0] = 121.0
        self.assertEqual(trouble.demote("lap", order), ["192.168.8.127", "192.168.8.201"])
        self.assertEqual(trouble.recent("lap"), set())

    def test_one_adapter_lets_windows_choose_after_it(self):
        self.assertEqual(route.bind_order(LAPTOP, [WLAN]), ["192.168.8.127", ""])
        self.assertEqual(route.bind_order(LAPTOP, [ETHERNET_OTHER]), [""])

    def test_a_remembered_way_this_pc_no_longer_has_is_skipped(self):
        # On the road: WLAN gone, only WireGuard (VPN) and Tailscale.
        self.assertEqual(route.bind_order(LAPTOP, [WIREGUARD, TAILSCALE], ["192.168.8.127"]),
                         ["192.168.8.201", ""])

    def test_remembered_way_into_another_network_does_not_hold_a_tailscale_host(self):
        self.assertEqual(route.bind_order("100.101.7.9", [WLAN, WIREGUARD, TAILSCALE],
                                          ["192.168.8.127"]),
                         ["100.101.1.2", ""])

    def test_routed_peer_keeps_the_remembered_own_address(self):
        self.assertEqual(route.bind_order("172.16.4.4", [WLAN, ETHERNET_OTHER], ["10.0.0.5"]),
                         ["10.0.0.5", ""])

    def test_adapter_label(self):
        self.assertEqual(route.adapter_label("192.168.8.127", [WLAN]), "WLAN (192.168.8.127)")
        self.assertEqual(route.adapter_label("", [WLAN]), "automatic (Windows chooses)")


class RememberedWayTests(unittest.TestCase):
    def test_same_entry_only_the_way_changes(self):
        peer = {"name": "LAPTOP", "device_id": "lap", "host": LAPTOP}
        self.assertTrue(route.remember_way(peer, "192.168.8.127", "WLAN (192.168.8.127)", LAPTOP, 45781, now=10))
        self.assertFalse(route.remember_way(peer, "192.168.8.127", "WLAN (192.168.8.127)", LAPTOP, 45781, now=20))
        self.assertEqual(route.remembered_way(peer)["at"], 20)
        self.assertTrue(route.remember_way(peer, "192.168.8.201", "WireGuard", LAPTOP, 45781, now=30))
        self.assertEqual(peer["device_id"], "lap")
        self.assertEqual(route.remembered_way(peer)["local_address"], "192.168.8.201")

    def test_bad_stored_values(self):
        self.assertIsNone(route.remembered_way({"route": "x"}))
        self.assertIsNone(route.remembered_way({"route": {"local_address": "1.2.3.4"}}))
        self.assertEqual(route.remembered_way({"route": {"host": "h", "local_address": "nonsense"}})
                         ["local_address"], "")


class ScanAnswerTests(unittest.TestCase):
    def test_lookup_by_device_or_address_and_expiry(self):
        now = [100.0]
        answers = route.ScanAnswers(clock=lambda: now[0], ttl=60)
        answers.note([{"host": LAPTOP, "device_id": "LAP", "local_address": "192.168.8.127",
                       "adapter": "WLAN (192.168.8.127/24)"}])
        self.assertEqual(answers.lookup(device_id="lap")["local_address"], "192.168.8.127")
        self.assertEqual(answers.lookup(host=LAPTOP)["device_id"], "lap")
        self.assertIsNone(answers.lookup(device_id="other"))
        now[0] += 61
        self.assertIsNone(answers.lookup(device_id="lap"))


class FailureTextTests(unittest.TestCase):
    tried = [
        {"host": LAPTOP, "port": 45781, "via": "lan", "bind": "192.168.8.127",
         "way": "WLAN (192.168.8.127)", "reason": "timeout"},
        {"host": LAPTOP, "port": 45781, "via": "lan", "bind": "192.168.8.201",
         "way": "WireGuard (192.168.8.201)", "reason": "timeout"},
    ]

    def test_every_adapter_with_its_reason(self):
        text = route.failure_text(self.tried, [WLAN, WIREGUARD])
        self.assertIn("192.168.8.18 (LAN) over WLAN (192.168.8.127): no answer (timeout)", text)
        self.assertIn("over WireGuard (192.168.8.201): no answer (timeout)", text)

    def test_firewall_only_when_no_adapter_got_an_answer(self):
        self.assertIn("Windows Firewall", route.failure_text(self.tried, [WLAN, WIREGUARD]))
        # Search (UDP) answered, no adapter got a TCP answer: TCP rule missing.
        answer = {"local_address": "192.168.8.127"}
        text = route.failure_text(self.tried, [WLAN, WIREGUARD], answer)
        self.assertIn("The search got an answer from this PC over WLAN (192.168.8.127)", text)
        self.assertIn("no adapter got an answer on TCP port 45781", text)
        refused = [dict(self.tried[0], reason="refused"), self.tried[1]]
        self.assertNotIn("Windows Firewall", route.failure_text(refused, [WLAN, WIREGUARD]))
        self.assertNotIn("Windows Firewall", route.failure_text(refused, [WLAN, WIREGUARD], answer))

    def test_no_address(self):
        self.assertEqual(route.failure_text([]), "no address known for this PC.")


class SameNetworkHintTests(unittest.TestCase):
    def test_wlan_and_wireguard_in_one_network(self):
        hints = route.same_network_hints([WLAN, WIREGUARD, TAILSCALE, ETHERNET_OTHER])
        self.assertEqual(len(hints), 1)
        self.assertIn("192.168.8.0/24", hints[0])
        self.assertIn("WLAN (192.168.8.127) and WireGuard Tunnel (192.168.8.201)", hints[0])

    def test_no_hint_for_separate_networks(self):
        self.assertEqual(route.same_network_hints([WLAN, ETHERNET_OTHER, TAILSCALE]), [])

    def test_diagnostics_shows_it(self):
        snap = diag.collect_environment_snapshot(config={}, adapters=[WLAN, WIREGUARD])
        self.assertEqual(len(snap["network_hints"]), 1)
        report = diag.format_diagnostics_report(snap)
        self.assertIn("Two network adapters lead into the same network", report)
        self.assertIn("WireGuard Tunnel: 192.168.8.201/24 VPN", report)
        self.assertNotIn("network_hints", diag.collect_environment_snapshot(config={}))


class RouteSourceTests(unittest.TestCase):
    def test_reads_the_source_of_a_udp_connect(self):
        class Sock:
            def __init__(self, *_a):
                pass

            def connect(self, addr):
                self.addr = addr

            def getsockname(self):
                return ("192.168.8.201", 50000)

            def close(self):
                pass

        self.assertEqual(route.route_source(LAPTOP, socket_factory=Sock), "192.168.8.201")
        self.assertEqual(route.route_source("not-an-ip", socket_factory=Sock), "")


# ── The connector of tray.py against socket stand-ins ───────────────
class _WaySocket:
    """``socket.socket`` stand-in: only the WLAN way reaches the laptop."""
    attempts = []
    working = {"192.168.8.127"}

    def __init__(self, *_args):
        self.bound = ""

    def settimeout(self, _value):
        pass

    def setsockopt(self, *_args):
        pass

    def bind(self, address):
        self.bound = address[0]

    def connect(self, address):
        _WaySocket.attempts.append((address[0], self.bound))
        if self.bound not in _WaySocket.working:
            raise socket.timeout("timed out")

    def getsockname(self):
        return (self.bound or "192.168.8.201", 50000)

    def close(self):
        pass


class TrayWayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from test_peer_reach import _import_tray
        cls.tmp = tempfile.TemporaryDirectory(prefix="fs-route-", ignore_cleanup_errors=True)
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

    def setUp(self):
        tray = self.tray
        saved = tray.istate.config
        self.addCleanup(setattr, tray.istate, "config", saved)
        self.logs = []
        self.handled = []
        self.stop = threading.Event()
        self.adapters = [WLAN, WIREGUARD]

        def fake_handler(conn, addr, is_server, dial_host=None, dial_port=None,
                         stop_event=None, entry_address=None):
            self.handled.append(addr)
            self.stop.set()

        _WaySocket.attempts = []
        _WaySocket.working = {"192.168.8.127"}
        fake_socket_module = mock.MagicMock(wraps=socket)
        fake_socket_module.socket = _WaySocket
        self.answers = route.ScanAnswers()
        for target, value in (("CONFIG_FILE", os.path.join(self.tmp.name, "config.json")),
                              ("log", lambda level, msg: self.logs.append((level, msg))),
                              ("peer_handler", fake_handler),
                              ("_set_tcp_nodelay", lambda s: None),
                              ("_tailscale_status_cached", lambda: None),
                              ("_peer_reach", pr.ReachTracker()),
                              ("_scan_answers", self.answers),
                              ("get_local_ipv4_networks", lambda: list(self.adapters)),
                              ("socket", fake_socket_module)):
            patcher = mock.patch.object(tray, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        tray.istate.config = {"device_id": "aaaa1111", "device_name": "BOOK-Viktor", "port": 45781,
                              "peers": [{"name": "LAPTOP-K85O4NIN", "host": LAPTOP, "port": 45781,
                                         "device_id": "lap"}],
                              "hotkeys": []}

    def peer(self):
        return self.tray.istate.config["peers"][0]

    def test_connects_over_the_adapter_of_the_search_answer_and_remembers_it(self):
        # The WireGuard way is the one Windows prefers; the search answer came over WLAN.
        self.tray.note_scan_answers([{"host": LAPTOP, "device_id": "lap",
                                      "local_address": "192.168.8.127", "adapter": "WLAN"}])
        self.tray.connect_one("device:lap", self.stop)
        self.assertEqual(_WaySocket.attempts, [(LAPTOP, "192.168.8.127")])
        way = route.remembered_way(self.peer())
        self.assertEqual(way["local_address"], "192.168.8.127")
        self.assertEqual(self.peer()["device_id"], "lap")
        self.assertTrue(any("connected via 192.168.8.18:45781 (LAN) over WLAN (192.168.8.127)" in m
                            for _l, m in self.logs))

    def test_failed_first_way_tries_the_other_adapter(self):
        # Viktor 29.11.: WLAN first even with the search answer over WireGuard;
        # when the WLAN way fails (a full tunnel blocks it), WireGuard connects.
        self.tray.note_scan_answers([{"host": LAPTOP, "device_id": "lap",
                                      "local_address": "192.168.8.201"}])
        _WaySocket.working = {"192.168.8.201"}
        self.tray.connect_one("device:lap", self.stop)
        self.assertEqual(_WaySocket.attempts, [(LAPTOP, "192.168.8.127"), (LAPTOP, "192.168.8.201")])
        self.assertEqual(route.remembered_way(self.peer())["local_address"], "192.168.8.201")

    def test_switch_to_vpn_on_the_road_without_a_hand_movement(self):
        route.remember_way(self.peer(), "192.168.8.127", "WLAN", LAPTOP, 45781, now=10)
        self.adapters = [WIREGUARD]
        _WaySocket.working = {"192.168.8.201", ""}
        self.tray.connect_one("device:lap", self.stop)
        self.assertEqual(_WaySocket.attempts[0], (LAPTOP, "192.168.8.201"))
        self.assertEqual(route.remembered_way(self.peer())["local_address"], "192.168.8.201")
        self.assertEqual(len(self.tray.istate.config["peers"]), 1)

    def test_round_failure_names_each_adapter_and_the_tcp_firewall_after_a_search_answer(self):
        _WaySocket.working = set()
        self.tray.note_scan_answers([{"host": LAPTOP, "device_id": "lap",
                                      "local_address": "192.168.8.127"}])
        stop_after_round = threading.Event()
        original = self.tray._peer_reach.round_failed

        def round_failed(*args, **kwargs):
            original(*args, **kwargs)
            stop_after_round.set()

        with mock.patch.object(self.tray._peer_reach, "round_failed", round_failed):
            self.tray.connect_one("device:lap", stop_after_round)
        text = self.tray.peer_reach_snapshot("device:lap")["failure"]["text"]
        self.assertIn("over WLAN (192.168.8.127): no answer (timeout)", text)
        self.assertIn("over WireGuard Tunnel (192.168.8.201): no answer (timeout)", text)
        self.assertIn("no adapter got an answer on TCP port 45781", text)

    def test_ping_uses_the_same_way_and_names_the_adapters_on_failure(self):
        _WaySocket.working = set()
        self.tray.note_scan_answers([{"host": LAPTOP, "device_id": "lap",
                                      "local_address": "192.168.8.127"}])
        with self.assertRaises(socket.timeout) as ctx:
            self.tray.ping_peer("device:lap")
        self.assertEqual([b for h, b in _WaySocket.attempts if h == LAPTOP],
                         ["192.168.8.127", "192.168.8.201"])
        self.assertIn("over WireGuard Tunnel (192.168.8.201)", ctx.exception.ping_hint)
        self.assertIn("no adapter got an answer on TCP port 45781", ctx.exception.ping_hint)

    def test_update_channel_dials_over_the_same_way(self):
        self.tray.note_scan_answers([{"host": LAPTOP, "device_id": "lap",
                                      "local_address": "192.168.8.127"}])
        sent = []
        with mock.patch.object(self.tray.peer_update, "send_msg", lambda s, m: sent.append(m)):
            channel = self.tray._open_peer_update_channel(self.peer(), {"type": "hello"})
        self.assertEqual(channel._sock.bound, "192.168.8.127")
        self.assertEqual(sent, [{"type": "hello"}])


if __name__ == "__main__":
    unittest.main()
