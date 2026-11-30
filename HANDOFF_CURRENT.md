# FlowShift - Current State

## Release state

- Current version: `0.7.9-dev.7` (`v0.7.8` is published, LAPTOP-K85O4NIN
  runs it since 29.11. 11:55; main goes on towards `v0.7.9`, raised with
  `scripts/bump_dev_version.py`).
  Task `flowshift-main-test-update-seite-rot` (Viktor 30.11.: trial build
  `publish_github_release.py build --version 0.7.9 --vom-main` on main
  `9ff27c2` stopped at `npm test`, 1 of 204 red, test "names the kind of
  network failure ..." found no `update-network-retry`):
  - Cause, not time-dependent: `flowshift-installieren-und-update-zweiter-pc`
    showed the retry hint only while `lastError` was set;
    `flowshift-update-seite-eine-uebersicht` sets `lastError` to null for
    every check error (the error moved to its source row in the overview).
    Its round-3 merge of main (`539cf70`) combined both without a conflict,
    so the hint could never show. The page was wrong, the test right.
  - Fix: the hint ("FlowShift checks again by itself in about N minutes",
    `network_retry_seconds`) now stands under "Last error" in the followed
    GitHub/Forgejo row of `UpdateOverview.jsx` (`formatRetry` moved there);
    the dead block in `SoftwareUpdateSection.jsx` is gone. The test also
    checks that the hint is in the GitHub row.
  - Why the pre-merge check missed it: the autopilot test runner runs only
    the Python tests that work without Windows; vitest and `vite build` run
    nowhere before the merge (no Forgejo CI workflow in this repo, no
    `node_modules` in the autopilot working copy), and both tasks wrote
    "WebGUI tests not run here". The first run of vitest is the build step
    of `publish_github_release.py`.
  - Not run here: `npm test`, `vite build` and the full trial build.
- Previous: `0.7.9-dev.6`. Task `flowshift-update-seite-eine-uebersicht` (Viktor 30.11.: BOOK-Viktor on
  `0.7.8-dev.5` was offered `0.7.8` by the laptop and could not tell why that
  is newer; separate areas for GitHub/Forgejo and connected PCs):
  - New pure module `update_overview.py` (installer list, `build_release.ps1`
    and its test): `explain_version` ("Development state 5 on the way to
    0.7.8", "Release 0.7.8"), `compare_versions` (newer/same/older with the
    reason in one sentence), `channel_after` (stays on Development/Stable
    after the install), `build_overview(update_payload, peer_snapshot)`:
    sources `github`, `forgejo`, `peer` (followed channel first) with offer,
    comparison, status line, last check, last error (code), `selectable`,
    `best` (highest offered version, tie: followed channel), policy per
    source. Only the followed channel is checked; the other one says "Not
    checked ... Follow". `web_api` adds it as `update.overview` to
    `GET /api/update/status` (`_update_overview`, peer snapshot of the
    `peer_update` controller).
  - WebGUI: `UpdateOverview.jsx` replaces the summary grid at the top of
    `SoftwareUpdateSection.jsx` (installed card, list of source rows with
    radio for offering sources, "Best offer", "Follow GitHub/Forgejo",
    Policy of the followed channel, setting of the connected PCs saved on
    change, check errors at their row). One Check/Download/Install row below
    for every source (`runPeerAction` for the peer offer, Cancel while it is
    fetched/waits); Channel and Policy selects left the settings grid;
    "Update history" box renders `update.history`. `PeerUpdatePanel.jsx` is
    now "Connected PCs: details" (trust, progress, waiting, refused package,
    last result, log) without own buttons/setting; exports
    `PEER_ERROR_TEXT`. Touch: rows, selects, checkboxes and buttons 44 px.
  - Rule after a publication (point 5): after `v0.7.8` `plan` reported
    BLOCKED ("v0.7.8 already exists") because only the next build run raised
    `VERSION`, and main stayed at `0.7.8-dev.5` below the release. Now
    `publish_github_release.ruecktrag` adds one commit `VERSION` =
    `X.Y.(Z+1)-dev.1` to the backport branch while main is still at
    `X.Y.Z-dev.N` (`version_after_release`); an existing branch is checked
    by `_backport_problem` (merge -s ours alone, or plus exactly that VERSION
    commit); `plan` names the backport PR as the way out. AGENTS.md 7/13 and
    `docs/setup.md` say so.
  - Tests: `test_update_overview` (13), `test_web_api_updates` (overview in
    the status), `test_publish_github_release` (backport raises only
    VERSION; merging it alone unblocks `plan`), `test_webgui_button_names`
    (peer Download/Install are the shared buttons of
    `SoftwareUpdateSection.jsx`, setting at the source in
    `UpdateOverview.jsx`) green here. WebGUI tests and
    `vite build` not run here (no `node_modules`).
  - Merge with main `0.7.9-dev.5` (`flowshift-installieren-und-update-zweiter-pc`):
    its `update_history.py` feeds "Last installed" and "Update history" of
    the overview (`last_installed`, `history`); its extra "Last installed"
    cell of the old summary grid and its own history `<details>` in
    `SoftwareUpdateSection.jsx` are dropped, the overview shows both. Both
    program-file lists keep `update_history.py` and `update_overview.py`.
- Previous: `0.7.9-dev.5` (in main). Task `flowshift-installieren-und-update-zweiter-pc`
  (Viktor 30.11.: LAPTOP-K85O4NIN went from USB `0.7.1-dev.6` to `0.7.8` only
  after four manual runs of the install script; unclear whether the
  connection installed too; BOOK-Viktor's log 29.11. 11:55:16 "The last check
  failed: The connection to GitHub failed", 11:56:43 "Up to date"):
  - Installer stop (cause found in code, not run on Windows): the old
    `Wait-FlowShiftPortsClosed` counted every TCP entry on 45781/45782, also
    TIME_WAIT entries (owner PID 0) that Windows keeps ~2 min after FlowShift
    closed its links to BOOK-Viktor; after 20 s the run failed with "ports
    still used by another program", restarted the old FlowShift (which linked
    again), so the next run met the same. New stop block in
    `install_flowshift.ps1` (`Get-FlowShiftPortUsers` only living owners,
    TCP+UDP, WebGUI port from `webgui\config.json`; `Get-FlowShiftProcessSet`
    program folder + tray/service/overlay_host from another folder + child
    tree incl. `msedgewebview2.exe`, never the own ancestors or
    installer/updater; `Stop-RunningFlowShift`: control socket, then
    `Stop-ScheduledTask`, 15 s grace, kill children first, one deadline
    `$StopTimeoutSec` 60 s, error and `install.log` name what still runs;
    `Move-InstallDirAside` retries 30 s and names file holders through the
    Windows Restart Manager `Get-InstallDirLockers`; `Fail` logs the run state).
    Uninstaller wait filters TIME_WAIT too. Marker `manual_install.json` gets
    `installed_by` (`setup` from `FlowShift.iss` `-InstalledBy setup`, `usb`,
    `script`) and `previous_version`. Contract tests `test_install_stop.py`.
  - GitHub check: `update_client.classify_network_error` (DNS no answer /
    unknown with Pi-hole hint, `dns_blocked` after one resolve finds only
    `0.0.0.0`/loopback, `tls_error`, `proxy_error`, timeout with seconds,
    refused/no route `offline`, reset `transport_error`); HTTP: `rate_limit`
    only for 403 + `X-RateLimit-Remaining: 0` or 429 (reset time), other 403
    `http_error`. Every error has `host` (`api.github.com`, `github.com`,
    `release-assets.githubusercontent.com`, Forgejo); `UpdateResult.host`,
    `last_error.host`, download errors too (`update_download._network_failure`),
    sent in `peer_update_diagnosis.error.host`. `UpdateManager` re-checks
    after a network failure (`NETWORK_RETRY_DELAYS` 2/5/15/30 min, then 60;
    `network_retry_seconds` in the status). Live cause on the laptop on 29.11.
    unknown (old client said only `transport_error`, the next check was green).
  - Update history: new `update_history.py`
    (`updates/update_history.json`, 200 entries, repeats within 6 h merged);
    `UpdateManager` records `install_started` (github/forgejo) and on every
    start `reconcile_start` (manual marker, pending install, `unknown`,
    `install_failed` with cause code, never raw updater text);
    `PeerUpdateController`/`PeerUpdateMonitor(history=...)` record offer,
    decline (reason), transfer, install start/fail and, on the sender, offered,
    peer declined/transferred/installed/failed. Status: `last_installed`,
    `history` (40), shown in Software Update and in "Update state of the other
    PCs" (`last_installed`). WebGUI tests written, not run here.
  - New program file `update_history.py` in installer `RequiredProgramFiles`,
    `build_release.ps1`, `test_release_packaging.ps1`; release tests
    `test_update_history`, `test_install_stop`.
  - Smoke red in round 1, two causes fixed: (a) clipboard stream_v2: a
    `resume_request` still in flight from the sender after a cancel reached
    the receiver once the cancelled session was purged there, and
    `_on_stream_v2_offer` opened a fresh stage nobody fed; it held the peer's
    next transfer until the preflight timeout (reproduced here,
    `test_cancellation_storm` iteration 18). The receiver now remembers
    cancelled transfers 10 min after the drop (`_stream_v2_cancelled`, at most
    512) and answers `transfer_terminal`, as it already did while the record
    existed. The storm test also holds each stage at 2 MiB until its cancel is
    out, instead of polling a ~0.1 s window. (b) `test_peer_hand_entered`
    kept a reference to `istate.config` that `_learn_peer_device` replaces
    with an updated copy; it now reads the current config (test only, the
    copy-on-write in the app is right).
  - Smoke red in round 2 after merging main: `test_tray_remote_preview`
    `test_edge_switch_then_return_ends_in_idle` (reproduced here every run).
    `_handle_edge_return` called `deactivate_forward("edge-return")` before
    `_clear_edge_session()`; `deactivate_forward` publishes the status, so the
    WebGUI got idle preview next to a still active edge session. The session
    is now cleared first (`deactivate_forward` does not read it for
    `edge-return`). Both round-1 reds pass on the merged main.
- Before: `0.7.9-dev.4` (in main). Task
  `flowshift-kante-zurueck-bei-ungleicher-anordnung` (Viktor 30.11. 06:23,
  BOOK-Viktor `0.7.8-dev.5` has LAPTOP North, the laptop `0.7.8` has
  BOOK-Viktor East). Built on main `0.7.9-dev.3`
  (`flowshift-zeiger-rueckkehr-zu-frueh`, below):
  - Dead state, confirmed in code: the laptop's edge watcher started its own
    switch from the pointer BOOK-Viktor was driving (east -> BOOK-Viktor).
    Its `edge_enter` came first; BOOK-Viktor accepted as target, then the
    laptop's `fwd_control request_deactivate` made `deactivate_forward`
    cancel that brand-new target session (it cancelled every session). The
    `edge_cancel` reached the laptop before its own session existed, so the
    laptop forwarded anyway (06:30:57/06:31:13 "device is forwarding to us"):
    both sides "active", nobody at the laptop.
  - New pure module `edge_handover.py`: `controlled_edge_decision` (entry
    edge -> `edge_return`; edge leading to the controlling PC -> `edge_home`;
    a person at this PC, own mouse moved < 0.5 s -> takeover; else nothing),
    `incoming_enter_decision` (controller gets `edge_enter` from the PC it
    drives: forwarded movement < 0.5 s -> home + reject `controlled_by_you`,
    else takeover after stopping), `home_edge` (opposite of the exit edge),
    `ControlWatchdog` (both forwarding 1.5 s, no usable link 2 s, hooks left
    1.5 s -> local; target session without control 4 s -> cleared;
    `edge_home` unanswered 1.5 s -> `fwd_control request_deactivate`; one
    WARN line each), arrangement (`wire_edges`, `arrangement_mismatch`,
    `mirror_layout`), `hook_origin` + `InputOriginStats`.
  - `tray.py`: `edge_watcher` -> `_edge_watch_once(pos, now)` (testable),
    `_controlled_edge_step`, `_send_edge_home`, `_come_home`,
    `_handle_edge_home`, `_watchdog_tick`, `mirror_arrangement`;
    `deactivate_forward` ends only an own source session (`_HOME_REASONS`
    keep the placed pointer); `_start_source_edge_session_impl` asks the
    controlling peer to stop BEFORE `edge_enter` and drops a session the
    other side cancelled before the ack (`_note_edge_cancelled`);
    `fwd_state active=false` releases keys injected here; hello carries
    `display_edges`, `layout_info` on change; capabilities `edge_home`,
    `input_extra_buttons`. `POST /api/display/mirror`, status
    `peers[].arrangement`, `edge_switching.arrangement_mismatches`; WebGUI
    `ArrangementHints.jsx` on Peers and Display Layout ("Mirror arrangement").
  - Ctrl and touchpad: the hooks left every event with an injected flag
    local, and the keyboard used the mouse bit values (`LLMHF_INJECTED` was
    0x10). Keys from a remapper and touchpad input from a driver helper never
    reached the other PC. Now only FlowShift's own signature (and touch/pen
    promoted mouse) stays local (`hook_origin`). New: side buttons (wire
    `button` 3/4) and `hwheel` (touchpad sideways scroll) to peers with
    `input_extra_buttons` (else swallowed); `rm.mouse_button_input` validates
    the button; modifiers re-read when the hooks start (`reset_mods`); the
    always-on mouse hook reads `istate.active` without the lock (a click
    must never wait for another thread: plausible cause of "moves but no
    click", not proven). Not proven from the log which of these hit
    BOOK-Viktor; `forwarding deactivated (...); hook input while forwarding:
    ...` names it next time. Precision-touchpad two-finger scroll and
    gestures may not reach a low-level hook at all (Windows sends them
    through DirectManipulation): open in `TODO_CURRENT.md`.
  - Installer `RequiredProgramFiles`, `packaging/build_release.ps1`,
    `test_release_packaging.ps1` list `edge_handover.py`. No port, setting
    or dependency.
  - Tests: new `test_edge_handover.py` (decisions, watchdog, arrangement,
    hook origin, both PCs as a small model with Viktor's arrangement),
    `test_tray_edge_handover.py` (real `peer_handler` over a socket pair in
    both roles: home, `controlled_by_you` after `fwd_state`, takeover order,
    target session kept, watchdog, cancel before start, hooks with injected
    Ctrl/touchpad, side buttons/hwheel, mirror). WebGUI
    `ArrangementHints.test.jsx` and `vite build` not run here. Open:
    `MANUAL_TEST_CHECKLIST.md` "Test 9".
- Previous: `0.7.9-dev.3`. Task `flowshift-zeiger-rueckkehr-zu-frueh`
  (Viktor 30.11.: controlling LAPTOP-K85O4NIN from BOOK-Viktor, the switch
  back came while the preview still showed the pointer in the middle). Built
  on main `0.7.9-dev.2`:
  - Causes found in code: (a) the target injected every received relative
    move as `MOUSEEVENTF_MOVE`; Windows runs that through the target's pointer
    speed and "Enhance pointer precision" again, after the source's own
    acceleration (the hook deltas are already accelerated): fast moves ran
    ahead, the pointer was lower than the hand meant. (b) The preview drew the
    arrow into the picture at capture time, so it came only with the next
    picture (capture + JPEG + transfer, window of 2), small after scaling.
    Not a cause: the edge decision already runs on the target with
    `GetCursorPos`; coalescing keeps the sum; TCP loses nothing silently.
    The four log lines `edge return: pointer moved inwards ...` were not edge
    returns at all: that line came only from `deactivate_forward` with another
    reason (hotkey, cancel, lost link); it now says `control ended (<reason>):
    pointer moved inwards ...`.
  - Target: `tray.inject` turns a relative move into an absolute position
    (`rm.AbsoluteMoveTracker`: last injected point within 0.1 s, else
    `GetCursorPos`; reset by `_set_cursor_pos`; `_clamp_to_monitor`), injected
    with `MOUSEEVENTF_ABSOLUTE|VIRTUALDESK` and `rm.absolute_from_pixel`
    (pixel centre; `normalize_absolute` can land one pixel off). Without a
    position the move stays relative. Raw-input programs (games) on the target
    now see absolute moves.
  - Diagnosis: `rm.MoveTally` on both sides (`_received_moves` reset at
    `edge_enter` with the entry point, `_sent_moves` at the edge start from
    the new ack fields `entry_point`/`target_screen`, reset without start by
    hotkey). `edge_return` carries `pointer`/`target_screen`; log lines
    `edge return <edge> at the real pointer: reported .., estimated .., from N
    move(s) sum .., difference .. px` (target) and `edge return from <PC>:
    ...` (source), `rm.edge_return_diagnosis`.
  - Preview: `preview_request.cursor_overlay` (true since now); such a target
    leaves the arrow out (`StreamCapture(cursor=None)`), names the captured
    area in every frame part (`rect`, also in the picture key) and runs
    `preview_stream.CursorFeed` (`preview_cursor {x, y}` on every move, at most
    60/s, keepalive 1 s, `PRIO_CONTROL`, stopped with the stream). The source
    `PreviewWindow.cursor` repaints the cached picture with a larger arrow
    (`preview_window.cursor_point`, `finish`) at once. Older targets: arrow in
    the picture as before; older sources never get `preview_cursor`.
  - Tests: new `test_pointer_position.py` (pixel round trip on every pixel
    of 1920/1080/7680/2160/1366, tracker with a fixed clock, tally and
    diagnosis line, productive `tray.inject` against an accelerating pointer
    stand-in also with `GetCursorPos` one move behind: exact, the old relative
    way > 300 px lower); `test_preview_stream` (rect, cursor message,
    `CursorFeed`), `test_preview_window` (`cursor_point`, arrow; the Pillow
    case skips without Pillow), `test_preview_capture`, `test_remote_preview`,
    `test_tray_remote_preview` (mouse apart on both sides, old source, source
    diagnosis line), `test_manual_peer_edge` (ack fields). No new file for
    installer/packaging (only a test), no new setting or port.
  - Open: `MANUAL_TEST_CHECKLIST.md` "Controlled pointer where the preview
    shows it" on both PCs (needs Windows).
- Previous: `0.7.9-dev.2`. Task
  `flowshift-clipboard-abgleich-bremst-steuerung` (Viktor 30.11., log of
  BOOK-Viktor 29.11. 12:14: dozens of `clipboard transfer sent` right after
  the switch, then `clipboard send failed: timed out`, the same transfers
  again and again, `forwarding deactivated (fail-safe)`). Built on the
  working tree of `flowshift-verbindung-bricht-mit-vorschau-ab`
  (`0.7.9-dev.1`, below; now in main, this branch builds on it):
  - Cause: `on_profile_activated` sent the manifest on every switch, inline
    on the switch path, and the receiver asked for every missing item in one
    `clipboard_request_items`; the sender streamed them all (1 MiB chunks)
    on the link that carries the input, and every reconnect asked again.
  - Receiver: `_on_manifest_locked` puts the missing items (hash diff as
    before) into `ClipboardManager._sync[identity]`; `sync_pump` /
    `_sync_step` (thread `clipboard-history-sync`, 0.5 s, plus right after a
    `clipboard_transfer_complete`/`_error`) asks for portions of
    `SYNC_PORTION_ITEMS` 4 / `SYNC_PORTION_BYTES` 2 MiB, one portion at a
    time, nothing while `busy_fn()` says `control`, `controlled` or `preview`
    (tray `_clip_sync_busy`); the no-answer budget (30 s + 30 s per MiB) does
    not count while paused. Failure (error, no answer, request not sent) ->
    `_sync_attempts` 5 s, 10 s, given up after `SYNC_MAX_ATTEMPTS` 3 (again
    after 30 min); kept across reconnects. Disconnect drops the backlog.
    File items come as stream_v2: `register_stream_v2_session` marks the
    outstanding item `seen_v2`; when its incoming stage is gone or ended the
    item is settled at once (cancelled: dropped, failed: an attempt).
  - Sender: `auto_sync` requests go to `_sync_send_queue` (own
    `TransferQueue`, one worker), duplicates of an item already on it are
    ignored, `_sync_lane_wait` holds such an item between chunks while busy;
    pastes and manual requests keep `_transfer_queue`. Legacy chunks are
    `clipboard_protocol.link_chunk_size` (256 KiB, receivers accept 64 KiB up
    to `safe_chunk_size`), so input waits behind at most ~350 KB.
  - tray: `_clip_sync_on_activate` sends the manifest in a thread (both
    activation paths); `/api/status` `clipboard_history_sync` (enabled,
    running, pending_items/bytes, paused, peers{}). Log per link
    `clipboard history sync with <id>: on|off, history N item(s) B bytes,
    pending M item(s) B bytes`; per manifest `missing=N (B bytes)
    history_sync=on|off`; pause / goes on / gave up / done lines.
  - WebGUI Settings > Clipboard: "Share clipboard while connected"
    (`enabled`) and "Sync clipboard history on connect" (`sync_on_activate`,
    now also honoured by the receiver), line `historySyncText` with what is
    pending and why it waits. vitest cases added, not run here (no toolchain).
  - Tests: new `test_clipboard_history_sync.py` (portions only of the
    missing, pause while busy, setting off, back-off and attempt limit with a
    fixed clock, no-answer budget paused, sender lane: paste served while a
    history item waits, artificially slow LinkWriter line 1 MB/s: every input
    written in < 0.9 s while 6 x 400 KB history items go over it; with the
    old chunk size its frame check fails). `test_clipboard_semantics`
    adjusted on purpose: `_queue_send_item(..., background=True)` for
    `auto_sync`, and a second manifest in the same run does not ask for an
    item already asked for (after a restart it does). Full Python run here:
    all green except the two known Linux-only cases
    (`test_clipboard_object_store_v2`, `test_clipboard_streaming_v2`).
    No new file for the installer/packaging (only a test), no new setting key.
- Previous: `0.7.9-dev.1`, task
  `flowshift-verbindung-bricht-mit-vorschau-ab` (Viktor 29.11., log of
  BOOK-Viktor `0.7.8-dev.5`):
  - Cause of the breaks under preview load, confirmed in code: input,
    clipboard and preview pictures shared one socket per direction with one
    lock, and the read loop's `FramedReader.read_message(1.0)` set the socket
    timeout to 1 s, which also limited every `sendall`. A 64 KB picture part
    or a clipboard message that needed longer than 1 s on the WLAN was cut off
    mid-frame ("clipboard send failed: timed out", then "remote_preview ack
    failed", "failed to send 1 event(s)", "forward send failed", edge session
    cancelled); after that the stream of the link was broken.
  - New pure module `link_sender.py`: `LinkWriter` per link slot
    (`slot["writer"]`, created in `install_peer_connection`, closed on
    remove/replace/close-all). One writer thread writes whole frames; callers
    wait (`tray._slot_send`), order `PRIO_INPUT` (input, fwd_*, edge_*) >
    `PRIO_CONTROL` > `PRIO_BULK` (clipboard_*) > `PRIO_PREVIEW`
    (preview_frame); a preview part waiting > 0.5 s raises `Dropped`. A
    failed write marks the link broken, fails all waiting messages
    (`LinkBroken`) and shuts the socket down (`_link_writer_broke`). Every
    former `with slot["lock"]: send_msg(...)` goes through `_slot_send`
    (slots without writer, built by hand in tests, keep the lock);
    `_reply_on_conn` now uses the slot of that very socket.
  - `runtime_model.FramedReader(sock, keep_timeout=True)`: waits with
    `select`, leaves the socket timeout (`lsend.SEND_TIMEOUT` 15 s, set in
    `peer_handler` once the first message is not a ping/channel hello), reads
    64 KB per `recv`. Other users keep the old behaviour.
  - `preview_stream`: parts of 16 KiB (`SEND_CHUNK_BYTES`, at most 86 parts so
    older receivers accept them), `Dropped` -> `flow.cancel(seq)`, stats
    `dropped`, snapshot `fps_actual`, `capture_ms`.
  - Way: `peer_route.bind_order(host, adapters, preferred, first=)`: the
    running link's address first (side channels), then every real adapter
    into the peer's network before every VPN adapter, preferred first within
    each. `WayTrouble`: a way whose outbound link ended by a fault
    (`_note_link_fault`: writer failed, reset, broken frame; not a clean close)
    goes last for 120 s, reconnect after 0.5 s. `_connect_peer_address`
    returns the used row with `fault` (or `None`). `peer_reach` reasons
    `blocked` (10013, full-tunnel VPN / WFP) and `address_gone` (10049): the
    WLAN "connection error" was most likely 10013 (WireGuard "Block
    untunneled traffic"); FlowShift cannot open that way while such a tunnel
    is on, the next log names the code.
  - Control: `_note_control_lost` on a failed input send (tray notice, keys
    released by `deactivate_forward`), `_offer_control_again` when that PC is
    linked again within 10 min (notice with the adapter, no automatic switch).
  - Capture: new `screen_grab.py` (`Grabber`, `scales = True`): GDI `BitBlt`
    of only the area or `StretchBlt` straight to the target size, own
    `WinDLL` instances; Pillow `ImageGrab` (all screens, then crop) only as
    fallback for 60 s after a GDI error. `preview_capture` passes
    `(rect, size)` to scaling grabbers; self-test names the way.
    DXGI Desktop Duplication not built (needs a COM/D3D11 binding); next step
    if GDI is still too slow on the PCs.
  - WebGUI `RemotePreviewSection.previewStateText`: "x pictures per second
    (24 set)" while showing, "x of 24 pictures per second (one picture takes
    y ms)" while sending; `/api/status` `preview.fps_set`. Test cases added,
    vitest/vite build not run here (no toolchain).
  - Installer `RequiredProgramFiles`, `packaging/build_release.ps1`,
    `test_release_packaging.ps1` list `link_sender.py` and `screen_grab.py`.
    No new port, setting or dependency.
  - Tests: new `test_link_sender.py` (order with an artificially slow write,
    drop, broken link, timeout, real socket pair with slow reader and small
    buffers: whole frames, input before the last picture part, read poll no
    longer changes the socket timeout); `test_preview_stream` (16 KiB parts,
    dropped picture), `test_peer_route` (real before VPN, `first`,
    `WayTrouble`), `test_peer_reach` (break -> other way first within 3 s,
    reasons, control offer), `test_preview_capture` (scaling grabber, GDI
    fallback). Open: `MANUAL_TEST_CHECKLIST.md` "Input first under preview
    load; real adapter before VPN" on both PCs.
- Earlier: `0.7.8-dev.5` (`0.7.8-dev.4` belongs to the parallel task
  `flowshift-stable-update-alte-usb-fassung`, `0.7.8-dev.2` to
  `flowshift-verbindung-gleicher-netzweg`). Task `flowshift-update-anderer-pc-von-hier` (Viktor
  28.11. 18:00/18:43: BOOK-Viktor `0.7.8-dev.1` offered three times to
  LAPTOP-K85O4NIN `0.7.1-dev.6`, no answer; the laptop refused the preview
  with `pairing_required` while it was linked and controlled BOOK-Viktor):
  - Cause confirmed in code: `0.7.1-dev.6` predates learning the device ID of
    an entry typed in by address (`rm.learn_peer_device` came in
    `0.7.1-dev.8`, `adopt_peer_device_id` in `0.7.2-dev.1`), so the laptop
    keeps BOOK-Viktor as `endpoint:...`, `trusted_peer` is None, offer and
    preview are refused; that version answered a refused offer with nothing.
    The laptop needs one update by hand (USB package) before any fix works
    there.
  - Receiver answers every offer (`PeerUpdateController._decline`,
    `peer_update_status` `state=idle` + `declined {code, pairing}`):
    `not_paired` (`pairing_hint` -> `address_entry`/`missing`),
    `development_version_not_allowed`, `not_newer`, `busy`; the same offer
    again repeats the current state. Statuses carry `trusts_sender`. Sender
    (`PeerUpdateMonitor`): phase `declined` with the missing click in the text
    (`describe(entry, this)`), `on_offer_sent` + virtual phase `no_answer`
    after `OFFER_ANSWER_SECONDS` (20 s) for receivers older than this version;
    declined-only statuses are taken also from unpaired PCs
    (`is_decline_only`).
  - Pairing from one place: an unpaired caller (hello) or an offer from it
    starts `tray._verify_address_entries`: ping (quiet) of every address-only
    entry, at most every 120 s each; the pong fills in the device ID
    (`ping_peer` -> `rm.learn_peer_device`). Caller's claims never upgrade.
  - Trusted device (`updates.from_peers.trusted_devices`, normalized in
    `config_schema`, max 16, `POST /api/update/peer/trust`, only paired
    device IDs, kept by `/api/update/peer/settings`): offers of it are at
    least downloaded, development versions allowed per entry, a declined
    development offer is taken again after the click (`_declined_offer`,
    `settings_changed`). `peer_update_install_request` (sender button
    "Install update on <PC> now", `tray.request_peer_install`,
    `POST /api/update/peer/remote-install`) -> `on_install_request`: only for
    a trusted, paired sender with the current offer; 15 s tray notice
    (`REMOTE_ANNOUNCE_SECONDS`), same safety wait as every install.
  - Update result: the updater starts the new version for its health check
    before it writes `last_update_result.json`, so the new process found
    "installing" and the success record of an earlier run and went to
    `error` (BOOK-Viktor 18:31). `UpdateManager._resolve_finished_install`:
    running the target of the interrupted install -> `up_to_date`;
    a success record of another run is no longer an error; a watcher reads
    the result file again for 5 min (`_watch_external_result`).
  - WebGUI: Dashboard `PeerUpdateState` button + phases `declined`/
    `no_answer`; `PeerUpdatePanel` "Always accept updates from <PC>", declined
    development offer, trusted list with Stop. Tests written
    (`Dashboard.test.jsx`, `PeerUpdatePanel.test.jsx`), not run here.
  - No new port, file, dependency or installer change (config key only,
    `config.example.json`).
- Parallel task, merged in: `0.7.8-dev.4`, task
  `flowshift-stable-update-alte-usb-fassung` (Viktor
  28.11. 18:50/18:55: LAPTOP-K85O4NIN, USB install `0.7.1-dev.6`, Stable with
  automatic download and install, "failed whenever Check is pressed"; exact
  text on the laptop still unknown):
  - Reproduced here against the live GitHub `releases/latest` `v0.7.7`
    (3 own assets + 2 source archives, 28.11.): the updater code of
    `0.7.1-dev.6` (commit `05a33f3`) finds `0.7.7` (`update_available`),
    downloads and verifies `FlowShift-Setup-0.7.7.exe` (redirect to the
    GitHub file host, SHA-256 matches) and hands it to its runner (plan
    `installer`, `0.7.1-dev.6 -> 0.7.7`). Asset names, manifest, SHA256SUMS,
    dev-vs-stable comparison, TLS and rate limit (59 left) are fine; the
    release format and `update_flowshift.ps1`/`FlowShift.iss`/`update_*.py`
    have not changed since `05a33f3`. A USB install has the same program files
    (`update_flowshift.ps1` is a required file of the package); commit
    `unknown` is normal for every installed copy (no `.git`).
  - Python-side ways it still ends red, in the simulation: without
    administrator rights (`not_elevated`, repeated after every Check because
    policy `install` downloads and hands over again; e.g. FlowShift not started
    through its task, or a Windows account that is not an administrator, where
    the task's `RunLevel Highest` gives no admin token), or FlowShift started
    from an unpacked folder (`development_checkout`, Install stays grey).
    What runs on Windows (Setup.exe `/FLOWUPDATE`, `install_flowshift.ps1`,
    health check) is not reproducible here; a failed run there shows under
    "Last install" with its cause and pauses automatic attempts for that
    version.
  - New `test_update_old_clients.py` (in `release_build.RELEASE_TEST_MODULES`):
    takes `src/python` of `0.7.1-dev.6`, `0.7.1`, `0.7.4`, `0.7.7` from Git
    (`git show`, no checkout) and runs, in an isolated Python per state,
    check, download and handoff against a release built with
    `release_build.manifest_bytes`/`checksums_bytes` and
    `publish_github_release.local_release_payload`/`release_notes`, with the
    GitHub redirect; a renamed asset makes the old state fail
    (`missing_asset`, the guard itself is tested). Skips only when a commit
    is missing (shallow clone).
  - New `update_diagnosis.py`: `peer_update_diagnosis` (docs/protocol.md) sent
    to paired PCs after the hello and on every change (`Broadcaster`, from
    `_update_status_event`, own thread); received only from paired PCs into
    `RemoteDiagnoses`, shown as `GET /api/status` `peers[].update_diagnosis`
    and in Software Update, box "Update state of the other PCs"
    (`PeerUpdateStates.jsx`, polls `/api/status` every 10 s). Older PCs get
    "FlowShift X ... does not report its update state yet".
  - `UpdateManager(elevation_check=update_handoff.is_elevated)`: snapshot
    `elevated` and `runtime_layout` (`installed`/`unpacked_package`/
    `source_checkout`); Software Update warns "no administrator rights" before
    the first install and names an unpacked USB folder with the one step
    (`install_flowshift.bat` there). Installer `RequiredProgramFiles`,
    `packaging/build_release.ps1`, `test_release_packaging.ps1` list
    `update_diagnosis.py`.
  - Open: on the laptop the text of the failed step (or, once it runs
    `0.7.8-dev.4`+, BOOK-Viktor's box); WebGUI tests
    (`SoftwareUpdateSection.test.jsx`) and `vite build` on a machine with the
    toolchain; `MANUAL_TEST_CHECKLIST.md` "Update state of the other PC ...".
- Previous: `0.7.8-dev.2` (`0.7.8-dev.1` is task
  `flowshift-usb-firewall-und-peer-version`, merged in below). Task `flowshift-verbindung-gleicher-netzweg`
  (Viktor 28.11. 18:03, log of BOOK-Viktor `0.7.7-dev.1`: home WLAN
  192.168.8.127/24 and WireGuard 192.168.8.201/24 at the same time; the scan
  found LAPTOP-K85O4NIN 192.168.8.18 "via vpn", then 509 connects timed out
  and the Peers page blamed the Windows Firewall; with WireGuard off it
  connected at once). Cause: search and connection took different adapters.
  - New pure module `peer_route.py`: `own_adapters` (lan_scan rows + `vpn`
    flag by name or 100.64/10), `bind_order(host, adapters, preferred)` (own
    addresses to bind to: preferred ones that this PC still has and that lead
    to the host, then the other adapters into the host's network, non-VPN
    first; `""` = Windows chooses, added when at most one adapter leads
    there), `remembered_way`/`remember_way` (`peer["route"]`: local_address,
    adapter, host, port, at; the entry stays the same device ID),
    `ScanAnswers` (in memory, 6 h), `failure_text` (per address and adapter;
    the firewall sentence only when no adapter got an answer),
    `same_network_hints`, `route_source` (UDP connect, nothing sent).
  - Search (`lan_scan.scan`): unicast targets inside an adapter's network are
    asked from that adapter's socket (from each, with two adapters into the
    same network), others from the unbound socket; every found PC carries
    `local_address` and `answered_on` (own addresses that got an answer);
    `route_source` names the own address for answers on the unbound socket.
    `web_api._scan_broadcast` hands the result to `tray.note_scan_answers`.
  - Every dial binds the socket: connector (`_peer_connect_ways`: each
    candidate address once per own address of `_peer_bind_order`: link
    address, newer of remembered way and search answer, the older, the other
    adapters), ping (`_dial_peer`), update from a connected PC
    (`peer_update.open_socket_channel(connect=)`), clipboard data channel
    (`_clip_open_channel`). The preview runs on the link, so it takes the
    link's way. The order is rebuilt on every connection: a way this PC no
    longer has (WLAN left, VPN off) is skipped; the first working one is
    remembered (also when Windows chose, via `getsockname`).
  - Surface: `peers[].way` (`local_address`, `adapter` of the running link,
    `remembered`), `reach.last_ok.local_address/adapter`, failure text per
    adapter; ping result `local_address`/`adapter`, failure `ping_hint` per
    adapter; scan rows `local_address`; Diagnostics `network_adapters`,
    `network_hints`, section "Network" in the report and an info box on the
    Diagnostics page. `peer_reach` timeout text no longer names a firewall;
    streaks are kept per (address, own address).
  - Overlap with task `flowshift-usb-firewall-und-peer-version` (merged from
    main): its point 4 runs on `peer_route.bind_order` only. Its
    `peer_reach.source_addresses`/`with_sources` are removed (their tests in
    `test_firewall_rules.SourceAddressTests` now check `bind_order`; one
    adapter binds to it, then `""`). Kept from it: `_open_peer_socket`,
    `_source_hints` (in-memory last working own address, also for typed-in
    peers without `peer["route"]`), `peer_discovery.SCAN_ANSWERS` (blocked
    text); `tray._peer_scan_answer` takes the newer of both search stores.
    Labels: `over <adapter> (<address>)`, `from <address>` without adapter
    name. Scan `via` is `broadcast` when an adapter socket got the answer.
    Firewall text after a search answer: when no adapter got a TCP answer
    `peer_route.failure_text` now says the UDP search gets through but TCP
    does not, Windows Firewall most likely blocks it (was "no firewall");
    with a refused/closed answer still no firewall.
  - Tests: new `test_peer_route.py` (adapter choice, remembered way, search
    answers, texts, Diagnostics, and `tray.connect_one`/`ping_peer`/update
    channel against socket stand-ins: Viktor's case WLAN+WireGuard, failing
    first way, switch to VPN on the road), `test_lan_scan.py` (two adapters
    into one network), `test_peer_discovery.py` adjusted. WebGUI
    `PeersPanel.test.jsx` (adapter in the connection column) written, not
    run here. Manual: `MANUAL_TEST_CHECKLIST.md` "Same way for search and
    connection".
- Before: `0.7.8-dev.1` (`v0.7.7` is tagged, so main goes on
  towards `v0.7.8`). Task `flowshift-usb-firewall-und-peer-version` (Viktor
  28.11. 17:51: LAPTOP-K85O4NIN answered the search, every connect and ping
  from BOOK-Viktor timed out, the Peers page said the PC may be off):
  - Cause narrowed down in code: the installer (also from a USB package, same
    `install_flowshift.ps1`) adds `FlowShift (TCP)`/`(UDP)` 45781 with
    `-Profile Any`, but only logs a WARN when that fails, and the runtime never
    checked; a block rule for Python (Windows prompt "Cancel") wins over it.
    Second cause on BOOK-Viktor: WLAN 192.168.8.127/24 and WireGuard
    192.168.8.201/24 in the same network. The search reply came over the WLAN
    socket (the log said "via vpn" only because the address was also in the
    WireGuard list), TCP went out over the route Windows chose; the other PC
    answers into the LAN and the answer of a connection from .201 is lost.
  - New `firewall_rules.py`: read the rules (no admin), `evaluate` per
    protocol and profile, block rules for FlowShift's own Python; startup
    check 5 s after start (log INFO/WARN), `GET /api/firewall`,
    `POST /api/firewall/check|repair`; repair runs through the administrator
    prompt (`Start-Process -Verb RunAs`) when not elevated, adds the installer
    rules, switches block rules for FlowShift's Python off. Peers page: red box
    with `Set up firewall`.
  - Search reply carries `version` and `variant` (`installed`/`usb`/`source`;
    installer writes `install_source` into `install_state.json`); list column
    "FlowShift", older PCs "unknown (older version)". Rows get `known`/
    `known_as` ("Already added as ..."), `/api/peers/add` refuses a known
    device ID (409). `local_address` = own address the answer came in on.
  - `peer_discovery.SCAN_ANSWERS` (6 h): a ping/connection without answer to a
    PC that answered the search says "answered the network search ..., Windows
    Firewall on that PC most likely blocks it" (`reach.blocked`,
    `search_answered`).
  - Two own adapters into the network of the peer: connector and ping bind
    to each own address in turn (since the merge with `0.7.8-dev.2` through
    `peer_route.bind_order`, see above).
  - Open: live check with two PCs (`MANUAL_TEST_CHECKLIST.md` "Search
    answered, connection blocked ..."), WebGUI tests and build on a machine
    with the toolchain.
  - Live acceptance: `smoke: unit-tests` only takes `tests/<file>.py`, and
    this repo has its tests in `src/python/`, so such a line is always "Ziel
    ungueltig". Acceptance lines grep the deployed main mirror instead
    (`/srv/opencode/lesestand/flowshift/...`); the unit tests themselves run
    in the test runner before the merge. Grep patterns must be one word
    without spaces (`Set up firewall` was refused, `handleRepairFirewall`
    is used instead); the test modules are checked by a test name, e.g.
    `test_reach_text_says_blocked_when_the_search_answered`.
- Previous task `flowshift-vorschau-stream-wirklich-bauen` (`0.7.7-dev.1`, Viktor
  27.11. 11:36 "den Videostream hinbekommen", finding 28.11.: only stage 1
  existed, the switch did nothing): the remote preview now shows a picture.
  - Target (controlled PC): `_answer_preview_request` checks pairing
    (`preview_authorization`), its own setting (`preview_disabled`) and capture
    (`_preview_can_send`: Windows + Pillow, else `capture_unavailable`), one
    controlling PC at a time (`preview_busy`), answers `preview_accept` and runs
    `preview_stream.PreviewStreamer` (thread below normal priority) with
    `preview_capture.StreamCapture`: monitor with the mouse each picture (or
    `primary`/number), `cursor_crop` cuts max_width x 16:9 around the mouse
    (the switch did nothing before), mouse arrow drawn in, JPEG 70 only when
    the pixel hash changed. `preview_frame` parts of 48 KiB, each under the
    slot lock of exactly that socket (`_send_on_conn`), at most 2 pictures
    without `preview_ack` (`FlowControl`), no new capture while full; 10 s
    without ack -> `stalled`. A failed grab while `OpenInputDesktop` is not
    `Default` -> `preview_status screen_locked` (asked only after a failure).
    Stops on `preview_stop`, `fwd_state active=false`, link end, setting off,
    shutdown.
  - Source (controlling PC): requests only when the window can open
    (`window_unavailable` otherwise); `preview_accept` -> `streaming`, new
    `preview_window.PreviewWindow` (own thread, layered
    `WS_EX_NOACTIVATE|WS_EX_TRANSPARENT|WS_EX_TOPMOST|WS_EX_TOOLWINDOW`,
    `SW_SHOWNA`, `WM_NCHITTEST -> HTTRANSPARENT`, newest picture only) in the
    set corner of the work area of the monitor with the frozen mouse;
    `FrameAssembler` checks order, size, CRC; ack per complete picture; return,
    cancel, link end, shutdown hide it. A `0.7.6` target answers
    `preview_unavailable`, now worded "older FlowShift version"; hello
    capability `remote_preview_stream` tells new from old.
  - Honest surface: `GET /api/status` `preview` (state, `reason_text`, peer,
    notice, receiving fps/KB/s/dropped, sending counts, `can_send`,
    `window_error`) and `peers[].remote_preview`; WebGUI Settings > Remote
    Preview shows it live (`PreviewLiveState`, status from SettingsPanel),
    Dashboard card shows fps or the reason text. Self-test steps now:
    settings, monitor, capture, encode, rate (+Mbit/s), loopback
    (`preview_stream.loopback_transfer`: link framing over a socket pair),
    window (real window 2 s), display (browser `onLoad`).
  - No new port, no new dependency (Pillow pinned in `requirements.txt`
    already in installer and USB package); installer `RequiredProgramFiles`,
    `packaging/build_release.ps1`, `test_release_packaging.ps1` list
    `preview_stream.py` and `preview_window.py`. The link is not encrypted by
    FlowShift (as input/clipboard); WireGuard/Tailscale encrypt it.
  - Tests: new `test_preview_stream.py` (21: protocol, assembler, flow
    control, stall, locked screen, abort between parts, interleaving, thread,
    loopback), `test_preview_window.py` (4), `test_preview_capture.py`
    (StreamCapture, crop, lock), `test_tray_remote_preview.py` rewritten (15:
    both sides through the real `peer_handler`), all green with the adjacent
    suites. WebGUI tests (`RemotePreviewSection.test.jsx`,
    `Dashboard.test.jsx`) written, not run here (no `node_modules`). The
    window, `ImageGrab` and `OpenInputDesktop` run only on Windows: manual
    `MANUAL_TEST_CHECKLIST.md` "Remote preview with picture" (LAN and
    WireGuard).
  - Live check after rollout: the autopilot `smoke: unit-tests` only takes
    `tests/<file>.py` (run as `python3 tests/<file>.py` from the repo root),
    so `smoke: unit-tests src/python/test_preview_stream.py` was always
    "Ziel ungueltig". New root folder `tests/` with starters that load the
    real modules from `src/python/` by path (no copies):
    `tests/test_preview_stream.py` (transfer) and
    `tests/test_preview_stream_live.py` (capture, transfer, window, tray,
    WebGUI API). Add a starter there for any future live check of a module.
- Before: `0.7.6-dev.1` (`v0.7.5` is tagged, so main goes on
  towards `v0.7.6`; raised with `python3 scripts/bump_dev_version.py`). Task
  `flowshift-stream-und-peer-diagnose` (Viktor 27.11. 11:36, log of BOOK-Viktor
  26.11. 18:31 to 27.11. 11:35, no connection to Laptop-Bettina all night):
  - Finding a paired PC again: new `peer_reach.py`. The connector
    (`tray.connect_one` -> `_peer_connect_candidates`, `_connect_peer_address`)
    tries per round: the address that worked last, the entry's `host`, the
    other remembered `peer["addresses"]` (newest first, at most 6, with
    `via` lan/tailscale/vpn and `last_ok`), then the device of the same name
    in `tailscale status --json` (cached 60 s, only when Tailscale runs). A
    working outbound address and the address of a peer that called in are
    stored in the entry (`_remember_peer_address`, saved only when the list
    changes); the entry's `host` stays as typed in. `peer_handler(...,
    entry_address=)` keeps the entry's endpoint as alias and learns the device
    ID for the entry. `ReachTracker`: first failure of a streak as INFO,
    then one summary line every 10 minutes, a recovery line with the number of
    failed attempts (was 7597 DEBUG lines a night); status `peers[].reach`
    (`last_ok`, `failure.text`, `failing_since`) and `peers[].addresses`; the
    Peers page shows a column `Connection`; the edge failure notice carries
    the sentence.
  - Why the VPN search of `flowshift-peer-finden-ueber-vpn` found nothing at
    Viktor's: not provable from the log, because the scan wrote no line at
    all. The missing `100.x` probe proves nothing either: Tailscale is a /32
    point-to-point adapter (no broadcast comes back to the own PC), and a
    unicast probe shows up only in the log of the PC that is asked. Now the
    scan writes three INFO lines (`peer_discovery.scan_log_lines`: every
    adapter and its result, Tailscale state with the reason it was not used
    (`read_tailscale_status(diag=)`: not installed, exit code + message,
    timeout, `BackendState`), offline devices skipped, VPN addresses asked, what
    was found), the connector logs the Tailscale state once per change, and a
    probe from another PC is INFO (`discovery probe from ... (Tailscale):
    answering`, once a minute per address; own probes stay DEBUG).
  - Remote preview: the stream never worked because only stage 1 exists
    (the target refuses with `preview_unavailable`). Every step is now INFO
    (also in the Event Log, kind Connection): setting at start, "not
    requested" with the reason (setting off, no link, peer does not offer
    it), request, refusal with a plain sentence (`remote_preview.reason_text`).
    New `preview_capture.py` (capture with Pillow `ImageGrab`, scale to
    `max_width`, JPEG, timings, monitor choice incl. `_monitor_rects` via
    `EnumDisplayMonitors`) and `POST /api/remote-preview/self-test`
    (`tray.preview_self_test`): WebGUI Settings > Remote Preview "Run
    self-test" lists the steps and shows the picture; "Picture shown" turns OK
    only on the image's `onLoad`. Transfer and preview window followed in
    `0.7.7-dev.1`.
  - Hotkeys: the WebGUI stored `forward_<identity>` (runtime: unknown
    action); now `forward_peer:<identity>`, and `rm.normalize_forward_action`
    rewrites the old form on load and on save. `rm.rebind_orphaned_forward_hotkeys`
    (in `sync_hotkeys` before new hotkeys are added) binds a hotkey whose PC
    vanished to the PC with the stored `target_name` / label, or as the only
    candidate. A hotkey without PC keeps a plain reason (red in Settings, its
    old target stays selectable as "Forward (PC no longer in the peer list)").
  - Doubled log lines: two runtimes ran at once. `runtime_singleton.py`: lock
    on `%ProgramData%\FlowShift\flowshift_runtime.lock` (all sessions) plus
    the mutex read with `use_last_error` (the old `windll` `GetLastError`
    could miss 183); the TCP listener uses `SO_EXCLUSIVEADDRUSE` on Windows.
    The unused `runtime_instance_already_running` is gone. Installer
    (`RequiredProgramFiles`), `packaging/build_release.ps1`,
    `test_release_packaging.ps1` list the three new modules; uninstall removes
    the lock file also when data is kept.
  - Tests: new `test_peer_reach.py`, `test_hotkey_peer_binding.py`,
    `test_runtime_singleton.py`, `test_preview_capture.py`,
    `test_scan_and_preview_api.py`; full discovery green except
    `test_clipboard_object_store_v2` / `test_clipboard_streaming_v2` (one
    hashing/fsync count test each, modules not touched) and the Windows/Pillow
    import errors of `test_clipboard_gif` / `test_overlay_lifecycle` in this
    container. WebGUI tests (`PeersPanel.test.jsx`, `SettingsPanel.test.jsx`,
    `RemotePreviewSection.test.jsx`) written, not run here (no `node_modules`).
    Manual: `MANUAL_TEST_CHECKLIST.md` "Peers wiederfinden, Vorschau-Selbsttest,
    Hotkeys, Einzelinstanz".
- Before: `0.7.5-dev.1` (Viktor 27.11. 10:15: `v0.7.4` is
  published, `plan` blocked with "v0.7.4 already exists"; main goes on
  towards `v0.7.5`, raised with `python3 scripts/bump_dev_version.py`).
  Why the clipboard build run after the publication counted only
  `0.7.4-dev.2`: the script read local tags only (`git tag --list`), and the
  tag `v0.7.4` sits on the release commit on `release/v0.7.4`, which reaches
  `main` only with the backport (PR 64, Viktor's merge). A checkout that
  fetches just `main` gets only tags inside main's history, so `v0.7.4` was
  missing there. `released_versions(repo, remotes)` now also reads
  `git ls-remote --tags` of Forgejo `origin` and GitHub (`RELEASE_REMOTES`,
  used by the bump and `--check`; an unreachable remote is skipped, 30 s
  timeout each). Test: `TagOnlyOnTheRemoteTests` in
  `src/python/test_bump_dev_version.py` (bare Forgejo, tag only on the
  release branch, build checkout with just `main`: local sees `v0.7.3`, with
  the remote `v0.7.4`, the bump gives `0.7.5-dev.1`).
- Before: `0.7.4-dev.2` (Viktor 27.11. 08:43: Pinned and
  Clipboard get separate clear buttons again, no button clears both).
  New shared `webgui/src/components/ClipboardClearBar.jsx` in the overlay and
  in WebGUI `/clipboard`, row under the Recent/Pinned tabs: `Clear clipboard`
  (aria "Clear clipboard (not pinned)") and `Clear pinned`, each greyed out
  while its area is empty, inline question with count and area (`Delete N`,
  `Cancel`, Escape closes only the question). `api.clearClipboard(profile,
  scope)` -> `POST /api/clipboard/clear?profile=&scope=unpinned|pinned` ->
  new `ClipboardManager.clear_area` (ids of that area -> `delete_items`;
  `unpinned` also cancels receives of new items). Without `scope` the route
  still clears everything (older WebGUIs); a bad or empty scope is 400.
  Multi-select unchanged (All + Delete is the only way to clear both).
  Local only like Delete, no protocol change. Tests: new
  `test_clipboard_clear_area.py` (9) green with `test_clipboard_delete_selected`
  and `test_web_api_request_guard`; WebGUI tests (3 in
  `ClipboardOverlay.test.jsx`, 2 in `ClipboardView.test.jsx`, stateful mock
  API and `clickWhenEnabled` for load) not run here (no `node_modules`);
  manual step `MANUAL_TEST_CHECKLIST.md` "Separate clear buttons".
- Before: `0.7.4-dev.1` (`v0.7.3` is tagged, so main goes on
  towards `v0.7.4`; Viktor 27.11. 04:02 after testing
  `v0.7.3` with two PCs, his PC with three monitors, PC 2 on North, his PC on
  South of PC 2: a return, mostly by hotkey Ctrl+Alt+0, left the pointer at
  the North edge and switched straight back). Cause: the pointer is frozen at
  the exit point while forwarding, and a hotkey return set no cooldown at
  all; the other returns had only a time cooldown, which also let PC 2, whose
  pointer rests on its South edge after a return, switch to PC 1 by itself.
  New `runtime_model.EdgeRearmGuard` (`tray._edge_rearm`): after every return
  on both PCs (`deactivate_forward` except `edge-return`, `_handle_edge_return`,
  `_handle_edge_cancel`, target `_cancel_active_edge_session` incl. lost link,
  the target's own `edge_return`, `fwd_state active=false`) and on the target
  after `edge_enter`, the session edge plus every edge the pointer touches is
  held until the pointer was `display_layout.rearm_distance_px` (40) away
  once and `rearm_ms` (400) passed; `edge_watcher` checks it before a switch
  and before a return (`_edge_held_back`, one INFO line per hold:
  `edge switch|return <edge> held back: ...`, Event Log kind edge). Chosen
  over a pure time lock because a resting pointer would fire again; 0 px =
  time lock only. Hotkey/cancel/lost-link return moves a pointer in an edge
  band inwards by the distance on its monitor (`_monitor_rect_at`,
  `rm.point_moved_inward`); the return over PC 2's edge keeps `inset_px`.
  WebGUI Display Layout > Edge Settings: `Re-arm PX`, `Re-arm MS`; Settings
  summary line; status `edge_switching.held_edges`; installer fresh config.
  Tests: new `test_edge_rearm.py` (16), adjacent edge/tray/web API tests
  green; WebGUI `DisplayConfig.test.jsx` (2 new) not run here (no
  `node_modules`); manual two-PC check `MANUAL_TEST_CHECKLIST.md` "Test 8".)
- Before: `0.7.3-dev.2` (test only, no program change: the
  WebGUI test `ClipboardOverlay.test.jsx` "offers Set for available items
  and Get ..." failed once under load in the `v0.7.3` trial build, timeout in
  `waitFor(pinItem)`. Cause: an item action disables every card button until
  its request settled (busy guard); `waitFor(api call)` can return before
  React re-rendered the buttons as enabled, so the next `fireEvent.click`
  hit a still disabled button and was dropped by design. The test now clicks
  through `clickWhenEnabled` and also checks each API was called exactly
  once with device and item id. "keeps the scroll offset ..." no longer
  waits for a real 700 ms progress poll: setInterval is faked in that test
  and advanced by hand. No overlay bug: a click on a visibly disabled button
  being ignored is the intended double-action guard. Other overlay tests
  checked: the copy loop and `CommandWheel.test.jsx` wait for a notice/alert
  set in the same render as `busy = null`, `OverlayShell.test.jsx` already
  uses fake timers; unchanged. vitest was not runnable in the build run (no
  `node_modules`, node 20); the 20-run proof under load is open in
  `TODO_CURRENT.md`.)
- Before: `0.7.3-dev.1` (Viktor 26.11. 15:00: `v0.7.2` is
  published, `plan` blocked with "v0.7.2 already exists"; main goes on
  towards `v0.7.3` with the three fixes below). Who raises VERSION after a
  publication: the first build run, with `python3 scripts/bump_dev_version.py`
  (no `--target` any more, default was a stale `0.5.0`): it reads the stable
  tags `vX.Y.Z` and gives `X.Y.(Z+1)-dev.1` while VERSION still belongs to a
  published release, else `dev.N + 1`. `--check` and the new
  `src/python/test_bump_dev_version.py` are red until then, and `plan` names
  the command in its "already exists" line. Not in the backport PR: its
  `merge -s ours` must stay content-neutral (the backport task checks for an
  empty diff), it waits for Viktor's merge, and a VERSION line there would
  conflict with the build runs. Rule in AGENTS.md 7 (protected PR). Merged
  with `main` at `0.7.2-dev.6` (backport step `ruecktrag`, below); VERSION
  stays `0.7.3-dev.1`, the higher free number.
- Before: `0.7.2-dev.6` (rework 1 of the backport task: the
  script was live in `/srv/opencode/lesestand/flowshift`, only the
  acceptance line was broken: `ap pruefe` runs without a shell, so a `*`
  in a path is not expanded and `grep` ended with exit 2 "no such file".
  Acceptance lines now name exact paths, a path with spaces in single
  quotes, and check a code feature instead of a version number. No code
  change.)
- Before: `0.7.2-dev.5` (`0.7.2-dev.3` is the Tailscale discovery
  and `0.7.2-dev.4` the tray menu/update-box buttons on `main`, below;
  backport of
  a release into Forgejo `main`
  is part of the publication, Viktor 25.11. 20:30). Tooling only, no change
  to the program. `scripts/publish_github_release.py`: new step `ruecktrag
  --version X.Y.Z` (branch `task/release-vX.Y.Z-nach-main` from
  `origin/main` + `git merge -s ours --no-edit origin/release/vX.Y.Z` in a
  temporary worktree, checks empty diff and the release commit as ancestor,
  pushes only that new branch to Forgejo, never forced, no tags, nothing to
  GitHub; opens or reuses the PR through the Forgejo API with git's
  credential for `origin` (`ForgejoPulls`, Basic auth, never printed), else
  prints the compare link; says to merge it as a merge commit). `publish`
  runs it right after the pushes, `assets` again after `verify` (reuses
  branch and PR); an existing branch that is not a content-neutral merge of
  the release stops it (never forced). `plan` and `verify` print one
  sentence "Backport of vX.Y.Z: done / still missing ..." (`verify` only as
  information); the BLOCKED hint names `ruecktrag`. Bot runs keep their
  `git merge` ban; the script runs from Claude at the console only.
  `flowshift-github release` passes every subcommand through, so no infra
  change. `test_publish_github_release.py` 44 tests green (dry run with
  stand-in Forgejo/GitHub repos: diff empty, release commit ancestor, `plan`
  without BLOCKED after the PR merge, reuse, foreign branch not forced).
  The `v0.7.0` backport itself is already merged (PR #44). Merged with
  `main` (`0.7.2-dev.1` to `0.7.2-dev.4`, below); no overlap with program
  code. Open finding for a separate task (not fixed here):
  `test_clipboard_stress_v2` "cancellation storm" sometimes fails
  (`AssertionError: Lists differ`, one staging folder left under
  `incoming/`). Suspected cause: the V2 session registry in
  `clipboard_runtime.py` is cleaned up by transfer id only, so purging an old
  stage can also drop a fresh receiver stage that a late `resume_request`
  registered under the same id; then no preflight timeout removes its folder.
- Before: `0.7.2-dev.4` (tray menu, auto-start, empty buttons, Event
  Log filter; Viktor 26.11. 10:59; merged with `0.7.2-dev.2` of main, Event
  Log with warnings and errors, and `0.7.2-dev.3` of main, finding the other
  PC over Tailscale/WireGuard, below). Tray menu (`tray.tray_menu_items`):
  Clipboard, Web GUI, Open FlowShift Directory, new Open Data Directory
  (`tray.data_dir()` = folder of `CONFIG_FILE`, installed
  `C:\ProgramData\FlowShift`), Auto-start with Windows, Exit; "Start
  forwarding" and "Settings" are gone, `gui.py` is removed (`git rm`, no
  longer in `build_release.ps1`, forbidden in the payload, the installer
  deletes the old Start Menu `FlowShift GUI.lnk`; `tray.py` without `--tray`
  just runs). Auto-start: new `src/python/autostart.py`, used by the tray tick
  and `/api/auto-start`; before, both read an HKCU `Run` value the installer
  never writes (the installer uses the task `FlowShift`), so the tick showed
  off and "off" did nothing. Now: task present -> on = task enabled and an
  enabled logon trigger; switching runs `Set-ScheduledTask` on the trigger
  only (task stays for `schtasks /Run`), removes an old `Run` value, reads
  back and raises `AutoStartError` (API 409 with the real state, tray balloon)
  when Windows refused; without the task the `Run` value. The installer keeps
  a disabled trigger over an update; the uninstaller also removes the old
  `Run` value. WebGUI switch acts at once, shows the result next to it and
  re-reads on window focus. Empty buttons: `PeerUpdatePanel.jsx` used Font
  Awesome icons only (CDN, renders nothing offline); now inline
  `ButtonIcon` + text (Download, Install, Cancel, Save), Download/Install only
  with an offer, Save disabled until something changed.
  `test_webgui_button_names.py` (Python, so the test runner runs it) reads
  every WebGUI `.jsx` and fails on a button without visible text or a
  labelled inline symbol. In the merge with `0.7.2-dev.3` it caught three
  icon-only close buttons of main's `PeersPanel.jsx` ("Add here too" box,
  added note, ping hint); they now show `ButtonIcon` + "Not now"/"Close".
- Before: `0.7.2-dev.3` (finding the other PC over WireGuard and
  Tailscale, Viktor 26.11. 09:42: after a USB install the second PC did not
  appear, because the `discover` broadcast on UDP 45781 does not pass a VPN
  tunnel). New `src/python/peer_discovery.py`: `collect_unicast_targets`
  sends the same `discover` call directly to the online devices of
  `tailscale status --json` (only when `tailscale`/`%ProgramFiles%\Tailscale\
  tailscale.exe` exists) and to the addresses of this PC's VPN interfaces
  (name/description WireGuard, Tailscale, OpenVPN, ZeroTier ... or a
  100.64.0.0/10 address; the interface network plus its routes such as
  WireGuard `AllowedIPs`; no default route, nothing larger than /22 except the
  /24 around an own address, no walk of 100.64.0.0/10, own addresses left
  out, at most 1024), one PowerShell call (`Get-NetIPAddress`,
  `Get-NetRoute`, `Get-NetAdapter`). `web_api._scan_broadcast` takes these
  targets and hands them to the per-adapter scan of `0.7.1-dev.8`
  (`lan_scan.scan(unicast=...)`, one extra socket for the direct requests,
  same `discover` with `reply_port`), lists each device once with `via`
  (`broadcast`/`tailscale`/`vpn`) next to `adapter`; `/api/peers/scan`
  returns `searched`, `hint` (`scan_hint`, English, "Over a VPN this is
  normal ..."), `this_pc` (name, device ID, port, addresses) and, from
  `0.7.1-dev.8`, `adapters`/`adapters_text`.
  Ping failures: `ping_peer` marks the exception with `ping_target`,
  `/api/peers/ping` answers 502 with `message` = `ping_failure_hint`
  (timeout -> Windows Firewall, profile Public, UDP+TCP 45781, block rule for
  Python, Tailscale ACL; refused -> FlowShift not running; unreachable -> VPN
  not connected; unknown name). Both PCs in each other's list: when a device
  not in the own list connects (`peer_handler`, inbound only),
  `PairRequests.note` keeps it (validated ID, name cut to 64, source address,
  max 16, 1 h); `GET /api/peers` lists `pair_requests` and `this_pc`,
  `POST /api/peers/requests/accept|dismiss` adds it only after the click
  (`_add_peer_to_config`, shared with `/api/peers/add`). WebGUI
  `PeersPanel.jsx`: hint box and open address field ("IP address or name",
  port 45781) after an empty scan, `Found via` column, "Add here too" box,
  note "Both PCs need each other in their list", "This PC" block, red ping
  hint. Installer checked: the firewall rules already use `-Profile Any`
  (unchanged); `peer_discovery.py` added to `$RequiredProgramFiles`,
  `packaging/build_release.ps1` and `test_release_packaging.ps1`. Tests:
  `test_peer_discovery.py` (24, incl. a real unicast UDP reply),
  `test_web_api_request_guard.py` route list, `test_lan_scan.py` (direct
  requests), `PeersPanel.test.jsx` (not run here, no `node_modules`).
  Merged with `main` (`0.7.2-dev.1`, below): both stay; in `peer_handler`
  `_learn_peer_device`, then `_learn_peer_device_id`, then (inbound only)
  `PairRequests.note`. Merged with `main` again (`0.7.2-dev.2`, Event Log,
  below): both stay, this change moved to `0.7.2-dev.3`; route inventory in
  `test_web_api_request_guard.py` and the packaging lists hold both
  `peer_discovery.py` and `event_log.py`.
- Event Log (one implementation, from main `0.7.2-dev.2` plus the filter of
  `0.7.2-dev.3`): `src/python/event_log.py`: `tray.log` records every
  INFO/WARN/ERROR line (not DEBUG, not `web_api: ...` access lines) in
  `event_log.BUFFER` (last 500, text cut at 4000 chars, user folder in paths
  -> `%USERPROFILE%`) with `kind` (connection, edge, clipboard, update,
  web_api, other; keywords of the first line) and `device` (configured peer
  whose name, host or device ID occurs, `tray._event_log_devices`, read
  without `istate.lock`, cached 5 s) and publishes it as SSE `{"type": "log",
  seq, time, level, kind, device, text}` (`web_api.publish_log_entry`, outside
  the bus replay history so nothing shows twice). `GET /api/logs
  [?after=seq]` returns the buffer plus `log_folder`/`log_file`; `POST
  /api/logs/open-folder` (guarded) opens the data folder in Explorer
  (`tray._open_log_folder`). An SSE subscriber dropped after a full queue
  ends its stream so the browser reconnects; the page then reloads
  `/api/logs?after=`. WebGUI `EventLog.jsx`: loads the buffer on open, after
  Resume and after a reconnect, colours WARN/ERROR, plain-words sentences
  from `webgui/src/logExplain.js`, button "Open log folder" with the path;
  filters (`eventLogFilter.js`, kept in `localStorage`): level chips (Info,
  Warning, Error), kind chips, device, free text, time range (15 min, hour,
  24 h, from-to), "Also internal events" (status events), "Reset filter".
  The branch's own `GET /api/event-log` (polling) was dropped in the merge.
  The Dashboard edge notices of `0.7.2-dev.1` are unchanged. Packaging:
  `event_log.py` and `autostart.py` in `packaging/build_release.ps1`,
  `packaging/test_release_packaging.ps1` and `$RequiredProgramFiles` in
  `install_flowshift.ps1`. Tests: `test_autostart.py`, `test_event_log.py`
  (buffer, kind/device, `/api/logs`, open-folder guard, real `tray.log`
  path), `test_webgui_button_names.py`, `test_web_api_request_guard.py`
  (route inventory), `test_peer_hand_entered.py` (waits for `istate.lock`
  and the saved config: `_learn_peer_device_id` updates, saves and reloads
  the hotkeys in one locked step, the test read the entry without the lock
  and failed in the full run); vitest `PeerUpdatePanel`, `EventLog`,
  `SettingsPanel` (not run by the test runner). Open: `elevated_task.py` is
  unused since `gui.py` is gone.
  Before: `0.7.2-dev.2` (Event Log of main), `0.7.2-dev.1` (target release
  `v0.7.2`; tag `v0.7.1` exists, release commit `8ec6bb0` on
  `release/v0.7.1`). In `0.7.2-dev.1`, Viktor's
  `flowshift.log` of 26.11. (two Windows PCs, same USB package), three bugs:
  1. Screen edge `invalid_target` with a peer typed in by IP (Scan Network
     found nothing, so no `device_id`): the source sent its own config key
     `endpoint:192.168.8.18:45781` as `target_identity`, the target compared
     it with `device:<own id>`. Now (a) the source sends the identity of the
     link (`_link_wire_identity`: `device:<device_id>` from the hello);
     (b) the first hello of a link to that address/port or the first pong
     fills `device_id` and the announced `display_name` into the entry
     (`name` stays the label), sets `identity` to `device:<id>` and moves
     edge assignments and hotkey actions there, then saves and reloads the
     hotkeys (`rm.adopt_peer_device_id`, `tray._learn_peer_device_id`; the
     connector restarts once under the new token); at start entries that
     already have a `device_id` but endpoint references are moved
     (`rm.migrate_peer_identities` in `load_config`); (c) the target also
     accepts `endpoint:<host>:<port>` when the port is its listen port and the
     host the local address of the link (or loopback), for `0.7.1` sources
     (`rm.edge_target_matches`); (d) the last refused edge is kept in
     `/api/status` `edge_switching.last_rejection` and shown as a plain-words
     notice on the Dashboard (`EdgeRejectionNotice`, cleared by the next
     accepted switch); (e) paired = the rule of the update from a connected
     PC (`peer_update.trusted_peer`: link `device:<id>` and an entry with that
     device ID) also for the remote preview (`preview_authorization(meta,
     paired_peer)`): a paired peer now gets `preview_unavailable` instead of
     `pairing_required` (stage 1 still has no picture; stages 2-4 are not
     built). The update from a connected PC needed no change: it works for a
     typed-in entry as soon as the device ID is filled in.
  2. `GET /api/hotkeys` 500 (`UnboundLocalError` for `it`): a loop variable
     `it` in the clipboard items branch of `do_GET` hid `input_trigger as
     it` for the whole handler; renamed to `raw_item`.
  3. `flowshift.log` 19 MB: `tray.log` rotates at 5 MB to `.1`-`.3`
     (`rm.rotate_log_file`, about 20 MB at most); the web API no longer logs
     successful GET/HEAD/OPTIONS requests (`web_api._quiet_request`), POST,
     DELETE and every status from 400 still are.
  Tests: `test_peer_hand_entered.py` (peer without `device_id` through the
  real `peer_handler`, edge north, target check, Dashboard rejection,
  pairing for update and preview, rotation), `test_web_api_hotkeys.py`
  (Viktor's Ctrl+Alt+1 / Ctrl+Alt+0, quiet log), `test_remote_preview.py`,
  `test_tray_remote_preview.py`; WebGUI `Dashboard.test.jsx`,
  `RemotePreviewSection.test.jsx` (vitest not run here). No installer change:
  no new file, rotated logs live in the data folder that `-PurgeData`
  already removes.
  Merged with `main` (`0.7.1-dev.8`, below), which fixed the same edge
  bug in parallel: both paths stay. The target accepts its own
  `endpoint:` address via `rm.identity_is_self` (local IPv4s) or
  `rm.edge_target_matches` (address of the link); after a hello or pong
  `tray._learn_peer_device` (main: device ID and screen, now also reloads
  the hotkeys) runs first, then `tray._learn_peer_device_id` (announced
  name, further ports). Status carries `last_failure` and
  `last_rejection`; the Dashboard shows `EdgeSwitchNotice` and only without
  `last_failure` the older `EdgeRejectionNotice`, so one hint per refusal.
  Before (from `main`): `0.7.1-dev.8` (scan finds nothing in the same network,
  edge switch to a peer typed in by IP does nothing; Viktor 26.11., two
  Windows PCs). Scan: new `src/python/lan_scan.py`, one UDP socket per IPv4
  adapter bound to its address, sending to the real broadcast address from
  the prefix length (`Get-NetIPAddress` `PrefixLength`/`InterfaceAlias`,
  `tray.get_local_ipv4_networks`; /24 only when the mask is unknown,
  `mask_known` false) and to 255.255.255.255; /31 and /32 adapters
  (Tailscale) are listed as `point_to_point` and skipped; wait 3 s. The
  request carries `reply_port` (the FlowShift port): `discovery_thread`
  replies to the source port and also to that port on the same host, and
  hands a `discover_reply` arriving on 45781 to `lan_scan.INBOX` while a
  scan runs. The installer already allows TCP and UDP 45781 inbound with
  `-Profile Any`, so the reply passes the firewall. `/api/peers/scan`
  returns `adapters` and `adapters_text`; Peers shows "Searched via: ...".
  The address field on an empty scan is part of
  `flowshift-peer-finden-ueber-vpn` (`0.7.1-dev.7`, its own branch). Edge:
  a peer typed in by address is `endpoint:<ip>:<port>`; the target refused
  that `edge_enter` as "foreign target". Now
  `runtime_model.identity_is_self` accepts its own address and port, and
  `rm.learn_peer_device` (`tray._learn_peer_device`, after a successful
  ping and after the hello of a link) stores `device_id`, `screen` and the
  name and moves edges and hotkeys to `device:<id>` (the connector restarts
  once). A triggered but dropped switch (no peer for the edge, connection
  failed, send failed, refused, no answer) is
  `status.edge_switching.last_failure` and the Dashboard notice "Edge switch
  did not happen" for two minutes. Tests: `test_lan_scan.py`,
  `test_manual_peer_edge.py`, `Dashboard.test.jsx` (vitest, not run by the
  test runner).
  Before: `0.7.1-dev.6` (last red WebGUI test of the `0.7.1`
  trial build from `main` `95a668e`, 25.11. 20:24 UTC: 1 of 145 red,
  `SoftwareUpdateSection.test.jsx` "offers the browser-saved Python
  installer after a failed python.org download"). Not flaky, a real bug:
  the merge of `flowshift-usb-paket-python-pruefsumme-falsch` round 2
  (`1922b98`) gave the button "Use downloaded Python installer" in
  `UsbPackagePanel.jsx` an `aria-label` ("Use the Python installer saved in
  the Downloads folder") that replaced its visible text as accessible name,
  so screen readers and voice control ("click Use downloaded ...") did not
  find it by its label (WCAG 2.5.3). The `aria-label` is gone, the `title`
  stays as tooltip; the test is unchanged. The test runner runs no vitest,
  so only the release build saw it.
  Before: `0.7.1-dev.5` (no code change: `v0.7.0` is published,
  `releases/latest` = `v0.7.0` since 25.11. 18:09 UTC, and its release
  commit `52f3e56e` (`release/v0.7.0`, GitHub `master`) is an ancestor of
  Forgejo `main` through `git merge -s ours` (merge `4ea0b5c5`, content of
  `main` unchanged). `flowshift-github release plan` no longer blocks: it
  shows `v0.7.1` as next publication and waits only for Viktor's approval
  (given 25.11. 19:12). Live check readable by the Leitstand without a
  GitHub token: `ap git flowshift diff --quiet
  origin/main...52f3e56e75141eb89c6446d38f6b6a8ee130b814` exits 0 only when
  the release commit is in `main`; `ap befund` is no check for this, it only
  reads reports of host tools under `/srv/opencode/befunde`).
  Before: `0.7.1-dev.4` (course and display of an update of a
  connected PC, Viktor 25.11. 17:34). `peer_update.py`: the receiver sends
  `peer_update_status` over the link to the PC of the offer on every change
  (state, transfer percent, `wait_reason`, error, `failed_attempts`, `paused`;
  `restarting` as the last report before the shutdown) and, after its restart,
  once per process `updated` or `failed` with the updater's reason
  (`on_peer_linked`, only for the handoff record of the last day with
  `peer_identity`). `PeerUpdateMonitor` on the sender turns hello versions,
  link end and these reports into one phase per peer (`older`, `offered`,
  `transferring`, `interrupted`, `ready`, `waiting`, `installing`,
  `restarting`, `updated`, `failed`, `update_only`; restart timeout 5 min ->
  `failed`/`no_return`; `failed`/`not_updated` only when the peer was
  disconnected while `installing`/`restarting` and comes back with the old
  version, a second hello of the other link direction keeps `waiting`/`ready`), sends tray messages at the start and when the peer is
  back, and refuses a switch (edge and hotkey/Dashboard activation) to a peer
  that installs or restarts with "<PC> is being updated ..." (tray message,
  `_tell_switch_blocked`). The receiver keeps waiting while it is controlled
  (`_runtime_install_safety`: `forwarding_active`, `edge_session_active`; the
  sender shows "waits until you are back on this PC"). No update loop: the
  handoff record counts `attempts`; after `MAX_AUTOMATIC_ATTEMPTS` (2) failed
  installs of the same version automatic installs pause (message on both PCs,
  Install by hand still works). Hello carries `update_protocol`;
  `peer_update.link_mode` marks a link with another `protocol_version` as
  `update_only` (link stays up for hello/offer/status/package, switching is
  refused). Status rows (`/api/status` peers) carry `update` and `link_mode`;
  WebGUI `Dashboard.jsx` `PeerUpdateState` per row and `PeerUpdateNotice`.
  Smaller updates: `install_flowshift.ps1` `Get-ReusableVenv` copies the
  previous `.venv` (from `FLOWSHIFT_PREVIOUS_INSTALL` = the runner's rollback
  folder, or `FlowShift.previous`) when `requirements.txt` is byte-identical
  and the venv was built on the same Python; no pip run then; any doubt ->
  fresh venv as before. The peer package itself was already only program +
  WebGUI (about 2-3 MB).
  Before: `0.7.1-dev.3` (the 7 red WebGUI tests of the `v0.7.0`
  build and the Shift-click range, task `flowshift-071-tests-und-umschaltklick`).
  Each red test sorted: `CommandWheelSection.test.jsx` 2 outdated (the
  modifier boxes are those of the shared hotkey field since dev.49 and are
  named `wheel hotkey modifier Alt`, not `wheel modifier Alt`; the boxes
  exist): test uses the real name. `SettingsPanel.test.jsx` 3 outdated: 2
  look for the save error once while it stands on purpose at the top and
  next to the button (dev.51), now checked in `settings-save-result` and
  counted twice; 1 expected `mods: 5` for a cleared peer row after a
  recorded Ctrl+side button (the row keeps `mods: 1`, `key: 0`, no mouse,
  so nothing is registered), now `mods: 1`. `SoftwareUpdateSection.test.jsx`
  1 real: the channel list said "Development (Forgejo main, ...)" on a
  Stable PC although the checklist says no Forgejo text anywhere; the option
  is now "Development (every merged version, own network only)".
  `ClipboardOverlay.test.jsx` 1 real bug, also in WebGUI `/clipboard`:
  `useClipboardSelection.check` read `anchorRef` inside the state updater,
  which React may run only at the next render, when the anchor already is the
  Shift-clicked item; so only both ends were checked. The anchor is now read
  before it moves. Proof: `clipboardSelection.test.js` (both directions,
  both clicks in one React batch, which fails with the old code; range within
  the shown tab), `ClipboardView.test.jsx` (Shift-click range on the page),
  the existing overlay test. New `publish_github_release.py build --version
  0.7.1 --vom-main`: release build of Forgejo `main` as `0.7.1` before the
  approval (VERSION only in the temporary worktree, no tag, no upload, every
  check strict); `test_publish_github_release.py` 33 tests green. Vitest did
  not run here (no `node_modules`, `npm ci` not allowed in this run).
  Before: `0.7.1-dev.2` (update from a connected device, Viktor
  25.11. 16:50: "the client with the lower version is updated and restarted by
  the client with the higher version"). New `src/python/peer_update.py`: after
  the hello the PC with the higher `app_version` sends `peer_update_offer`
  (version, size, SHA-256 of `FlowShift-Peer-<version>.zip`) over the link,
  but only to a device in its own `peers` list with device ID; the package is
  built once on demand into `ProgramData\FlowShift\updates\peer_outbox`
  (`usb_package.collect_program`: program files + stamped WebGUI as
  `webgui/dist`, no offline Python files, `peer_package.json` with size and
  SHA-256 of every file). The receiver (`PeerUpdateController`) takes offers
  only from links whose identity is `device:<id>` of its own device list,
  only versions above the installed one (`accept_decision`: no downgrade, no
  build metadata, `-dev` on Stable only with `updates.from_peers.
  allow_development`), and follows `updates.from_peers.policy` (`notify`
  default / `download` / `install`, `config_schema.DEFAULT_PEER_UPDATES`).
  It dials the address from its own device list (never the offer's source
  address) on the existing FlowShift port with `peer_update_channel_hello`
  (first framed message, dispatched in `peer_handler` like the clipboard
  data-channel hello; no new port); the sender answers only for devices in
  its list and with its own device ID, which must match. 512 KiB base64
  chunks into `updates\downloads\FlowShift-Peer-<version>.zip.part`, three
  tries, each continues at the saved byte; cancel deletes the part file.
  `verify_package` checks size and SHA-256 of the whole file, every ZIP entry
  against `peer_package.json` (nothing missing or extra, no unsafe path or
  link, no `offline/`), `VERSION` and `webgui/dist/VERSION` = offered version
  and the installer's `$RequiredProgramFiles`. Install: announced a minute
  ahead for `install` (tray + WebGUI, cancellable), waits until
  `_runtime_install_safety` is safe and no other update/installation runs,
  reserves the maintenance gate, then `update_handoff.handoff_peer_package`
  (plan `package_kind = peer`); `update_flowshift.ps1` unpacks it like a
  source archive and runs its `install_flowshift.ps1` (prebuilt WebGUI, no
  Node.js; Python packages from PyPI as for every non-USB install), same lock,
  rollback and health check. `updates\peer_update.json` keeps the last
  handoff for the panel after the restart. Web-API `GET /api/update/peer`,
  `POST /api/update/peer/settings|download|install|cancel`; WebGUI
  `PeerUpdatePanel.jsx` in Software Update (icon-only buttons `btn-icon
  btn-touch`, 44 px, `title` + `aria-label`: fa-download, fa-power-off,
  fa-xmark, fa-floppy-disk; test finds them by aria-label). Uninstaller removes
  `updates\peer_outbox` and `updates\peer_update.json`; `peer_update.py` in
  `$RequiredProgramFiles`, `packaging/build_release.ps1` and its test.
  Before: `0.7.1-dev.1` (release build without GitHub Actions,
  Viktor 24.11.: the GitHub account is locked for billing, nothing on GitHub
  may cost money; the `v0.7.0` tag push of 24.11. 22:55 started the
  workflow, GitHub cancelled it after 3 s). `main` carries the content of
  `release/v0.7.0` (only `VERSION` differed) and continues with
  `0.7.1-dev.1`. GitHub releases still work with the token:
  `flowshift-github release probe` created a draft (id 457407445) with one
  asset, read it back and deleted it, no tag left. New
  `scripts/release_build.py` + `publish_github_release.py` steps `build`
  (build and check, no upload, no token), `assets` (build from a clean tag
  checkout, updater validation, upload into a draft, read back and compare,
  publish as latest, `verify --download-setup`) and `probe`. Toolchain
  without root under `~/.cache/flowshift-release-tools`, all pinned by
  SHA-256: Wine 10.0 (Debian trixie wine64/libwine amd64+i386 PE DLLs,
  libunwind8, libz-mingw-w64), Inno Setup 6.7.4 (headless, Wine graphics
  driver `null`), Node.js 24.18.1 + npm 12.0.2; link `~/fsw-nls` for Wine's
  NLS tables. `.github/workflows/release.yml` runs by hand only.
  At that time `v0.7.0` was not published yet: the first real `assets --version 0.7.0` run (with
  Viktor's approval of 24.11. 21:54) built everything up to the WebGUI tests
  and stopped there: `npm test` 7 of 132 red in 4 files
  (`CommandWheelSection.test.jsx` 2: looks for the removed "wheel modifier
  Alt" checkbox; `SettingsPanel.test.jsx` 3: the hotkey conflict text now
  appears twice; `SoftwareUpdateSection.test.jsx` 1: `/Forgejo/` also matches
  the channel option; `ClipboardOverlay.test.jsx` 1: Shift-click range in the
  overlay selects only both ends, possibly a real bug). The WebGUI tests ran
  nowhere since the test runner has no Node. Nothing was uploaded,
  `releases/latest` is still `v0.6.3`. An evidence build of the same tag with
  the red vitest step only logged produced `FlowShift-Setup.exe` 2 683 335
  bytes (sha256 `aa1f25f5...`) that passes the updater validation (not
  uploaded). **`v0.7.0` is now published as it is** (Viktor 25.11. 16:50,
  variant a; approval for `v0.7.0` of 24.11. 21:54 still applies): new
  explicit option `--rote-webgui-tests-nur-protokollieren` of `assets` and
  `build` (never a default) runs `npm test` and, if vitest reports failed
  tests, writes `WARNUNG: WebGUI-Tests rot: N von M` into the build log and
  builds on; a vitest crash or a run without a summary of failed tests still
  stops, and `npm ci`/`audit`/`build`, payload rules, ISCC, manifest,
  SHA256SUMS, the updater validation and the draft read-back stay strict.
  Without the option a red `npm test` stops the build as before. Run:
  `/srv/opencode/autopilot/bin/flowshift-github release assets --version
  0.7.0 --freigabe "Viktor 24.11. 21:54 + 25.11. 16:50 Variante a"
  --rote-webgui-tests-nur-protokollieren`. The red WebGUI tests and the
  Shift-click range in the clipboard overlay are fixed as `0.7.1` (own task
  `flowshift-071-tests-und-umschaltklick`), which is also the real update
  test from `v0.7.0`; `v0.7.1` needs Viktor's approval for that version.
  Before: `0.7.0-dev.56` (USB package and source-only packages,
  Viktor 24.11. 22:38 on dev.53, second try: the Python download went through,
  then "The Python packages for Python 3.15 could not be downloaded: ERROR: No
  matching distribution found for proxy-tools==0.1.0"). `proxy-tools` (needed
  by pywebview) is on PyPI only as sdist, and the build asked pip for wheels
  only (`--only-binary=:all: --platform win_amd64`), so no package could ever
  be built; `test_usb_package.py` stayed green because its PyPI stand-in wrote
  wheels for every requirement. Now `usb_package.wheel_report` asks the PyPI
  JSON API for every line of `requirements.txt` and every Python 3.11-3.15
  which locked file (hash in `requirements.txt`) is a Windows amd64 wheel,
  before anything big is downloaded; a source-only package is built once with
  `pip wheel --no-deps --require-hashes --no-binary <name>` (sdist hash checked
  by pip) and must be `-none-any`, else those Python versions are skipped
  (bundled: stop, `wheels_missing`). `offline/requirements-offline.txt` =
  `requirements.txt` + the built wheel's SHA-256 (manifest `requirements`,
  `built_from_source`; `--check-package` compares it with `requirements.txt`);
  wheel sets are downloaded with it and `--find-links` to the built wheels;
  `install_flowshift.ps1` (`Read-UsbPackage` -> `Requirements`) installs with
  that file, `--no-index --find-links --require-hashes`. Messages name package
  and version and what to do (`wheels_missing`, `source_build_failed`,
  `pypi_unreachable`, `wheels_download_failed` with pip's "No matching
  distribution found for ..."). `usb_package.PIP_COMMAND` lets the PyPI test
  choose pip; without a pip of its own it puts the pinned pip wheel (SHA-256
  checked) on `PYTHONPATH` and starts `python -m pip` (environment patched
  for `_run_pip` and the test's own pip calls; `PipCommandTests` offline).
  Proof: `test_usb_package_pypi.py` against
  the real PyPI (report, real build, offline `pip install --no-index
  --find-links --require-hashes --platform win_amd64 --target` for 3.11-3.15,
  plain `requirements.txt` refused), `test_usb_package.py`
  (`SourceOnlyPackageTests`, `WheelTagTests`); one full real build with the
  real python.org installer: 90 MB ZIP, 49 offline files, `--check-package`
  ok, all five sets installed offline. Windows steps
  `docs/install_test_checklist.md` N3. The 22:29 "wrong SHA-256" was an
  incomplete first download (the 22:38 try passed). Before: `0.7.0-dev.55`
  (USB package Python download, Viktor
  24.11. 22:29 on dev.53: "Create USB package" ended with "The downloaded
  Python installer has the wrong SHA-256"; the pinned SHA-256 and size
  45555248 are right, checked against python.org). Cause found in the code:
  `default_fetch_python` copied the urllib response without comparing
  `Content-Length`; urllib ends a broken connection like a normal end, so a
  cut download was hashed as a whole file. Now `usb_package.py` counts size
  and SHA-256 while the bytes arrive (fsync, close, then rename with a short
  wait for a scanner lock), raises `incomplete` on a short body, records HTTP
  status, content type, redirect and proxy, tries twice
  (`DOWNLOAD_ATTEMPTS`), and the message names the cause (`incomplete`,
  `not_installer` = proxy/filter page, `changed_on_disk` = scanner,
  `http_error`, `network`/`timeout`, `wrong_bytes`), expected/received size
  and shortened SHA-256, HTTP/type and the `flowshift.log` path (one log line
  per try). Way out without dropping the check: the page links the
  python.org file and "Use downloaded Python installer" posts
  `{"python_installer": "downloads"}` (only accepted body, no path); the
  build takes `python-3.15.1-amd64*.exe` from Downloads only with the pinned
  SHA-256 and rechecks the copy. pip and the bundled Python's wheel set get a
  second try; a non-wheel file (proxy page) fails. `install_flowshift.ps1`
  has `$PythonInstallerSize` (message only). Proof: `test_usb_package.py`
  (FetchPython/DownloadPython/PythonFromDownloads/BuildFallback/Job tests),
  `test_web_api_updates.UsbPackageApiTests`; Windows steps
  `docs/install_test_checklist.md` N2. Before: `0.7.0-dev.54` (no code
  change: acceptance of the hotkeys-with-mouse-buttons follow-up checks code
  markers in the read copy instead of a fixed version number, see
  "Server-side live checks" below). Before: `0.7.0-dev.53` (USB stick
  package, Viktor 24.11.: "ein
  zip auf einen USB stick packen ... auf anderen PC's verteile und
  installiere"; the other PCs have no Git, Node.js or Forgejo access).
  Settings > Software Update on an installed PC with channel Development
  shows "Create USB package" (`UsbPackagePanel.jsx`,
  `GET/POST /api/update/usb-package`, empty POST body, 409 on another
  channel or while a build runs, 503 without the job). `usb_package.py`
  packs the installed `Program Files\FlowShift` (program, installer/updater/
  uninstaller scripts, `docs`, `src`; installed `webgui` as `webgui/dist`
  without the port `config.json`) plus `offline/`: the python.org installer
  with version and SHA-256 read from `install_flowshift.ps1`, `pip==26.2` and
  `pip download --only-binary=:all: --platform win_amd64 --require-hashes`
  wheel sets for every Python 3.11-3.15 PyPI has (the bundled 3.15 is
  mandatory), `usb_package.json` with every SHA-256. Work folder
  `%ProgramData%\FlowShift\updates\usb-build` (removed after the run and by the
  uninstaller), result `Downloads\FlowShift-<version>-usb.zip`.
  `install_flowshift.ps1` now copies itself, the `.bat` and
  `install_webgui.ps1` into the program folder (needed to pack it; an
  installation before dev.53 gets "install the current version once more"),
  and with `offline\usb_package.json` (`Read-UsbPackage`) checks every
  offline file, uses the bundled Python if no Python with a wheel set is
  found, installs pip and the requirements with `--no-index --find-links`, and
  sets `updates.channel` to stable via `usb_package.py --stable-channel`
  (config otherwise kept). Same lock, staging and `FlowShift.previous`
  fallback as every run. WebView2 is not bundled (clear message if missing and
  offline). Software Update on Stable says in one sentence that a newer
  installed version than GitHub needs nothing and nothing is downgraded
  (stable discovery already reports an older GitHub release as up to date).
  Setup.exe payload now has `install_flowshift.bat` and `usb_package.py`.
  Proof: `src/python/test_usb_package.py` (build, unpack, PATH with only
  Python, `--check-package`, install copy, Web-API start, `/api/status`
  version, `index.html`/`overlay.html`, channel stable) and
  `test_web_api_updates.UsbPackageApiTests`. Windows steps:
  `docs/install_test_checklist.md` section N. Before:
  `0.7.0-dev.52` (stable channel without Git, Node.js and
  Forgejo, Viktor 24.11.: other PCs update only from GitHub
  `releases/latest`. Fixed on that path: (1) the handoff refused every stable
  update of a PC with an installed prerelease (`0.7.0-dev.N` -> `0.7.0`:
  `invalid_release`); now only the target must be stable. (2) Stable checked
  only at start: a running PC with policy download/install never saw a new
  release; now every 6 h (`STABLE_CHECK_INTERVAL_SECONDS`, counted from the
  policy start when "check on start" is off). (3) After a switch from
  development to stable the page kept the Forgejo result/error: the snapshot
  now shows `idle` ("not checked yet") for a check result of the other
  channel and never a Forgejo-only error (`FORGEJO_ONLY_ERRORS`) on stable.
  (4) Software Update shows Check / Download / Install as a row of steps
  (done/running/failed/next) and after each click the outcome in plain words
  (`STABLE_ERROR_HINTS` for every stable error; restart notice during
  install). Publication Forgejo -> GitHub is one step,
  `scripts/publish_github_release.py` (plan / publish with `--freigabe` /
  verify), only with Viktor's approval; see `docs/setup.md` "Publishing a new
  version for all PCs"). Before: `0.7.0-dev.51` (one command wheel hotkey that is really
  saved, Viktor 24.11. on dev.50: changed or cleared wheel hotkey, "Save",
  F5 -> Ctrl+Right click again; "Add another hotkey" was not asked for.
  Cause, traced request by request: the page has two save buttons; Viktor's
  "Save" was "Save Settings" at the bottom, which posts only
  `POST /api/settings`, and that route ignores `command_wheel` since dev.50
  on purpose, answered "Settings saved." and left config.json unchanged.
  Earlier tests were green because the Python tests posted straight to
  `/api/actions/wheel` and `SettingsPanel.test.jsx` replaces the wheel
  section with an empty stub. Now "Save Settings" first saves a changed
  wheel through `POST /api/actions/wheel` (`CommandWheelSection` ref
  `saveIfChanged`) and shows both results next to the button; every save
  shows success or the error. `command_wheel` version 3 has exactly one
  `hotkey` (no `extra_hotkeys`, no `command_wheel_extra_*` slots, no
  `tray.ID_HK_WHEEL_EXTRA`); version 2 blocks migrate on load, first set
  entry of `[hotkey, *extra_hotkeys]` wins; an unreadable stored hotkey is
  read as cleared, never as Ctrl+Right click. Clearing asks before saving
  and the page says in one neutral sentence that only Ctrl+Right click on
  the tray icon opens the wheel then. The Web-API ignores an empty
  `extra_hotkeys` from an old page and refuses a non-empty one with
  "reload the page". Proof: `src/python/test_wheel_hotkey_roundtrip.py`
  (real HTTP handler + real config.json, restart, GET) and
  `webgui/src/components/SettingsWheelSave.test.jsx` (real page + real
  wheel section, recorded routes and bodies). Before:
  `0.7.0-dev.50` (wheel hotkey change holds, Viktor
  24.11.: Ctrl+Alt+Space without Alt came back after save + F5. Cause in
  his state (`3b27f8a`): "Save Settings" posted the page's whole loaded
  config, `POST /api/settings` wrote its stale `command_wheel` over the wheel
  just saved by `POST /api/actions/wheel` (wheel protected since dev.49).
  Now `web_api.SETTINGS_FOREIGN_KEYS` (`command_wheel`, `peers`,
  `display_layout`, `updates`) are ignored by `/api/settings` and never sent
  by the Settings page; both hotkey save routes wait up to 1.5 s for the
  new registration report (`seq`) and answer `registration`
  (`pending`, `entries`, `inactive`); a hotkey Windows refuses stays saved
  and the WebGUI says next to the save button "saved, but not active: ...
  already taken by Windows or another program"; "Save Settings" shows its
  result next to the button; unsaved wheel changes show "Not saved yet";
  `overlay_actions.wheel_config_from` falls back per field, so one invalid
  part never resets the chosen hotkey. See `docs/hotkey-config.md` "Save
  confirmation and refused hotkeys"). Before:
  `0.7.0-dev.49` (hotkeys with mouse buttons, Viktor
  24.11.: every hotkey field of the WebGUI (command wheel, clipboard overlay,
  peer switching, return to local) records a key or a mouse button (left,
  right, middle, side buttons, wheel) with Ctrl/Alt/Shift/Win, has a list to
  pick a mouse button and `Clear`; a plain left/right click or wheel is
  refused. Model `input_trigger.py`: `{mods, vk}` (RegisterHotKey),
  `{mods, mouse}` (always-on mouse hook, `MouseTriggerMatcher` swallows the
  matching press and release), `null` = cleared (no report entry, no red
  text). `command_wheel` version 2: `hotkey` is the one main trigger,
  default Ctrl+Right click (the formerly fixed path; nothing doubled),
  `extra_hotkeys` up to three more; migration keeps a self-chosen keyboard
  hotkey and the side button as extra hotkeys, drops only the old default
  Ctrl+Alt+Space. Hold and swipe, `tap_open`/`hold_swipe` work with key and
  mouse triggers. Hotkeys assigned twice are refused by both save routes
  (`400 hotkey_conflict` naming both uses) and shown in the WebGUI before
  saving; `POST /api/settings` no longer overwrites `command_wheel` with
  the page's stale copy. See `docs/hotkey-config.md`). Before:
  `0.7.0-dev.48` (remote screen preview stage 1 of 4,
  [Karte 833](http://kanban.thegoodhunter.vps/tasks/833): settings, peer
  messages, lifecycle and a lock that refuses every request with
  `pairing_required` until device pairing exists; no image, see "Remote
  screen preview" below). Before:
  `0.7.0-dev.47` (copied pictures, Viktor 24.11.: a
  picture copied in the browser ("Copy image") or cut out of a program shows
  its thumbnail on the clipboard card like the file previews, transparency
  kept, and pastes again as a picture, also into Paint. The item now keeps
  the registered `PNG` format when present (before only `CF_DIB`: browser
  transparency lost), else the DIB the program placed first (`CF_DIBV5`
  with alpha or `CF_DIB`); setting it puts `PNG` + `CF_DIBV5` + `CF_DIB`
  back. Thumbnails come from the file-preview service and cache
  (`generate_clip_image`, key = content hash); HTML with only an image
  address shows the neutral `IMG` tile and nothing is loaded from the
  network. See `docs/clipboard.md` "Copied pictures"). Before:
  `0.7.0-dev.46` (WebGUI warnings, buttons and fields,
  Viktor 24.11.: red warnings only for real problems of switched-on
  functions, every button with symbol or word plus tooltip, dropdowns and
  fields in the FlowShift style, spacing between Settings sections; see
  "WebGUI warnings, buttons and fields" below). Before:
  `0.7.0-dev.45` (clipboard copy actions back, Viktor
  24.11.: every file entry in the overlay and the WebGUI has the buttons
  `Full path`, `Folder path`, `File name`, `Root name`, `Relative path`
  (row `Copy`, tooltips); each writes exactly that text, one line per file,
  to the Windows clipboard without a new history entry; `Set` still puts the
  files themselves there. Full/folder path come from the private
  `source_paths` of a local copy and are written by the host
  (`clipboard_model.public_card_copy_text` fields `full_paths`,
  `folder_paths`); the card API only gets `file_card.local_paths` (bool), so
  for files from another PC the two buttons are dimmed with the hint "Only for
  files copied on this PC". The dev.40 display switch `Show files as`
  (`clipboard.file_path_display`) is removed: it was not requested, had
  replaced these buttons and was not visible in Viktor's overlay).
  Before: `0.7.0-dev.44` (clipboard file previews, Viktor 23.11.:
  file cards in the overlay and the WebGUI show a preview per file, see
  "Clipboard file previews" below). Before: `0.7.0-dev.43` (body limit per
  writing route on top of the request guard, 16 KiB for `actions/execute` and
  `actions/wheel`, and handler table with central check in `execute_action`,
  see "Web-API origin check and action handlers" below). Before:
  `0.7.0-dev.42` (Web-API request guard: every POST/DELETE needs the local
  Host, the own WebGUI Origin and JSON, every `/api/` GET the local Host; see
  "Web-API request guard" below). Before: `0.7.0-dev.41`
  (clipboard multi-select covers every entry: `All`/`Invert`/`None` act on
  Recent and Pinned alike, Viktor 23.11.; dev.38 had skipped pinned items).
  Before: `0.7.0-dev.40` (clipboard overlay fixes, Viktor 23.11.:
  (1) window drag is host-driven (`overlay_host.DragSession`,
  `bridge_begin_drag`, pywebview `easy_drag=False`): ends on button release
  anywhere, Escape, focus loss; the old page-driven drag kept following the
  mouse when its mouseup was lost; the stored placement follows the move.
  (2) a `Show files as` display switch (removed again in dev.45, replaced by
  the per-entry copy buttons); loose files get their source
  folder name (last part of the private `base`) as root, before all three
  forms were the file name. (3) Card `Copy` writes via
  `perform_windows_write(..., mark_current=False)` (`tray.write_clipboard_text`),
  so the watcher no longer records it as a new item. (4) `GET
  /api/clipboard/items` lists newest first (`clipboard_model.newest_first`),
  the store order was oldest first. (5)/(6) `DismissPolicy`: clicks on the
  overlay's own windows (search field, dropdowns: `WindowFromPoint` +
  `GA_ROOTOWNER`) are inside for the clipboard; the reference foreground of
  a show is read before an own window is hidden and skips own windows
  (`_previous_foreground`); a ~0.6 s settle phase accepts the foreground
  shuffle of the show itself (wheel -> clipboard). Earlier dismissal rules
  (Escape, outside click, Alt+Tab, wheel hub/gaps, hold-and-swipe) unchanged).
  Before: `0.7.0-dev.38` (clipboard multi-select: check several
  items in the overlay and the WebGUI Clipboard tab, All/Invert/None, delete
  at once without confirmation, see "Clipboard multi-select" below). Before:
  `0.7.0-dev.37` (Command Wheel hover: only the sector
  under the mouse or the swipe aim turns blue, all other sectors keep their
  resting look; the 50 % dimming of the others (`DIM_FACTOR` in
  `overlay_native_wheel.wheel_scene`, `.sector--dim` in `overlay.css`) and
  the 90 ms opacity/fill transitions of the WebView2 wheel are gone, Viktor
  22.11.: fast mouse moves looked like flicker). Before: `0.7.0-dev.36`
  (Command Wheel drawn natively in its own
  layered window with `UpdateLayeredWindow` per-pixel alpha instead of
  WebView2; DWM corner rounding/backdrop/border switched off and read back;
  see "Overlay host" below). Before: `0.7.0-dev.35` (installer/updater: one install lock for
  manual install, update runner, in-program updater and uninstaller; the
  installer stages and checks the new files before it swaps the program
  folder and keeps the previous one until the new version runs; the rollback
  copy is never deleted on a failure; no automatic update right after a
  manual install. Before: `0.7.0-dev.34` (overlay: per-pixel alpha via
  `transparent=True` + black form + DWM blur-behind instead of the colour key,
  on-screen pixel measurement after every show (`overlay pixel check`),
  `POST /api/overlay/probe`; `0.7.0-dev.33` set the WebView2 background and
  form colour key on the WinForms UI thread, no dark root `color-scheme` in the
  overlay page, region also on the child windows, every overlay window listed
  in `flowshift.log`; `0.7.0-dev.32` tried the WebView2 background from the
  worker thread; `0.7.0-dev.31` fixed the automatic update
  "access denied" on `C:\Program Files\FlowShift`, `0.7.0-dev.30` the overlay
  window region, `0.7.0-dev.29` the development update channel from Forgejo)).
- Current stable release: `v0.7.1` (tag and release commit `8ec6bb0` in
  Forgejo; whether GitHub `releases/latest` already shows it is checked with
  `flowshift-github release plan`). Older note: `v0.6.3` (published; tag-triggered workflow `success`, assets `FlowShift-Setup.exe`, `SHA256SUMS.txt`, `update-manifest.json` verified; the immutable `v0.6.0`, `v0.6.1`, and `v0.6.2` tags exist without releases, see below).
- Server-side live checks (autopilot acceptance lines) read the merged code
  from the read copy `/srv/opencode/lesestand/flowshift` (follows Forgejo
  `main`), e.g. `grep -c input_trigger
  /srv/opencode/lesestand/flowshift/src/python/tray.py`. There is no
  FlowShift copy under `/srv/opencode/werkstatt` (that is the Werkstatt
  service repo); a check there fails with exit 2 (file not found).
  Never pin an exact `VERSION` in such a check (`grep -c 0.7.0-dev.N
  .../VERSION`): parallel tasks merge into `main` in any order and raise
  `VERSION` past it, so the line fails with exit 1 although the code is live
  (hotkeys-with-mouse-buttons follow-up 2: the check asked for dev.50, a
  number of another task, while main stood at dev.52). Check a code marker
  of the feature instead, e.g. `grep -c NEEDS_MODIFIER
  /srv/opencode/lesestand/flowshift/src/python/input_trigger.py`.
  Behaviour on Windows is only confirmed by Viktor at the PC.
- Active implementation phase: Phase 4 - Clipboard Overlay and Command Wheel (target `v0.7.0`).
- Active phase specification: `docs/phases/phase_4_clipboard_overlay_command_wheel.md`.
- Phase 4 done so far:
  - `overlay_actions.py`: validated Action Registry (keys actions
    copy/paste/cut/delete/select_all/undo/redo, runtime actions
    open_clipboard/clipboard_sync), wheel config `config["command_wheel"]`
    (pages <= 16 x 8 slots, main hotkey default Ctrl+Right click since
    dev.49, before Ctrl+Alt+Space; exactly one hotkey since dev.51,
    version 3).
  - Web-API: `GET /api/actions`, `POST /api/actions/wheel`,
    `POST /api/actions/execute` (runtime refs `execute_action`,
    `reload_hotkeys`). Fixed `_normalize_runtime_peers` (`/api/peers`,
    `/api/display/layout` raised NameError with configured peers).
  - Web-API origin check and action handlers (dev.43, [Karte 725](http://kanban.thegoodhunter.vps/tasks/725)
    stages 1 and 2): every POST/DELETE first passes the request guard from
    dev.42 (`_guard_request`/`request_rejection`: local Host, own `Origin`
    required, no `Transfer-Encoding`, `application/json`), then
    `_authorize_local_write` with the per-route limit from
    `_write_request_policy`, both before the body is read: 16 KiB for
    `actions/execute` and `actions/wheel`, 1 KiB copy-text, 1 MiB clipboard
    delete, else 64 KiB (413 `<label> request body is too large`).
    `execute_action(action, context=None, channel="web_api")` runs through
    `action_handlers.HandlerRegistry.dispatch`: handler and risk class by
    `kind` (`keys` = L1, `runtime` = L0; a handler without class is refused
    at registration), channel check (`wheel_swipe`/`web_api`, else
    `invalid_channel`), one log line `action check id=… channel=… class=…`,
    then the handler. The tray binds the channel: `wheel_swipe` in
    `_finish_wheel_hold`, `web_api` via `functools.partial` when it registers
    `execute_action` with `web_api.init`; the request body can never set it
    (`validate_execute_request` still allows only `action_id`, `context`).
  - Remote screen preview (dev.48, stage 1 of 4): `remote_preview.py`
    (stdlib only) holds `normalize_settings` for `config["remote_preview"]`
    (`enabled` false, `fps` 5-30/15, `max_width` 480-1920/960, `monitor`
    `cursor`|`primary`|0-63, `cursor_crop`, `window.corner`/`width_px`
    200-1200/480), `parse_message` for `preview_request|accept|reject|stop`
    (2 KiB, session id <= 64 plain characters, ranges), `PreviewSession`
    (`idle -> requested -> streaming -> stopping -> idle`; `streaming` only in
    tests) and `preview_authorization`, which always returns
    `(False, "pairing_required")` and is the single exchange point for
    pairing ([Karte 722](http://kanban.thegoodhunter.vps/tasks/722)).
    Capability `remote_preview` in `hello` only while enabled; after a WebGUI
    change `announce_remote_preview_capability` sends a fresh `hello` and a
    repeated `hello` only updates that flag. `tray._notify_fwd_state(...,
    True)` (hotkey/tray and edge) calls `_preview_request`; `peer_handler`
    dispatches `preview_*` to `_handle_preview_message` (target: always
    `preview_reject`; source: `rejected` + log line
    `remote_preview rejected reason=pairing_required`, an accept is answered
    with `preview_stop`). `_preview_stop` in `deactivate_forward` (covers
    edge return/cancel), the `finally` of `peer_handler` (only for the socket
    the request went over) and `request_shutdown`. `GET /api/status` has
    `preview_state`/`preview_reason`; `/api/settings` reads and writes
    `remote_preview` (partial merge, invalid or unknown field -> 400
    `invalid_remote_preview`, nothing stored). WebGUI: Settings > Remote
    Preview (`RemotePreviewSection.jsx`), Dashboard card "Remote Preview".
    Capture, transfer and window followed in `0.7.6-dev.1`/`0.7.7-dev.1`
    (see the top of this file); still no extra port.
  - Overlay host: per-mode sizes (`overlay_geometry.MODE_SIZES_CSS`, wheel
    360x360 centered on the cursor, clipboard 420x520 next to it, clamped;
    a wheel shifted at a screen edge moves the cursor onto its hub). The
    native window is clipped with `SetWindowRgn` to the visible shape
    (`overlay_geometry.overlay_shape_polygons`): wheel = ring sectors of the
    current page plus the hub page pill, clipboard = rounded panel; hub,
    gaps and corners are transparent and click-through. React reports page
    changes via `overlay_event("wheel_page")`.
    The form itself is opaque (`background_color="#111827"`, pywebview has no
    reliable per-pixel alpha on Windows), so without the region Viktor saw the
    whole dark square (dev.29, 20.11.). The region was skipped silently when
    `window.native.Handle` did not resolve. Since dev.30 the host reads the
    HWND as `IntPtr` or int (`native_handle_value`), falls back to its own
    top-level window titled `FlowShift Overlay` (`_Win32.own_window`), checks
    after `window.show()` with `GetWindowRgn` that the region is still set and
    re-applies it once (`_ensure_shape`). Failures are logged as
    `overlay host: overlay host shape ... (failed|re-applied after show|missing after show)`.
    dev.31 live (Viktor 20.11. 18:12): square still visible although no
    failure line was logged, i.e. the region was set and kept. Cause: pywebview
    sets the WebView2 `DefaultBackgroundColor` opaque to #111827, and WebView2
    (DirectComposition) is not reliably clipped by the window region. Since
    dev.32 `_clear_webview_background` sets it to `Color.Transparent` on the
    UI thread before the first show; the region stays for click-through.
    The control is resolved as pywebview stores it, `native.browser.web_view`
    (fallback `native.webview`, `webview2_control`); logged as
    `overlay webview control path=...`, on failure with `native attrs=...`.
    INFO diagnostics in `flowshift.log`: `overlay webview background
    transparent=ok alpha=0`, `overlay shape set ... hwnd= placement= dpi=
    window= window_dpi= exstyle= polygons= setwindowrgn= region= box=`,
    `overlay shape after show ... kept`, `overlay window tree ... children=`.
    dev.32 live (Viktor 20.11. 21:15): square still visible; log
    `transparent=failed (CoreWebView2Controller members can only be accessed
    from the UI thread ... get_DefaultBackgroundColor)`, region set and kept
    (hwnd 0x130ecc, 360x360, dpi 96, `region=3`). Since dev.33: all WebView2
    and form reads/writes run inside `form.Invoke`; the form gets
    `BackColor`/`TransparencyKey` = `OVERLAY_KEY_COLOR` #111827 (layered
    colour key); `overlay.css` moved `color-scheme: dark light` from `:root`
    to `body` (a dark root colour scheme makes Chromium paint the canvas
    dark despite the transparent background); the region is also set on every
    child window; `overlay window top|child hwnd= class= pid= rect= visible=
    region= exstyle=` lists all windows of the host process once per host.
    dev.33 live (Viktor 21.11. 21:42): square still visible although every
    line reported success (`transparent=ok ui_thread=1 alpha=0
    form_key=#111827/a255 layered=1`, region on the only visible window and
    all five children, kept). The page has no frame/card behind the wheel
    (checked `overlay.css`). Since dev.34 the colour key is gone: the form is
    created with pywebview `transparent=True` (WebView2 alpha 0 from the
    start; the host clears `window.transparent` in `before_show` so pywebview
    no longer shows the hidden window on navigation), paints black
    (`OVERLAY_FORM_COLOR`) and gets `DwmEnableBlurBehindWindow` with an empty
    blur region (per-pixel alpha, as winit/tao do). Log:
    `overlay webview background transparent=ok strategy=alpha ui_thread=1
    alpha=0 form=#000000/a255 form_key=#000000/a0 layered=0 blur=ok`.
    The screen is now measured: desktop under the hidden window before the
    show, the same points 0.4 s after it (`overlay pixel mode= point= ...
    below= shown= result= source= hit=` per point, then `overlay pixel check
    mode= verdict=ring_only|panel_only|square_visible|background_visible|
    nothing_drawn|unknown ... clear= clickthrough= drawn= painted= region=
    rects=`). `POST /api/overlay/probe {"mode":"command_wheel"|"clipboard"}`
    triggers the same measurement.
    dev.34 live (Viktor 21.11. 23:33, "Das Rechteck ist immer noch da"):
    his screenshots show a ~356x356 rounded rectangle in #202020 with the thin
    light Windows 11 window border; sector fill #141920 is exactly
    rgba(19,24,32,0.9) over #202020, gaps #202020: the page is transparent,
    but DWM composes it onto a window surface that neither region nor
    alpha/blur removes. Since dev.36 the wheel no longer uses WebView2:
    `overlay_native_wheel.py` draws it with GDI+ into a 32-bit premultiplied
    bitmap and hands it to a `WS_POPUP` + `WS_EX_LAYERED|TOPMOST|TOOLWINDOW`
    window via `UpdateLayeredWindow(ULW_ALPHA)` on its own thread and message
    loop. Alpha-0 pixels show the desktop and pass clicks through; no window
    region. `DWMWA_WINDOW_CORNER_PREFERENCE=DONOTROUND`,
    `DWMWA_BORDER_COLOR=NONE`, `DWMWA_SYSTEMBACKDROP_TYPE=NONE` are set and
    read back (also on the WebView2 form for the clipboard panel). Hover
    spotlight, aim, mouse-wheel paging (`overlay_event wheel_page`), labels,
    error text and the two page dots are drawn natively; a click posts
    `/api/actions/execute {source: command_wheel}` like the React wheel. The
    clipboard panel stays WebView2. If the native window cannot start or
    paint, the host logs it and falls back to the WebView2 wheel. Log:
    `overlay native wheel ready hwnd= exstyle= corner=set:/read: border=
    backdrop= paint=updatelayeredwindow`, `overlay native wheel shown ...
    dwm_corner= dwm_backdrop=`, `overlay shape native ... region=none`,
    pixel check with `strategy=native_layered` and `dwm_corner=`. Not yet
    verified on Windows: done only when the corner pixels read `result=clear
    source=below` (not #202020).
    Viktor decided (20.11. 17:58): the two page dots in the hub stay visible
    ("sie indizieren die Seiten des Commandwheel"), the rest of the hub is
    see-through (current region: hub pill only).
  - Dismissal (`overlay_host.DismissPolicy`, 30 ms polling, no hook): the
    overlay no longer needs the foreground. The old focus watcher closed it
    after 0.75 s whenever Windows refused `SetForegroundWindow` (dev.22 bug,
    wheel and clipboard). It now closes only on a new Escape press, a new
    mouse press outside the visible shape, or another window becoming
    foreground. Every close is logged by the controller as
    `overlay_hidden reason=<escape|outside_click|focus_lost|close_button|action|runtime|swipe|swipe_center|tap_off> mode=<mode>`.
    `window.flowshiftOverlay.hide()` unmounts the React views on hide, so a
    hidden clipboard overlay stops polling. Outside clicks currently also
    reach the window below (region click-through); swallowing them would
    need a low-level mouse hook and is an open decision for Viktor.
  - Hold and swipe (dev.26, `wheel_gesture.py`): hotkey (registered with
    `MOD_NOREPEAT`), Ctrl+RightClick and the optional mouse side button
    (`command_wheel.trigger.mouse_button` none/x1/x2, unassigned keeps
    back/forward) open the wheel with `data.hold`; the runtime reports the
    release as IPC `wheel_release {held_ms}` (hotkey release by
    `GetAsyncKeyState` polling, mouse release from the trigger hook). The host
    highlights the sector in the cursor direction while held
    (`window.flowshiftOverlay.aim`), ignores mouse presses during the hold and
    answers `wheel_released`: tap (< `hold_ms`, default 250) keeps it open for
    clicking (or closes with `tap_off` when `tap_open` is off), a hold runs the
    sector in that direction (`swipe`, direction only, 30 CSS px dead zone ->
    `swipe_center`). The runtime waits up to 1 s for released modifiers, then
    `execute_action(source=wheel_swipe)`. WebGUI Settings > Command Wheel edits
    side button, tap, hold and threshold (`trigger`, `400 trigger_disabled`
    when both are off). While forwarding no trigger opens a local wheel.
    The curated release payload was missing `hotkey_status.py` (tray import
    would fail in a packaged build); it and `wheel_gesture.py` are now listed
    in `build_release.ps1` and checked by `test_release_packaging.ps1`.
  - Overlay hotkey status (dev.24, `hotkey_status.py`): `register_runtime_hotkeys`
    records every clipboard/wheel registration; a busy combination
    (`RegisterHotKey` error 1409, e.g. Win+V, Ctrl+Win+V, Ctrl+Alt+Space on
    Viktor's laptop) is published as `GET /api/status` -> `overlay_hotkeys`
    with a plain-text message and the working alternative, shown once per new
    conflict set as a tray balloon (+ tooltip hint), as Dashboard banner and
    list, and next to each hotkey in Settings. The clipboard overlay hotkey is
    configurable (`clipboard.overlay_hotkey`, default Ctrl+Alt+V, Settings >
    Clipboard; must differ from the wheel hotkey, `400 hotkey_conflict`).
    WebGUI modifier bits now match the runtime (Shift=2, Alt=4; before, a
    WebGUI "Ctrl+Alt" was stored as Ctrl+Shift). Captures into the local
    history are no longer announced like a peer (no more
    `clipboard announcement failed -> local`). Win+V/Ctrl+Win+V are not
    intercepted via the keyboard hook (Viktor 18.11.: Ctrl+Alt+V suffices).
  - React overlay: `OverlayShell` routes `command_wheel` -> `CommandWheel`
    (SVG sectors <= 8, cyclic mouse-wheel paging, dots, spotlight hover),
    `clipboard` -> `ClipboardOverlay` (fixed-height list, async polling + SSE,
    same list node and scroll offset across refreshes, Set/Get/Pin/Delete,
    legacy + stream V2 progress via `clipboardFormat.js`), diagnostic card only
    with `data.diagnostic === true`.
  - Stream V2 telemetry reports privacy-safe current-file name, one-based file
    ordinal/count, independent current-file and total bytes/percent, rate,
    `HH:mm:ss` ETA and last completed-file duration. Batch cards render separate
    current and total bars; single-file and non-file cards render one bar.
  - `tray.py`: Ctrl+Alt+V, Ctrl+Win+V and (opt-in) Win+V open the clipboard
    overlay; global Ctrl+RightClick (always-on mouse-only hook
    `WheelTriggerHook`, swallows only the Ctrl right click, inactive while
    forwarding), Ctrl+RightClick on the tray icon or the configurable
    wheel hotkey (`ID_HK_WHEEL`) opens the wheel; `execute_action` hides the
    overlay, restores the remembered foreground window and enqueues key events
    into `inject_queue`; runtime actions open the clipboard overlay or send the
    profile manifest. The Tkinter clipboard tab/window and `gui.py --clipboard`
    entry have been removed.
  - WebGUI Settings includes `CommandWheelSection`: it loads the validated
    registry/wheel, edits ordered pages and slots within server limits, captures
    the wheel hotkey with shared hotkey-format helpers, and saves through
    `POST /api/actions/wheel` so the runtime immediately re-registers it.
  - WebGUI `ClipboardView` keeps its list DOM node and scroll offset across
    item/progress refreshes, rejects stale overlapping profile responses, and
    renders legacy plus stream V2 progress through `clipboardFormat.js`; detail
    and list rows share the same polling snapshot.
  - Tkinter retirement prerequisite: WebGUI Settings now exposes the productive
    `persist` and `max_item_gb` controls. `POST /api/settings` normalizes the
    complete clipboard block through `clipboard_model.clipboard_settings`,
    preserves unrelated top-level config, refreshes `istate.hotkeys`, publishes
    status, and requests immediate OS-hotkey re-registration.
  - WebGUI routes are URL-backed; `/clipboard` opens the Clipboard tab directly
    and the HTTP server serves the SPA there. The tray Clipboard menu entry opens
    that route; tray double-click and Web GUI still open the dashboard. Current
    architecture, clipboard and manual-test documentation describes the React UI.
  - Public clipboard card contract: `GET /api/clipboard/items` returns
    whitelisted `public_card_item` rows (relative `file_card` summary, bounded
    previews/names, `is_current`, no `files`/`abspath`/`source_paths`/`base`/
    fingerprint data) plus top-level `current_item_id`; item detail returns the
    same public row plus a bounded relative `file_manifest` slice
    (`manifest_offset`/`manifest_limit`). Covered by
    `test_web_api_clipboard.py`.
  - Clipboard presentation: overlay and WebGUI use the shared `ClipboardCard`
    for one type-specific card per history item, separate Recent/Pinned views,
    safe text/file/batch previews, current/download metadata and item actions.
    File cards expose bounded relative root/name/path lists; copy buttons call
    the local-only JSON `copy-text` route, which regenerates text from the
    persisted public fields instead of trusting client content. File detail
    text also uses only validated relative manifest paths.
  - Local clipboard without peer: every capture also lands in the persistent
    `local` history (`This PC`); overlay payload and
    `GET /api/clipboard/profiles` list `local` first; missing profile params
    fall back to `local`; WebGUI and overlay default to it; sync on `local`
    is an ok-noop.
  - Clipboard multi-select (dev.37, Viktor 22.11.): before this, a single item
    was deleted with the card's `Delete` button ->
    `DELETE /api/clipboard/item/<id>?profile=` -> `ClipboardManager.delete_item`
    (marks the id as deleted for receivers, releases leases, cancels transfers)
    -> `ClipboardStore.delete_item` (removes the row, clears `current` if it
    was that item, writes `index.json`, removes the unreferenced object and the
    preview). The WebGUI tab also had `Clear` (confirm dialog, `POST
    /api/clipboard/clear`, removes pinned items too). The history lives in
    `%ProgramData%\FlowShift\clipboard\profiles\<profile>\index.json` plus
    `objects/<sha256>` and `previews/`. Now both views share
    `clipboardSelection.js` (`useClipboardSelection`) and
    `ClipboardSelectionBar.jsx`: checkbox per card, Ctrl-click toggles,
    Shift-click range, `N of M selected` as text, then four icon-only buttons
    (inline SVG in Font Awesome style, since the overlay does not load Font
    Awesome; each has `title` and `aria-label`, hit area 32 px WebGUI / 28 px
    overlay): check-square `All` (Ctrl+A), arrows `Invert` (Ctrl+I), empty
    square `None` (Ctrl+Shift+A), trash can `Delete selected` with the count as
    a badge (Delete key; greyed out without a selection). The selection spans
    the whole profile (Viktor 23.11.): `All`/`Invert`/`None` act on every
    entry, Recent and Pinned; `useClipboardSelection(scope, visible)` takes
    the search-filtered entries of both tabs as scope (count `M`, All,
    Invert, Delete) and the current tab only for Shift-click ranges.
    Switching tabs keeps the selection; switching profile clears it, a search
    prunes it to the matching entries. Delete is immediate
    and optimistic, one `POST /api/clipboard/delete?profile=` with
    `{"item_ids": [...]}` (central request guard, JSON, at most
    10 000 ids) -> `ClipboardManager.delete_items` -> `ClipboardStore.delete_items`
    (one `index.json` write), logged as `clipboard delete selected profile=
    requested= deleted=`. The single WebGUI `Clear` button is gone; since
    `0.7.4-dev.2` `ClipboardClearBar.jsx` has `Clear clipboard` and `Clear
    pinned` (one area each, `scope=` on the clear route). Selection clicks
    (checkbox, Ctrl/Shift click, Ctrl/Shift double-click) never call
    `pasteItem`; plain double-click and `Set` paste as before. The Windows
    clipboard is never touched by deleting; deleting the `Current` item only
    drops the mark, the content stays pasteable and comes back into the history
    only when copied again (the watcher reacts to new clipboard sequence
    numbers only).
  - Clipboard file previews (dev.43, Viktor 23.11.): before this, file cards
    showed only the `FILE`/`FILES` badge and names. Now
    `clipboard_file_preview.FilePreviewService` (created in `tray.py` as
    `_file_previews`, passed to `web_api.init(file_previews=...)`) answers
    `GET /api/clipboard/file-previews/<item>?profile=&count=` at once
    (`pending|ready|missing`, kind `image|animated|video|icon|none`, no
    paths) and generates on one background thread into
    `%ProgramData%\FlowShift\clipboard\previews` (`<key>.json` + `.still` /
    `.anim`; key = sha256 of path, size, mtime, size class; limit
    `clipboard.file_preview_cache_mb` default 128, oldest first down to 80 %,
    entries older than 30 days and stale `.tmp-*` removed). Images: Pillow
    thumbnail (JPEG draft decode, max 80 MP, sources over 64 MB only get the
    type icon). GIF/APNG/animated WebP: detected by bounded header parsing,
    scaled animated WebP (GIF fallback, max 90 frames, sources up to 32 MB).
    Videos: Windows shell thumbnail (`IShellItemImageFactory`, ctypes) as
    still; `GET /api/clipboard/file-preview/<item>/<index>/video` streams the
    copied mp4/m4v/mov/webm/ogv with HTTP Range for a muted hover clip (first
    4 s in a loop). Everything else: shell icon of the file, or the type icon
    by extension (`SHGetFileInfoW`) for remote items without local files.
    Missing, moved, changed (size/mtime differ) or locked files answer
    `missing` (retry after 15 s), the UI shows a neutral tile with the
    extension. WebGUI: `clipboardPreview.js`, `ClipboardFilePreviews.jsx`
    (loads when the card scrolls into view, polls while pending); single
    file = preview in the icon slot, batch = first 4 tiles plus `+N`;
    tooltips show the relative path. Settings > Clipboard: `Animated File
    Previews` (Always/Hover, `file_preview_animation`), `Video Preview on
    Hover` (`file_preview_video_hover`), `File Preview Cache (MB)`. Uninstall
    without `-PurgeData` removes the preview cache too. Tests:
    `test_clipboard_file_preview.py`, `ClipboardFilePreviews.test.jsx`.
  - Copied pictures (dev.47, Viktor 24.11.): `clipboard_win.read_image`
    picks the source with `pick_image_source` (registered `PNG`/`image/png`
    first, trimmed with `clipboard_image.trim_png`; else the DIB the program
    placed first by `EnumClipboardFormats` order, `CF_DIBV5` or `CF_DIB`, as
    BMP). `ClipboardManager.capture_image` stores mime `image/png` or
    `image/bmp`, display name `Bild WxH` from `clipboard_image.image_size`.
    `set_image` writes `clipboard_image.paste_formats`: PNG item = exact
    `PNG` (both registered names) + `CF_DIBV5` (alpha) + `CF_DIB` (on white,
    both via Pillow; without Pillow only `PNG`), BMP item = its DIB
    (`CF_DIBV5` when the header is V5). Write suppression still matches
    because the read-back returns the same PNG bytes. Card thumbnail: the
    file-preview routes accept `image`/`gif` items, `FilePreviewService`
    answers one row with `source: "clipboard"` and enqueues a `clip` job
    that reads the stored bytes on the worker (`web_api._clip_image_loader`);
    `generate_clip_image` (Pillow, else `bmp_thumbnail_rgba` sampling only
    the output pixels, PNG pass-through up to 4 MB), cache key
    `clip_image_key(sha256, px)`, same cache limit and cleanup. Not on this
    device / damaged: neutral `IMG` tile. HTML items with only `<img>` get
    `metadata.image_only` (`clipboard_html.html_is_image_only`) and the
    neutral tile; the HTML detail iframe gets a CSP that blocks network
    loads (`clipboardPreview.offlineHtml`). The never-working PPM card
    thumbnail of the WebGUI (`api.getThumbnail`) is removed; the
    `/api/clipboard/thumbnail` route stays for the legacy GUI. Tests:
    `test_clipboard_image_preview.py`, `test_clipboard_sync.py` (PNG
    roundtrip), `ClipboardFilePreviews.test.jsx`.
  - WebGUI warnings, buttons and fields (dev.46, Viktor 24.11., WebGUI
    only, no behaviour change): red only for real problems of switched-on
    functions. `HotkeyStatus.hotkeyEntryLevel` sorts every overlay hotkey
    entry into `ok`/`notice`/`conflict`/`off`: the extra Ctrl+Win+V shortcut
    (`clipboard_ctrl_win_v`, Windows 11 owns it) is a neutral `notice`, Win+V
    is left out while `intercept_win_v` is off and all clipboard slots while
    the clipboard is off (Settings page passes its settings); the Dashboard
    banner lists only `conflict`. Dashboard hotkey table: no action = `not
    assigned` (neutral). Edge-layout warnings (Display tab, Settings) are
    neutral while edge switching is off. Buttons: `ButtonIcon.jsx` draws the
    symbols of icon-led buttons inline (Font Awesome comes from a CDN and
    can be missing): wheel slot `Up`/`Down` (symbol + word + tooltip), remove
    buttons, display picker close, update access save/remove; every button
    and field has a tooltip or name. Pro-only `fa-files` replaced by
    `fa-copy`. `App.css` "Form controls": one look for inputs, dropdowns and
    textareas (`:where` baseline, hover, accent focus ring, own dropdown
    arrow, dark option list via `color-scheme: dark`); `.settings-group`
    has `margin-bottom: 20px` on every page; `.dot` status dots styled.
    The tray balloon for a taken hotkey is unchanged (not WebGUI).
    Same version, stream V2 receiver fix (found by the CI smoke
    `test_clipboard_stress_v2` disk-full test): `IncomingTransferStage.
    _terminal_failure` now commits the retryable `failed` journal before it
    publishes `state == "failed"`. Before, a status poll or a racing resume
    request could see a failed stage whose on-disk journal still said
    `receiving` (resume then rejected as `transfer_terminal`).
- Last completed phase specification: `docs/phases/phase_3_clipboard_transfer_hardening.md`.
- Phase 3 toolchain and dependency modernization is complete.
- The productive legacy clipboard path and binding V2 target architecture are
  documented in `docs/clipboard_transfer_v2.md`.
- Capability negotiation, metadata-first schema-2 capture, canonical batch
  manifests, centralized Windows path validation, and the persistent
  thread-safe transfer-session foundation are implemented.
- Strict typed V2 JSON-control and raw binary-payload framing is implemented,
  including incremental parsing, absolute read deadlines, protocol limits,
  SHA-256 chunk verification, and serialized per-socket writes; it carries the
  productive V2 channel.
- Bounded V2 flow control is implemented as a transport-neutral foundation:
  global and per-peer admission, count/byte-bounded send and receive queues,
  per-transfer in-flight windows, finite ACK deadlines, strict cumulative ACKs,
  batching by bytes/chunks/time/file completion, and slow-receiver loopback
  coverage, including separate verified and durable offsets plus restored sender
  windows; the productive transport uses it.
- The productive legacy transfer queue rejects duplicate IDs and releases
  terminal, rejected, cancelled, and shutdown job closures.
- Transport-neutral direct V2 file streaming and receiver staging are
  implemented. Sources are opened one at a time, read once sequentially, hashed
  during transfer, and revalidated by path and open-handle fingerprint. Incoming
  data is written sequentially to private index-based `.part` files, flushed,
  `fsync`ed, size/hash/fingerprint verified, and atomically renamed per file to
  `.verified` before a finalized manifest revision is returned. Typed-channel
  tests exercise bounded queues, cumulative ACKs, slow receiver backpressure,
  and exact staged bytes.
- Transport-neutral persistent V2 resume is implemented with strict canonical
  incoming/outgoing journals, generation-CAS atomic commits, startup inventory
  and quarantine, checkpoint batching, durable ACK progress, source/partial
  prefix re-hashing, sender/receiver/dual restart reconstruction, tail
  truncation, pause/cancel/purge states, and rename/commit crash reconciliation.
  Productive resume messages and V2 routing remain open.
- Transport-neutral V2 preflight and shared per-file publication are implemented.
  Accepted estimates bind manifest/transfer and durable resume evidence; source
  reads and stage allocation are gated. Same-volume hardlink publication reuses
  receiver hash/change-time evidence, retains retry pins, and commits the same
  history item plus durable receipt before journal completion and stage cleanup.
  Index-write failures, restart finalization, completed cleanup, explicit purge,
  cross-profile dedup/GC, Windows restored-mtime tampering, lock contention, and
  corrupt-index recovery have focused end-state tests. Legacy-only indexes stay
  schema 2; V2 receipt indexes use schema 3. Journal schema 1 migrates with backup
  and CAS generation increment to schema 2; old stage-only completion becomes
  finalizing. V2-only objects are not advertised as legacy ZIP payloads.
  Automatic GC, provider/cache transitions, materialization, runtime preflight
  routing, and productive network activation remain open.
- V2 materialization is implemented (`clipboard_materialize_v2.py`) and wired
  into `ClipboardManager.materialize_files_result` for `object_manifest_v2`
  items: same-volume hardlinks with device/inode confirmation, verified
  streaming copy fallback (cross-volume, unsupported FS, permission, link
  failure), staged build plus atomic rename into the lease directory, `.active`
  markers and `set_lease`, no ZIP output; lease release unlinks only the
  materialization while shared objects remain.
- V2 availability is two-level: load/listing/`known_hashes`/provider state use
  cheap `item_is_deliverable` (regular file + exact size, no payload reads);
  delivery (`v2_manifest_for_item`) and publication verification rehash.
- V2 cache eviction is integrated: V2 receipts record a received-cache entry
  (content identity, `payload_size = total_size`); eviction sets the item to
  `missing`, marks the local provider `unavailable`, prunes the receipt in the
  same index write, and runs reference-aware GC that references objects only
  from deliverable items (pins/hardlinks protect via link count). Runtime
  eviction now removes only the LRU excess over `cache_max_mb`; the previous
  unbounded eviction while under budget was a latent legacy defect.
- Lease retirement is productive: `tray.clipboard_watcher` and
  `perform_windows_write` call `retire_leases_for_sequence`; stale leases keep
  their tree until `cleanup_leases(clipboard_temp_cleanup_max_age_hours)`.
  The temp cleanup settings key mismatch is fixed.
- Preflight V2 and the update idle gate are wired in the runtime:
  `ClipboardManager.preflight_stream_v2_receive` / `prepare_stream_v2_receive`
  (real free space, no stage or journal on rejection, `disk_full` keeps the
  journal retryable with partials) and `transfer_activity_state` feeding
  `activity_snapshot` so the updater `WAITING_FOR_IDLE` loop defers; durable
  V2 `paused`/`waiting_reconnect` stages allow updates, legacy paused jobs block.
  Journal store convention: `<store_root>/journals`.
- Cancellation, timeouts, progress, and cache-disabled materialization are
  implemented for the receiver side (`clipboard_transfer_control_v2.py`:
  `TransferTimeouts`, `DeadlineTracker`, EWMA `TransferRateTracker`).
  `ClipboardManager.cancel_stream_v2_session` works in every phase (journal
  `cancelled`, partials purged after peer ACK or `final_complete_ack` timeout);
  `run_stream_v2_maintenance` is ticked from `tray.clipboard_watcher`;
  `stream_v2_status` is exposed under `diagnostics()["stream_v2"]`
  (`/api/clipboard/status`) with relative file names only. Timeout settings:
  `clipboard_transfer_v2_<name>_timeout_s`. With `cache_received_payloads`
  off, V2 items publish uncached, materialize into the lease tree, are retired,
  and their objects are collected at lease end. Sender-side `manifest_ack` /
  `window_ack` deadlines are live in the outgoing session.
- The V2 transport is productive (`clipboard_transport_v2.py`): both peers
  advertise the capability in hello; `tray.py` selects the strategy
  (`select_clipboard_transfer_strategy`) and hands it to the manager together
  with a channel dialer; the copy path (`_on_request`) starts
  `OutgoingTransferSession` when negotiated, else legacy ZIP. Control messages
  (offer/accept/reject/resume/cancel/cancel_ack) travel on the legacy link;
  payload uses a dedicated socket (channel hello + single-use nonce, typed
  frames, cumulative window ACKs, complete/complete_ack). Receiver dispatch:
  offer -> `prepare_stream_v2_receive` -> `ReceiverSession` -> publish via
  `publish_stream_v2_session` with legacy `make_current`/`enforce` semantics.
  Disconnect -> `waiting_reconnect` -> resume from durable offsets. Peer
  cancels are always ACKed, also for terminal sessions (resume/cancel race).
  Setting `clipboard_transfer_v2_force_legacy` (default false) forces legacy.
- Restart resume is implemented on both sides. Receiver restart: a
  `T_RESUME_REQUEST` reopens the incoming journal via
  `prepare_stream_v2_receive(resume=True)`. Sender restart:
  `ClipboardManager.resume_outgoing_stream_v2(identity)` (called from
  `on_peer_connected`) scans `journals/outgoing`, restores resumable journals
  (`OutgoingTransferSession.restore`, identity/digest checked with
  `validate_resume_match`) and re-offers them with `T_RESUME_REQUEST`; terminal
  leftovers are purged; journals whose source item vanished or changed are
  purged and the peer receives `T_CANCEL(source_missing|source_changed)`.
  A `T_CANCEL` for a transfer without a live session purges an orphaned
  incoming journal/stage (`_purge_orphan_incoming_stream_v2`). A restart counts
  as one resume attempt; `MAX_RESUME_ATTEMPTS` is 128 (cumulative, not reset on
  progress). Retry counts are persisted in the outgoing journal. Receiver
  session stage mutations are serialized through the session lock (cancel vs.
  in-flight `accept` race). A `failed` receiver session with a retryable
  `failed` journal (disk full) accepts a resume request. An unchanged published
  V2 row may be metadata-refreshed by a peer manifest (`_add_item_locked`);
  previously the refresh raised and dropped the whole peer message.
- Known limitations: `resume_inventory` lower-device-id coordination and
  provider failover remain planned; V2 sessions are not mirrored as legacy
  `TransferJob`s (decision: the section-22 status API is
  `diagnostics()["stream_v2"]`, no legacy GUI mirroring in Phase 3); the
  sender's local item stays provisional (revision 0); during update
  maintenance `_begin_incoming_operation` admits only legacy continuations, so
  V2 cancel/cancel_ack are deferred. Lease `pending_write` persistence before
  the clipboard write and startup revalidation of unbound leases remain
  planned. Cross-host channel dialing (`hello.port`) is only exercised on
  localhost. Journal commits validate and digest every entry (about 3 commits
  per file), so batches of several hundred small files approach the default
  `final_complete_ack` timeout; the sender holds its session lock during ACK
  journal commits. Incoming journals whose sender never re-offers and never
  cancels are not timed out without a live stage. A premature duplicate
  `cancel_ack` can let the receiver purge before an in-flight resume request
  arrives (then bounded by the preflight timeout).
- The immutable `v0.5.3`, `v0.6.0`, `v0.6.1`, and `v0.6.2` tags remain unchanged; their release workflows failed and created no release. `v0.6.2` passed the full 627-test regression on CPython 3.14.6 and failed only in `worker_smoke_test.py`: the `activate` control call used a 2 s socket timeout while the hook thread start is bounded by 5 s; the smoke test now allows 15 s, prints the activation latency and dumps the runtime logs on abort (no productive change). `v0.6.1` failed at tag/VERSION validation because commits `8995b8c` and `9678b2b` did not update `VERSION` (bookkeeping error, `VERSION` stayed `0.6.0`). `v0.6.0` failed only in CI (CPython 3.14.6, runner TEMP with 8.3 short names): `safe_target_path` test compared against `Path.resolve()`, and the status-polling stress test used the 8 s FAST final-ack deadline; both tests were corrected, no productive change.

## Agent structure

- Permanent rules live in `AGENTS.md`.
- The active phase is tracked in `TODO_CURRENT.md`.
- The active phase specification is referenced from `TODO_CURRENT.md`.
- `HANDOFF_CURRENT.md` is the compaction checkpoint and operational snapshot.
- Run full repository regression only before a stable release.
- Use focused tests during individual slices.

## Current setup state

- Release CI uses CPython 3.15.1 and Node.js 24.18.1 LTS; dependency CI also
  tests Node.js 26.5.1 Current.
- GitHub Actions are immutable SHA pins and Dependabot covers Actions, npm, and
  Python dependencies.
- Runtime Python dependencies and audit tooling are fully hash-locked; direct
  npm dependencies and npm 12.0.2 are exact and package-lock v3 is committed.
- WebGUI development dependencies use Vite 8.3.5 and Vitest 4.1.12; resolved
  source-map-js 1.2.2 and undici 8.12.3 leave `npm audit` at zero findings.
- The installer accepts supported 64-bit CPython 3.11-3.15. When Python is
  missing it downloads the official CPython 3.15.1 x64 installer and verifies
  the published SHA-256 before execution. It preserves user ownership and
  requires hashed dependencies.
- Python search (dev.28, fix for "Python not found" after the WebGUI build on
  Viktor's laptop with Python 3.13.2): the old probe
  `& $py -c '...print(f"...")' 2>&1` can never succeed under Windows
  PowerShell 5.1 (inner double quotes reach Python unescaped -> SyntaxError;
  stderr + `$ErrorActionPreference = 'Stop'` -> swallowed exception). Setup.exe
  and the updater always use 5.1; the `.bat` path uses 5.1 whenever it does not
  self-elevate into `pwsh`. The new `Invoke-PythonProbe` starts each candidate
  as its own process (`-I -c` probe without quotes, stdin closed, PYTHONHOME/
  PYTHONPATH/VIRTUAL_ENV removed, 20 s limit) and logs per candidate
  `python candidate <path>: exit=.. time=..s stdout=.. stderr=.. -> <verdict>`.
  Candidates: py/python/python3 on PATH, `%SystemRoot%\py.exe`, PEP 514
  registry, `Program Files[ (x86)]\Python3*`, `%LOCALAPPDATA%\Programs\Python\Python3*`
  (no recursive Program Files search, FlowShift's own venv excluded); the real
  `sys.executable` builds the venv. The log also records the PowerShell host.
- Installer order (dev.28): WebGUI build -> Python check -> Python install only
  if nothing usable exists (announced with version, target folder and duration;
  no download if `Program Files\Python315\python.exe` already exists; download
  300 s limit, setup 600 s limit with a progress line every 15 s, setup log
  `%ProgramData%\FlowShift\logs\python-setup.log`) -> stop the running
  FlowShift -> replace files. A failure before the file step leaves the old
  installation untouched; the failure box ends with a `Status :` line saying so
  and whether the old FlowShift answers again (`/api/status` version).
  Native calls with stderr (venv, pip, import smoke, NSSM) go through
  `Invoke-NativeCapture`.
- Tests: `src/python/test_installer_python_probe.py` (no Windows: reproduces the
  PowerShell 5.1 argument passing and the old SyntaxError, runs the real probe
  text, checks step order and failure note) and `test_install_python_probe.ps1`
  (Windows, also in release CI: real installer functions, WebGUI build step
  then Python search under `Stop`, hostile PYTHONHOME, timeout, failing
  candidate; `-RealWebGuiBuild` uses `install_webgui.ps1`).
- The packaged end-user path remains Node-free.
- One installer for program and WebGUI: `install_flowshift.ps1` always
  replaces `%ProgramFiles%\FlowShift\webgui` from the prebuilt, VERSION-stamped
  `webgui/dist` (Vite plugin `flowshift-version-stamp` writes `dist/VERSION`),
  stops/restarts a running FlowShift, keeps `%ProgramData%\FlowShift`, asks
  nothing except UAC (`-Interactive` opt-in) and finally verifies that the
  running runtime reports the same VERSION as the WebGUI and serves
  `index.html` + `overlay.html`. `install_webgui.ps1` is only an internal build
  helper (never installs Node.js); the separate WebGUI bat/uninstaller entry
  points are removed. Setup.exe runs only `install_flowshift.ps1`;
  `build_release.ps1` requires `webgui/dist/VERSION` = VERSION; the updater
  health check requires `overlay.html` and `status.webgui.ok` for the target
  version. The uninstaller asks nothing, removes program + WebGUI and keeps
  user data unless `-PurgeData`.
- Runtime WebGUI check (`webgui_health.py`, `status.webgui`): missing
  `overlay.html` blocks the overlay host start and shows a tray balloon; version
  mismatch/unversioned WebGUI shows tray balloon + dashboard warning. The
  overlay controller backs off 1/2/5/15/30/60 s also before the first ready host
  and gives up for 10 min after 5 failed starts (`overlay.gave_up`).
- The curated release payload includes `web_api.py`, `overlay_actions.py`, and
  the other productive Python modules; its contract test imports them directly
  from the staged payload.

## Productive path

- `src/python/tray.py --tray` is the productive Windows runtime.
- `webgui/` is the React/Vite settings UI (the settings interface; new
  settings go only here) and diagnostic overlay shell.
- The legacy tkinter GUI `src/python/gui.py` was removed in `0.7.2-dev.3`
  (Viktor 26.11.); the WebGUI is the only settings interface.

## Repository rules (see `AGENTS.md`)

- Development source is Forgejo `private-platform/flowshift` (`main`); GitHub
  receives only releases approved by Viktor.
- Update channels (dev.29): `stable` = GitHub `releases/latest` (stable only,
  FlowShift-Setup.exe; default of every new installation; needs no Git,
  Node.js or Forgejo access; checked at start and every 6 h since dev.52;
  publication only via `scripts/publish_github_release.py` after Viktor's
  approval); `development` = merged state of Forgejo
  `private-platform/flowshift` branch `main` at
  `http://forgejo.thegoodhunter.vps` (`update_model.FORGEJO_*`). No package
  build, no Forgejo runner, no workflow (Viktor 19.11. 22:09). Check:
  `GET /api/v1/repos/private-platform/flowshift/branches/main` (commit ID),
  `GET .../raw/VERSION?ref=<commit>`; only if newer the source archive
  `GET .../archive/<commit>.zip` is downloaded once and checked
  (`update_model.validate_source_archive`: ZIP comment = commit ID from
  `git archive`, one top folder, no `..`/absolute/drive paths, size limits,
  required files, VERSION matches). Its size and SHA-256 bind download
  (`updates\downloads\FlowShift-Source-<version>.zip`) and handoff (plan
  `package_kind = source`). `update_flowshift.ps1` unpacks entry by entry to
  `ProgramData\FlowShift\updates\source\<version>`, keeps the old version as
  `Program Files\FlowShift.rollback-<version>`, runs the archive's
  `install_flowshift.ps1 -FlowUpdate -NonInteractive` in the same PowerShell
  host (5.1 or 7), then the usual start + health check + rollback, and logs
  to `ProgramData\FlowShift\logs\update.log` (install steps: `install.log`).
  Moving the program folder aside (dev.31, Viktor's laptop 20.11.: dev.29 ->
  dev.30 failed with "Der Zugriff auf den Pfad C:\Program Files\FlowShift
  wurde verweigert"): the run was elevated (it only logs after
  `Test-Administrator`; the runtime runs via the `FlowShift` task with
  `RunLevel Highest`), but the runner inherited the runtime's working
  directory `Program Files\FlowShift\src\python`, and that alone blocks the
  rename. Since dev.31 `update_handoff` starts the runner with
  `cwd = ProgramData\FlowShift\updates`, the runner switches there itself
  (`Enter-RunnerDirectory`, also for the installer child processes), stops
  processes still running from the program folder (venv python, `tray.py` /
  `overlay_host.py` / `gui.py` under the base interpreter, their WebView2
  children; `Stop-FlowShiftInstallProcesses`, 10 s grace) and retries the move
  5 times; the final error contains `program folder in use`. The runner
  deletes `update_plan.json` right after its ack; the runtime removes any
  leftover plan at startup (`UpdateStateStore.remove_stale_update_plans`) and
  drops file notices whose file is gone. After a failed run the restarted
  runtime reports `last_error.code = update_install_failed` (with `cause`)
  instead of `interrupted_operation`, and `/api/update/status` carries
  `last_install {from_version, to_version, result, finished_at, installed,
  cause}` (`update_manager.classify_install_failure`: program_folder_in_use,
  runtime_did_not_stop, installer_failed, new_version_did_not_start,
  rollback_failed, other); Software Update explains it in plain words with
  what to do. A runtime without administrator rights no longer hands over
  (`not_elevated`, no unattended UAC prompt); the desktop shortcut
  `FlowShift.lnk` now starts the `FlowShift` task (`schtasks /Run`), so the
  runtime always has the task's highest privileges. An installed dev.29/dev.30
  still has the old runner: dev.31 has to be installed once by hand.
  The WebGUI of a source state is built by `install_webgui.ps1`, so Node.js
  24+ must be on the PC; `update_handoff.find_node` checks this before
  FlowShift is stopped (`node_missing`). Minimum updater for source states:
  `SOURCE_UPDATER_MIN_VERSION = 0.7.0-dev.29`; older installs switch once by
  hand. Access token: Windows Credential Manager `FlowShift:forgejo-update`
  (`update_credentials.py`), entered by Viktor once in the WebGUI
  (`POST /api/update/development-access`, write-only), sent only to the
  Forgejo origin (also on redirects); nothing in config.json, repo or
  scripts. The manager re-checks development every 15 min and on a channel
  switch; unreachable Forgejo (VPN off) -> `last_error.code =
  source_unreachable`, quiet, with `last_successful_check_at` kept. A failed
  or rolled-back version is not installed again automatically
  (`automatic_install_held`, read from `last_update_result.json`); a click on
  Install still can. A downloaded package of the other channel is not
  installable (`blocked_reason = channel_changed`). `version.SemVer` ranks
  `0.7.0` above `0.7.0-dev.N`.
- Every change to installed files, dependencies, folders, autostart, registry,
  ports, WebGUI assets or `%ProgramData%\FlowShift` data updates installer,
  updater, uninstaller and `packaging/` in the same task; checks include
  installing over an older installation and a clean uninstall.
- Every task keeps `README.md`, `HANDOFF_CURRENT.md`, `TODO_CURRENT.md`,
  `MANUAL_TEST_CHECKLIST.md` and `docs/` in line with the code.
- Rust (`src/service`, `src/viewer`) remains experimental.

## Verified baseline (release regression for `v0.6.3`)

Run locally on Windows with CPython 3.12 and Node.js 26.5.0 using the exact
release-workflow commands (CI runs CPython 3.14.6 / Node.js 24.18.1):

- `python -m compileall src/python`: clean.
- `python -m unittest discover -p "test_*.py"` in `src/python`: 627 tests OK on CPython 3.12 and 3.13 (the latter with an 8.3 short-name TEMP)
  (one skipped Windows symlink-privilege test), incl. transport V2 (28),
  stress V2 (10: 10k typed frames, 100 disconnect/resume cycles, 200-file
  batch, cancel storm, concurrent status polling, slow receiver window bound,
  disk-full resume, 10 restarts without thread leak, 1k malformed frames,
  >4 GiB offsets), tray localhost E2E (3, real TCP through `peer_handler` /
  `_clip_send` / `_clip_open_channel`), transfer control V2 (24 incl. raced
  purged-journal release), `test_service.py`, updater, WebGUI API, overlay,
  and legacy transfer/sync/streaming suites.
- `worker_smoke_test.py` (activate answered in 0.02 s locally), `e2e_test.py`, `reconnect_stress_test.py 30`,
  `overlay_ipc_stress_test.py`, `overlay_show_hide_stress_test.py`: exit 0.
- `test_update_flowshift.ps1`: 7 passed; all PowerShell sources parse.
- `python -m pip_audit -r requirements.txt`: no known vulnerabilities.
- WebGUI: `npm ci`, `npm audit --include=dev --audit-level=high` (0
  vulnerabilities after vitest 4.1.11 / nanoid 3.3.19), `npm test` (9 passed),
  `npm run build`: OK.
- `packaging/test_release_packaging.ps1`: passed.

## Last pushed commits

- `5e0c659` - Phase 4 dev.16: refresh WebGUI dependencies (task branch).
- `fda49a6` - Release v0.6.3: Phase 3 clipboard transfer hardening (tag `v0.6.3`; workflow success, release published).
- `e7bb274` - Release v0.6.2: Phase 3 clipboard transfer hardening (tag `v0.6.2`; smoke-test timeout on CI, workflow failed).
- `9678b2b` - Release v0.6.1: Phase 3 clipboard transfer hardening (tag `v0.6.1`; VERSION not updated, workflow failed).
- `8995b8c` - Phase 3 v0.6.1-dev.1: make path containment and status-polling tests CI-stable (VERSION not updated).
- `a7dcadc` - Release v0.6.0: Phase 3 clipboard transfer hardening (tag `v0.6.0`; workflow failed, see release state).
- `6005228` - Phase 3 dev.17: close V2 documentation, release raced receiver stages, and patch WebGUI audit findings.

## Last successful focused tests (Phase 4)

- Update from a connected device (dev.57), Linux: `test_peer_update` (30:
  two instances over real TCP sockets with an installed-layout sender, install/
  notify/download policies, waiting for idle, cancel, Stable without and with
  the development tick, unpaired device, sender refusing an unlisted device,
  other device ID, failed version not repeated, resume after a broken
  transfer, unreachable peer, changed/extra/missing/unsafe files, wrong
  VERSION, downgrade, bytes that differ from the offer; peer handoff plan),
  `test_web_api_updates` (peer routes, strict settings, foreign origin),
  `test_web_api_request_guard`, `test_update_handoff`, `test_update_channel`,
  `test_update_stable_path`, `test_usb_package`, `test_version_config`. Full
  discovery: 1211 tests, only the known `test_clipboard_object_store_v2` /
  `test_clipboard_streaming_v2` read and fsync counters and the Windows-only
  import errors fail (they import nothing this change touches). Not run here:
  WebGUI `npm test` (`PeerUpdatePanel.test.jsx`, `SoftwareUpdateSection.
  test.jsx`) and `npm run build`, PowerShell parsing of
  `update_flowshift.ps1`, `packaging/test_release_packaging.ps1`, two real
  Windows PCs (`docs/install_test_checklist.md` O).

- USB package source-only packages (dev.56): `test_usb_package` (54 with
  `test_web_api_updates`), `test_usb_package_pypi` against the real PyPI
  (2 tests, about 35 s, needs internet; skipped with the reason when there
  is no network path to PyPI, as in the automatic test run's sandbox), one full real build incl. the
  python.org installer and offline `--target` installs for 3.11-3.15.

- Hotkeys with mouse buttons (dev.49): `test_input_trigger` (new: validation,
  display, conflicts, peer rows, `MouseTriggerMatcher` press/release/wheel/
  forwarding), `test_hotkey_status`, `test_overlay_actions` (incl. wheel
  migration), `test_wheel_gesture`, `test_web_api_actions` (mouse hotkey set,
  cleared and set back, old wheel block read migrated, peer mouse rows,
  conflicts refused, settings save keeps the wheel), `test_toolchain_policy`
  green on Linux. `test_tray_overlay_actions.py` (mouse hook decision,
  registration paths, cleared hotkeys, hook missing) updated, Windows only.
  WebGUI tests (`HotkeyStatus.test.jsx`, `CommandWheelSection.test.jsx`,
  `SettingsPanel.test.jsx`) written but not run here (no `node_modules`):
  `npm test`/`npm run build` are Windows check steps.
- Remote screen preview stage 1 (dev.48), Linux: `test_remote_preview` (25
  tests: settings ranges/types/defaults, message size/fields/types, every
  session transition, stop from every state, the lock with `enabled` and a
  claimed known `device_id`), `test_tray_remote_preview` (11 tests through the
  real `tray.peer_handler` on a socket pair; `tray` imported with a
  `ctypes.windll` stand-in off Windows: hotkey and edge switch -> request ->
  `rejected`/`pairing_required`, return, `edge_cancel`, connection drop and
  shutdown -> `idle`, accept -> `preview_stop`, target refuses every request;
  removing the stop in the `finally` makes the drop test fail),
  `test_web_api_remote_preview` (5), `test_web_api_actions`,
  `test_web_api_request_guard`, `test_web_api_clipboard`,
  `test_web_api_updates`, `test_overlay_actions`, `test_update_safety`,
  `test_service.py`: OK. Not run here (no Windows / no `node_modules`):
  WebGUI `npm test` and `npm run build`, `test_tray_overlay_actions`,
  `test_tray_stream_v2_e2e`, `test_release_packaging.ps1`, PowerShell parsing.
- Copied pictures (dev.47), Linux without Pillow:
  `test_clipboard_image_preview` (27 tests: PNG/DIB source choice, PNG
  trim, V5 alpha kept, ALPHABITFIELDS, unused alpha byte = opaque,
  top-down/bottom-up, palette, 3000x2000 thumbnail under 2 s, paste formats,
  generation with/without Pillow, background service pending/ready/missing,
  cache limit, HTTP descriptor and thumbnail, HTML image-address-only; the
  Pillow paste-format test is skipped here), `test_clipboard_file_preview`,
  `test_web_api_clipboard`, `test_clipboard_events`,
  `test_web_api_request_guard`, `test_clipboard_image.py`,
  `test_clipboard_html.py`, `test_clipboard_sync.py`: OK. Not run here (no
  Windows / no `node_modules` / no Pillow): reading and setting the real
  Windows clipboard, the Pillow paste formats, WebGUI `npm test`
  (`ClipboardFilePreviews.test.jsx`) and `npm run build`.
- WebGUI warnings, buttons and fields (dev.46): WebGUI change plus the
  receiver journal-order fix in `clipboard_streaming_v2.py`:
  `test_clipboard_stress_v2` (10 tests, 207 s), `test_clipboard_resume_v2`,
  `test_clipboard_transfer_control_v2`, `test_clipboard_streaming_v2` green on
  Linux (except the known Windows-only fsync count). WebGUI tests written/updated (`HotkeyStatus.test.jsx`,
  `SettingsPanel.test.jsx`, `Dashboard.test.jsx`, `DisplayConfig.test.jsx`,
  `CommandWheelSection.test.jsx`, `SoftwareUpdateSection.test.jsx`) but not
  run here (no `node_modules`, npm not available to the build agent): WebGUI
  `npm test` and `npm run build` are open Windows check steps.
- Clipboard file previews (dev.43), Linux without Pillow:
  `test_clipboard_file_preview` (30 tests: sniffing GIF/APNG/WebP
  animation, PNG encoder, GDI pixel conversion, generation with a fake
  shell, bounded reads of huge files, locked/missing/changed files, cache
  limit/expiry/leftovers, background worker, HTTP descriptor/image/Range
  routes, settings; the Pillow scaling test is skipped here),
  `test_web_api_clipboard`, `test_web_api_actions`,
  `test_clipboard_delete_selected`: OK. Full discovery: 962 tests, only the
  known non-Linux cases fail (`test_clipboard_gif` and
  `test_overlay_lifecycle` exit at import without Pillow/Windows, the two
  Linux-only fsync/hardlink tests). Not run here (no Windows / no
  `node_modules` / no Pillow): the Pillow test, Windows shell thumbnails and
  icons, WebGUI `npm test` (`ClipboardFilePreviews.test.jsx`) and
  `npm run build`, `test_release_packaging.ps1`.
- Clipboard file previews, review round 3: every default and range lives
  only in `clipboard_model.DEFAULT_CLIPBOARD_SETTINGS` /
  `FILE_PREVIEW_INT_LIMITS` (`file_preview_animation`, `_video_hover`,
  `_cache_mb` 8-4096, `_cache_max_age_days` 30, `_px` 96, `_icon_px` 32,
  `_max_count` 8, `_max_image_source_mb` 64, `_max_animated_source_mb` 32,
  `_max_passthrough_mb` 4, `_max_source_megapixels` 80, `_max_frames` 90,
  `_gif_scan_kb` 2048, `_miss_retry_s` 15, `_response_max_mb` 16);
  `clipboard_file_preview.preview_settings` only converts the normalised
  values to working units, `generate`/`PreviewCache`/the service and
  `web_api` take them from there (no module constants or own clamps). The
  WebGUI settings fields show the server's normalised values without own
  fallbacks or ranges. The resume-journal speed-up and the relaxed
  `test_malformed_frame_burst_is_contained` of round 2 were taken out again
  (separate task); `test_clipboard_stress_v2` passes unchanged here (10
  tests, about 150 s). The request-guard route list includes the two
  read-only file-preview GET routes.

- Clipboard overlay fixes (dev.40), Linux: `test_overlay_dismiss` (drag end
  on release outside/Escape/focus loss, search-field click inside with stale
  placement, settle phase, previous foreground), `test_web_api_clipboard`
  (newest first, source folder root/path, setting validation),
  `test_web_api_actions` (setting saved/read back), `test_clipboard_events`
  (own text write suppressed, no new item, current unchanged), overlay
  modes/shape/native wheel/gesture/actions: OK. Not run here (no Windows /
  no `node_modules`): `test_tray_overlay_actions` (payload field), WebGUI
  `npm test` (`ClipboardOverlay.test.jsx`, `ClipboardView.test.jsx`) and
  `npm run build`.

- Repeated text, HTML, image, file and file-batch copy events create distinct
  persistent history items while content identities and object bytes remain
  deduplicated; each repeated multi-file selection remains one batch item.
- Release packaging includes and imports `overlay_actions.py` from the curated
  staged payload; `packaging/test_release_packaging.ps1` passes.
- Python dependency/toolchain refresh: hashed runtime and audit locks install
  on CPython 3.13; Pillow 13.0.0, CFFI 2.1.1 and pythonnet 3.2.1 publish
  CPython 3.15-compatible Windows artifacts; `pip-audit` reports no known
  vulnerabilities. Toolchain policy, clipboard GIF, overlay foundation and
  overlay lifecycle tests pass; PowerShell parsing and Python compile checks
  are clean. GitHub Actions supplies the pinned CPython 3.15.1 release.
- Python: test_overlay_actions, test_web_api_actions, test_web_api_clipboard, test_web_api_updates, test_overlay_modes, test_tray_overlay_actions, test_tray_stream_v2_e2e (unittest); test_overlay_lifecycle.py, test_overlay_foundation.py, test_service.py, overlay_show_hide_stress_test.py, overlay_ipc_stress_test.py: all OK.
- Hold and swipe (dev.26): `test_wheel_gesture` (30), `test_overlay_dismiss`,
  `test_overlay_modes`, `test_overlay_actions`, `test_web_api_actions`,
  `test_hotkey_status` (99 tests) and `test_overlay_foundation` (110 checks):
  OK on Linux. Not run here (no Windows/Node): `test_tray_overlay_actions`
  (new side button / hold tests), `test_release_packaging.ps1`, WebGUI
  `npm test` (new trigger and aim tests) and `npm run build`.
- Clipboard cards: `test_web_api_clipboard.py` (8 tests), changed-module
  compile checks, WebGUI `npm test` (40 tests), `npm run build`, and
  `git diff --check`: OK. Linux skips the 13 Windows-only tray overlay tests.
- Installer/WebGUI consistency (dev.23): `test_webgui_health` (11 tests incl.
  overlay give-up/backoff), `test_web_api_actions`, `test_web_api_clipboard`,
  `test_web_api_updates`, `test_tray_overlay_actions` (Windows-only cases
  skipped on Linux), Python compile: OK. Not run here (no Windows/Node 24):
  PowerShell parsing, `test_release_packaging.ps1`, `test_update_flowshift.ps1`,
  `test_overlay_lifecycle.py`, WebGUI `npm test` (new `Dashboard.test.jsx`) and
  `npm run build`.
- Transfer telemetry: `test_clipboard_transfer_control_v2` (25 tests),
  `test_clipboard_transport_v2` (28 tests), WebGUI `npm test` (41 tests), Python
  compile and `git diff --check`: OK. Stream V2 now persists all per-file
  `storage_state=verified` transitions in one contiguous journal generation;
  the latest 200-file batch stress passes in 101.937 s instead of exceeding 240 s.
- WebGUI baseline before this slice: npm test (34 tests) and npm run build: OK.
- Dependency refresh on Node 24.18.1 / npm 12.0.2: clean `npm ci`, 34 tests,
  production build, and `npm audit --include=dev --audit-level=high` with zero
  findings. Linux Python discovery completed 677 tests in 454.650 s; five
  assertions and the Windows named-pipe lifecycle module remain non-green on Linux.

- Update channel (dev.29, source states from Forgejo main):
  `test_update_channel` (28: commit binding, unsafe archive paths, token only
  to Forgejo, VPN off, Node probe, held automatic install),
  `test_update_manager`, `test_update_handoff`, `test_update_stress`,
  `test_update_runtime`, `test_web_api_updates`, `test_update_client.py`,
  `test_update_safety.py`, `test_version_config.py`: OK on Linux. Not run here
  (no Windows/Node 24): WebGUI `npm test` and `npm run build`, PowerShell
  parsing, `test_update_flowshift.ps1`, `test_release_packaging.ps1`, a real
  source update on Windows (check steps in `docs/install_test_checklist.md`).
- Update "access denied" fix (dev.31): `test_update_handoff` (runner
  `cwd` outside the program folder, `not_elevated`), `test_update_manager`
  (Viktor's dev.29 -> dev.30 state: plan removed, `update_install_failed` /
  `program_folder_in_use`, `last_install`; failure causes),
  `test_update_channel`, `test_web_api_updates`: OK on Linux. Not run here (no
  Windows/Node): PowerShell parsing, `test_update_flowshift.ps1` (new: busy
  folder retried, permanently busy folder keeps and restarts the old
  version), WebGUI `npm test` (new last-install tests) and `npm run build`,
  a real update on Windows.

- Install lock and safe replace (dev.35; 21.11. two update runs and a manual
  install of an older checkout ran at once, one removed the other's source
  and rollback copy, FlowShift was gone): `test_install_lock` (lock held =
  sharing violation, busy runner ack, handoff stops before writing the plan,
  install blocked while locked, first start after a manual install waits one
  check interval), `test_installer_python_probe` (staging before stop, swap
  after the check, lock before step 1, marker before start, previous folder
  removed only after the final check), `test_update_manager`,
  `test_update_handoff`, `test_update_channel`, `test_update_stress`,
  `test_web_api_updates`, `test_tray_overlay_actions`: OK on Linux (152
  tests). Not run here (no Windows/Node): PowerShell parsing,
  `test_update_flowshift.ps1` (new: held lock -> `busy` without changes,
  lock free after a run, rollback failure keeps the copy and notifies, missing
  copy leaves the folder untouched, failed start and failed backup bring the
  old version back, older copies removed only after success),
  `test_release_packaging.ps1` (`install_lock.py` in the payload), WebGUI
  `npm test` (`install_busy` hint) and `npm run build`, a real install and
  update on Windows (`docs/install_test_checklist.md` L).

- Origin check and handler table (dev.43, merged with the dev.42 request
  guard), Linux: `test_web_api_actions` (`OriginCheckTests`: foreign/`null`
  Origin, foreign Host, `text/plain`, missing Content-Type, chunked, oversize
  body on 18 writing routes with a counting fake for execute, inject,
  save_config and the other runtime refs, all counters 0; missing Origin with
  local Host is refused (`origin_required`) on every route; WebGUI Origin runs
  execute/inject/save; WebGUI DELETE with JSON type; body with
  channel/origin/confirm is 400), `test_overlay_actions` (`HandlerTableTests`),
  `test_web_api_request_guard`, plus `test_web_api_updates`,
  `test_web_api_clipboard`, `test_clipboard_delete_selected`,
  `test_update_channel`, `test_overlay_native_wheel` green.
  Mutation check: with the origin check disabled the new tests fail.
  Windows only (not run here): `test_tray_overlay_actions` (channel cases),
  `test_release_packaging.ps1` (`action_handlers.py` in the payload), manual
  steps in `MANUAL_TEST_CHECKLIST.md` "Web-API origin check".

- Native Command Wheel (dev.36): `test_overlay_native_wheel` (27: sector hit
  test incl. gaps/hub/corners, single-slot ring, paging, aim over hover,
  nothing drawn beyond the outer radius, hub only pill + two dots, error
  label, host shows the wheel natively without region, clipboard back on
  WebView2, aim/hide/paging routed natively, fallback to WebView2 on start or
  paint failure, action POST incl. 409/400/unreachable),
  `test_overlay_window_shape`, `test_overlay_dismiss`, `test_overlay_modes`,
  `test_overlay_foundation`, `test_toolchain_policy`: OK on Linux. Not run here
  (no Windows): the real layered window (GDI+/`UpdateLayeredWindow`), the
  pixel check on the desktop, `test_overlay_lifecycle.py`,
  `test_tray_overlay_actions` Windows cases, `test_release_packaging.ps1`
  (`overlay_native_wheel.py` in the payload), PowerShell parsing.

- Clipboard multi-select (dev.41): `test_clipboard_delete_selected` (12:
  store/manager delete of selected ids, pinned deleted when selected,
  All with pinned entries + Delete leaves the history empty after restart,
  current cleared, history empty after restart, endpoint validation, origin
  and content-type guard, `local` fallback), `test_web_api_clipboard`,
  `test_clipboard_semantics`, `test_clipboard_materialize_v2`, `test_clipboard`:
  OK on Linux. `test_clipboard_object_store_v2.test_no_second_full_read_in_normal_publication_commit_and_availability`
  fails on Linux independently of this change (POSIX rehash path; file not
  touched). Not run here (no `node_modules`): WebGUI `npm test`
  (`clipboardSelection.test.js`, `ClipboardSelectionBar.test.jsx`, the
  All-with-pinned and All + Delete cases in `ClipboardOverlay.test.jsx` and
  `ClipboardView.test.jsx`) and `npm run build`; the overlay on Windows.

- Web-API request guard (dev.42, expert round on Kanban card 725): before,
  only `update/*`, `clipboard/delete` and `copy-text` checked Host/Origin;
  `actions/execute`, `actions/wheel`, `inject/*`, settings, peers, overlay,
  shutdown etc. did not, so any web page could post to `127.0.0.1:5000`.
  Now `web_api.request_rejection()` runs in `do_POST`/`do_DELETE` before the
  router `_route_post` and in `do_GET` for `/api/`: local `Host` (DNS
  rebinding), POST/DELETE also `Origin` = own WebGUI (API port, WebGUI port,
  5173; missing Origin refused), `application/json`, no chunked body. Refusal:
  403/415/400 with `error_code`, log `web_api rejected <METHOD> <path>
  reason=<code>` (no query/body). The WebGUI has no token. WebGUI `del()` now
  sends `Content-Type: application/json`; the native Command Wheel
  (`overlay_host._native_execute`) sends `Origin` of its overlay URL.
  `test_web_api_request_guard` (every POST/DELETE route x foreign origin, null
  origin, no origin, foreign Host, foreign port, text/plain, form, no type:
  refused, nothing reaches the runtime; WebGUI/localhost/Vite origins pass;
  native wheel click through the real guard; route inventory fails on a new
  unlisted route), `test_web_api_updates`, `test_web_api_clipboard`,
  `test_clipboard_delete_selected`, `test_web_api_actions`,
  `test_update_channel`, `test_overlay_native_wheel`, `test_service.py`: OK on
  Linux. Not run here: WebGUI `npm test`/`npm run build`, the live WebGUI and
  wheel on Windows.
- Stable channel without Git/Node/Forgejo (dev.52): `test_update_stable_path`
  (real discovery, download, manager and handoff against a fake GitHub that
  fails on any other host, an Authorization header, the Forgejo token
  provider or the Node.js probe: new-install default stable; Check/Download/
  Install by hand from `0.7.0-dev.50` to `0.7.0`; offline check with reason;
  no prerelease on stable; notify/download/install pick up a release
  published after start via the periodic check; check-on-start off waits for
  the interval; switch dev -> stable hides Forgejo errors and re-checks
  GitHub; every stable error has a WebGUI hint; Setup payload covers every
  imported module; Setup/updater call no git/node), `test_publish_github_release`
  (bare stand-in repos: plan read-only, publish needs approval and the planned
  version, pushes release commit + tag to both without touching Forgejo main,
  diverged GitHub blocks; verify), plus `test_update_manager`,
  `test_update_handoff`, `test_update_channel`, `test_web_api_updates`,
  `test_update_stress`, `test_update_runtime`, `test_update_safety`,
  `test_update_client`, `test_version_config`: OK on Linux. Not run here (no
  Windows/vitest): WebGUI `npm test` (`SoftwareUpdateSection.test.jsx`, four
  new cases) and `npm run build`, PowerShell parsing of the changed
  `install_flowshift.ps1` message, a real GitHub update on Windows.

## Open work

- Full release regression and the `v0.7.0` tag workflow remain open in
  `TODO_CURRENT.md`.
- Manual hardware and VM checks remain open in `TODO_CURRENT.md`, including
  the Phase 3 two-device matrix in `MANUAL_TEST_CHECKLIST.md`.
- Development channel: needs no build infrastructure (source states of
  `main`); open are only the Windows check steps in `TODO_CURRENT.md`.
- Stable publication: ready as one step (`scripts/publish_github_release.py`);
  waiting for Viktor's decision whether and when to publish, and whether a
  "pre-release" channel (GitHub prereleases) is wanted; see `TODO_CURRENT.md`.
- Edge handover (`0.7.9-dev.4`): live check with two PCs open
  (`MANUAL_TEST_CHECKLIST.md` "Test 9"). Known limits: a controlled PC
  never chains a switch to a third PC over an edge (hotkey instead); a
  person at the controlled PC is recognised only through the always-on
  mouse hook (if it failed to install, the edge brings the controller home);
  precision-touchpad scroll/gestures may not reach the hook.
- Remote screen preview: all four stages exist since `0.7.7-dev.1`. Known
  limits: one controlling PC per target at a time (`preview_busy`); JPEG per
  picture (no video codec), so a constantly changing full screen needs several
  Mbit/s (the self-test step `rate` names the figure); the link is not
  encrypted by FlowShift itself (WireGuard/Tailscale encrypt it; secured
  pairing, Kanban card 722); the window is not DPI-scaled per monitor; the
  first live check on two PCs is open in `TODO_CURRENT.md`.
- Update from a connected device: questions for Viktor (development versions
  on Stable PCs, automatic levels before secured pairing) and the Windows
  checks are in `TODO_CURRENT.md`. Known limits: the checksums prove a
  complete, unchanged transfer, not the builder (until pairing, Kanban card
  722); the receiving PC needs PyPI for the Python packages.

## Next planned phase

- None defined after Phase 4.
