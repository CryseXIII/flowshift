# FlowShift Protocol

This document describes the **protocol that the productive Python runtime
(`src/python/tray.py`) actually speaks today**. The Rust `flowshift-shared`
protocol enum is a *different, experimental* design and is NOT what runs in
production (see the note at the bottom).

## Transport

- **Control / input link**: TCP, default port **45781**.
- **Discovery**: UDP broadcast on the same port (45781).
- **Local control** (GUI ↔ local runtime): TCP on **127.0.0.1:45782**.

## Framing

Every message on the TCP links is length-prefixed JSON:

```
[ 4 bytes big-endian unsigned length N ][ N bytes UTF-8 JSON payload ]
```

The reader is timeout-tolerant: partial frames are buffered and never desync the
stream (`runtime_model.FramedReader`).

### Frame size limit

A single frame may not exceed **`runtime_model.MAX_FRAME_SIZE` = 28 MiB**. This
is a hard defence against a peer announcing a huge 4-byte length and forcing
unbounded memory allocation:

- `pack_frame(msg)` raises `ValueError` if the serialised payload exceeds the cap
  (a bug/oversized message is never put on the wire).
- `recv_msg(sock)` reads the 4-byte length and raises `ValueError` **before**
  reading the body if it exceeds the cap.
- `FramedReader._try_parse()` raises `ValueError` on an oversized announced
  length instead of buffering it; `peer_handler` treats the raised error like any
  other read failure and drops the connection.

The 28 MiB cap applies to the JSON control link, including the legacy Base64
`clipboard_transfer_chunk` messages. The `clipboard_stream_v2` payload does not
use this link: it travels on a dedicated channel socket with its own typed
frames (4 MiB payload bound per frame, see the clipboard section below).

## Peer messages (TCP 45781)

### `hello` (both directions on connect) — protocol v1 + capabilities

```json
{
  "type": "hello",
  "protocol_version": 1,
  "device_id": "a1b2c3d4",
  "display_name": "Laptop-Viktor",
  "os": "windows",
  "desktop": "win32",
  "input_backend": "win32",
  "port": 45781,
  "screen": { "x": 0, "y": 0, "left": 0, "top": 0, "width": 1920, "height": 1080 },
  "capabilities": {
    "keyboard_capture": true,
    "mouse_capture": true,
    "keyboard_inject": true,
    "mouse_inject": true,
    "screen_info": true,
    "requires_privileged_helper": false,
    "requires_uinput": false,
    "requires_evdev": false,
    "clipboard_stream_v2": true,
    "remote_preview": false,
    "remote_preview_stream": false,
    "edge_home": true,
    "input_extra_buttons": true
  },
  "display_edges": { "north": "98194f67" }
}
```

Both sides send a `hello` and read the peer's `hello`. A connection whose
`device_id` equals the local one is rejected (self-connection guard).

Fields:
- `os`: `windows` | `linux` | `macos` | `unknown`.
- `desktop`: `win32` | `x11` | `wayland` | `unknown`.
- `input_backend`: `win32` | `evdev_uinput` | `unsupported`.
- `capabilities`: what the peer can actually do and what it still requires.
  `clipboard_stream_v2` (default `false` when absent or not a bool) advertises
  the streaming file transfer engine; `stream_v2` is selected for a link only
  when both peers advertise it (`platform_capabilities.select_clipboard_transfer_strategy`),
  otherwise `legacy_zip_v1`.
  `remote_preview` is `true` only while the setting `remote_preview.enabled`
  is on; a source sends `preview_request` only to a peer that advertises it, so
  older peers never see a preview message. After the setting changes in the
  WebGUI, FlowShift sends a fresh `hello` on its open links; a repeated `hello`
  on an established link only updates `remote_preview` and
  `remote_preview_stream`. `remote_preview_stream` (since `0.7.7-dev.1`) is
  `true` when the setting is on and this PC can send pictures (Windows with
  Pillow); a peer with `remote_preview` but without it is older and cannot.
- `screen`: carries **both** `x/y` (canonical) and `left/top` (kept for the
  existing mouse-scaling code) plus `width/height`.
- `edge_home` (since `0.7.9-dev.4`): the peer understands `edge_home` (see
  "Edge handover" below). `input_extra_buttons`: it injects side buttons
  (`button` 3/4) and `hwheel`; a source sends them only to such a peer and
  swallows them otherwise (no "Back" on the controlling PC).
- `display_edges` (since `0.7.9-dev.4`): `{edge: device_id}` of the sender's
  Display Layout (only peers with a known device ID). It is repeated as
  `{"type": "layout_info", "edges": {...}}` on every open link when the
  layout changes. Absent (older peer): no arrangement check.

**Backward compatibility:** old peers send a minimal `hello` (just
`device_id`/`display_name`/`os`/`screen`). `platform_capabilities.parse_hello`
fills conservative defaults (a Windows peer without a `capabilities` block is
assumed input-capable; an unknown-OS peer is assumed to be able to do nothing),
so old peers are handled tolerantly and never crash the runtime.

### `ping` / `pong` (one-shot reachability check)
A `ping` client connects, sends `ping` (same v1 shape as `hello`), receives
`pong` (same shape), and the socket is closed.

### `input` (event batch, source → target)
```json
{
  "type": "input",
  "events": [
    { "type": "mousemove", "dx": 12, "dy": -3, "mode": "relative" },
    { "type": "mousedown", "button": 0 },
    { "type": "mouseup",   "button": 0 },
    { "type": "wheel",     "delta": 120 },
    { "type": "key",       "code": 65 },
    { "type": "key_up",    "code": 65 }
  ]
}
```

#### Event types
| `type`      | Fields                              | Meaning                              |
|-------------|-------------------------------------|--------------------------------------|
| `mousemove` | `dx`, `dy`, `mode:"relative"`       | relative hardware delta (default)    |
| `mousemove` | `x`, `y`, `source_screen`, `mode:"absolute"` | absolute src-screen position (GUI synthetic only) |
| `mousedown` | `button` (0=L,1=R,2=M,3=X1,4=X2)   | button pressed (3/4 only to `input_extra_buttons` peers) |
| `mouseup`   | `button`                            | button released                      |
| `wheel`     | `delta` (±120 per notch)           | vertical wheel                       |
| `hwheel`    | `delta`                             | horizontal wheel / touchpad sideways scroll (`input_extra_buttons` peers) |
| `key`       | `code` (Windows VK)                | key down                             |
| `key_up`    | `code`                             | key up                               |

#### Mouse movement — relative delta (commit e137af8)
The source cursor is **frozen** at the activation anchor position. The hook reads
`ms.pt` (intended new position = anchor + hardware_delta) and forwards
`dx = ms.pt.x − anchor.x`, `dy = ms.pt.y − anchor.y`. The anchor stays fixed
(never updated), so every event carries the correct physical hardware delta
regardless of how many events have been suppressed.

The target injects with `MOUSEEVENTF_MOVE` only (no `MOUSEEVENTF_ABSOLUTE`),
which moves the target cursor by the raw delta.

Absolute `mousemove` (with `x`,`y`,`source_screen`) is still accepted for
synthetic/control events sent via the GUI Live Test tab.

#### Mouse coalescing (sender side, smoothing)
The low-level mouse hook never touches the network: it only enqueues relative
delta events. A dedicated sender thread (`tray.forward_loop`) accumulates those
deltas in a `runtime_model.MouseCoalescer` and flushes an integer `(dx, dy)`
batch on a fixed interval. This turns a flood of tiny hardware moves into a small
number of network sends + `SendInput` calls (the main jitter source) while
preserving total travel; sub-pixel remainders are carried across flushes so slow
moves never vanish. Keyboard, mouse-button and wheel events are sent immediately
and in order; a pending movement is always flushed **before** such an event so a
click lands at the right position. No key/click is ever coalesced or dropped.

`TCP_NODELAY` is set on every peer socket so small frames are not delayed by
Nagle's algorithm.

Configurable via the optional `"mouse"` block in `config.json`:

```json
"mouse": {
  "flush_interval_ms": 6,
  "max_batch_ms": 12,
  "sensitivity": 1.0,
  "accumulate_subpixel": true
}
```

- `flush_interval_ms` (default 6) — how often accumulated moves are flushed
  (~166 Hz). Bounds move latency.
- `max_batch_ms` (default 12) — hard upper bound on move latency under load.
- `sensitivity` (default 1.0) — multiplier on raw hardware deltas (0.1–10.0).
- `accumulate_subpixel` (default true) — keep fractional remainders so
  scaled/slow moves are not lost.

#### Screen scaling (absolute mode only)
- The source attaches `source_screen` (its virtual desktop rect).
- The target attaches `target_screen` (its own virtual desktop rect) on receive.
- `mousemove` absolute is scaled from source to target rect and clamped, then
  normalised to the `0..65535` absolute `SendInput` range
  (`runtime_model.scale_mouse_point` + `normalize_absolute`).
- Relative moves bypass scaling entirely.

#### Pressed-state safety
The source tracks keys/buttons it forwarded; on stop / disconnect / shutdown it
sends synthetic `key_up` / `mouseup` for anything still held. The target tracks
what it injected and releases it if the peer vanishes. So no key/button stays
stuck. This includes modifiers (Shift/Ctrl/Alt/Win), so a held modifier is never
left down on the target after Return-to-local or a disconnect.

#### Which hook events are forwarded (`0.7.9-dev.4`)
`edge_handover.hook_origin` decides per hook event: only FlowShift's own
injection (`dwExtraInfo` = `0x46535348`) and mouse messages Windows promotes
from a touch screen or pen (`0xFF5157xx`) stay local. Events with the injected
flag from any other program (a key remapper, a touchpad driver helper) are the
user's input and are forwarded like physical ones. Before, every event with an
injected flag stayed local, and the keyboard check used the mouse bit values
(Ctrl and touchpad input did not arrive, Viktor 30.11.). Deactivation logs
`forwarding deactivated (<reason>); hook input while forwarding: key:physical=..,
mousemove:injected=..` so a log shows what the hooks saw. When the forwarding
hooks start, the modifier state is read from the keyboard again (a Ctrl+Alt
left over from the last switch turned digits into hotkeys).

#### Extended-key injection (Shift+Arrow selection)
Navigation keys — arrows, Home/End, Insert/Delete, PageUp/PageDown, right
Ctrl/Alt, Win, PrintScreen, numpad `/`, NumLock — MUST be injected with
`KEYEVENTF_EXTENDEDKEY`. Without it, `SendInput` maps them to numpad scan codes
and, with Shift held, Windows toggles NumLock behaviour instead of extending the
selection — which is why Shift+Arrow / Ctrl+Shift+Arrow / Shift+Home/End
selection previously failed remotely. The extended-key set lives in
`runtime_model.EXTENDED_KEY_VKS` / `is_extended_key(vk)` and is applied in
`tray.inject`. Modifiers themselves are forwarded as normal `key`/`key_up`
events (never filtered), so held-Shift + arrow arrives correctly on the target.

### `fwd_state` (forwarding direction notification, source → target)

Sent by the machine that activates or deactivates forwarding so the **peer's
GUI** can display the correct direction label without polling.

```json
{ "type": "fwd_state", "active": true, "source_name": "Laptop-Viktor" }
```

- `active: true` → this machine is now forwarding input **to you**.
- `active: false` → forwarding stopped.
- `source_name` → display name of the forwarder (shown in the peer's profile row).

The peer stores `remote_forwarding_active` + `remote_forwarding_source` in its
link state and includes them in the status snapshot. The GUI shows e.g.
`Laptop-Viktor → Surface-Viktor` (Ziel) on Surface when Laptop is the source.

A `fwd_state` is also sent on clean deactivation, on service shutdown, and
implicitly (link cleared) when the TCP connection drops.

### `fwd_control` / `fwd_control_result` (flying direction switch)

To switch forwarding direction without ever having both directions active at
once, the side that wants to start forwarding asks the peer to stop first:

```json
{ "type": "fwd_control", "action": "request_deactivate",
  "requested_by": "<device_id>", "reason": "switch-direction" }
```

Reply:

```json
{ "type": "fwd_control_result", "action": "request_deactivate",
  "status": "ok|rejected|timeout|failed", "message": "..." }
```

Flow: A→B is active. On B, activating B→A detects (via the `fwd_state` it holds
for A) that A forwards to it, sends `fwd_control request_deactivate` to A, and
**waits** for the result. A stops forwarding and replies `ok`; only then does B
activate B→A. If the result is not `ok` (timeout/rejected/failed), B does **not**
activate (and never swallows input). The waiter is registered before sending so a
fast reply is never missed. During a switch the old direction releases held
keys/buttons and drains its queue (clean cutover).

### Edge switching (screen-edge auto switch)

Canonical layout stored by the WebGUI:

```json
{
  "enabled": true,
  "threshold_px": 3,
  "inset_px": 24,
  "cooldown_ms": 600,
  "return_cooldown_ms": 400,
  "rearm_distance_px": 40,
  "rearm_ms": 400,
  "edges": {
    "north": null,
    "south": null,
    "east": { "peer_identity": "device:abc123", "target_entry_edge": "west" },
    "west": null
  }
}
```

Messages:

- `edge_enter` source -> target, sent after the edge trigger and after the peer
  connection is ready.
- `edge_enter_ack` target -> source, sent after the target cursor is positioned
  and the session is accepted. Since `0.7.9-dev.3` it carries `entry_point`
  `[x, y]` (where the pointer was put) and `target_screen` (the target's
  virtual screen); the source sums its sent moves from there
  (`runtime_model.MoveTally`). Older sources ignore both.
- `edge_enter_reject` target -> source, sent for invalid/busy/cursor errors
  (`error`: `invalid_target`, `invalid_edge`, `busy`, `set_cursor_failed`,
  `update_maintenance`). The source keeps the last one in `GET /api/status`
  `edge_switching.last_rejection` (`peer`, `identity`, `edge`, `reason`, `at`;
  `null` after the next accepted switch); the Dashboard explains it in plain
  words. The log line `edge_enter rejected: <error>` (WARN) also appears on
  the WebGUI Event Log page with a plain-words sentence (see "Event Log"
  below).
- `edge_return` target -> source, sent when the cursor crosses the return edge.
  The target decides this with its real pointer (`GetCursorPos`), never with
  an estimate. Since `0.7.9-dev.3` it carries `pointer` `[x, y]` (that real
  position) and `target_screen`. Both PCs log the comparison (Viktor 30.11.):
  the target `edge return <edge> at the real pointer: reported x,y, estimated
  x,y, from N move(s) sum dx=.. dy=.., difference dx,dy px` (sum of the moves
  it injected), the source `edge return from <PC>: ...` with the sum of the
  moves it sent.

Mouse moves (`input` `mousemove` `mode: relative`, `dx`/`dy` from the source's
low-level hook, so after the source's own pointer speed and acceleration):
since `0.7.9-dev.3` the target injects every relative move as an absolute
position, its real pointer plus `dx`/`dy`, kept on the nearest monitor
(`runtime_model.AbsoluteMoveTracker`, `absolute_from_pixel`). Before, it
injected `MOUSEEVENTF_MOVE`, which Windows runs through the target's pointer
speed and "Enhance pointer precision" a second time: fast moves went further
than the hand did (Viktor 30.11.: the switch back came before the preview
showed the pointer at the edge). The move now feels 1:1 like on the source.
Within 0.1 s of its last move the tracker starts from the point it injected
(Windows may not have moved the pointer there yet); after a pause, a
`SetCursorPos` or without such a point from `GetCursorPos`. Without a known
position the move stays relative. Programs that read raw relative mouse
input (some games) see absolute moves on the target since then.
- `edge_cancel` either direction, sent on disconnect/shutdown/manual cleanup.
  A cancel for a session this PC does not (yet) know is remembered: a switch
  of this PC still waiting for its `edge_enter_ack` with that ID does not start.
- `edge_home` controlled -> controlling PC (`0.7.9-dev.4`, peers with the
  `edge_home` capability): `{"type": "edge_home", "exit_edge": "east",
  "orthogonal_position": 0.5, "session_id": "", "source_identity": "..."}`,
  see "Edge handover".
- `edge_enter_reject` with `error: "controlled_by_you"`: the sender is driven
  by this PC right now; its mouse went home instead (after `fwd_state
  active=false`, so the sender holds its edge first).

#### Edge handover (`0.7.9-dev.4`, `edge_handover.py`, Viktor 30.11.)

A PC that is being controlled (a link reports `fwd_state active=true`, or an
edge session as target) never starts its own switch from a pointer the other
PC drives:

- the entry edge of the session returns as before (`edge_return`);
- an edge that leads to the controlling PC by this PC's own layout sends
  `edge_home`; the controlling PC ends forwarding (`fwd_state active=false`,
  keys released, preview stopped), puts its own pointer at the opposite edge
  of the one the pointer left by (out east there, in west here), at the same
  height, holds that edge and works locally at once. A controlling PC older
  than `0.7.9-dev.4` gets `fwd_control request_deactivate` instead;
- an edge to a third PC or to nothing does nothing;
- a person at the controlled PC (its own mouse moved within 0.5 s, seen by the
  always-on mouse hook) switches as usual, but `fwd_control
  request_deactivate` goes first and `edge_enter` only after `ok`.

The controlling PC answers an `edge_enter` from the PC it drives with
`controlled_by_you` and comes home when it forwarded movement within 0.5 s
(older FlowShift there); otherwise someone sits there: it stops forwarding
first, then accepts. `deactivate_forward` ends only an own source session; a
session as target is left alone (cancelling it caused the dead state of
30.11.).

Control watchdog (`edge_handover.ControlWatchdog`, every 40 ms): forwarding
while the peer says it forwards to this PC (1.5 s), forwarding without a
usable link (2 s), hooks left running (1.5 s): back to local; an edge session
as target without control from there (4 s): cleared; `edge_home` without
`fwd_state active=false` (1.5 s): `fwd_control request_deactivate`. Each
logs one WARN line `control watchdog: ...` (Event Log).

Arrangement check: from `display_edges`/`layout_info` both PCs compare the
pair (`edge_handover.arrangement_mismatch`). `GET /api/status` gives
`peers[].arrangement` and `edge_switching.arrangement_mismatches` (`kind`
`different`/`missing_here`/`missing_there`, `own_edges`, `remote_edges`,
`mirror_edges`, `can_mirror`, `message`). `POST /api/display/mirror
{"peer_identity": "..."}` puts the peer at the edges that mirror its own
arrangement (it leaves its other edges; an edge it takes from another peer is
returned in `replaced`).

Behaviour:

- The source activates forwarding only after `edge_enter_ack`.
- `target_identity` is the identity the target announced in its hello
  (`device:<device_id>` of the link), not the source's own config key; a peer
  typed in by address may still be `endpoint:<host>:<port>` there
  (`0.7.2-dev.1`, before: `invalid_target` on every try).
- The target accepts its own identity, `device:<own device_id>` and, for
  sources up to `0.7.1`, `endpoint:<host>:<port>` when the port is its own
  listen port and the host the local address of the link the message came on
  or a loopback address (`runtime_model.edge_target_matches`).
- `target_entry_edge` comes from the layout entry and only falls back to the
  opposite edge when not configured.
- On return, the target clears its session locally and asks the source to turn
  forwarding off and warp the cursor back to the source edge.
- Re-arm after a return (`0.7.4-dev.1`, `runtime_model.EdgeRearmGuard`, no
  protocol change): after every return on both PCs (hotkey, `edge_return`,
  `edge_cancel`, lost link, `fwd_state active=false`) and on the target after
  `edge_enter`, the edge of that return, plus every edge whose band the pointer
  touches, is held: it neither switches nor returns until the pointer was
  `rearm_distance_px` (default 40) away from it once and `rearm_ms` (default
  400) have passed. Resting at the edge never re-arms it (a pure time lock
  would, also on the other PC whose pointer stays where it left);
  `rearm_distance_px: 0` is a time lock only. A return to this PC by hotkey,
  cancel or lost link moves a pointer left in an edge band inwards to
  `max(rearm_distance_px, threshold_px + 1)` from that edge, clamped to the
  monitor it is on; a return over the other PC's edge keeps `inset_px`. The
  first held-back trigger per hold logs one INFO line `edge switch <edge>
  held back: ...` / `edge return <edge> held back: ...` (Event Log, kind
  edge); `GET /api/status` lists the held edges in
  `edge_switching.held_edges`.

Peers typed in by address: an entry without `device_id` gets the device ID and
the announced name (`display_name`; the own `name` stays the label) at the
first hello of a link to that address and port, or at the first pong of a
ping. Its `identity`, the edge assignments and the hotkey actions then move
from `endpoint:<host>:<port>` to `device:<device_id>` and the config is saved
(`runtime_model.adopt_peer_device_id`; log line `peer <host> identified as
device:<id> ...`). The connector of that entry restarts once under the new
key. At start, entries that already have a `device_id` but older references
are moved the same way (`runtime_model.migrate_peer_identities`). An entry with
another device ID, or a device ID that a second entry already holds, is never
changed.

Since `0.7.8-dev.5` a device that calls in (or offers an update) without being
in the list starts a check of every entry typed in by address without device
ID: this PC pings that address (`tray._verify_address_entries`, at most every
2 minutes per entry, failures logged as INFO) and the pong fills in the device
ID as above. The caller's own name or address never upgrades an entry; only
what answers at the address the user typed in does (the same trust as an own
connection, until secured pairing,
[Karte 722](http://kanban.thegoodhunter.vps/tasks/722)).

Update messages added in `0.7.8-dev.5` (older PCs ignore them):
`peer_update_status` with `state: "idle"` and `declined: {code, pairing}`
answers an offer or install request that is not taken (`not_paired` with
`pairing` `address_entry`/`missing`, `development_version_not_allowed`,
`not_trusted`, `no_offer`, `busy`); the sender shows it even from a device it
has not paired. Every other status carries `trusts_sender`. The sender's
`peer_update_install_request {version}` starts the install on the receiver
only when the receiver's `updates.from_peers.trusted_devices` holds the
sender's device ID (set by "Always accept updates from <PC>" there).

### Remote screen preview

A live preview of the target's screen on the source while it controls the
target ([Karte 833](http://kanban.thegoodhunter.vps/tasks/833)), since
`0.7.7-dev.1`. The window appears on the switch and disappears on the return.
Only paired peers get pictures: the link identity is `device:<id>` and the
target's own device list has an entry with that device ID (same rule as the
update from a connected PC, `peer_update.trusted_peer`, Viktor 26.11.).
`remote_preview.preview_authorization` stays the single exchange point; secured
pairing ([Karte 722](http://kanban.thegoodhunter.vps/tasks/722)) will replace
the rule there. Both PCs need the setting on.

Everything goes over the existing peer link (TCP 45781, the same framed JSON
connection as input and clipboard): no new port, no firewall change. The link
is not encrypted by FlowShift (like input and clipboard, see
[clipboard_transfer_v2.md](clipboard_transfer_v2.md)); over WireGuard or
Tailscale the tunnel encrypts it. Encryption of the link itself belongs to
secured pairing.

Modules: `remote_preview` (settings, control messages, session lifecycle),
`preview_capture` (stage 2: capture of the monitor with the mouse or the area
around it, scaled to `max_width`, mouse arrow drawn in only for sources
before `0.7.9-dev.3` (newer ones get `preview_cursor`), JPEG quality 70, only
when the pixels changed), `preview_stream` (stage 3: parts, flow control,
reassembly), `preview_window` (stage 4: the window). Runtime dependencies:
Pillow (already in `requirements.txt`, installer and USB package) and the
Windows API through `ctypes`.

```json
{ "type": "preview_request", "session_id": "3f2a...", "fps": 15,
  "max_width": 960, "monitor": "cursor", "cursor_crop": false, "cursor_overlay": true }
{ "type": "preview_cursor", "session_id": "3f2a...", "x": 960, "y": 1079 }
{ "type": "preview_accept", "session_id": "3f2a...", "fps": 15, "max_width": 960 }
{ "type": "preview_frame", "session_id": "3f2a...", "seq": 1, "part": 0, "parts": 2,
  "size": 61234, "crc": 3735928559, "width": 960, "height": 540, "data": "<base64>" }
{ "type": "preview_ack", "session_id": "3f2a...", "seq": 1 }
{ "type": "preview_status", "session_id": "3f2a...", "reason": "screen_locked" }
{ "type": "preview_reject", "session_id": "3f2a...", "reason": "pairing_required" }
{ "type": "preview_stop", "session_id": "3f2a...", "reason": "stopped" }
```

Messages:

- `preview_request` source -> target, after a successful switch (hotkey/tray
  and screen edge, both after `fwd_state active=true`), only when the local
  setting is on, the preview window can open on the source and the target
  advertises `remote_preview`. A target that advertises `remote_preview` but
  not `remote_preview_stream` runs `0.7.6` or older; it is asked anyway and
  answers `preview_unavailable`, which the source shows as "older FlowShift
  version".
- `preview_accept` target -> source: pictures follow. The target uses `fps`,
  `max_width`, `monitor` and `cursor_crop` of the request.
- `preview_reject` target -> source with `reason`: `pairing_required`,
  `preview_disabled` (setting off on the target), `capture_unavailable`
  (no Pillow / not Windows), `preview_busy` (it already streams to another
  PC), `invalid_request`; `preview_unavailable` comes only from `0.7.6` and
  older. A request without a usable `session_id` is dropped.
- `preview_frame` target -> source: one JPEG picture in parts; since
  `0.7.9-dev.1` parts of 16 KiB (`preview_stream.SEND_CHUNK_BYTES`, larger
  only so a picture keeps at most 86 parts), receivers accept up to 48 KiB
  (`CHUNK_BYTES`), so older versions take the new parts. `seq` counts
  pictures from 1, `crc` is CRC-32 of the whole JPEG. Each part is its own
  frame, so other messages go between the parts (sending order below).
  Since `0.7.9-dev.3` every part carries `rect` `[left, top, width, height]`,
  the captured area in the target's screen pixels (older receivers ignore it).
- `preview_cursor` target -> source, since `0.7.9-dev.3`, only when the
  request has `cursor_overlay: true` (sources since then always set it):
  `{"x", "y"}`, the target's real mouse in screen pixels, sent apart from the
  pictures on every move (up to 60 times a second, unchanged again after 1 s,
  `preview_stream.CursorFeed`), ahead of picture parts on the link. The
  pictures then leave the arrow out; the source lays a large white arrow over
  the last picture at once, placed by its `rect` (`preview_window.cursor_point`),
  and shows none while the mouse is outside that area. Before, the arrow was
  only drawn into the picture and came with the next picture (Viktor 30.11.:
  the preview showed the mouse in the middle while it was at the edge). An
  older target ignores `cursor_overlay` and draws the arrow in as before.
- `preview_ack` source -> target once a picture is complete and checked.
- `preview_status` target -> source: `screen_locked` (sign-in or lock screen,
  Windows allows no picture), `capture_failed`, or `""` when pictures come
  again. The session stays open; the window shows the sentence.
- `preview_stop` either way: the source on return, `edge_cancel`,
  deactivation; the target when the setting is switched off, on shutdown or
  when the source no longer confirms (`stalled`). The target also stops on
  `fwd_state active=false` and when the link ends.

Flow control (`preview_stream.FlowControl`, `PreviewStreamer`): at most 2
pictures without `preview_ack` (`WINDOW`). While the window is full the target
takes no new picture (counted as `skipped_slow`), so a slow line drops
pictures instead of filling the connection; input goes the other way and never
waits behind a picture. An unchanged screen sends nothing (`skipped_same`). No
ack for 10 s ends the stream (`stalled`). The capture thread runs below
normal priority. A capture error is retried once a second. A part the link
writer dropped (below) skips that picture (`dropped`, its `seq` leaves the
window without ack, the receiver throws its parts away) and the stream goes
on. The sending status (`/api/status` `preview.sending`) carries `fps`
(set), `fps_actual` (sent over the last 3 s) and `capture_ms` (one capture
with encoding, moving average); `preview.fps_set` is this PC's own setting.

Capture (`screen_grab.Grabber`, since `0.7.9-dev.1`): GDI `BitBlt` of only
the chosen area (the monitor under the mouse or the area around it), or
`StretchBlt` straight to the target width; Pillow `ImageGrab` (copies every
screen, then cuts and scales) only when GDI fails, then for 60 s. The
self-test names the way (`GDI, only this area` / `Pillow, all screens`).

Sending order on a link (`link_sender.LinkWriter`, since `0.7.9-dev.1`,
Viktor 29.11.): every link socket has one writer thread that writes whole
frames only; the callers wait for their frame as before. Order: `input`,
`fwd_*`, `edge_*` first, then protocol and answers (`preview_ack`,
`preview_cursor`, hello, update), then `clipboard_*`, then `preview_frame`. A picture part waiting
longer than 0.5 s is dropped instead of queueing. The link socket's timeout
(15 s) limits one frame; the read loop waits with `select` and no longer sets
the socket timeout (before, its 1 s poll also limited `sendall` and cut large
frames off in the middle, which broke the link: BOOK-Viktor 29.11. "clipboard
send failed: timed out", "remote_preview ack failed", "forward send failed").
A frame that cannot be written ends the link at once (the connector dials
again, see "Two own adapters" below).

Checks: control messages as before (`remote_preview.parse_message`: at most
2048 bytes, `session_id` 1-64 characters of `A-Z a-z 0-9 . _ : -`, `fps` 5-30,
`max_width` 480-1920, `monitor` `cursor` | `primary` | integer 0-63,
`cursor_crop` boolean, `reason` 1-64 characters of `a-z 0-9 _`). Stream
messages (`preview_stream.parse_stream_message`): `seq` 1..2^53, `parts`
at most 86, `part` below `parts`, `size` 1 byte to 4 MiB, `width`/`height`
1-8192, `data` valid base64 of at most 48 KiB (length checked before
decoding). `FrameAssembler` drops a picture whose parts come out of order,
whose size or CRC does not match, or that is older than the last complete one.
A malformed message is dropped and never ends the link.

Lifecycle on the source (`remote_preview.PreviewSession`): `idle -> requested
-> streaming -> stopping -> idle`. Duplicate requests and foreign session ids
are discarded. Return, `edge_cancel`, deactivation, the end of the connection
the request went over and shutdown hide the window and put it back to `idle`.
`GET /api/status` reports `preview_state`, `preview_reason` and `preview`
(`state`, `reason`, `reason_text`, `peer`, `notice`, `receiving` with
`frames`/`fps`/`kb_per_s`/`dropped`, `sending` on the target with
`sent`/`skipped_same`/`skipped_slow`/`problem`, `can_send`, `can_send_text`,
`window_error`); every peer row has `remote_preview` (`ready`,
`peer_too_old`, `preview_disabled` with a sentence). Every step is an INFO
line (Event Log kind `connection`).

Self-test `POST /api/remote-preview/self-test` (WebGUI Settings > Remote
Preview, no second PC): steps `settings`, `monitor`, `capture`, `encode`,
`rate` (incl. the Mbit/s a changing screen needs), `loopback` (the picture
through `frame_messages` -> link framing over a local socket pair ->
`FrameAssembler`, CRC compared), `window` (the real preview window for 2 s)
and `display` (set by the WebGUI once the browser loaded the picture). Answer
`{ok, steps[], image: "data:image/jpeg;base64,...", width, height,
fps_possible, message}`; `ok` is true when capture, encoding, loopback and
window work.

### `peer_update_diagnosis` (own update state, both directions, since `0.7.8-dev.4`)

Each PC sends its own update state to a paired PC (`peer_update.trusted_peer`)
right after the hello and again whenever it changes
(`update_diagnosis.Broadcaster`, download progress does not count). Display
only; the receiver accepts it only from paired devices and shows it under
Settings > Software Update > "Update state of the other PCs"
(`GET /api/status` `peers[].update_diagnosis`).

```json
{"type": "peer_update_diagnosis", "version": "0.7.8", "variant": "usb",
 "layout": "installed", "channel": "stable", "automatic": true, "policy": "install",
 "state": "error", "latest_version": "0.7.9",
 "last_check_at": "2026-11-28T18:55:00Z", "last_successful_check_at": "2026-11-28T18:55:00Z",
 "elevated": false,
 "error": {"code": "not_elevated", "operation": "install", "at": "2026-11-28T18:55:10Z",
           "message": "...", "host": "api.github.com"},
 "last_install": {"result": "rolled_back", "from_version": "0.7.8", "to_version": "0.7.9",
                  "cause": "installer_failed", "finished_at": "...", "installed": false},
 "last_installed": {"version": "0.7.8", "at": "2026-11-29T11:54:00Z", "source": "manual",
                    "peer": null},
 "text": "The last install failed: ..."}
```

Since `0.7.9`: `error.host` is the address of the failed request
(`api.github.com` for the release, `github.com` and the GitHub file host
`release-assets.githubusercontent.com`/`objects.githubusercontent.com` for the
update description and the installer, the Forgejo host on the development
channel; only a host name passes `validate`), and network failures carry their
kind as code: `dns_error` (DNS server did not answer or does not know the
name), `dns_blocked` (the name resolves to `0.0.0.0`/loopback: a DNS filter
such as Pi-hole), `tls_error` (certificate not trusted, handshake), `timeout`,
`offline` (refused, no route), `proxy_error`, `transport_error` (cut off),
`rate_limit` (403 with `X-RateLimit-Remaining: 0` or 429), `http_error` (other
403, unexpected status), `server_error`. `last_installed` comes from the update
history (`update_history.py`): version, time and `source`
`github`/`forgejo`/`peer`/`manual`/`unknown` with the other PC's name for
`peer`. Older senders leave both out.

`variant` `installed`/`usb`/`source`, `layout` `installed`/`unpacked_package`
/`source_checkout`, `elevated` whether the runtime has administrator rights
(else every install ends in `not_elevated`). No paths, log lines or access
data. `update_diagnosis.validate` drops every field that is not a known value,
a version, a time or a code (`[a-z0-9_:.-]`, 64 characters); messages are
bounded to 200 characters, `text` to 600, control characters removed. The
receiver words the codes it knows itself and uses `text` only for codes of a
newer sender. Older PCs ignore the message (no `else` in their read loop) and
send none; for a connected PC without a report the row says which version it
runs and that `0.7.8` or newer reports its state.

### Clipboard messages (see [clipboard.md](clipboard.md))

The model, persistent store, runtime manager and both transfer paths are
implemented and tested for text, HTML, file/batch, image and GIF-backed items.
Text, HTML and image payloads and the legacy file path use the chunked JSON
messages below; between two peers that both advertise `clipboard_stream_v2`,
file/batch payloads use the `clipboard_stream_v2_*` messages and the dedicated
channel described afterwards.
Message shapes:

- `clipboard_manifest` — metadata of a profile's history (no data): `profile_id`,
  `device_id`, `history_revision`, `items[]` (item_id, sha256, kind, mime, size,
  created_at, seq, display_name, preview_text, preview_hash, file_count,
  total_file_size, available).
- `clipboard_request_items` — `profile_id`, `item_ids[]`, `include_data`,
  `reason` (auto_sync|manual_retry|paste_request), `final_ack` (bool; `true`
  asks the sender to wait for `clipboard_transfer_ack`). Since `0.7.9-dev.2`
  the history sync sends `auto_sync` requests of at most 4 items / 2 MiB, the
  next only after the previous portion arrived or failed, and none while a PC
  is controlled or a preview runs; the sender serves `auto_sync` items on a
  lane of their own (one at a time, a duplicate request for an item already
  on it is ignored) and holds them between chunks while busy. No new message
  type or field: older peers keep working.
- `clipboard_sync_result` — `received`, `skipped_existing`, `manual_required`,
  `failed`.
- `clipboard_transfer_start` — `transfer_id`, `item_id`, `sha256`, `total_size`,
  `chunk_size`, `chunk_count`, `kind`, `mime`, `file_count`, `display_name`.
- `clipboard_transfer_chunk` — `transfer_id`, `item_id`, `chunk_index`, `offset`,
  `size`, `sha256` (optional per-chunk), `data` (base64). Chunk size stays under
  `MAX_FRAME_SIZE` after base64 + envelope; senders use 256 KiB
  (`clipboard_protocol.link_chunk_size`) so input waits behind at most one
  such frame, receivers accept 64 KiB up to that limit.
- `clipboard_transfer_complete` — `transfer_id`, `item_id`, `sha256`, `status`.
- `clipboard_transfer_ack` — `transfer_id`, `item_id`, `status: "final_complete"`.
  Sent by the receiver after it has committed `clipboard_transfer_complete`;
  the sender waits for it (with `clipboard_transfer_final_ack_*` timeout and
  retries) when the request carried `final_ack: true`. There is no per-chunk
  ACK on the legacy path.
- `clipboard_transfer_error` — `transfer_id`, `item_id`, `code`
  (disk_full|hash_mismatch|too_large|not_found|timeout|aborted), `message`.
- `clipboard_transfer_resume` — `transfer_id`, `item_id`, `next_index`.

#### `clipboard_stream_v2` (file/batch streaming between 0.6.0 peers)

Control messages on the normal peer link (all carry `schema_version: 1`,
`protocol_major: 2`, `transfer_id`; validated strictly, malformed ones are
logged and dropped):

- `clipboard_stream_v2_offer` — item id/revision, the canonical batch manifest
  and its digest (acts as preflight request).
- `clipboard_stream_v2_accept` — fresh single-use `channel_nonce` (32 hex,
  60 s lifetime), preflight lifetime, optional resume flag and per-file durable
  offsets; `clipboard_stream_v2_reject` — `item_id`, `reason` code (e.g.
  `legacy_only`, `device_mismatch`, `duplicate_transfer`, `transfer_terminal`,
  or the preflight result such as `disk_full` / `too_large`).
- `clipboard_stream_v2_resume_request` / `_resume_response` — same shapes as
  offer/accept, used after a disconnect or restart to continue from the
  receiver's durable offsets.
- `clipboard_stream_v2_cancel` / `_cancel_ack` — `reason`; unknown transfers
  get only a `cancel_ack`.

Data channel: the sender opens a second TCP connection to the peer's listening
port and sends one JSON `clipboard_stream_v2_channel` hello (`transfer_id`,
`device_id`, `channel_nonce`). `tray.peer_handler` never installs that socket
as a peer link; `ClipboardManager.accept_stream_v2_channel` consumes the nonce
and answers with JSON `clipboard_stream_v2_channel_ack` (`ok`, optional
`reason`). After a positive ack the socket switches to typed frames only:

```text
uint32_be following_length   bytes after this field
uint8     frame_kind         1 = JSON control, 2 = binary payload
uint8     protocol_major     2
uint16_be flags              0
body
```

Binary payload bodies start with `16 bytes transfer UUID, uint32_be
entry_index, uint64_be offset, uint32_be payload_length, uint8 checksum_kind
(0 none, 1 SHA-256), 0/32 bytes checksum`, followed by the raw bytes; payload
is at most 4 MiB per frame (2 MiB default chunk), JSON control frames at most
16 MiB. JSON control frames on the channel are `clipboard_stream_v2_manifest`
/ `_manifest_ack` (receiver offsets and window), `clipboard_stream_v2_ack`
(cumulative window ACK), `clipboard_stream_v2_complete` (sender file hashes
and fingerprints) and `_complete_ack` (finalized digest and revision). Any
protocol violation closes the channel and cancels only that transfer. Full
lifecycle, journals and resume rules:
[clipboard_transfer_v2.md](clipboard_transfer_v2.md).

## Local overlay IPC (Windows Named Pipe)

The productive runtime owns an isolated overlay host through
`multiprocessing.connection` with the `AF_PIPE` transport. Each host lifetime
uses a random pipe name and random authentication key. This transport is local
to Windows and is not exposed on TCP, UDP or the LAN.

Messages use `send_bytes`/`recv_bytes` with UTF-8 JSON; the pickle-based
`send`/`recv` APIs are never used. A message is limited to 65,536 bytes and has
exactly this envelope:

```json
{
  "protocol": 1,
  "type": "show_overlay",
  "request_id": "request-uuid",
  "payload": {
    "mode": "clipboard",
    "target": {"kind": "local", "identity": "local"},
    "x": 120,
    "y": 240,
    "data": {}
  }
}
```

Protocol-v1 message types are `hello`, `ready`, `ping`, `pong`,
`show_overlay`, `hide_overlay`, `overlay_visible`, `overlay_hidden`,
`overlay_event`, `shutdown`, and `error`. Requests are correlated by
`request_id`; malformed, oversized, unsupported or unknown messages produce a
controlled error where possible. The only accepted modes are `clipboard` and
`command_wheel`.

Coordinates are physical Windows virtual-desktop pixels and may be negative.
Targets are either `{ "kind": "local", "identity": "local" }` or a remote peer
identity. Phase 1 renders local diagnostic overlays only; remote targets return
an explicit unsupported result rather than silently opening a local overlay.

## Platform-neutral event model (cross-platform target)

The current productive wire above carries **Windows virtual-key codes** in
`code`. To prepare a cross-platform agent (Linux `evdev`/`uinput`), FlowShift
defines a platform-neutral event shape and a mapping layer so the protocol is
not bound to Windows codes:

```json
{
  "kind": "key_down|key_up|mouse_move|mouse_down|mouse_up|wheel",
  "code": "KeyA",
  "native_code": 65,
  "os": "windows",
  "button": "left|right|middle|x1|x2",
  "mode": "absolute|relative",
  "x": 100, "y": 200,
  "dx": 0, "dy": 0,
  "delta": 120,
  "source_screen": { "x": 0, "y": 0, "width": 1920, "height": 1080 },
  "modifiers": { "ctrl": false, "alt": false, "shift": false, "meta": false }
}
```

- `code` is a canonical key name (W3C `KeyboardEvent.code` style: `KeyA`,
  `Digit1`, `ArrowLeft`, `ControlLeft` …).
- `native_code` is the original OS code (Windows VK **or** Linux evdev code).
- **Injection rule:** if the receiver's OS equals the event's `os` and a
  `native_code` is present, use it directly (loss-less same-OS path); otherwise
  map via the canonical `code`. So Windows↔Windows stays loss-less and a future
  Linux backend plugs in without a protocol break.
- `mouse_move` distinguishes **absolute** (`x`,`y`) and **relative** (`dx`,`dy`).

### Mapping layer

`src/python/keymap.py` holds the tables:

```
Windows VK   <->  canonical key name  <->  Linux evdev code
```

with `win_vk_to_canonical` / `canonical_to_win_vk` /
`evdev_to_canonical` / `canonical_to_evdev` and the OS-generic
`from_native(code, os)` / `to_native(name, os)`. `src/python/input_events.py`
converts between the current Windows event dicts and the neutral shape
(`win_event_to_neutral` / `neutral_to_win_event`).

> Status: the mapping + neutral model are **implemented and unit-tested**; the
> productive Windows wire still sends Windows VK events. Migrating the wire to
> the neutral shape (and adding the Linux backend) is not scheduled for a
> specific phase — see [linux_backend_plan.md](linux_backend_plan.md).

## Discovery (UDP broadcast and unicast 45781)

Request (broadcast, `src/python/lan_scan.py`): one UDP socket per IPv4
adapter, bound to the adapter address, sent to the broadcast address of its
network (from the prefix length; /24 only when the mask is unknown) and to
`255.255.255.255`. Adapters with /31 or /32 (Tailscale) have no broadcast
network and are skipped. The scan waits 3 s. The same request is also sent
directly (from one extra socket, `lan_scan.scan(unicast=...)`) to each
Tailscale device of `tailscale status --json` and to the addresses of this
PC's VPN networks, at most 1024, because broadcasts do not pass a WireGuard
or Tailscale tunnel (`peer_discovery.collect_unicast_targets`); a found
device carries `via` (`broadcast`/`tailscale`/`vpn`). Each scan writes
three INFO lines (`peer_discovery.scan_log_lines`: adapters and their result,
Tailscale state or why it was not used, VPN addresses asked, what was found);
a probe from another PC is logged as INFO once a minute per address:
```json
{ "type": "discover", "reply_port": 45781 }
```
Reply (unicast to the source address and port, and since `0.7.1-dev.8`
also to `reply_port` on the same host, which the firewall rule for UDP
45781 lets in; the discovery listener hands it to the running scan):
```json
{ "type": "discover_reply", "device_id": "b5c6d7e8", "display_name": "Surface-Viktor",
  "port": 45781, "screen": { ... }, "version": "0.7.8-dev.1", "variant": "usb" }
```
`version` and `variant` (`installed`, `usb` = last install or update from a
USB package, `source` = not the official install folder) exist since
`0.7.8-dev.1`; older PCs send neither, the scan reports `""` and the Peers
page shows "unknown (older version)". Odd values are dropped
(`lan_scan.clean_version` / `clean_variant`).

Since `0.7.8-dev.2` a unicast target inside an adapter's network is asked
from that adapter's socket (from each of them when two adapters lead into
the same network, e.g. WLAN and WireGuard), the others from the unbound
socket. Each found device carries `local_address` (own address its first
answer came in on; for the unbound socket the route source of a UDP
`connect`) and `answered_on` (`[{ "address", "adapter" }]`). The runtime keeps
these per device (`peer_route.ScanAnswers`, 6 h) and binds every TCP dial to
that peer (link, ping, update channel, clipboard data channel) to an own
address in the order of `peer_route.bind_order`: the address of a running
link (side channels take the link's way), then every real adapter (LAN,
WLAN) into the peer's network before every VPN adapter (since `0.7.9-dev.1`,
Viktor 29.11.: the VPN only when there is no direct way, even when it worked
last or the search answer came in over it), within each the newer of the
remembered way (`peer["route"]`: `local_address`, `adapter`, `host`, `port`,
`at`) and the search answer first; `""` (Windows chooses) only when at most
one adapter leads there. The first working way is stored in `peer["route"]`;
the order is rebuilt on every connection. When a running outbound link ends
by a fault (a frame could not be written, reset, broken frame; not a clean
close by the other PC), that way goes last for 120 s
(`peer_route.WayTrouble`) and the connector dials again after 0.5 s instead
of 5 s, so it takes the other way without a click. Forwarding that the break
ended is switched off with all keys released (fail-safe) and a tray notice;
when the PC is linked again within 10 minutes a second notice offers control
again (screen edge or hotkey, no automatic switch).

Connect errors carry their own reason since `0.7.9-dev.1`: `blocked`
(WSAEACCES 10013: Windows on this PC refused the connection over that
adapter before sending, typically a full-tunnel VPN with "Block untunneled
traffic", e.g. WireGuard with `AllowedIPs = 0.0.0.0/0`; most likely the WLAN
"connection error" of BOOK-Viktor 29.11. while WireGuard connected, the next
log names it) and
`address_gone` (WSAEADDRNOTAVAIL 10049: the own address is gone).

`/api/peers/scan` returns `peers` (with `adapter`, `via`, `local_address`,
`answered_on`, `version`, `variant`, `known`, `known_as`), `adapters` (per adapter
`name`, `address`, `prefix`, `broadcast`, `mask_known`, `status` `sent`,
`point_to_point` or `failed`) and `adapters_text`. `via` is `broadcast` when
an adapter socket got the answer (then `local_address` is that adapter's own
address), else the way of the asked address. `known` marks PCs that are in
the list already (by device ID or address, `known_as` is their name); the
Peers page shows "Already added" for them instead of Add, and
`/api/peers/add` refuses a device ID that is in the list already (409).
Every scan notes its answers for six hours (`peer_discovery.SCAN_ANSWERS`):
a ping or connection to such a PC that gets no answer says "answered the
network search, but does not accept the connection on TCP port 45781:
Windows Firewall on that PC most likely blocks it" instead of "the PC is
off" (ping `message`, `search_answered`; Peers page connection column,
status `peers[].reach.blocked`).

Two own adapters into the same network (BOOK-Viktor 28.11.: WLAN
192.168.8.127/24 and WireGuard 192.168.8.201/24): the connector, the ping,
the update channel and the clipboard data channel bind the TCP socket to
each own address of that network in turn (`peer_route.bind_order`, see
above; one implementation for both tasks). Before, Windows picked the route
(often WireGuard), the other PC answered into the LAN and every connect
timed out although the UDP search worked. Log lines name the adapter
(`connect to 192.168.8.18:45781 (LAN) over WLAN (192.168.8.127) failed ...`;
`from <address>` when the adapter name is unknown). The firewall is named
only when no adapter got any answer (all timeouts); with a search answer the
text then says the UDP search gets through but TCP does not.

Windows Firewall of this PC (`firewall_rules`, since `0.7.8-dev.1`): five
seconds after start the runtime reads the inbound rules (no admin rights)
and logs whether TCP and UDP 45781 are open in the Domain, Private and Public
profile and whether a block rule for FlowShift's Python wins.
`GET /api/firewall` (also `firewall` in `GET /api/peers`) gives the state,
`POST /api/firewall/check` checks again, `POST /api/firewall/repair` adds
`FlowShift (TCP)` and `FlowShift (UDP)` for all profiles (the same rules as
the installer) and switches off (does not delete) block rules for
FlowShift's Python; the runtime runs that through the Windows administrator
prompt when it is not elevated (`repair.status` `done`, `cancelled`,
`failed`).

A peer typed in by address has the identity `endpoint:<host>:<port>` until
it answers a ping or a link hello; then its `device_id`, `screen` and name
are stored and edges and hotkeys move to `device:<id>`. An `edge_enter`
whose `target_identity` is `endpoint:<own address>:<own port>` is accepted
by the target. A switch that is triggered but dropped is
`status.edge_switching.last_failure` (`reason` `no_peer`,
`connection_failed`, `send_failed`, `rejected`; `edge`, `peer`, `detail`,
`message`, `at`).

A unicast reply is listed like a broadcast reply; `POST /api/peers/scan`
answers `{ "peers": [...each with "via": "broadcast" | "tailscale" | "vpn"],
"searched": {...}, "hint": "<plain text when nobody answered>", "this_pc":
{ "name", "device_id", "port", "addresses": [{ "address", "kind" }] } }`.

Pair requests: when a device that is not in this PC's `peers` list connects
(it has this PC in its list), the WebGUI Peers page offers "Add here too"
(`GET /api/peers` field `pair_requests`, `POST /api/peers/requests/accept` or
`/dismiss` with `key`); nothing is added without that click. The address is
the one the connection came from.

## Local control (TCP 127.0.0.1:45782)

Same framing. Commands (GUI → runtime):

| Request `type` | Extra fields | Response |
|---|---|---|
| `status` | – | `{ "type": "status", "status": { ...snapshot... } }` |
| `activate` | `profile` | `{ "type": "ok", "status": {...} }` or `{ "type": "error", "error": "..." }` |
| `deactivate` | – | `{ "type": "ok", "status": {...} }` |
| `toggle` | `profile` | `{ "type": "ok", "status": {...} }` |
| `ping_peer` | `profile` | `{ "type": "ok", "ping": {...} }` |
| `overlay_show` | `mode`, optional `x`, `y`, `payload` | starts/reuses the local host and returns `overlay_visible`; remote interaction targets return an error in Phase 1 |
| `overlay_hide` | – | returns `overlay_hidden` and keeps the host preloaded |
| `overlay_ping` | – | starts/reuses the host and returns its health result |
| `shutdown` | – | `{ "type": "ok" }` then the runtime exits |
| `send_synthetic` | `events` | `{ "type": "ok", "queued": N }` — pushes events into the forward pipeline |
| `type_text` | `text` | `{ "type": "ok", "queued": N }` — Unicode text via remote keyboard |
| `clip_list` | `profile` | `{ "type": "ok", "items": [...], "total_size": N }` |
| `clip_capture` | `profile`, `text` | `{ "type": "ok", "item": {...} }` — manual add / capture a text |
| `clip_capture_files` | `profile`, `paths` | `{ "type": "ok", "item": {...} }` — capture a file/batch item |
| `clip_capture_image` | `profile`, `bmp_b64` | `{ "type": "ok", "item": {...} }` — capture an image (base64 BMP) |
| `clip_capture_html` | `profile`, `cf_html_b64` | `{ "type": "ok", "item": {...} }` — capture Windows CF_HTML bytes |
| `clip_thumbnail` | `profile`, `item_id`, `max_px` | `{ "type": "ok", "ppm_b64": "..." }` — image thumbnail as base64 PPM |
| `clip_preview_frames` | `profile`, `item_id`, `max_px`, `max_frames` | `{ "type": "ok", "frames": [...], "truncated": bool }` — animated GIF preview frames |
| `clip_progress` | – | `{ "type": "ok", "progress": { item_id: {received,total,percent,rate,active} } }` |
| `clip_get` | `profile`, `item_id` | `{ "type": "ok", "set": bool, "kind": "text\|html\|file\|file_batch\|image\|gif", "count"? }` — set item to the Windows clipboard (text=CF_UNICODETEXT, HTML=`HTML Format` + text fallback, files=CF_HDROP, image/GIF=CF_DIB) |
| `clip_request` | `profile`, `item_ids` | `{ "type": "ok", "requested": N }` — manual retry/download |
| `clip_pin` | `profile`, `item_id`, `pinned` | `{ "type": "ok", "pinned": bool }` |
| `clip_delete` | `profile`, `item_id` | `{ "type": "ok", "deleted": bool }` |
| `clip_clear` | `profile` | `{ "type": "ok" }` |
| `clip_sync` | `profile` | `{ "type": "ok" }` — resend our manifest to the peer |

The status snapshot includes `running`, `shutting_down`, `active`,
`active_peer`, `active_peer_identity`, `hook_running`, `network_connected`,
`forwarding_active`, `capture_active`, `interaction_target`, `overlay`
(`enabled`, `process_alive`, `ipc_connected`, `ready`, `mode`, `visible`,
`restart_count`, `last_error`), connection labels, and the peer list
(with per-peer `identity`, `connected_in`/`connected_out`, `link_label`,
`direction`, `remote_forwarding_active`, `remote_forwarding_source`).

---

## Event Log (local web API, 127.0.0.1:5000)

Every `tray.log` line from INFO upwards (`INFO`, `WARN`, `ERROR`; `OK`
counts as INFO, `WARNING`/`CRITICAL` are folded into WARN/ERROR) is kept in
memory (`event_log.BUFFER`, last 500, text cut at 4000 characters) and
published on `GET /api/events` (SSE) as
`{"type": "log", "seq": N, "time": <epoch s>, "level": "WARN", "kind": "edge",
"device": "<peer name or empty>", "text": "..."}`. `kind` is one of
`connection`, `edge`, `clipboard`, `update`, `web_api`, `other` (keywords of
the first line); `device` is the configured peer whose name, address or device
ID occurs in the line. The page filters on these fields (level, kind, device,
text, time range). A user folder in a path becomes `%USERPROFILE%`. DEBUG lines and the access lines of the web API (`web_api: ...`) stay in
`flowshift.log` only. Log events are not part of the SSE replay history.

- `GET /api/logs[?after=<seq>]` -> `{"ok": true, "entries": [...], "capacity":
  500, "log_folder": "<data folder>", "log_file": "flowshift.log"}`, oldest
  first, only entries with a larger `seq` than `after`. The Event Log page
  calls it when it opens, after a pause and after an SSE reconnect.
- `POST /api/logs/open-folder` (guarded like every POST: WebGUI origin, JSON
  body `{}`) opens the folder in Explorer and returns `opened` and
  `log_folder`; when it cannot open it, the page still shows the path.

---

## Experimental Rust protocol (NOT productive)

`src/shared/src/protocol.rs` defines a separate, richer enum
(`Message::{Hello, RoutingUpdate, InputEvent, StreamAnnounce}` and
`InputEventKind::{MouseMove, MouseButton, MouseWheel, KeyDown, KeyUp}`). It is
**not wire-compatible** with the Python protocol above and is not used in
production. Unifying the two is future work; until then the Python protocol in
this document is the single source of truth.
