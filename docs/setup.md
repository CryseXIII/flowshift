# Setup Guide (current Python prototype)

The productive FlowShift today is a **Python prototype for Windows** distributed
through a packaged Windows setup. There is no video viewer or Tauri GUI yet.

## Requirements

- Windows 10/11
- 64-bit CPython 3.11-3.15 (the installer can securely install Python 3.15.1
  from python.org when missing)
- All devices on the same LAN (Ethernet recommended)
- Firewall must allow **TCP 45781** (peer link) and **UDP 45781** (discovery)
  inbound; the installer adds both rules for all profiles (`-Profile Any`).
  Since `0.7.8-dev.1` FlowShift checks this at start; when a profile is closed
  or a block rule for FlowShift's Python wins, the Peers page shows why and
  the button **Set up firewall** (Windows asks for administrator rights).
  Scan replies also arrive on UDP 45781, so a scan works on a Public network
  profile too.

## Install

### Option 1 - packaged setup (recommended, Windows x64)

1. Download the latest stable
   [FlowShift-Setup.exe](https://github.com/CryseXIII/flowshift/releases/latest/download/FlowShift-Setup.exe).
2. Run it and accept the UAC prompt.
3. It installs to `%ProgramFiles%\FlowShift`, keeps config/logs in
   `%ProgramData%\FlowShift`, creates Desktop + Start Menu shortcuts, and
   registers a **user-session Scheduled Task** (`FlowShift`, AtLogOn) that runs
   the runtime in your interactive session (where input hooks + `SendInput`
   work). It starts the runtime immediately and verifies the control socket.

The initial release is not code-signed and may trigger Windows SmartScreen.
Verify its SHA-256 against `SHA256SUMS.txt` from the same GitHub Release.

> **Important — Session 0 / services:** input forwarding must run in the
> interactive user session. A Windows *service* (session 0) CANNOT capture or
> inject interactive input. The installer therefore does NOT install a service by
> default; the primary path is the scheduled task above. `-WithNssm` adds an
> OPTIONAL helper service (manual start) that is explicitly NOT the input path.
> The GUI shows a red `Session: 0 (Dienst)` warning if the runtime ever runs in
> session 0, and refuses to run the live test there.

The packaged setup contains prebuilt WebGUI assets. Node.js, npm, and Vite are
build-time dependencies only and are not required on the target machine.

### Option 2 - source installer

1. Clone or copy the repository.
2. Double-click `install_flowshift.bat`. It installs or upgrades the program
   and the WebGUI together (the WebGUI is mandatory). Run it over an older
   installation without uninstalling first: it stops a running FlowShift,
   replaces program and WebGUI files (no old WebGUI assets remain), keeps
   `%ProgramData%\FlowShift` (config.json, clipboard history, logs), starts
   FlowShift again and verifies that the running runtime reports the same
   `VERSION` as the WebGUI and serves `index.html` and `overlay.html`.
   It asks nothing except the Windows UAC prompt; `-Interactive` enables
   confirmation questions.

   The WebGUI is taken from the prebuilt, version-stamped `webgui/dist` (no
   Node.js needed). Only if that build is missing or belongs to another
   version and Node.js 24+ is already installed, the internal helper
   `install_webgui.ps1` rebuilds it. There is no separate WebGUI installer or
   uninstaller anymore.

### Option 2b - USB stick package (other PCs without Git, Node.js or Forgejo)

Since `0.7.0-dev.53`. Simple steps:

1. On your own PC (update channel "Development"): WebGUI → **Settings →
   Software Update → Create USB package**. After a few minutes the page shows
   `Saved: ...\Downloads\FlowShift-<version>-usb.zip`, for example
   `FlowShift-0.7.0-dev.53-usb.zip`. It is the version installed on this PC.
2. Copy the ZIP to a USB stick.
3. On the other PC: unpack the ZIP, open the unpacked folder, double-click
   `install_flowshift.bat`, accept the Windows prompt. Done.

An older FlowShift on the other PC is updated by the same double-click, with
the same lock and the same fallback to the old version on an error as every
installation; settings and clipboard history stay.

What the ZIP contains: the program, the installer/updater/uninstaller, the
ready-built WebGUI (`webgui/dist`, so no Node.js), and the folder `offline`
with the official Python installer (same version and SHA-256 as the
installer uses), pip and all Python packages as Windows wheel files for every
supported Python version that has them. The installer checks every file there
against the SHA-256 in `offline/usb_package.json`, takes Python and packages
only from the stick (`pip --no-index`) and downloads nothing from Forgejo,
python.org or PyPI. Why everything is bundled: the other PCs may have no
internet or a filtered one, and a half-finished installation is worse than a
bigger ZIP (about 70-100 MB). If the PC already has a Python for which the
stick has no packages, the bundled Python is installed next to it and used for
FlowShift.

Not bundled: the Microsoft WebView2 runtime (about 150 MB; part of Windows 11
and current Windows 10). If it is missing, the installer tries to download it
and otherwise says plainly that the PC has to be online once.

After the installation the PC uses the update channel **Stable (GitHub)**
(set by the installer even if an older configuration said Development) and
never contacts Forgejo. Its version is often newer than the latest GitHub
release; Software Update then says in one sentence that there is nothing to
do. FlowShift never installs an older version.

The button exists only on the development channel of an installed FlowShift
(not in a development checkout). It packs what is installed in
`C:\Program Files\FlowShift`; an installation older than `0.7.0-dev.53` has no
installer scripts in its program folder yet, then the page asks to install the
current version once more. The work folder
`%ProgramData%\FlowShift\updates\usb-build` is removed after every run and by
the uninstaller; the ZIP in Downloads stays.

**When a download fails** (since `0.7.0-dev.55`). The Python installer is
counted while it arrives (size and SHA-256) and compared with the
`Content-Length` of python.org, because a broken connection otherwise looks
like a normal end. Every download is tried twice. If the Python installer is
still wrong, the page names the cause (`incomplete`: connection broke off;
`not_installer`: a web page of a proxy, firewall or web filter came back;
`changed_on_disk`: the bytes arrived right but the file was changed on disk
afterwards, usually a virus scanner; `http_error`, `network`/`timeout`;
`wrong_bytes`), the expected size (`$PythonInstallerSize` in
`install_flowshift.ps1`) and SHA-256, what arrived (size, shortened SHA-256,
HTTP status, content type) and the path of `flowshift.log`, which holds one
line per try (`usb package python download try N: cause=... http=... type=...
content_length=... received=... sha256=... stream_sha256=...`, plus proxy and
redirect if any). The way out keeps the check: click the
`python-3.15.1-amd64.exe` link under the message, save the file with the
browser in Downloads, click **Use downloaded Python installer**. The build
then takes the newest `python-3.15.1-amd64*.exe` in Downloads whose SHA-256 is
the pinned one (also `... (1).exe`), refuses any other file with its size and
SHA-256, and checks the copy in the work folder once more. The API accepts
only the fixed body `{"python_installer": "downloads"}`, never a path. pip and
the wheel sets are tried twice too (the bundled Python's set; other Python
versions without wheels on PyPI are skipped after one try), and a file that is
not a real wheel (a proxy page) counts as a failure; the message names the
last pip lines and asks to check access to `pypi.org` and
`files.pythonhosted.org`.

**Packages that PyPI has only as source** (since `0.7.0-dev.56`). Before
anything big is downloaded, the build asks the PyPI JSON API
(`https://pypi.org/pypi/<name>/<version>/json`) for every line of
`requirements.txt` and every supported Python (3.11-3.15) whether a locked
file (SHA-256 in `requirements.txt`) is a wheel for Windows amd64
(`usb_package.wheel_report`). `proxy-tools==0.1.0` (needed by pywebview)
exists only as sdist, so `pip download --only-binary=:all:` alone ended with
"No matching distribution found for proxy-tools==0.1.0" (Viktor 24.11. 22:38).
Such a package is built once with `pip wheel --no-deps --require-hashes
--no-binary <name>` (pip checks the sdist against `requirements.txt` first) and
must come out as a pure-Python `-none-any` wheel; otherwise it would need a
compiler on the other PC and the Python versions concerned are skipped (for
the bundled Python the build stops). `offline/requirements-offline.txt` is
`requirements.txt` plus the SHA-256 of each built wheel (nothing else changes;
`--check-package` and the installer compare it), `usb_package.json` lists it
under `requirements` and the build under `built_from_source` (sdist and wheel
SHA-256). The wheel sets are downloaded with that file and `--find-links` to
the built wheels, and the installer runs `pip install --no-index --find-links
<offline\wheels\cp3XY> --require-hashes -r offline\requirements-offline.txt`.
Messages name the package and version: `wheels_missing` (no Windows wheel and
no buildable source; trying again does not help, FlowShift needs another
version in `requirements.txt`), `source_build_failed` (building failed,
usually network; check `pypi.org`/`files.pythonhosted.org`),
`pypi_unreachable`, and `wheels_download_failed` names the package from pip's
"No matching distribution found for ...". `src/python/test_usb_package_pypi.py`
runs all of this against the real PyPI (see `docs/install_test_checklist.md`
N3).

### Option 3 - manual / dev

1. Copy the `src/python/` folder to **every** device.
2. Optionally edit `config.json` (or `config.example.json` as a template), or
   configure everything from the GUI.
3. Set `FLOWSHIFT_CONFIG` / `FLOWSHIFT_LOG_DIR` to keep runtime data out of the
   repo (the installer does this automatically).

## Run

Settings: use the **WebGUI** (tray menu → Web GUI, served locally on
`127.0.0.1:5000`). It is the settings interface of FlowShift; new settings are
added only there.

The legacy Tkinter GUI (`gui.py`) was removed in `0.7.2-dev.4` and is no
longer shipped; the tray menu has no "Settings" or "Start forwarding" entry.

Tray menu (right click on the FlowShift icon): **Clipboard**, **Web GUI**,
**Open FlowShift Directory** (program folder), **Open Data Directory**
(`%ProgramData%\FlowShift` with `config.json` and `logs\`), **Auto-start with
Windows**, **Exit**. The tick and the switch under Settings → Management are
one setting: both read the logon trigger of the scheduled task `FlowShift`
(without the task, in a source checkout: the HKCU `Run` value `FlowShift`) and
switch it at once. "Off" disables only the trigger, so the desktop shortcut and
the updater can still start the task, and an update keeps the choice.

Productive runtime directly (this is what actually forwards input):
```cmd
python tray.py --tray
```

> Input hooks and `SendInput` injection generally require the runtime to run
> with the **same privilege level** as the target apps. Run as Administrator if
> forwarding into elevated windows.

## First configuration

1. Start FlowShift on **all** devices (`tray.py --tray`, or the desktop shortcut).
2. Open the WebGUI → Peers → Scan Network. Devices in the same LAN answer the
   broadcast; over Tailscale or WireGuard the scan also asks the Tailscale
   devices and the VPN network addresses directly. If nobody answers, the page
   says why and opens the address field (IP or name, port 45781). The other PC
   then offers "Add here too" for this PC; otherwise add it there by hand with
   the address shown under "This PC". Every scan writes into the Event Log
   which adapters were asked, whether Tailscale was used (or why not) and
   what was found.
   A paired PC is found again under any address that worked before (LAN,
   Tailscale, VPN) and, with Tailscale running, under the Tailscale device of
   the same name; the column "Connection" on the Peers page says over which
   address it is connected, or since when and why not.
   With two adapters into the same network (home WLAN and WireGuard at the
   same time) FlowShift dials over the adapter the search answer came in on,
   then the others, and remembers the first that works; the column
   "Connection" names it (`over WLAN (192.168.8.127)`), Diagnostics shows a
   hint, and a failure lists every adapter with its reason (the firewall is
   only suspected when no adapter got any answer).
3. Assign hotkeys (WebGUI Settings). Each peer gets a `Ctrl+Alt+<n>` forward hotkey;
   `Ctrl+Alt+0` returns input to the local machine.
4. Press a peer's hotkey to forward keyboard/mouse to it; press it again or
   `Ctrl+Alt+0` to return.

## Emergency stop

Kill switch: **Ctrl+Alt+Shift+Win+F12** stops forwarding and quits the runtime.

## Updates and rollback

The WebGUI Software Update section can notify, download automatically, or
download and install automatically. Since `0.7.9-dev.6` (Viktor 30.11.) it
starts with one overview (`update_overview.py`, `GET /api/update/status`
field `overview`, `UpdateOverview.jsx`):

- **Installed on this PC**: the version in plain words ("Development state 5
  on the way to 0.7.8" or "Release 0.7.8"), which channel this PC follows,
  "Last installed" (version, time, source; recorded by the update history of
  `update_history.py` once that task is merged, else "not recorded yet") and
  the status.
- **One list of sources side by side**: GitHub (Stable), Forgejo
  (Development) and the connected PCs. Each row says what the source offers,
  whether that is newer and why (for example "0.7.8 is the finished release;
  0.7.8-dev.5 is a development state on the way to it"), the last check, the
  last error of a check in plain words, and, for an offer, whether this PC
  stays on its channel after the install. The row carries its own setting:
  the policy of the followed channel, "Follow GitHub"/"Follow Forgejo" on the
  other channel (switches and checks at once), and the policy and the tick
  "Also accept development versions" of the connected PCs (saved on change).
- **One flow**: Check, Download and Install below the list work with the
  chosen source; the best offer (highest version, on a tie the followed
  channel) is chosen by default, another offering source can be picked with
  its round button. An offer of a connected PC uses the same Download and
  Install buttons (and Cancel while it is fetched or waits).
- **Update history** under the flow: every entry the update history records
  (offers, transfers, installs, with time, version and source).

The version rule shown under the list: `0.7.8-dev.N` are development states
on the way to `0.7.8`, the release `0.7.8` is newer than all of them, and
`0.7.9-dev.1` is the first development state after it. A PC on Development
gets a release from a connected PC only when it is really newer than its own
version, and stays on Development afterwards.

- **Updates from connected devices** (from `0.7.1-dev.2`): when this PC is
  connected to one of its paired devices (in the device list with device ID)
  and that device runs a newer FlowShift, the device offers its installed
  version. The offer is a row in the list of sources (see above) with its own
  setting with the same three levels: "Notify only"
  (default: nothing is transferred before you click Download or Install,
  which installs and restarts), "Download automatically" and "Download, install
  and restart automatically" (FlowShift tells you a minute before, never
  restarts during a transfer, a clipboard action or forwarding, and Cancel
  stops it). The box "Connected PCs: details" below keeps the one-time
  permission, progress, refused packages, the last result and what happened.
  A PC on Stable takes development versions from another PC only
  with the tick "Also accept development versions" (for your own PCs). The
  package is checked file by file before anything is installed, never an
  older version is installed, and a broken transfer continues where it
  stopped. The box lists what happened; `flowshift.log` and `update.log`
  have the details. Only program and WebGUI travel (about 2 to 3 MB); when
  `requirements.txt` did not change, the installer copies the Python packages
  of the previous version instead of downloading them, otherwise the other PC
  needs internet for them, as for every update.

- **Update both PCs from one place** (from `0.7.8-dev.5`): on the PC with
  the older version, click **Always accept updates from <PC>** once in that
  box (only for a device in the device list with its device ID; it also takes
  that device's development versions; **Stop** takes it back). That PC then
  fetches and checks every newer version of that device by itself, and the
  Dashboard of the offering PC shows **Install update on <PC> now**: one
  click starts the install there (tray message 15 s before, never during a
  transfer, a clipboard action or forwarding); progress and result follow in
  the same line. Without that one-time permission it stays an offer.
- **Every offer is answered** (from `0.7.8-dev.5`): the Dashboard of the
  offering PC says "waits for a click on <PC>", "did not take update: <this
  PC> is not in its device list" (click Add at the pair request there),
  "knows <this PC> only by its address" (it confirms the device ID by itself
  when it connects, or click Ping there), or "takes no development versions".
  A PC older than `0.7.8-dev.5` does not answer; after 20 s the line says "no
  answer" with the likely causes. An entry typed in by address takes the
  device ID when that address itself answers with it (own connection, Ping,
  or the check a call of the other PC starts); the caller's name or address
  alone never upgrades an entry.

- **What the PC with the newer version shows** (from `0.7.1-dev.4`): the
  versions are compared as soon as two paired PCs connect, not at the screen
  edge. The Dashboard shows for each older peer one line: "Older version X",
  "Update is being transferred (N %)", "Update waits until you are back on
  this PC" (the other PC never restarts while you control it), "Is being
  installed", "Restarts (connection gone for about 90 s)", "Connected again,
  version Y" or "Update failed: reason; runs on with X". A tray message
  tells you when the update starts and when the other PC is back. Moving the
  mouse over the edge to a PC that installs or restarts shows "<PC> is being
  updated ..." instead of nothing; switching works again as soon as it is
  connected. The other PC dials in again by itself after the restart. A
  failed install is rolled back and its reason shown on both PCs; after two
  failed attempts with the same version automatic attempts pause until you
  click Install on that PC or a newer version comes. PCs whose link protocols
  differ still connect for the hello and the update; only forwarding waits
  until both are on the same protocol.

- Channel **Stable** is the default for every new installation and the way all
  PCs except Viktor's development laptops get updates. It accepts only stable
  releases from `CryseXIII/flowshift` (GitHub `releases/latest`) and needs
  nothing on the PC but internet: **no Git, no Node.js, no Forgejo access**
  (the Setup.exe contains the prebuilt WebGUI). FlowShift checks GitHub at
  start and every 6 hours while it runs, so a new release reaches a running PC
  without a restart:
  - policy `install`: downloads, verifies and installs it by itself (when
    FlowShift is idle) and restarts;
  - policy `download`: downloads and verifies it, then waits for a click on
    Install;
  - policy `notify` (or automatic updates off): Settings > Software Update shows
    "Update available"; click **Check**, **Download**, **Install** one after
    another.
  The three steps are shown as a row with a tick (done), a cross (failed) or
  an arrow (next). After each click the page says what came out ("Check
  finished: FlowShift 0.7.0 is available. Next step: Download.") or, in plain
  words, what went wrong and what to do (no internet, GitHub busy, checksum
  wrong, ...). During Install FlowShift closes and starts again after about a
  minute; the page says so and reconnects by itself.
  A PC that once ran a development build (`0.7.0-dev.N`) also installs the next
  stable release through this channel; prereleases are never installed.
  Every state from `0.7.1-dev.6` on (also installed from a USB package) can
  read, download and hand over the current release layout
  (`src/python/test_update_old_clients.py` runs the updater code of those
  states from the Git history against a release built by today's tooling;
  the release build runs it, so a release old PCs cannot take is not
  published). Checked live on 28.11. against `v0.7.7`: `0.7.1-dev.6` finds,
  downloads and hands over `0.7.7` without error.
  Without administrator rights (FlowShift started without its autostart task,
  or a Windows account that is not an administrator) every install ends with
  "no administrator rights"; since `0.7.8-dev.4` the page says so before the
  first try. A FlowShift started straight from an unpacked USB folder (not
  from Program Files\FlowShift) is named as such, with the one step that
  fixes it (double-click `install_flowshift.bat` in that folder).
- **Update state of the other PCs** (from `0.7.8-dev.4`): each paired PC
  reports over the connection how its own updates stand: version, channel,
  how it was installed (installed, USB package), automatic updates, last
  check, newest version found and the last problem in plain words (for
  example "The last install failed: FlowShift runs there without
  administrator rights ..."). Software Update shows it in the box "Update
  state of the other PCs", so nobody has to walk to the other PC. Older PCs
  do not report it; their row says which version they run.
- **Update history and "Last installed"** (from `0.7.9-dev.5`): every PC keeps
  `%ProgramData%\FlowShift\updates\update_history.json` (last 200 steps,
  `src/python/update_history.py`) and Software Update shows "Last installed"
  (version, time, source: GitHub, Forgejo, the other PC by name, or by hand
  with Setup.exe, the install script or a USB package) and the list "Update
  history" (offer received or declined with the reason, transferred, install
  started, installed, failed; on the sending PC offered, declined by the other
  PC, transferred, installed there). A version change without any of these
  steps is recorded at the next start as "unknown source".
- **Kind and address of a failed GitHub check** (from `0.7.9-dev.5`): the check
  calls `api.github.com` (latest release), then `github.com` and the GitHub
  file host (`release-assets.githubusercontent.com` /
  `objects.githubusercontent.com`) for `flowshift-update.json`; the download
  takes the same way for `FlowShift-Setup.exe`. The error names the address
  and the kind (`dns_error` DNS server did not answer or does not know the
  name, `dns_blocked` the name resolves to `0.0.0.0` behind a DNS filter such
  as Pi-hole, `tls_error`, `timeout`, `offline`, `proxy_error`,
  `transport_error`, `rate_limit` with the time GitHub frees the 60 requests
  per hour again, `http_error`, `server_error`). After a network failure the
  check repeats by itself after 2, 5, 15 and 30 minutes, then every hour.
- Channel **Development** follows branch `main` of `private-platform/flowshift`
  in the own Forgejo (`http://forgejo.thegoodhunter.vps`, own network or VPN
  only). There is no package build: FlowShift reads the newest `main` commit
  and its `VERSION` every 15 minutes and right after switching. For a newer
  version it downloads the source archive of exactly that commit, checks it
  (commit ID in the ZIP comment, no paths outside the archive, matching
  `VERSION`, size limits), and installs it with the `install_flowshift.ps1`
  it contains (`-FlowUpdate -NonInteractive`). No Git and no manual download
  or unpacking on the PC.
- Because `webgui\dist` is not in the repository, a development update builds
  the WebGUI itself: Node.js 24 or newer (LTS) must be installed. Without it
  the page says so before FlowShift is stopped.
- The channel needs a Forgejo access token with read access to the repository,
  entered once in the WebGUI and kept in the Windows Credential Manager
  (`FlowShift:forgejo-update`), never in `config.json`, the repository or a
  script. It is only sent to the Forgejo address. Without network or VPN the
  check is skipped quietly and shown as "Forgejo is not reachable" with the
  last successful check.
- A development state whose installation failed and was rolled back is not
  retried automatically; Install retries it, the next merged state is
  installed normally.
- One-time switch from FlowShift older than `0.7.0-dev.29`: download the
  current `main` from Forgejo as ZIP once, unpack, double-click
  `install_flowshift.bat`, then choose channel Development and enter the
  access in the WebGUI.

Switching from a development build back to Stable installs nothing until a
stable release newer than the installed version exists (`0.7.0` is newer than
every `0.7.0-dev.N`). Right after the switch the page shows "Not checked yet"
instead of the development result, never a Forgejo error, and FlowShift checks
GitHub at once. FlowShift verifies release metadata,
installer size, and SHA-256 before installation. Automatic installation waits
for forwarding, input, overlay, and clipboard activity to become idle.

Installation runs in a separate elevated process. It backs up user JSON and the
Scheduled Task, keeps the previous `%ProgramFiles%\FlowShift` directory as a
temporary rollback, starts the new runtime, and checks its control socket, API,
version, and WebGUI. A setup or health failure restores the prior installation.
`%ProgramData%\FlowShift` remains the persistent user-data location. Every
update run is logged to `%ProgramData%\FlowShift\logs\update.log`; the steps of
a development (source) installation are in `install.log`.

The update runs from `%ProgramData%\FlowShift\updates`, never from inside the
program folder, and stops processes still running from
`%ProgramFiles%\FlowShift` (overlay host, legacy settings window) before it
moves the folder aside; a folder that stays busy is retried a few times. If it
still fails, the previous version keeps running and Software Update says in
plain words what happened and what to do. Updates need the administrator
rights of the `FlowShift` autostart task; the desktop shortcut starts FlowShift
through that task, so no UAC prompt appears. FlowShift `0.7.0-dev.29` and
`0.7.0-dev.30` cannot update themselves past this point ("access denied"):
install `0.7.0-dev.31` or newer once with `install_flowshift.bat`.

Never two installations at once (since `0.7.0-dev.35`): `install_flowshift.ps1`
(by hand, from Setup.exe or inside an update), `update_flowshift.ps1`, the
updater inside FlowShift and the uninstaller share one lock,
`%ProgramData%\FlowShift\updates\install.lock`, held open for the whole run
(Windows releases it when the process ends, also after a crash). A manual
installation that starts during an update waits for it (up to 20 minutes); an
update that finds the lock taken changes nothing, FlowShift keeps running and
tries again at its next regular check (Software Update: "Another FlowShift
installation or update was running").

Check first, then replace: `install_flowshift.ps1` copies the new program
files to `%ProgramFiles%\FlowShift.staging` and checks them (required files,
`VERSION`, file count) while the old FlowShift still runs. Only then is the
program folder swapped. A manual run keeps the previous folder as
`%ProgramFiles%\FlowShift.previous` until the new version answered the final
check and moves it back on any failure; during an update the update runner
keeps `%ProgramFiles%\FlowShift.rollback-<version>`. The rollback copy is only
ever moved back, never deleted on a failure, and copies of older versions are
removed only after the new version runs. If the previous version cannot be
started again, a Windows message says where the copy is and to run
`install_flowshift.bat` once more.

After a manual installation FlowShift does not update itself right away: the
first start waits one regular check interval (15 minutes) before its first
automatic check. A manual installation from an older folder says that a newer
version is installed or known, installs what was asked for, and the automatic
update brings the newer version back at that next check.

Development checkouts may check and download releases, but cannot install them.

## Publishing a new version for all PCs

Forgejo `main` is where FlowShift is developed; the other PCs only see GitHub
releases. Bringing the current Forgejo state to them is one step,
`scripts/publish_github_release.py`, and it runs **only after Viktor approved
exactly this version** (AGENTS.md 0.3 and 13). It needs Git and push rights to
both repositories on the machine that publishes, never on the PCs.

1. Overview, changes nothing (fetch only):
   `python3 scripts/publish_github_release.py plan`
   Shows the Forgejo `main` commit and its `VERSION` (`0.7.0-dev.N`), the
   version it would become (`0.7.0`), the last GitHub release, every commit
   since then, and anything that blocks (tag exists already, version not newer,
   GitHub `master` not a fast forward of `main`).
   "Tag exists already ... main is still at X.Y.Z-dev.N" right after a
   publication means the backport PR of step 7 is not merged yet: merging it
   puts `main` on the next development version at once (`0.7.8-dev.5` becomes
   `0.7.9-dev.1`, AGENTS.md 7; after `v0.7.8` main stayed at `0.7.8-dev.5`
   until the next build run, and Development PCs hung behind the release). A
   build run that comes first raises it the same way with `python3
   scripts/bump_dev_version.py`; `--check` and
   `src/python/test_bump_dev_version.py` are red until then. The script reads
   the tags locally and from Forgejo and GitHub (`git ls-remote --tags`; an
   unreachable remote is skipped): the tag sits on the release commit, which
   reaches `main` only with the backport, so a checkout that fetched just
   `main` does not have it yet. The backport of step 7 changes `VERSION` only.
2. Before asking Viktor: run the full regression of AGENTS.md section 5 "Before
   a stable release" (Windows lanes included) and list what is new, untested or
   known broken. The release build itself is proven green before the approval
   with `python3 scripts/publish_github_release.py build --version 0.7.1 --vom-main`:
   it builds Forgejo `main` (which must be at `0.7.1-dev.N`) exactly like
   `assets` would, with `VERSION` = `0.7.1` only in the temporary worktree, no
   tag, no upload, no token, and every check strict (a red `npm test` stops it;
   the option for red WebGUI tests is refused together with `--vom-main`).
3. With Viktor's approval:
   `python3 scripts/publish_github_release.py publish --version 0.7.0 --freigabe "Viktor <date> <where>"`
   It creates the release commit (`VERSION` = `0.7.0`, the approval in the
   commit message) on top of Forgejo `main` in a temporary worktree, the tag
   `v0.7.0`, pushes both to Forgejo (branch `release/v0.7.0` and the tag) and
   then to GitHub (`master` as fast forward, never forced, and the tag), and
   then the backport of step 7.
4. Build and publish the release **on the server, without GitHub Actions**
   (the GitHub account is locked for billing and nothing on GitHub may cost
   money; GitHub releases themselves are free):
   `/srv/opencode/autopilot/bin/flowshift-github release assets --version 0.7.0 --freigabe "Viktor <date> <where>"`
   `scripts/release_build.py` builds from a clean checkout of the tag: Python
   unit tests, WebGUI `npm ci` / `npm audit` / `npm test` / `npm run build`
   (Node.js 24.18.1, npm 12.0.2), the curated payload with the lists of
   `packaging/build_release.ps1` and the rules of
   `packaging/test_release_packaging.ps1`, `FlowShift-Setup.exe` with Inno
   Setup 6.7.4 under Wine 10 (no root, headless), `update-manifest.json` and
   `SHA256SUMS.txt`. The script checks the three files with the updater's
   validation, uploads them into a draft release, downloads them back and
   compares the hashes, and only then publishes the release as latest and runs
   `verify --download-setup` on `releases/latest`. A published release is never
   replaced; a failed run leaves an invisible draft that the next run reuses.
   The toolchain is installed once under `~/.cache/flowshift-release-tools`;
   every download is pinned by SHA-256 (Debian packages from the signed
   trixie index, Inno Setup from the official jrsoftware release, Node.js from
   nodejs.org). The full build log is in the printed work folder.
   A red `npm test` stops the build. Only when Viktor decided to publish with
   known red WebGUI tests (as for `v0.7.0`, Viktor 25.11.) add the explicit
   option `--rote-webgui-tests-nur-protokollieren` (also for `build`): the
   build log then says `WARNUNG: WebGUI-Tests rot: N von M` and the build goes
   on; a vitest crash still stops it, and every other check stays strict. It
   is never a default, and `v0.7.1` and later are built without it.
   `flowshift-github release probe` proves without any trace that the token
   may create releases and upload assets (a draft that is deleted again).
5. Check anytime, read-only:
   `python3 scripts/publish_github_release.py verify --version 0.7.0 --download-setup`
   checks `releases/latest` with the same validation an installed FlowShift
   uses (tag, assets, manifest, checksums, Setup.exe hash).
6. On a Windows PC: download `FlowShift-Setup.exe` from the release and install
   it once over an existing installation; the server cannot run the installer.
7. Backport (Ruecktrag), done by `publish` itself and checked again at the
   end of `assets`: the script creates the branch
   `task/release-v0.7.0-nach-main` from `origin/main`, runs
   `git merge -s ours --no-edit origin/release/v0.7.0` there (main's content
   stays) and, while `main` is still at `0.7.0-dev.N`, one commit that raises
   `VERSION` to `0.7.1-dev.1` (the only file of the PR's diff; empty diff when
   `main` already went on), pushes
   only that branch to Forgejo (never forced, no tags, nothing to GitHub) and
   opens its PR through the Forgejo API with git's credential for `origin`
   (without it, it prints the compare link). It prints which PR to merge:
   Viktor merges it in Forgejo **as a merge commit** (never squash or rebase,
   that would drop the release commit again). By hand, repeatable (an existing
   branch or PR is reused, a merged backport needs nothing):
   `python3 scripts/publish_github_release.py ruecktrag --version 0.7.0`.
   `plan` and `verify` say in one sentence whether the backport is still
   missing; until it is merged GitHub `master` is no ancestor of `main` and
   `plan` blocks the next publication. The script is started by Claude at the
   console only (with Viktor's approval of the version); bot runs keep their
   ban on `git merge`. `flowshift-github release` passes every subcommand
   through, so `ruecktrag` needs no change there.
8. `main` stands on the next development version (`0.7.1-dev.1`) as soon as
   the backport PR is merged; the next own commit goes on with `0.7.1-dev.2`.

`.github/workflows/release.yml` no longer starts on tags; it can only be run
by hand on GitHub and would only work again with a paid or unlocked account.

PCs with policy `install` then update by themselves within 6 hours (or at
their next start); the others see "Update available" in Software Update.

## Troubleshooting

| Problem | Fix |
|---|---|
| Device not found | Check firewall (UDP/TCP 45781), same subnet; over a VPN enter the address on the Peers page |
| Found by the scan, but ping/connect time out | The other PC blocks TCP 45781: on that PC open Peers and click **Set up firewall** (older versions: install the current FlowShift there, e.g. from a USB package) |
| Ping fails over WireGuard/Tailscale | Windows treats the VPN as a "Public" network: the installer's rules `FlowShift (TCP)`/`FlowShift (UDP)` allow 45781 for all profiles (`-Profile Any`); a block rule for Python/FlowShift under Inbound Rules wins over them; with Tailscale the ACL must allow both PCs |
| Scan finds the PC, connection times out | Two adapters into the same network (WLAN and WireGuard): since `0.7.8-dev.2` FlowShift binds to the adapter the search answer came in on and tries the others; Diagnostics shows the hint. If every adapter still fails, turn the VPN off at home |
| Cannot connect | Confirm the peer runs `tray.py --tray`, correct IP/port |
| Hotkey shows "(ungültig)" | Its target peer was removed; reassign or reset hotkeys |
| Input not injected into elevated app | Run the runtime as Administrator |

## Not available yet

- `flowshift-viewer.exe` (no video receiver; `src/viewer` is a stub)
- `flowshift-service.exe` (Rust service is experimental and does not build)
- video/monitor matrix

## Linux (planned, not working yet)

Cross-platform support (Linux↔Linux, Windows↔Linux) is **prepared but not
functional**. The protocol, capability handshake, backend abstraction and key
mapping are in place, but the Linux input backend is still a stub
(`src/python/input_backends/linux_stub.py`).

When implemented, the Linux backend will:
- capture via **evdev** (`/dev/input/event*`) and inject via **uinput**
  (`/dev/uinput`) — desktop-agnostic, working under both X11 and Wayland;
- require **device permissions**: read access to `/dev/input/event*`, read/write
  to `/dev/uinput` (via a udev rule + group, or a small privileged helper /
  systemd service).

Do not expect Linux forwarding to work until this is actually implemented and
tested. Full plan: [linux_backend_plan.md](linux_backend_plan.md).
