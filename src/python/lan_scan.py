"""Broadcast scan for FlowShift PCs in the local networks, one socket per adapter.

A single socket bound to ``0.0.0.0`` lets Windows send the broadcast out of
the adapter with the lowest metric only (often WireGuard or Tailscale on a
laptop), and the old code assumed a /24 network for every address. Here every
IPv4 adapter gets its own socket bound to its address, sending to the real
broadcast address of its network (from the prefix length) and to
255.255.255.255, which Windows sends out of the bound adapter.

The reply to a random source port can be dropped by the Windows Firewall
(depending on the profile). The request therefore carries ``reply_port``
(the FlowShift port, 45781 by default): an answering PC sends its reply to
the source port and also to that port. The installer allows UDP 45781
inbound for all profiles, and the discovery listener of this PC hands such
replies to :data:`INBOX` while a scan runs.

Since ``0.7.8-dev.1`` the reply also names the FlowShift ``version`` and
``variant`` (``installed``, ``usb`` or ``source``) of the answering PC, so the
list shows what runs there without a connection; older PCs send neither
(``""``, shown as unknown).

Each found PC carries the own address and adapter its answer came in on
(``local_address``, ``answered_on``): the connection, ping, update and
preview later dial it from that same adapter (``peer_route``, Viktor 28.11.),
which matters when two adapters lead into the same network (WLAN and
WireGuard with the same /24 on BOOK-Viktor).
"""

import ipaddress
import json
import re
import socket
import threading
import time

DEFAULT_TIMEOUT = 3.0
LIMITED_BROADCAST = "255.255.255.255"
ASSUMED_PREFIX = 24

STATUS_SENT = "sent"
STATUS_POINT_TO_POINT = "point_to_point"
STATUS_FAILED = "failed"


def network_entry(address, prefix=None, name=""):
    """One adapter network: address, prefix, broadcast address, adapter name.

    ``prefix`` None (unknown mask) assumes /24 and says so in ``mask_known``.
    Returns None for loopback, link-local and invalid addresses.
    """
    try:
        ip = ipaddress.IPv4Address(str(address).strip())
    except (ipaddress.AddressValueError, ValueError):
        return None
    if ip.is_loopback or ip.is_link_local or ip.is_unspecified:
        return None
    mask_known = True
    try:
        prefix = int(prefix)
        if not 0 < prefix <= 32:
            raise ValueError(prefix)
    except (TypeError, ValueError):
        prefix = ASSUMED_PREFIX
        mask_known = False
    net = ipaddress.IPv4Network(f"{ip}/{prefix}", strict=False)
    # /31 and /32 are point-to-point links (Tailscale, many WireGuard setups):
    # nothing to broadcast to.
    broadcast = str(net.broadcast_address) if prefix <= 30 else None
    return {
        "name": str(name or "").strip(),
        "address": str(ip),
        "prefix": prefix,
        "mask_known": mask_known,
        "broadcast": broadcast,
    }


def adapter_networks(items):
    """Normalise adapters (dicts with address/prefix/name or plain IP strings)."""
    out = []
    seen = set()
    for item in items or ():
        if isinstance(item, dict):
            entry = network_entry(item.get("address") or item.get("IPAddress"),
                                  item.get("prefix", item.get("PrefixLength")),
                                  item.get("name") or item.get("InterfaceAlias") or "")
        else:
            entry = network_entry(item)
        if entry is None or entry["address"] in seen:
            continue
        seen.add(entry["address"])
        out.append(entry)
    return out


def parse_netipaddress(text):
    """Adapters from ``Get-NetIPAddress ... | Select IPAddress,PrefixLength,InterfaceAlias | ConvertTo-Json``."""
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return []
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        return []
    return adapter_networks([d for d in data if isinstance(d, dict)])


VARIANTS = ("installed", "usb", "source")
_VERSION = re.compile(r"^[0-9A-Za-z.+-]{1,40}$")


def clean_version(value):
    """The announced FlowShift version, or ``""`` (older PC, odd value)."""
    text = str(value or "").strip() if isinstance(value, str) else ""
    return text if _VERSION.match(text) else ""


def clean_variant(value):
    text = str(value or "").strip().lower() if isinstance(value, str) else ""
    return text if text in VARIANTS else ""


def build_request(reply_port):
    return json.dumps({"type": "discover", "reply_port": int(reply_port)}).encode("utf-8")


def reply_targets(addr, request):
    """Where an answering PC sends its ``discover_reply``.

    Always the source address; with a valid ``reply_port`` also that port on
    the same host (never another host, so nobody can redirect replies).
    """
    targets = [tuple(addr)]
    port = request.get("reply_port") if isinstance(request, dict) else None
    if isinstance(port, int) and not isinstance(port, bool) and 1024 <= port <= 65535:
        extra = (addr[0], port)
        if extra not in targets:
            targets.append(extra)
    return targets


class ReplyInbox:
    """Replies that arrived on the FlowShift port, handed over to running scans."""

    def __init__(self):
        self._lock = threading.Lock()
        self._collectors = []

    def open(self):
        box = []
        with self._lock:
            self._collectors.append(box)
        return box

    def close(self, box):
        with self._lock:
            if box in self._collectors:
                self._collectors.remove(box)

    def deliver(self, reply, addr):
        """Give ``reply`` to every running scan; False when no scan runs."""
        with self._lock:
            for box in self._collectors:
                box.append((reply, tuple(addr)))
            return bool(self._collectors)


INBOX = ReplyInbox()


def _adapter_label(adapter):
    name = adapter.get("name") or "adapter"
    return f"{name} ({adapter['address']}/{adapter['prefix']})"


def _open_socket(factory, address):
    sock = factory(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.bind((address, 0))
        sock.settimeout(0.0)
    except Exception:
        sock.close()
        raise
    return sock


def _in_network(host, adapter):
    """True when ``host`` lies in the broadcast network of ``adapter``."""
    if not adapter.get("broadcast"):
        return False
    try:
        net = ipaddress.IPv4Network(f"{adapter['address']}/{adapter['prefix']}", strict=False)
        return ipaddress.IPv4Address(host) in net and str(net.network_address) != "0.0.0.0"
    except (KeyError, ValueError):
        return False


def scan(port, adapters, timeout=DEFAULT_TIMEOUT, local_device_id="",
         socket_factory=socket.socket, inbox=None, clock=time.monotonic,
         sleep=time.sleep, unicast=(), route_source=None):
    """Ask every adapter network for FlowShift PCs.

    ``unicast`` are ``{"host", "via"}`` (Tailscale devices, VPN network
    addresses): the same request sent directly, because broadcasts do not
    pass a VPN tunnel. A host inside an adapter's network is asked from that
    adapter's socket (from each, when two adapters lead into the same
    network, WLAN and WireGuard at BOOK-Viktor 28.11.), the others from one
    extra unbound socket.

    Returns ``(found, searched)``: ``found`` are ``{name, host, port,
    device_id, adapter, via, local_address, answered_on, version, variant}``
    (each PC once, own device skipped, ``via`` ``broadcast`` or the way of
    the asked address, ``local_address`` the own address the first answer
    came in on, ``answered_on`` every own ``{"address", "adapter"}`` that got
    an answer from it, ``version``/``variant`` ``""`` for older PCs). For
    answers on the unbound socket ``route_source(host)`` names the own
    address Windows would use (``""`` when unknown). ``searched`` lists every
    adapter with its broadcast address and ``status``.
    """
    inbox = INBOX if inbox is None else inbox
    msg = build_request(port)
    local_id = str(local_device_id or "").strip().lower()
    sockets = []
    searched = []
    via_by_host = {}
    for target in unicast or ():
        host = target.get("host") if isinstance(target, dict) else None
        if host and host not in via_by_host:
            via_by_host[host] = target.get("via") or "vpn"
    adapter_rows = adapters_or_default(adapters)
    covered = [h for h in via_by_host
               if any(_in_network(h, a) for a in adapter_rows)]
    direct_hosts = [h for h in via_by_host if h not in covered]
    asked_from_adapter = set()
    if direct_hosts:
        try:
            sock = _open_socket(socket_factory, "0.0.0.0")
        except Exception:
            sock = None
        if sock is not None:
            sent = 0
            for host in direct_hosts:
                try:
                    sock.sendto(msg, (host, port))
                    sent += 1
                except Exception:
                    pass
            if sent:
                sockets.append((sock, {"label": "direct", "address": "0.0.0.0"}))
            else:
                sock.close()
    for adapter in adapter_rows:
        row = dict(adapter)
        row["label"] = _adapter_label(adapter)
        targets = [t for t in (adapter.get("broadcast"), LIMITED_BROADCAST) if t]
        if adapter.get("broadcast") is None and adapter.get("address") != "0.0.0.0":
            # Point-to-point: no broadcast network behind it.
            row["status"] = STATUS_POINT_TO_POINT
            searched.append(row)
            continue
        try:
            sock = _open_socket(socket_factory, adapter["address"])
        except Exception as e:
            row["status"] = STATUS_FAILED
            row["error"] = str(e)
            searched.append(row)
            continue
        sent = 0
        for target in targets:
            try:
                sock.sendto(msg, (target, port))
                sent += 1
            except Exception as e:
                row["error"] = str(e)
        row["status"] = STATUS_SENT if sent else STATUS_FAILED
        searched.append(row)
        if sent:
            for host in covered:
                if _in_network(host, adapter):
                    try:
                        sock.sendto(msg, (host, port))
                        asked_from_adapter.add(host)
                    except Exception:
                        pass
            sockets.append((sock, row))
        else:
            sock.close()
    left = [h for h in covered if h not in asked_from_adapter]
    if left:
        # The adapter of these hosts could not send: ask them unbound.
        try:
            sock = _open_socket(socket_factory, "0.0.0.0")
            for host in left:
                try:
                    sock.sendto(msg, (host, port))
                except Exception:
                    pass
            sockets.append((sock, {"label": "direct", "address": "0.0.0.0"}))
        except Exception:
            pass

    found = []
    by_key = {}

    def own_address(row, host):
        address = row.get("address") or ""
        if address and address != "0.0.0.0":
            return address
        if route_source is None:
            return ""
        try:
            return str(route_source(host) or "")
        except Exception:
            return ""

    def take(reply, addr, row):
        if not isinstance(reply, dict) or reply.get("type") != "discover_reply":
            return
        remote_id = str(reply.get("device_id", "") or "").strip().lower()
        if remote_id and local_id and remote_id == local_id:
            return
        key = remote_id or addr[0]
        label = row.get("label", "") if isinstance(row, dict) else ""
        local = own_address(row, addr[0]) if isinstance(row, dict) else ""
        # An adapter socket (bound to an own address) got the answer: that is
        # the LAN way, whatever list the asked address came from.
        on_adapter = isinstance(row, dict) and (row.get("address") or "0.0.0.0") != "0.0.0.0"
        entry = by_key.get(key)
        if entry is not None:
            if local and local not in [a["address"] for a in entry["answered_on"]]:
                entry["answered_on"].append({"address": local, "adapter": label})
            if on_adapter and not entry["local_address"] and entry["host"] == addr[0]:
                # The same PC also answered on an adapter socket: that is the
                # way the connection should take.
                entry.update(local_address=local, adapter=label, via="broadcast")
            elif local and not entry["local_address"] and entry["host"] == addr[0]:
                entry.update(local_address=local, adapter=label)
            return
        reply_port = reply.get("port", port)
        entry = {
            "name": reply.get("display_name", ""),
            "host": addr[0],
            "port": reply_port if isinstance(reply_port, int) else port,
            "device_id": remote_id,
            "adapter": label,
            "via": "broadcast" if on_adapter else via_by_host.get(addr[0], "broadcast"),
            "local_address": local,
            "answered_on": [{"address": local, "adapter": label}] if local else [],
            "version": clean_version(reply.get("version")),
            "variant": clean_variant(reply.get("variant")),
        }
        by_key[key] = entry
        found.append(entry)

    box = inbox.open()
    try:
        deadline = clock() + max(0.1, float(timeout))
        while True:
            for sock, row in sockets:
                while True:
                    try:
                        data, addr = sock.recvfrom(4096)
                    except (BlockingIOError, socket.timeout):
                        break
                    except OSError:
                        # Windows reports an ICMP "port unreachable" as
                        # ConnectionResetError on the next receive.
                        break
                    try:
                        take(json.loads(data.decode("utf-8")), addr, row)
                    except (ValueError, UnicodeDecodeError):
                        continue
            while box:
                reply, addr = box.pop(0)
                take(reply, addr, _row_for(addr[0], searched))
            if clock() >= deadline:
                break
            sleep(0.03)
    finally:
        inbox.close(box)
        for sock, _ in sockets:
            try:
                sock.close()
            except Exception:
                pass
    return found, searched


def adapters_or_default(adapters):
    """The adapters, or one wildcard entry when none is known."""
    adapters = list(adapters or ())
    if adapters:
        return adapters
    return [{"name": "any", "address": "0.0.0.0", "prefix": 0, "mask_known": False,
             "broadcast": None}]


def _row_for(host, searched):
    """The adapter row whose network contains ``host`` (reply on the FlowShift port).

    That reply came in on the listener bound to every address, so the own
    address is only known when exactly one adapter leads into that network;
    with two (WLAN and WireGuard in the same network) it stays open
    (``address`` ``""``) and the label names the first.
    """
    try:
        ip = ipaddress.IPv4Address(host)
    except (ipaddress.AddressValueError, ValueError):
        return {"label": "", "address": ""}
    rows = []
    for row in searched:
        try:
            net = ipaddress.IPv4Network(f"{row['address']}/{row['prefix']}", strict=False)
        except (KeyError, ValueError):
            continue
        if row.get("prefix") and ip in net:
            rows.append(row)
    if not rows:
        return {"label": "", "address": ""}
    return {"label": rows[0].get("label", ""),
            "address": rows[0].get("address", "") if len(rows) == 1 else ""}


def summary(searched):
    """Short line for the WebGUI: which adapters were searched."""
    used = [r["label"] for r in searched if r.get("status") == STATUS_SENT]
    return ", ".join(used)
