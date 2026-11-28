"""Broadcast scan, one socket per adapter (lan_scan): masks, sockets, replies."""

import json
import socket
import unittest

import lan_scan


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class FakeSocket:
    """UDP socket stand-in: records bind/sendto, answers from a reply queue."""

    def __init__(self, net, *_args):
        self.net = net
        self.bound = None
        self.sent = []
        self.replies = []
        self.options = {}
        self.closed = False
        net.sockets.append(self)

    def setsockopt(self, level, name, value):
        self.options[(level, name)] = value

    def settimeout(self, value):
        self.timeout = value

    def bind(self, addr):
        if addr[0] in self.net.refuse_bind:
            raise OSError("cannot bind")
        self.bound = addr

    def sendto(self, data, addr):
        self.sent.append((json.loads(data.decode("utf-8")), addr))
        for reply, source in self.net.answers.get((self.bound[0], addr[0]), []):
            self.replies.append((json.dumps(reply).encode("utf-8"), source))

    def recvfrom(self, _size):
        if self.replies:
            return self.replies.pop(0)
        raise BlockingIOError()

    def close(self):
        self.closed = True


class FakeNet:
    def __init__(self):
        self.sockets = []
        self.answers = {}
        self.refuse_bind = set()

    def factory(self, *args):
        return FakeSocket(self, *args)


def reply(device_id, name="PC2", port=45781):
    return {"type": "discover_reply", "device_id": device_id, "display_name": name, "port": port}


class NetworkEntryTest(unittest.TestCase):
    def test_slash_23_gives_the_real_broadcast_address(self):
        entry = lan_scan.network_entry("192.168.0.23", 23, "WLAN")
        self.assertEqual(entry["broadcast"], "192.168.1.255")
        self.assertTrue(entry["mask_known"])
        self.assertEqual(entry["prefix"], 23)

    def test_unknown_mask_assumes_24_and_says_so(self):
        entry = lan_scan.network_entry("10.1.2.3")
        self.assertEqual(entry["broadcast"], "10.1.2.255")
        self.assertFalse(entry["mask_known"])

    def test_point_to_point_and_local_addresses(self):
        self.assertIsNone(lan_scan.network_entry("100.64.1.2", 32, "Tailscale")["broadcast"])
        self.assertIsNone(lan_scan.network_entry("127.0.0.1", 8))
        self.assertIsNone(lan_scan.network_entry("169.254.3.4", 16))
        self.assertIsNone(lan_scan.network_entry("nonsense", 24))

    def test_parse_get_netipaddress_output(self):
        text = json.dumps([
            {"IPAddress": "192.168.0.23", "PrefixLength": 23, "InterfaceAlias": "WLAN"},
            {"IPAddress": "10.8.0.2", "PrefixLength": 24, "InterfaceAlias": "WireGuard"},
            {"IPAddress": "127.0.0.1", "PrefixLength": 8, "InterfaceAlias": "Loopback"},
        ])
        rows = lan_scan.parse_netipaddress(text)
        self.assertEqual([(r["name"], r["broadcast"]) for r in rows],
                         [("WLAN", "192.168.1.255"), ("WireGuard", "10.8.0.255")])
        single = lan_scan.parse_netipaddress(json.dumps(
            {"IPAddress": "192.168.5.9", "PrefixLength": 24, "InterfaceAlias": "Ethernet"}))
        self.assertEqual(single[0]["broadcast"], "192.168.5.255")
        self.assertEqual(lan_scan.parse_netipaddress("not json"), [])


class ScanTest(unittest.TestCase):
    def setUp(self):
        self.net = FakeNet()
        self.clock = FakeClock()
        self.inbox = lan_scan.ReplyInbox()
        self.adapters = lan_scan.adapter_networks([
            {"address": "192.168.0.23", "prefix": 23, "name": "WLAN"},
            {"address": "10.8.0.2", "prefix": 24, "name": "WireGuard"},
            {"address": "100.101.1.2", "prefix": 32, "name": "Tailscale"},
        ])

    def scan(self, timeout=3.0, local_device_id="laptop"):
        return lan_scan.scan(45781, self.adapters, timeout, local_device_id,
                             socket_factory=self.net.factory, inbox=self.inbox,
                             clock=self.clock, sleep=self.clock.sleep)

    def test_one_socket_per_adapter_bound_to_its_address_with_its_broadcast(self):
        found, searched = self.scan()
        self.assertEqual(found, [])
        bound = [s.bound for s in self.net.sockets]
        self.assertEqual(bound, [("192.168.0.23", 0), ("10.8.0.2", 0)])
        wlan, wireguard = self.net.sockets
        self.assertEqual([a for _, a in wlan.sent],
                         [("192.168.1.255", 45781), ("255.255.255.255", 45781)])
        self.assertEqual([a for _, a in wireguard.sent],
                         [("10.8.0.255", 45781), ("255.255.255.255", 45781)])
        for sock in self.net.sockets:
            self.assertEqual(sock.options[(socket.SOL_SOCKET, socket.SO_BROADCAST)], 1)
            self.assertTrue(sock.closed)
        # The request asks for the reply on the FlowShift port too.
        self.assertEqual(wlan.sent[0][0], {"type": "discover", "reply_port": 45781})
        self.assertEqual([(r["name"], r["status"]) for r in searched],
                         [("WLAN", "sent"), ("WireGuard", "sent"), ("Tailscale", "point_to_point")])
        self.assertEqual(lan_scan.summary(searched),
                         "WLAN (192.168.0.23/23), WireGuard (10.8.0.2/24)")

    def test_pc_in_the_upper_half_of_a_slash_23_answers(self):
        # PC2 at 192.168.1.40: a /24 guess (192.168.0.255) never reached it.
        self.net.answers[("192.168.0.23", "192.168.1.255")] = [
            (reply("pc2"), ("192.168.1.40", 45781))]
        found, _ = self.scan()
        self.assertEqual(found, [{"name": "PC2", "host": "192.168.1.40", "port": 45781,
                                  "device_id": "pc2", "adapter": "WLAN (192.168.0.23/23)",
                                  "via": "broadcast", "local_address": "192.168.0.23",
                                  "answered_on": [{"address": "192.168.0.23",
                                                   "adapter": "WLAN (192.168.0.23/23)"}],
                                  "version": "", "variant": ""}])

    def test_unicast_targets_are_asked_directly_and_keep_their_way(self):
        # Tailscale PC: no broadcast reaches it, the direct request does.
        self.net.answers[("0.0.0.0", "100.101.1.3")] = [(reply("pc3", "PC3"), ("100.101.1.3", 45781))]
        found, _ = lan_scan.scan(45781, self.adapters, 3.0, "laptop",
                                 socket_factory=self.net.factory, inbox=self.inbox,
                                 clock=self.clock, sleep=self.clock.sleep,
                                 unicast=[{"host": "100.101.1.3", "via": "tailscale"},
                                          {"host": "100.101.1.3", "via": "vpn"},
                                          {"host": "10.8.0.9", "via": "vpn"}],
                                 route_source=lambda host: "100.101.1.2")
        direct = self.net.sockets[0]
        self.assertEqual(direct.bound, ("0.0.0.0", 0))
        self.assertEqual([a for _, a in direct.sent], [("100.101.1.3", 45781)])
        self.assertTrue(direct.closed)
        # 10.8.0.9 lies in the WireGuard network: asked from that adapter's socket.
        wireguard = [s for s in self.net.sockets if s.bound == ("10.8.0.2", 0)][0]
        self.assertIn(("10.8.0.9", 45781), [a for _, a in wireguard.sent])
        self.assertEqual([(f["device_id"], f["via"], f["local_address"]) for f in found],
                         [("pc3", "tailscale", "100.101.1.2")])

    def test_two_adapters_into_the_same_network_each_answer_is_kept(self):
        # BOOK-Viktor 28.11.: WLAN 192.168.8.127/24 and WireGuard 192.168.8.201/24.
        self.adapters = lan_scan.adapter_networks([
            {"address": "192.168.8.127", "prefix": 24, "name": "WLAN"},
            {"address": "192.168.8.201", "prefix": 24, "name": "WireGuard"},
        ])
        self.net.answers[("192.168.8.127", "192.168.8.255")] = [
            (reply("lap", "LAPTOP"), ("192.168.8.18", 45781))]
        self.net.answers[("192.168.8.201", "192.168.8.18")] = [
            (reply("lap", "LAPTOP"), ("192.168.8.18", 45781))]
        found, _ = lan_scan.scan(45781, self.adapters, 3.0, "laptop",
                                 socket_factory=self.net.factory, inbox=self.inbox,
                                 clock=self.clock, sleep=self.clock.sleep,
                                 unicast=[{"host": "192.168.8.18", "via": "vpn"}])
        # No unbound socket: the host lies in both adapter networks.
        self.assertNotIn(("0.0.0.0", 0), [s.bound for s in self.net.sockets])
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["local_address"], "192.168.8.127")
        self.assertEqual([a["address"] for a in found[0]["answered_on"]],
                         ["192.168.8.127", "192.168.8.201"])

    def test_answer_on_the_flowshift_port_with_two_adapters_leaves_the_address_open(self):
        self.adapters = lan_scan.adapter_networks([
            {"address": "192.168.8.127", "prefix": 24, "name": "WLAN"},
            {"address": "192.168.8.201", "prefix": 24, "name": "WireGuard"},
        ])

        def deliver(seconds):
            self.inbox.deliver(reply("lap"), ("192.168.8.18", 45781))
            self.clock.now += seconds

        found, _ = lan_scan.scan(45781, self.adapters, 3.0, "laptop",
                                 socket_factory=self.net.factory, inbox=self.inbox,
                                 clock=self.clock, sleep=deliver)
        self.assertEqual(found[0]["local_address"], "")
        self.assertEqual(found[0]["answered_on"], [])

    def test_reply_on_the_flowshift_port_counts_and_duplicates_and_self_are_dropped(self):
        self.net.answers[("192.168.0.23", "192.168.1.255")] = [
            (reply("pc2"), ("192.168.1.40", 45781)),
            (reply("laptop", "Laptop"), ("192.168.0.23", 45781))]

        def deliver_during_scan(seconds):
            # The discovery listener hands over what came in on port 45781.
            self.inbox.deliver(reply("pc2"), ("192.168.1.40", 45781))
            self.inbox.deliver(reply("pc3", "PC3"), ("192.168.1.41", 45781))
            self.clock.now += seconds

        found, _ = lan_scan.scan(45781, self.adapters, 3.0, "laptop",
                                 socket_factory=self.net.factory, inbox=self.inbox,
                                 clock=self.clock, sleep=deliver_during_scan)
        self.assertEqual([(f["device_id"], f["adapter"]) for f in found],
                         [("pc2", "WLAN (192.168.0.23/23)"), ("pc3", "WLAN (192.168.0.23/23)")])
        # Inbox closed after the scan: later replies go nowhere.
        self.assertFalse(self.inbox.deliver(reply("pc4"), ("192.168.1.42", 45781)))

    def test_reply_names_version_and_variant_and_odd_values_are_dropped(self):
        new = dict(reply("pc2"), version="0.7.8-dev.1", variant="usb")
        odd = dict(reply("pc3", "PC3"), version="<script>", variant="portable")
        self.net.answers[("192.168.0.23", "192.168.1.255")] = [
            (new, ("192.168.1.40", 45781)), (odd, ("192.168.1.41", 45781))]
        found, _ = self.scan()
        self.assertEqual([(f["device_id"], f["version"], f["variant"]) for f in found],
                         [("pc2", "0.7.8-dev.1", "usb"), ("pc3", "", "")])

    def test_answer_on_an_adapter_socket_gives_the_local_address_over_the_direct_one(self):
        # BOOK-Viktor 28.11.: the laptop is in the WLAN /24 and in the WireGuard
        # list. The direct (unicast) answer comes first, the broadcast answer
        # on the WLAN socket names the way the connection should take.
        self.net.answers[("0.0.0.0", "192.168.1.40")] = [(reply("pc2"), ("192.168.1.40", 45781))]
        self.net.answers[("192.168.0.23", "192.168.1.255")] = [(reply("pc2"), ("192.168.1.40", 45781))]
        found, _ = lan_scan.scan(45781, self.adapters, 3.0, "laptop",
                                 socket_factory=self.net.factory, inbox=self.inbox,
                                 clock=self.clock, sleep=self.clock.sleep,
                                 unicast=[{"host": "192.168.1.40", "via": "vpn"}])
        self.assertEqual(len(found), 1)
        self.assertEqual((found[0]["local_address"], found[0]["via"]), ("192.168.0.23", "broadcast"))

    def test_waits_the_full_timeout(self):
        self.scan(timeout=3.0)
        self.assertGreaterEqual(self.clock.now, 3.0)
        self.assertLess(self.clock.now, 3.1)

    def test_adapter_that_cannot_bind_is_reported_and_others_still_scan(self):
        self.net.refuse_bind.add("10.8.0.2")
        _, searched = self.scan()
        self.assertEqual([r["status"] for r in searched], ["sent", "failed", "point_to_point"])
        self.assertIn("cannot bind", searched[1]["error"])

    def test_no_adapter_known_falls_back_to_the_wildcard_socket(self):
        self.adapters = []
        _, searched = self.scan()
        self.assertEqual(self.net.sockets[0].bound, ("0.0.0.0", 0))
        self.assertEqual([a for _, a in self.net.sockets[0].sent], [("255.255.255.255", 45781)])
        self.assertEqual(searched[0]["status"], "sent")


class ReplyTargetsTest(unittest.TestCase):
    def test_source_port_and_flowshift_port_on_the_same_host(self):
        addr = ("192.168.0.23", 51234)
        self.assertEqual(lan_scan.reply_targets(addr, {"type": "discover", "reply_port": 45781}),
                         [addr, ("192.168.0.23", 45781)])

    def test_old_request_or_bad_port_only_source(self):
        addr = ("192.168.0.23", 51234)
        for request in ({"type": "discover"}, {"reply_port": 80}, {"reply_port": "45781"},
                        {"reply_port": True}, {"reply_port": 70000}):
            self.assertEqual(lan_scan.reply_targets(addr, request), [addr])
        self.assertEqual(lan_scan.reply_targets(("192.168.0.23", 45781), {"reply_port": 45781}),
                         [("192.168.0.23", 45781)])


if __name__ == "__main__":
    unittest.main()
