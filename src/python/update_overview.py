"""Overview at the top of Settings > Software Update: which version runs here
and what every update source offers, side by side.

Viktor 30.11.: BOOK-Viktor (``0.7.8-dev.5``, Development) was offered
``0.7.8`` by the laptop (Stable) and could not tell why that counts as newer;
Check/Download/Install of GitHub/Forgejo and the box for connected PCs were
separate areas. This module explains the installed version in plain words and
lists GitHub (Stable), Forgejo (Development) and the connected PCs as one list
of sources: what each offers, whether that is newer than the installed version
and why, its last check and its last error (as a code, the WebGUI has the plain
text), and which source the one Check/Download/Install flow takes by default.

It only reads the update status payload (``web_api._update_status_payload``)
and the snapshot of ``peer_update.PeerUpdateController``; it changes nothing.
"""
from __future__ import annotations

from version import parse_semver

SOURCE_GITHUB = "github"
SOURCE_FORGEJO = "forgejo"
SOURCE_PEER = "peer"
CHANNEL_STABLE = "stable"
CHANNEL_DEVELOPMENT = "development"
CHANNEL_SOURCE = {CHANNEL_STABLE: SOURCE_GITHUB, CHANNEL_DEVELOPMENT: SOURCE_FORGEJO}

NEWER = "newer"
SAME = "same"
OLDER = "older"
UNKNOWN = "unknown"

# Update states of the followed channel in which its offer is still the one
# being checked, downloaded or installed.
_CHANNEL_FOUND = frozenset({"update_available", "downloading", "downloaded", "waiting_for_idle",
                            "install_handoff", "installing", "restarting"})
_PEER_RUNNING = frozenset({"downloading", "waiting", "installing"})

RULE_TEXT = (
    "Versions count up like this: 0.7.8-dev.1, 0.7.8-dev.2 ... are development states on the way "
    "to 0.7.8; the release 0.7.8 is newer than all of them; 0.7.9-dev.1 is the first development "
    "state after it. FlowShift never installs an older version."
)


def _parse(value):
    try:
        return parse_semver(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _core(parsed):
    return f"{parsed.major}.{parsed.minor}.{parsed.patch}"


def _dev_number(parsed):
    if len(parsed.prerelease) == 2 and parsed.prerelease[0] == "dev" and parsed.prerelease[1].isdigit():
        return int(parsed.prerelease[1])
    return None


def explain_version(value):
    """``{"version", "kind", "target", "text"}`` for one version string.

    ``0.7.8`` -> "Release 0.7.8"; ``0.7.8-dev.5`` -> "Development state 5 on
    the way to 0.7.8".
    """
    parsed = _parse(value)
    if parsed is None:
        return {"version": value if isinstance(value, str) else None, "kind": UNKNOWN,
                "target": None, "text": f"Version {value}" if isinstance(value, str) and value else "Unknown version"}
    target = _core(parsed)
    if parsed.is_stable:
        return {"version": value, "kind": "release", "target": target, "text": f"Release {target}"}
    number = _dev_number(parsed)
    if number is not None:
        text = f"Development state {number} on the way to {target}"
    else:
        text = f"Pre-release {'.'.join(parsed.prerelease)} on the way to {target}"
    return {"version": value, "kind": "development", "target": target, "text": text}


def compare_versions(installed, offered):
    """``{"result": newer|same|older|unknown, "text": why}`` of ``offered`` against ``installed``."""
    left, right = _parse(installed), _parse(offered)
    if left is None or right is None:
        return {"result": UNKNOWN, "text": "The versions cannot be compared."}
    if right == left:
        return {"result": SAME, "text": f"{offered} is the installed version."}
    newer = right > left
    result = NEWER if newer else OLDER
    if _core(left) == _core(right):
        target = _core(left)
        if right.is_stable:
            text = (f"Newer: {offered} is the finished release; {installed} is a development state "
                    f"on the way to it (development states come before their release).")
        elif left.is_stable:
            text = (f"Older: {offered} is a development state on the way to {target}, and the "
                    f"release {target} is already installed.")
        else:
            a, b = _dev_number(left), _dev_number(right)
            if a is not None and b is not None:
                text = (f"{'Newer' if newer else 'Older'}: development state {b} comes "
                        f"{'after' if newer else 'before'} state {a} on the way to {target}.")
            else:
                text = f"{'Newer' if newer else 'Older'}: {offered} comes {'after' if newer else 'before'} {installed}."
        return {"result": result, "text": text}
    text = (f"{'Newer' if newer else 'Older'}: {_core(right)} comes {'after' if newer else 'before'} "
            f"{_core(left)}")
    if not right.is_stable and newer:
        text += f" ({offered} is a development state on the way to {_core(right)})"
    return {"result": result, "text": text + "."}


def channel_after(channel, offered):
    """Plain sentence: which channel this PC keeps after installing ``offered``."""
    parsed = _parse(offered)
    if parsed is None:
        return None
    if channel == CHANNEL_DEVELOPMENT:
        nxt = f"{parsed.major}.{parsed.minor}.{parsed.patch + 1}-dev.1" if parsed.is_stable else offered
        return (f"This PC stays on Development after the install: it then takes the next Forgejo "
                f"version newer than {offered} (for example {nxt} and up).")
    if parsed.is_stable:
        return "This PC stays on Stable: it gets the next release from GitHub."
    return (f"This PC stays on Stable: GitHub offers it only a release newer than {offered} "
            f"({_core(parsed)} or later); development states come only from connected PCs.")


def _channel_source(update, channel):
    source_id = CHANNEL_SOURCE[channel]
    followed = update.get("channel") == channel
    installed = update.get("current_version")
    entry = {
        "id": source_id,
        "label": "GitHub" if source_id == SOURCE_GITHUB else "Forgejo",
        "channel": channel,
        "channel_label": "Stable" if channel == CHANNEL_STABLE else "Development",
        "followed": followed,
        "takes_development": channel == CHANNEL_DEVELOPMENT,
        "offered_version": None,
        "offered": None,
        "comparison": None,
        "last_check_at": None,
        "last_successful_check_at": None,
        "last_error": None,
        "selectable": False,
        "channel_after": None,
        "policy": update.get("policy") if followed else None,
    }
    if not followed:
        other = "Development (Forgejo)" if channel == CHANNEL_STABLE else "Stable (GitHub)"
        entry["status"] = "not_followed"
        entry["status_text"] = (
            f"Not checked: this PC follows {other}. Click Follow to check this source instead "
            f"(FlowShift then checks it right away).")
        return entry
    checked = update.get("checked_channel")
    latest = update.get("latest_version") if checked in (None, channel) else None
    entry["last_check_at"] = update.get("last_check_at")
    entry["last_successful_check_at"] = update.get("last_successful_check_at")
    error = update.get("last_error")
    if isinstance(error, dict):
        entry["last_error"] = {key: error.get(key) for key in ("code", "message", "operation", "at", "host")
                               if error.get(key) is not None}
    state = update.get("state")
    if latest:
        entry["offered_version"] = latest
        entry["offered"] = explain_version(latest)
        entry["comparison"] = compare_versions(installed, latest)
    if state == "checking":
        entry["status"], entry["status_text"] = "checking", "Checking now..."
    elif entry["comparison"] and entry["comparison"]["result"] == NEWER:
        entry["status"] = "offers_newer"
        entry["status_text"] = f"Offers {latest}, newer than the installed version."
        entry["selectable"] = state in _CHANNEL_FOUND or state == "error"
        entry["channel_after"] = channel_after(update.get("channel"), latest)
    elif entry["comparison"] and entry["comparison"]["result"] in (SAME, OLDER):
        entry["status"] = "up_to_date"
        entry["status_text"] = ("Nothing newer: the installed version is the newest here."
                                if entry["comparison"]["result"] == SAME
                                else f"Nothing newer: {latest} is older than the installed version.")
    elif entry["last_error"] and entry["last_error"].get("operation") == "check":
        entry["status"], entry["status_text"] = "error", "The last check failed."
    else:
        entry["status"], entry["status_text"] = "not_checked", "Not checked yet. Click Check."
    return entry


def _peer_source(peer, installed, channel):
    entry = {
        "id": SOURCE_PEER,
        "label": "Connected PCs",
        "channel": None,
        "channel_label": None,
        "followed": True,
        "takes_development": None,
        "offered_version": None,
        "offered": None,
        "comparison": None,
        "last_check_at": None,
        "last_successful_check_at": None,
        "last_error": None,
        "selectable": False,
        "channel_after": None,
        "policy": None,
        "allow_development": None,
        "peer_name": None,
        "peer_state": None,
    }
    if not isinstance(peer, dict):
        entry["status"] = "unavailable"
        entry["status_text"] = "Updates from connected PCs are not available in this FlowShift."
        return entry
    entry["policy"] = peer.get("policy")
    entry["allow_development"] = bool(peer.get("allow_development"))
    entry["takes_development"] = channel == CHANNEL_DEVELOPMENT or entry["allow_development"]
    entry["peer_state"] = peer.get("state")
    offer = peer.get("offer") if isinstance(peer.get("offer"), dict) else None
    declined = peer.get("declined_offer") if isinstance(peer.get("declined_offer"), dict) else None
    unpaired = peer.get("unpaired_offer") if isinstance(peer.get("unpaired_offer"), dict) else None
    error = peer.get("error") if isinstance(peer.get("error"), dict) else None
    if error:
        entry["last_error"] = {key: error.get(key) for key in ("code", "message", "at") if error.get(key) is not None}
    shown = offer or declined or unpaired
    if shown:
        version = shown.get("version")
        entry["peer_name"] = shown.get("peer_name")
        entry["label"] = f"{shown.get('peer_name') or 'Connected PC'} (connected PC)"
        entry["offered_version"] = version
        entry["offered"] = explain_version(version)
        entry["comparison"] = compare_versions(installed, version)
        entry["last_check_at"] = shown.get("received_at")
    name = entry["peer_name"] or "The connected PC"
    if offer:
        entry["selectable"] = entry["comparison"]["result"] == NEWER
        entry["channel_after"] = channel_after(channel, offer.get("version"))
        state = peer.get("state")
        texts = {
            "downloading": "Fetching the package from that PC...",
            "downloaded": "Package fetched and checked; ready to install.",
            "waiting": "Installing soon, as soon as FlowShift is idle.",
            "installing": "Installing now.",
            "failed": "The last try was not installed.",
        }
        entry["status"] = "offers_newer"
        entry["status_text"] = texts.get(state, f"{name} offers {offer.get('version')}, newer than the installed version.")
    elif declined:
        entry["status"] = "declined"
        entry["status_text"] = (f"{name} offers {declined.get('version')}, a development state. This PC follows "
                                "Stable and takes development states only with the tick below.")
    elif unpaired:
        entry["status"] = "unpaired"
        entry["status_text"] = (f"{name} has {unpaired.get('version')}, but is not in this PC's device list "
                                "with its device ID, so nothing is taken from it.")
    else:
        entry["status"] = "no_offer"
        entry["status_text"] = ("No connected PC offers a newer version. A connected PC offers its version by "
                                "itself as soon as it is newer than this one.")
    return entry


def _best(sources):
    """Id of the source the one Check/Download/Install flow takes by default."""
    best = None
    for entry in sources:
        if not entry.get("selectable") or not entry.get("offered_version"):
            continue
        version = _parse(entry["offered_version"])
        if version is None:
            continue
        # The highest offered version wins; on a tie the followed channel
        # (GitHub/Forgejo, verified release files) comes before a connected PC.
        if best is None or version > best[0]:
            best = (version, entry["id"])
    return best[1] if best else None


def build_overview(update, peer=None):
    """The overview for ``GET /api/update/status`` (``update["overview"]``)."""
    update = update if isinstance(update, dict) else {}
    installed = update.get("current_version")
    channel = update.get("channel") if update.get("channel") in CHANNEL_SOURCE else CHANNEL_STABLE
    sources = [_channel_source(update, CHANNEL_STABLE), _channel_source(update, CHANNEL_DEVELOPMENT),
               _peer_source(peer, installed, channel)]
    # The followed channel first, then the other channel, then connected PCs.
    if channel == CHANNEL_DEVELOPMENT:
        sources[0], sources[1] = sources[1], sources[0]
    best = _best(sources)
    for entry in sources:
        entry["best"] = entry["id"] == best
    explained = explain_version(installed)
    if channel == CHANNEL_DEVELOPMENT and explained["kind"] == "release":
        follows = (f"This PC follows Development (Forgejo): it takes the next development state after "
                   f"{installed}.")
    elif channel == CHANNEL_DEVELOPMENT:
        follows = "This PC follows Development (Forgejo): every merged version, own network or VPN only."
    else:
        follows = "This PC follows Stable (GitHub): published releases only."
    return {
        "installed": {**explained, "channel": channel, "follows_text": follows},
        "last_installed": update.get("last_installed") if isinstance(update.get("last_installed"), dict) else None,
        "sources": sources,
        "best": best,
        "rule_text": RULE_TEXT,
    }
