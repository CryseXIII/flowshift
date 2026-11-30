"""Search and connection take the same way into the network (Viktor 28.11.).

BOOK-Viktor was in the home WLAN (192.168.8.127/24) and at the same time over
WireGuard in the same network (192.168.8.201/24). The peer scan found the
laptop, but every TCP connection to it timed out (509 tries) and the Peers
page blamed the Windows Firewall. With WireGuard off it connected at once:
the search answer came in over one adapter, Windows sent the connection out
over the other one (lower metric), and that way did not work.

This module decides from which own address (adapter) to dial a peer:

- ``own_adapters``: the IPv4 adapters of this PC (``lan_scan`` rows) with a
  ``vpn`` flag (WireGuard, Tailscale, OpenVPN, ... by name, or a Tailscale
  address).
- ``bind_order``: own addresses to bind the socket to, in order: the adapter
  of a running link (side channels), then every real adapter (LAN, WLAN) into
  the peer's network before every VPN adapter (Viktor 29.11.: the VPN only
  when there is no direct way), within each the way that worked last and the
  adapter the search answer came in on first. ``""`` means "let Windows
  choose" and is added when at most one adapter leads there (then Windows has
  nothing to get wrong).
- ``WayTrouble``: a way whose running link broke (write failed, reset) goes
  to the end for a while, so the connector takes the other way at once.
- ``remembered_way`` / ``remember_way``: the way that worked last, kept in
  the peer entry (``peer["route"]``); the entry stays the same PC (device ID),
  only the way changes. It is checked again on every connection: an address
  this PC no longer has (home WLAN left, VPN off) is skipped.
- ``ScanAnswers``: per found PC the own address and adapter the search answer
  came in on (in memory, also handed to a peer entry of the same device).
- ``failure_text``: why every way failed, per adapter, and the firewall
  suspicion only when no adapter got any answer from the PC.
- ``same_network_hints``: two adapters in the same network, for Diagnostics.

Pure module (standard library only, no Windows imports), unit-testable on any OS.
"""
from __future__ import annotations

import ipaddress
import re
import socket
import threading
import time

import peer_reach

ROUTE_KEY = "route"
SCAN_ANSWER_TTL = 6 * 3600.0
MAX_SCAN_ANSWERS = 64
WAY_TROUBLE_TTL = 120.0

_VPN_NAME = re.compile(r"wireguard|wintun|tailscale|zerotier|openvpn|vpn|tap-windows|nordlynx|\bwg", re.I)
_CGNAT = ipaddress.ip_network("100.64.0.0/10")

# Reasons that mean the PC itself answered (so no firewall drops FlowShift).
ANSWER_REASONS = {"refused", "closed"}
NO_ANSWER_REASONS = {"timeout", "unreachable"}


def _ipv4(value):
    try:
        address = ipaddress.ip_address(str(value or "").strip())
    except ValueError:
        return None
    return address if address.version == 4 else None


# ── Own adapters ────────────────────────────────────────────────────
def own_adapters(rows):
    """``[{"name", "address", "prefix", "vpn"}]`` of usable own IPv4 adapters, each address once."""
    out = []
    seen = set()
    for row in rows or ():
        if not isinstance(row, dict):
            continue
        address = _ipv4(row.get("address"))
        if address is None or address.is_loopback or address.is_unspecified or address.is_link_local:
            continue
        if str(address) in seen:
            continue
        try:
            prefix = int(row.get("prefix"))
        except (TypeError, ValueError):
            prefix = 24
        if not 0 < prefix <= 32:
            prefix = 24
        name = str(row.get("name") or "").strip()
        vpn = bool(row.get("vpn")) or bool(_VPN_NAME.search(name)) or address in _CGNAT
        seen.add(str(address))
        out.append({"name": name, "address": str(address), "prefix": prefix, "vpn": vpn})
    return out


def _network(adapter):
    prefix = adapter["prefix"]
    if prefix > 30:
        # /31, /32 (Tailscale, many WireGuard setups): the routes over it are
        # not known here; the /24 around the own address counts.
        prefix = 24
    return ipaddress.IPv4Network(f"{adapter['address']}/{prefix}", strict=False)


def leads_to(adapter, host):
    """True when ``adapter`` is a direct way into the network of ``host``."""
    ip = _ipv4(host)
    if ip is None or not isinstance(adapter, dict):
        return False
    own = _ipv4(adapter.get("address"))
    if own is None or own == ip:
        return False
    if ip in _CGNAT:
        return own in _CGNAT
    try:
        return ip in _network(adapter)
    except (KeyError, ValueError):
        return False


def adapters_to(host, adapters):
    """The adapters leading into the network of ``host``, non-VPN first."""
    rows = [a for a in own_adapters(adapters) if leads_to(a, host)]
    return [a for a in rows if not a["vpn"]] + [a for a in rows if a["vpn"]]


def route_source(host, port=45781, socket_factory=socket.socket):
    """Own address Windows sends to ``host`` from (``""`` when unknown).

    A UDP ``connect`` only looks up the route, nothing is sent.
    """
    if _ipv4(host) is None:
        return ""
    sock = None
    try:
        sock = socket_factory(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect((str(host), int(port)))
        address = sock.getsockname()[0]
    except Exception:
        return ""
    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass
    return address if address and address != "0.0.0.0" else ""


def adapter_of(address, adapters):
    """The own adapter holding ``address``, or None."""
    address = str(address or "").strip()
    for adapter in own_adapters(adapters):
        if adapter["address"] == address:
            return adapter
    return None


def adapter_label(address, adapters):
    """``WLAN (192.168.8.127)``; ``automatic (Windows chooses)`` for ``""``."""
    if not address:
        return "automatic (Windows chooses)"
    adapter = adapter_of(address, adapters)
    name = adapter["name"] if adapter and adapter["name"] else "adapter"
    return f"{name} ({address})"


def bind_order(host, adapters, preferred=(), first=""):
    """Own addresses to bind a connection to ``host`` to, in order (``""`` = Windows chooses).

    ``first`` (the adapter of a running link to that PC, so its side channels
    take the same way) stays first. ``preferred`` are the way that worked last
    and the adapter of the search answer; each counts only when this PC still
    has that address and it leads to ``host`` (or no adapter leads there, i.e.
    the peer is routed). When a real adapter (LAN, WLAN) leads into the
    network of ``host``, every real adapter comes before every VPN adapter:
    the VPN is the way only when there is no direct one (Viktor 29.11.), even
    when it worked last or the search answer came in over it.
    """
    own = own_adapters(adapters)
    matching = adapters_to(host, own)
    matching_addresses = [a["address"] for a in matching]
    own_addresses = {a["address"] for a in own}
    vpn = {a["address"] for a in own if a["vpn"]}

    def usable(address):
        return bool(address) and address in own_addresses and (
            not matching_addresses or address in matching_addresses)

    wanted = [str(a or "").strip() for a in preferred or ()]
    wanted = [a for a in wanted if usable(a)]
    order = []
    first = str(first or "").strip()
    if usable(first):
        order.append(first)
    if matching_addresses:
        candidates = ([a for a in wanted if a not in vpn] + [a for a in matching_addresses if a not in vpn]
                      + [a for a in wanted if a in vpn] + [a for a in matching_addresses if a in vpn])
    else:
        candidates = wanted
    for address in candidates:
        if address not in order:
            order.append(address)
    if len(matching_addresses) < 2:
        order.append("")
    return order


class WayTrouble:
    """Per peer the own addresses whose running link broke recently (in memory).

    ``demote(token, binds)`` moves those to the end of a bind order, so after
    a broken link the connector tries the other way first; after ``ttl``
    seconds the normal order (real adapter first) holds again.
    """

    def __init__(self, ttl=WAY_TROUBLE_TTL, clock=time.monotonic):
        self._ttl = float(ttl)
        self._clock = clock
        self._lock = threading.Lock()
        self._rows = {}

    def note(self, token, bind):
        with self._lock:
            self._rows.setdefault(str(token), {})[str(bind or "")] = self._clock()

    def recent(self, token):
        limit = self._clock() - self._ttl
        with self._lock:
            rows = self._rows.get(str(token), {})
            for bind in [b for b, at in rows.items() if at < limit]:
                del rows[bind]
            return set(rows)

    def demote(self, token, binds):
        bad = self.recent(token)
        binds = list(binds)
        return [b for b in binds if b not in bad] + [b for b in binds if b in bad]


# ── Remembered way (in the peer entry) ──────────────────────────────
def remembered_way(peer):
    """``{"local_address", "adapter", "host", "port", "at"}`` the last connection used, or None."""
    route = peer.get(ROUTE_KEY) if isinstance(peer, dict) else None
    if not isinstance(route, dict):
        return None
    local = str(route.get("local_address") or "").strip()
    host = str(route.get("host") or "").strip()
    if not host:
        return None
    try:
        port = int(route.get("port") or 0)
        at = int(float(route.get("at") or 0))
    except (TypeError, ValueError):
        port, at = 0, 0
    if local and _ipv4(local) is None:
        local = ""
    return {"local_address": local, "adapter": str(route.get("adapter") or "")[:64],
            "host": host, "port": port, "at": at}


def remember_way(peer, local_address, adapter, host, port, now=None):
    """Store the way a connection worked over in ``peer`` (in place).

    Returns True when the way changed (worth saving the configuration); the
    same way again only refreshes the time and returns False.
    """
    if not isinstance(peer, dict) or not str(host or "").strip():
        return False
    before = remembered_way(peer)
    way = {"local_address": str(local_address or "").strip(), "adapter": str(adapter or "")[:64],
           "host": str(host).strip(), "port": int(port or 0),
           "at": int(time.time() if now is None else now)}
    peer[ROUTE_KEY] = way
    if before is None:
        return True
    return (before["local_address"], before["host"], before["port"], before["adapter"]) != \
        (way["local_address"], way["host"], way["port"], way["adapter"])


# ── Search answers ──────────────────────────────────────────────────
class ScanAnswers:
    """Own address and adapter each found PC's search answer came in on (in memory)."""

    def __init__(self, clock=time.time, ttl=SCAN_ANSWER_TTL):
        self._clock = clock
        self._ttl = float(ttl)
        self._lock = threading.Lock()
        self._rows = []

    def note(self, found):
        """Take the rows of ``lan_scan.scan`` (``host``, ``device_id``, ``local_address``, ``adapter``)."""
        now = self._clock()
        with self._lock:
            for row in found or ():
                if not isinstance(row, dict) or not row.get("host"):
                    continue
                item = {"host": str(row["host"]), "device_id": str(row.get("device_id") or "").lower(),
                        "local_address": str(row.get("local_address") or ""),
                        "adapter": str(row.get("adapter") or ""), "at": now,
                        "answered_on": [dict(a) for a in row.get("answered_on") or ()
                                        if isinstance(a, dict)]}
                self._rows = [r for r in self._rows
                              if not (r["host"] == item["host"]
                                      or (item["device_id"] and r["device_id"] == item["device_id"]))]
                self._rows.insert(0, item)
            del self._rows[MAX_SCAN_ANSWERS:]

    def lookup(self, device_id="", host=""):
        """The newest answer of that device (by ID, else by address), or None."""
        device_id = str(device_id or "").strip().lower()
        host = str(host or "").strip()
        limit = self._clock() - self._ttl
        with self._lock:
            for row in self._rows:
                if row["at"] < limit:
                    continue
                if (device_id and row["device_id"] == device_id) or (host and row["host"] == host):
                    return dict(row)
        return None


# ── Texts ───────────────────────────────────────────────────────────
def _tried_label(row):
    text = f"{row.get('host')} ({peer_reach.via_label(row.get('via') or peer_reach.classify_via(row.get('host')))})"
    if row.get("bind"):
        text += f" over {row.get('way') or row['bind']}"
    return text


def firewall_suspected(tried, scan_answer=None):
    """True only when no adapter got any answer from the PC."""
    rows = [r for r in tried or () if isinstance(r, dict)]
    if not rows:
        return False
    return all((r.get("reason") or "error") in NO_ANSWER_REASONS for r in rows)


def failure_text(tried, adapters=(), scan_answer=None, port=45781):
    """Why every way to a PC failed: per address and adapter the reason, then what it means.

    ``tried`` rows: ``{"host", "port", "via", "bind", "way", "reason"}``
    (``bind`` the own address, ``""`` when Windows chose; ``way`` its adapter
    label). ``scan_answer`` is the ``ScanAnswers.lookup`` row of that PC, if
    the search found it. The firewall is named only when no adapter got any
    answer from the PC; a search answer then means the UDP search gets
    through but TCP does not (inbound TCP rule missing, e.g. USB variant).
    """
    rows = [r for r in tried or () if isinstance(r, dict)]
    if not rows:
        return "no address known for this PC."
    parts = [f"{_tried_label(r)}: {peer_reach.reason_text(r.get('reason'))}" for r in rows]
    text = "; ".join(parts) + "."
    no_answer = all((r.get("reason") or "error") in NO_ANSWER_REASONS for r in rows)
    if scan_answer and no_answer:
        over = (f" over {adapter_label(scan_answer['local_address'], adapters)}"
                if scan_answer.get("local_address") else "")
        text += (f" The search got an answer from this PC{over}, so it runs, but no adapter got an "
                 f"answer on TCP port {port}: Windows Firewall on that PC most likely blocks the "
                 "connection (on that PC: FlowShift > Peers > 'Set up firewall').")
    elif scan_answer and scan_answer.get("local_address"):
        text += (f" The search got an answer from this PC over "
                 f"{adapter_label(scan_answer['local_address'], adapters)}, so it runs and no "
                 "firewall blocks FlowShift; the ways listed do not work from here.")
    elif scan_answer:
        text += " The search got an answer from this PC, so no firewall blocks FlowShift."
    elif any((r.get("reason") or "") in ANSWER_REASONS for r in rows):
        text += " The PC answered, so no firewall drops the connection."
    elif firewall_suspected(rows, scan_answer):
        text += (" No adapter got any answer: the PC is off, FlowShift does not run there, "
                 f"or Windows Firewall on that PC blocks port {port}.")
    return text


def same_network_hints(adapters):
    """Hints for Diagnostics: two or more own adapters in the same network."""
    own = [a for a in own_adapters(adapters) if not (a["address"] and _ipv4(a["address"]) in _CGNAT)]
    groups = []
    for adapter in own:
        net = _network(adapter)
        for group in groups:
            if group["network"].overlaps(net):
                group["adapters"].append(adapter)
                if adapter["prefix"] <= 30 and net.prefixlen < group["network"].prefixlen:
                    group["network"] = net
                break
        else:
            groups.append({"network": net, "adapters": [adapter]})
    hints = []
    for group in groups:
        if len(group["adapters"]) < 2:
            continue
        names = " and ".join(f"{a['name'] or 'adapter'} ({a['address']})" for a in group["adapters"])
        hints.append(f"Two network adapters lead into the same network {group['network']}: {names}. "
                     "FlowShift connects over the adapter the search answer came in on and tries "
                     "the others if that fails; if a connection still fails, turn one of them off "
                     "(for example the VPN while at home).")
    return hints
