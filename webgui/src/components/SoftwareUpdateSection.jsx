import { useEffect, useRef, useState } from 'react'
import * as api from '../api.js'
import ButtonIcon from './ButtonIcon.jsx'
import UsbPackagePanel from './UsbPackagePanel.jsx'
import PeerUpdatePanel, { PEER_ERROR_TEXT } from './PeerUpdatePanel.jsx'
import UpdateOverview, { overviewSources } from './UpdateOverview.jsx'
import PeerUpdateStates from './PeerUpdateStates.jsx'

const ACTIVE_STATES = new Set([
  'checking', 'downloading', 'waiting_for_idle', 'install_handoff',
  'installing', 'restarting',
])

const STATE_LABELS = {
  idle: 'Idle',
  checking: 'Checking for updates',
  up_to_date: 'Up to date',
  update_available: 'Update available',
  downloading: 'Downloading update',
  downloaded: 'Ready to install',
  waiting_for_idle: 'Waiting for idle',
  install_handoff: 'Preparing installer',
  installing: 'Installing update',
  restarting: 'Restarting',
  error: 'Update error',
}

const CHANNEL_LABELS = {
  stable: 'Stable',
  development: 'Development',
}

const ERROR_HINTS = {
  source_unreachable: 'Forgejo is not reachable. The development channel needs your own network or VPN; FlowShift tries again automatically.',
  credentials_missing: 'Enter the Forgejo access below so FlowShift can fetch development versions.',
  credentials_rejected: 'Forgejo refused the stored access. Create a new access (read only) in Forgejo and enter it below.',
  node_missing: 'Development versions build their WebGUI with Node.js. Install Node.js LTS (version 24 or newer) once on this PC; FlowShift then installs the update by itself.',
  invalid_source_archive: 'The source archive from Forgejo failed the check and was not installed. FlowShift tries again with the next merged version.',
  install_busy: 'Another FlowShift installation or update was running, so nothing was changed. FlowShift tries again at its next regular check; to try right away, click Install once the other installation has finished.',
  not_elevated: 'FlowShift was started without administrator rights and cannot install updates. Sign out and in again (or restart the PC); FlowShift then starts through its autostart and installs the update by itself.',
}

// Stable channel (GitHub releases): every way a check, download or install
// can end, in plain words with what to do. No Git, Node.js or Forgejo access
// is involved on this channel.
const STABLE_ERROR_HINTS = {
  offline: 'No internet connection. Connect to the internet and click Check again.',
  dns_error: 'The DNS lookup failed: no internet yet, or the DNS server of this network (for example a Pi-hole) did not answer. FlowShift checks again by itself.',
  dns_blocked: 'A DNS filter in this network (for example Pi-hole) blocks GitHub: the name resolves to 0.0.0.0. Allow the address named below in the filter; FlowShift checks again by itself.',
  tls_error: 'The secure connection to GitHub failed. Usually a security program or proxy that inspects HTTPS, or a wrong clock on this PC. FlowShift checks again by itself.',
  proxy_error: 'The proxy set on this PC refused the connection to GitHub. FlowShift checks again by itself.',
  timeout: 'GitHub did not answer in time. Check the internet connection and click Check again.',
  transport_error: 'The connection to GitHub was cut off. Check the internet connection; FlowShift checks again by itself.',
  rate_limit: 'GitHub refused the check for now (too many requests from this network). FlowShift tries again later; you can also click Check again in an hour.',
  server_error: 'GitHub had a server problem. Click Check again in a few minutes.',
  http_error: 'GitHub answered unexpectedly. Click Check again later.',
  missing_asset: 'The newest release on GitHub is incomplete (installer or checksum file missing). Nothing was downloaded; FlowShift tries again later.',
  invalid_release: 'The newest release on GitHub failed the safety check. Nothing was downloaded; FlowShift tries again later.',
  invalid_manifest: 'The newest release on GitHub failed the safety check. Nothing was downloaded; FlowShift tries again later.',
  digest_mismatch: 'The newest release on GitHub failed the safety check (checksums differ). Nothing was downloaded; FlowShift tries again later.',
  incompatible_updater: 'This FlowShift is too old to install the newest version by itself. Open the GitHub release page (link under Source), download FlowShift-Setup.exe and run it once; your settings are kept.',
  download_http_error: 'The download from GitHub failed. Check the internet connection and click Download again.',
  download_timeout: 'The download from GitHub took too long. Check the internet connection and click Download again.',
  download_transport_error: 'The download from GitHub failed. Check the internet connection and click Download again.',
  download_interrupted: 'The download was interrupted. Click Download again.',
  download_filesystem_error: 'The installer could not be saved (disk full or no access to the FlowShift data folder). Free some space and click Download again.',
  size_mismatch: 'The downloaded installer did not match the published size and was not used. Click Download again.',
  hash_mismatch: 'The downloaded installer did not match the published checksum and was not used. Click Download again.',
  runner_missing: 'The FlowShift updater is missing in the program folder. Run FlowShift-Setup.exe from the GitHub release page once; your settings are kept.',
  ack_timeout: 'The updater did not start. Click Install again; if it happens again, restart the PC first.',
}

// Why the last install run failed (cause from the updater result) and what to
// do, in plain words. The updater keeps the technical details in update.log.
const INSTALL_CAUSES = {
  program_folder_in_use: {
    what: 'Windows did not let FlowShift replace its program folder because a program still had it open.',
    todo: 'Nothing to do: FlowShift now closes its leftover processes before an update and tries again with the next newer version. To try right away, click Install.',
  },
  runtime_did_not_stop: {
    what: 'FlowShift did not stop in time for the update, so nothing was changed.',
    todo: 'Click Install to try again. If it happens again, restart the PC first.',
  },
  installer_failed: {
    what: 'The new version could not be set up, so the previous version was put back.',
    todo: 'FlowShift tries again with the next newer version. The FlowShift log folder (install.log, update.log) has the details.',
  },
  new_version_did_not_start: {
    what: 'The new version did not start correctly, so the previous version was put back.',
    todo: 'FlowShift tries again with the next newer version. The FlowShift log folder (update.log) has the details.',
  },
  rollback_failed: {
    what: 'The update failed and the previous version could not be put back automatically.',
    todo: 'Download FlowShift-Setup.exe from the GitHub release page (link under Source) and run it once (development channel: install_flowshift.bat from your FlowShift folder); your settings are kept. The previous version stays in Program Files\\FlowShift.rollback-<version> until then.',
  },
  other: {
    what: 'The update could not be installed.',
    todo: 'Click Install to try again. The FlowShift log folder (update.log) has the details.',
  },
}

// Bookkeeping notices that only mirror files the updater keeps on purpose.
const TECHNICAL_NOTICES = new Set(['update_result_present', 'stale_update_plan'])

const DEFAULT_SETTINGS = {
  enabled: true,
  check_on_start: true,
  channel: 'stable',
  policy: 'notify',
}

function formatDate(value) {
  if (!value) return 'Never'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString()
}

function formatMegabytes(value) {
  if (typeof value !== 'number' || value < 0) return null
  return `${(value / (1024 * 1024)).toFixed(1)} MB`
}

// Network failures of a check: the hint plus the exact failure and the
// address it happened on (Viktor 30.11.: "The connection to GitHub failed"
// alone did not say whether DNS, the Pi-hole, TLS or a limit was the cause).
const NETWORK_CODES = new Set(['offline', 'dns_error', 'dns_blocked', 'timeout', 'transport_error', 'tls_error', 'proxy_error', 'rate_limit', 'server_error', 'http_error', 'source_unreachable'])

function errorText(error) {
  if (!error) return null
  if (typeof error === 'string') return error
  const hint = ERROR_HINTS[error.code] || STABLE_ERROR_HINTS[error.code]
  if (hint && NETWORK_CODES.has(error.code) && (error.message || error.host)) {
    const detail = error.message && error.message !== hint ? ` Details: ${error.message}` : ''
    const address = error.host && !(error.message || '').includes(error.host) ? ` Address: ${error.host}.` : ''
    return `${hint}${detail}${address}`
  }
  return hint || error.message || error.code || JSON.stringify(error)
}

function formatRetry(seconds) {
  if (typeof seconds !== 'number' || seconds < 0) return null
  if (seconds < 90) return 'in about a minute'
  return `in about ${Math.round(seconds / 60)} minutes`
}

const FOUND_STATES = new Set(['update_available', 'downloading', 'downloaded', 'waiting_for_idle', 'install_handoff', 'installing', 'restarting'])
const HAVE_DOWNLOAD_STATES = new Set(['downloaded', 'waiting_for_idle', 'install_handoff', 'installing', 'restarting'])
const INSTALL_RUNNING_STATES = new Set(['waiting_for_idle', 'install_handoff', 'installing', 'restarting'])

// The three steps of an update as Software Update shows them, each with
// done / running / failed / next / not needed and one short line.
function updateSteps(update, failedInstall) {
  const state = update.state
  const failedOperation = update.last_error?.operation
  const latest = update.latest_version
  const lastInstall = update.last_install
  let check
  if (state === 'checking') check = ['running', 'Checking...']
  else if (failedOperation === 'check') check = ['failed', 'Check failed']
  else if (FOUND_STATES.has(state) || (state === 'error' && latest && latest !== update.current_version)) check = ['done', `Found ${latest}`]
  else if (state === 'up_to_date') check = ['done', 'No newer version']
  else check = ['next', 'Not checked yet']
  let download
  if (state === 'downloading') {
    const percent = update.progress?.percentage
    download = ['running', typeof percent === 'number' ? `Downloading ${percent.toFixed(0)}%` : 'Downloading...']
  } else if (failedOperation === 'download') download = ['failed', 'Download failed']
  else if (HAVE_DOWNLOAD_STATES.has(state)) download = ['done', 'Downloaded and verified']
  else if (check[0] === 'done' && check[1] !== 'No newer version') download = ['next', 'Ready to download']
  else download = ['idle', 'Nothing to download']
  let install
  if (INSTALL_RUNNING_STATES.has(state)) install = ['running', state === 'waiting_for_idle' ? 'Waiting until FlowShift is idle' : 'Installing...']
  else if (failedOperation === 'install' || failedInstall) install = ['failed', 'Install failed']
  else if (state === 'downloaded') install = ['next', 'Ready to install']
  else if (lastInstall?.result === 'success' && lastInstall.installed) install = ['done', `Installed ${lastInstall.to_version}`]
  else install = ['idle', 'Nothing to install']
  return [['Check', ...check], ['Download', ...download], ['Install', ...install]]
}

const STEP_ICONS = { done: 'fa-circle-check', running: 'fa-spinner fa-spin', failed: 'fa-circle-xmark', next: 'fa-circle-right', idle: 'fa-circle' }

// Result of a clicked operation once the runtime has finished it.
function outcomeMessage(name, next) {
  const failed = next.last_error?.operation === name || (name === 'install' && next.last_error?.operation === 'install_prepare')
  if (failed) {
    const label = { check: 'Check', download: 'Download', install: 'Install' }[name]
    return { type: 'error', text: `${label} failed: ${errorText(next.last_error)}` }
  }
  if (name === 'check' && next.state === 'update_available') {
    return { type: 'success', text: `Check finished: FlowShift ${next.latest_version} is available. Next step: Download.` }
  }
  if (name === 'check' && next.state === 'up_to_date') {
    return { type: 'success', text: `Check finished: FlowShift ${next.current_version} is the newest version.` }
  }
  if (name === 'download' && next.state === 'downloaded') {
    return { type: 'success', text: `Download finished and verified: FlowShift ${next.latest_version} is ready. Next step: Install.` }
  }
  if (name === 'install' && INSTALL_RUNNING_STATES.has(next.state)) {
    return { type: 'success', text: `Installing FlowShift ${next.latest_version}: FlowShift closes now and starts again by itself in about a minute. This page reconnects by itself.` }
  }
  return null
}

function peerErrorText(error) {
  if (!error) return null
  return PEER_ERROR_TEXT[error.code] || error.message || error.code
}

const PEER_RUNNING = new Set(['downloading', 'waiting', 'installing'])

function peerSource(next) {
  return (next?.overview?.sources || []).find((entry) => entry.id === 'peer') || null
}

function operationMarker(name, next) {
  if (name === 'check') return `${next.last_check_at}|${next.state}`
  return `${next.state}|${next.last_error?.at || ''}`
}

export default function SoftwareUpdateSection() {
  const [update, setUpdate] = useState(null)
  const [draft, setDraft] = useState(DEFAULT_SETTINGS)
  const [operation, setOperation] = useState(null)
  const [saving, setSaving] = useState(false)
  const [message, setMessage] = useState(null)
  const [accessToken, setAccessToken] = useState('')
  const [savingAccess, setSavingAccess] = useState(false)
  const pollingRef = useRef(false)
  const operationRef = useRef(null)
  const dirtyRef = useRef(false)
  const editVersionRef = useRef(0)
  const fastPollingRef = useRef(true)
  const mountedRef = useRef(false)
  // Clicked operation whose result is still to be reported, and whether the
  // runtime is restarting for an install (the status call fails meanwhile).
  const pendingRef = useRef(null)
  const restartingRef = useRef(false)
  // Source the one Check / Download / Install row works with; null = the
  // best offer of the overview (else the followed channel).
  const [chosenSource, setChosenSource] = useState(null)

  const reportOutcome = (next) => {
    const pending = pendingRef.current
    if (!pending) return
    const active = ACTIVE_STATES.has(next.state) || next.operation_active === true
    if (active) pending.sawActive = true
    const changed = operationMarker(pending.name, next) !== pending.marker
    const installStarted = pending.name === 'install' && (next.state === 'installing' || next.state === 'restarting')
    if (!installStarted && (active || !(pending.sawActive || changed))) return
    pendingRef.current = null
    restartingRef.current = installStarted
    const outcome = outcomeMessage(pending.name, next)
    if (outcome) setMessage(outcome)
  }

  const applyStatus = (payload) => {
    const next = payload?.update
    if (!next || typeof next !== 'object') throw new Error('Update status response is invalid')
    fastPollingRef.current = ACTIVE_STATES.has(next.state) || next.operation_active === true
      || PEER_RUNNING.has(peerSource(next)?.peer_state)
    if (!ACTIVE_STATES.has(next.state)) restartingRef.current = false
    reportOutcome(next)
    setUpdate(next)
    if (!dirtyRef.current) {
      setDraft({
        enabled: next.enabled,
        check_on_start: next.check_on_start,
        channel: next.channel,
        policy: next.policy,
      })
    }
    return next
  }

  const refresh = async () => {
    if (pollingRef.current) return null
    pollingRef.current = true
    try {
      const payload = await api.getUpdateStatus()
      if (!mountedRef.current) return null
      const next = applyStatus(payload)
      setMessage((current) => current?.kind === 'load-error' ? null : current)
      return next
    } catch (error) {
      if (mountedRef.current && restartingRef.current) {
        setMessage({ kind: 'load-error', type: 'info', text: 'FlowShift is restarting for the update. This page reconnects by itself.' })
      } else if (mountedRef.current) {
        setMessage({ kind: 'load-error', type: 'error', text: `Could not load update status: ${error.message}` })
      }
      return null
    } finally {
      pollingRef.current = false
    }
  }

  useEffect(() => {
    mountedRef.current = true
    let idleSeconds = 10
    refresh()
    const timer = window.setInterval(() => {
      idleSeconds += 1
      if (fastPollingRef.current || idleSeconds >= 10) {
        idleSeconds = 0
        refresh()
      }
    }, 1000)
    return () => {
      mountedRef.current = false
      window.clearInterval(timer)
    }
  }, [])

  const changeSetting = (key, value) => {
    dirtyRef.current = true
    editVersionRef.current += 1
    setDraft((current) => ({ ...current, [key]: value }))
  }

  const runOperation = async (name, request) => {
    if (operationRef.current) return
    operationRef.current = name
    fastPollingRef.current = true
    setOperation(name)
    setMessage(null)
    pendingRef.current = update ? { name, marker: operationMarker(name, update), sawActive: false } : null
    try {
      const result = await request()
      if (!mountedRef.current) return
      if (result.status !== 'queued') pendingRef.current = null
      // A status poll may already have reported the result while the request ran.
      if (result.status !== 'queued' || pendingRef.current) {
        setMessage({
          type: result.status === 'queued' ? 'success' : 'info',
          text: result.message || `${name} ${result.status}`,
        })
      }
      await refresh()
    } catch (error) {
      pendingRef.current = null
      if (mountedRef.current) setMessage({ type: 'error', text: error.message })
    } finally {
      operationRef.current = null
      if (mountedRef.current) setOperation(null)
    }
  }

  const saveSettings = async () => {
    if (saving) return
    const editVersion = editVersionRef.current
    setSaving(true)
    setMessage(null)
    try {
      await api.saveUpdateSettings(draft)
      if (!mountedRef.current) return
      if (editVersionRef.current === editVersion) dirtyRef.current = false
      setMessage({ type: 'success', text: 'Update settings saved.' })
      await refresh()
    } catch (error) {
      if (mountedRef.current) setMessage({ type: 'error', text: error.message })
    } finally {
      if (mountedRef.current) setSaving(false)
    }
  }

  const saveAccess = async (token) => {
    if (savingAccess) return
    setSavingAccess(true)
    setMessage(null)
    try {
      await api.saveDevelopmentAccess(token)
      if (!mountedRef.current) return
      setAccessToken('')
      setMessage({ type: 'success', text: token === null ? 'Forgejo access removed.' : 'Forgejo access stored securely.' })
      await refresh()
    } catch (error) {
      if (mountedRef.current) setMessage({ type: 'error', text: error.message })
    } finally {
      if (mountedRef.current) setSavingAccess(false)
    }
  }

  // Download / Install of an offer of a connected PC: the same buttons as for
  // GitHub and Forgejo (Viktor 30.11.: one flow for every source).
  const runPeerAction = async (action) => {
    if (operationRef.current) return
    operationRef.current = action
    setOperation(action)
    setMessage(null)
    try {
      await api.peerUpdateAction(action)
      if (!mountedRef.current) return
      const text = {
        download: 'Fetching the package from the connected PC. It is checked file by file before anything is installed.',
        install: 'Installing the version of the connected PC: FlowShift restarts by itself as soon as it is idle.',
        cancel: 'Update from the connected PC cancelled.',
      }[action]
      setMessage({ type: 'success', text })
      await refresh()
    } catch (error) {
      if (mountedRef.current) setMessage({ type: 'error', text: PEER_ERROR_TEXT[error.message] || error.message })
    } finally {
      operationRef.current = null
      if (mountedRef.current) setOperation(null)
    }
  }

  const savePeerSetting = async (value) => {
    if (saving) return
    setSaving(true)
    setMessage(null)
    try {
      await api.savePeerUpdateSettings(value)
      if (!mountedRef.current) return
      setMessage({ type: 'success', text: 'Setting for updates from connected PCs saved.' })
      await refresh()
    } catch (error) {
      if (mountedRef.current) setMessage({ type: 'error', text: error.message })
    } finally {
      if (mountedRef.current) setSaving(false)
    }
  }

  // Follow the other channel (GitHub Stable or Forgejo Development) and check
  // it right away.
  const followSource = async (entry) => {
    if (saving || !entry?.channel) return
    setSaving(true)
    setMessage(null)
    try {
      await api.saveUpdateSettings({ ...draft, channel: entry.channel })
      if (!mountedRef.current) return
      dirtyRef.current = false
      setDraft((current) => ({ ...current, channel: entry.channel }))
      setChosenSource(null)
    } catch (error) {
      if (mountedRef.current) setMessage({ type: 'error', text: error.message })
      return
    } finally {
      if (mountedRef.current) setSaving(false)
    }
    await runOperation('check', api.checkForUpdates)
  }

  const state = update?.state
  const authoritativeBusy = ACTIVE_STATES.has(state) || update?.operation_active === true
  const busy = Boolean(operation) || authoritativeBusy
  const knownUpdate = Boolean(
    update?.latest_version
    && update.latest_version !== update.current_version
    && (state === 'update_available' || state === 'error')
  )
  const canDownload = knownUpdate && !busy
  const canInstall = state === 'downloaded' && update?.can_install === true && !busy
  const progress = update?.progress
  const downloadedMb = formatMegabytes(progress?.bytes_downloaded)
  const totalMb = formatMegabytes(progress?.bytes_total)
  const speedMb = formatMegabytes(progress?.bytes_per_second)
  const lastInstall = update?.last_install
  const failedInstall = lastInstall && lastInstall.result !== 'success' && !lastInstall.installed
    ? lastInstall
    : null
  const installCause = failedInstall ? (INSTALL_CAUSES[failedInstall.cause] || INSTALL_CAUSES.other) : null
  const installedOk = lastInstall && lastInstall.result === 'success' && lastInstall.installed ? lastInstall : null
  // A failed check is shown at its source in the overview.
  const lastError = (failedInstall && update?.last_error?.code === 'update_install_failed')
    || update?.last_error?.operation === 'check'
    ? null
    : errorText(update?.last_error)
  const notices = (update?.recovery_notices || []).filter((notice) => !TECHNICAL_NOTICES.has(notice?.code)
    && !(failedInstall && notice?.code === 'interrupted_operation'))
  const access = update?.development_access
  const sources = update ? overviewSources(update) : []
  const followedId = update?.channel === 'development' ? 'forgejo' : 'github'
  const selectableIds = sources.filter((entry) => entry.selectable).map((entry) => entry.id)
  const selected = (chosenSource && selectableIds.includes(chosenSource) && chosenSource)
    || update?.overview?.best || followedId
  const selectedEntry = sources.find((entry) => entry.id === selected) || sources[0] || null
  const peer = peerSource(update)
  const peerSelected = Boolean(selected === 'peer' && peer)
  const peerRunning = PEER_RUNNING.has(peer?.peer_state)
  const downloadEnabled = peerSelected
    ? !busy && !peerRunning && peer.peer_state !== 'downloaded' && Boolean(peer.offered_version)
    : canDownload
  const installEnabled = peerSelected
    ? !busy && !peerRunning && Boolean(peer.offered_version)
    : canInstall
  const peerCancellable = peerSelected && (peer.peer_state === 'downloading' || peer.peer_state === 'waiting')
  const history = Array.isArray(update?.history) ? update.history : null

  return (
    <section className="settings-group software-update" aria-labelledby="software-update-title">
      <h3 id="software-update-title"><i className="fas fa-arrows-rotate" /> Software Update</h3>

      {message && (
        <div className={`msg-box update-message ${message.type || 'info'}`} aria-live="polite">
          {message.text}
        </div>
      )}

      {!update ? (
        <p className="update-muted">Loading update status...</p>
      ) : (
        <>
          <UpdateOverview
            update={update}
            stateLabel={STATE_LABELS[state] || state || 'Unknown'}
            sources={sources}
            selected={selected}
            onSelect={setChosenSource}
            draft={draft}
            onChangeSetting={changeSetting}
            onFollow={followSource}
            onSavePeerSetting={savePeerSetting}
            busy={busy || saving}
            errorText={errorText}
            peerErrorText={peerErrorText}
          />

          <ol className="update-steps" data-testid="update-steps" aria-label="Update steps" hidden={peerSelected}>
            {updateSteps(update, failedInstall).map(([label, status, text]) => (
              <li key={label} className={`update-step ${status}`} data-status={status}>
                <i className={`fas ${STEP_ICONS[status]}`} aria-hidden="true" />
                <span className="update-step-label">{label}</span>
                <span className="update-step-text">{text}</span>
              </li>
            ))}
          </ol>

          {state === 'waiting_for_idle' && (
            <div className="update-notice" aria-live="polite">
              <strong>Waiting for idle</strong>
              <span>Update downloaded. Installation will start when FlowShift is idle.</span>
            </div>
          )}

          {update.channel === 'stable' && (
            <p className="update-muted" data-testid="update-no-downgrade">
              The installed version can be newer than the latest GitHub version (for example after installing from a USB package); then there is nothing to do, FlowShift never installs an older version.
            </p>
          )}

          {update.development_mode && update.runtime_layout === 'unpacked_package' && (
            <div className="update-notice warning" data-testid="update-unpacked-package">
              <strong>Not installed: FlowShift runs from an unpacked folder</strong>
              <span>
                This FlowShift was started straight from an unpacked folder (for example a USB package), not from its
                program folder Program Files\FlowShift, so it cannot install updates. In that folder double-click
                install_flowshift.bat once and accept the Windows prompt; your settings are kept and from then on
                updates install by themselves.
              </span>
            </div>
          )}
          {update.development_mode && update.runtime_layout !== 'unpacked_package' && (
            <div className="update-notice warning">
              <strong>Development checkout</strong>
              <span>Automatic installation unavailable in development checkout. Download remains available for verification.</span>
            </div>
          )}
          {!update.development_mode && update.elevated === false && (
            <div className="update-notice warning" data-testid="update-not-elevated">
              <strong>Updates cannot install: no administrator rights</strong>
              <span>
                FlowShift runs without administrator rights, so every install would stop with an error. Start FlowShift
                with its desktop icon (it starts through the autostart task) or sign out and in again. If this Windows
                account is not an administrator, run FlowShift-Setup.exe from the GitHub release page once with an
                administrator; your settings are kept.
              </span>
            </div>
          )}

          {progress && (state === 'downloading' || progress.bytes_downloaded > 0) && (
            <div className="update-progress" aria-label="Download progress">
              <div className="update-progress-heading">
                <span>{downloadedMb || `${progress.bytes_downloaded} bytes`}{totalMb ? ` / ${totalMb}` : ''}</span>
                {typeof progress.percentage === 'number' && <strong>{progress.percentage.toFixed(1)}%</strong>}
              </div>
              {typeof progress.percentage === 'number' && (
                <div className="transfer-bar-track">
                  <div className="transfer-bar-fill" style={{ width: `${Math.max(0, Math.min(100, progress.percentage))}%` }} />
                </div>
              )}
              <div className="update-progress-meta">
                {speedMb && <span>{speedMb}/s</span>}
                {typeof progress.eta_seconds === 'number' && <span>ETA {Math.ceil(progress.eta_seconds)}s</span>}
              </div>
            </div>
          )}

          {lastError && <div className="msg-box error update-error" aria-live="polite">{lastError}</div>}
          {lastError && update.last_error?.operation === 'check' && formatRetry(update.network_retry_seconds) && (
            <div className="update-recovery" data-testid="update-network-retry">
              FlowShift checks again by itself {formatRetry(update.network_retry_seconds)}.
            </div>
          )}
          {failedInstall && (
            <div className="update-notice warning" data-testid="update-last-install" aria-live="polite">
              <strong>Update to {failedInstall.to_version} was not installed ({formatDate(failedInstall.finished_at)})</strong>
              <span>
                {installCause.what}
                {failedInstall.cause !== 'rollback_failed' && ` FlowShift ${update.current_version} keeps running as before.`}
              </span>
              <span>What to do: {installCause.todo}</span>
            </div>
          )}
          {installedOk && (
            <div className="update-recovery" data-testid="update-last-install-ok">
              Last update: FlowShift {installedOk.to_version} was installed ({formatDate(installedOk.finished_at)}).
            </div>
          )}
          {update.automatic_install_held && (
            <div className="update-recovery" data-testid="update-held">
              FlowShift does not install {update.latest_version} again by itself after this failed attempt; it tries the next newer version automatically. Click Install to try {update.latest_version} now.
            </div>
          )}
          {notices.map((notice, index) => (
            <div className="update-recovery" key={`${notice.code || 'notice'}-${index}`}>{notice.message || notice.code}</div>
          ))}

          <div className="update-settings-grid">
            <label className="update-checkbox">
              <input type="checkbox" checked={draft.enabled} onChange={(event) => changeSetting('enabled', event.target.checked)} />
              <span>Enable automatic updates</span>
            </label>
            <label className="update-checkbox">
              <input type="checkbox" checked={draft.check_on_start} onChange={(event) => changeSetting('check_on_start', event.target.checked)} />
              <span>Check on start</span>
            </label>
          </div>

          {draft.channel === 'development' && (
            <div className="update-notice" data-testid="development-access">
              <strong>Forgejo access {access?.configured ? '(stored)' : '(missing)'}</strong>
              <span>
                Development versions come from your own Forgejo and are only reachable in your own network or VPN.
                {access?.configured
                  ? ' The access is stored in the Windows credential store of this PC.'
                  : ' Paste a Forgejo access token with read access once; it is stored in the Windows credential store, never in the settings file.'}
              </span>
              <label>
                <span>Forgejo access token</span>
                <input
                  type="password"
                  autoComplete="off"
                  value={accessToken}
                  onChange={(event) => setAccessToken(event.target.value)}
                  placeholder={access?.configured ? 'stored' : 'paste token'}
                />
              </label>
              <div className="update-actions">
                <button
                  type="button"
                  className="btn btn-outline btn-icon"
                  onClick={() => saveAccess(accessToken.trim())}
                  disabled={savingAccess || accessToken.trim().length < 8}
                  title={savingAccess ? 'Saving access...' : 'Save access'}
                  aria-label={savingAccess ? 'Saving access...' : 'Save access'}
                >
                  {savingAccess ? <i className="fas fa-spinner fa-spin" aria-hidden="true" /> : <ButtonIcon name="save" />}
                </button>
                {access?.configured && (
                  <button
                    type="button"
                    className="btn btn-ghost btn-icon"
                    onClick={() => saveAccess(null)}
                    disabled={savingAccess}
                    title="Remove access"
                    aria-label="Remove access"
                  >
                    <ButtonIcon name="trash" />
                  </button>
                )}
              </div>
            </div>
          )}

          <button className="btn btn-ghost btn-sm update-save" onClick={saveSettings} disabled={saving}>
            <i className={`fas ${saving ? 'fa-spinner fa-spin' : 'fa-floppy-disk'}`} />
            {saving ? 'Saving...' : 'Save Update Settings'}
          </button>

          {update.release_notes && (
            <div className="update-release-notes">
              <h4>Release notes</h4>
              <pre>{update.release_notes}</pre>
            </div>
          )}

          <div className="update-flow" data-testid="update-flow">
            <span data-testid="update-selected-source">
              {selectedEntry?.offered_version && selectedEntry.selectable
                ? `Download and Install take ${selectedEntry.offered_version} from ${selectedEntry.label}.`
                : `Check asks ${selectedEntry?.label || 'the followed source'}; connected PCs offer a newer version by themselves.`}
            </span>
            <div className="update-actions">
              <button className="btn btn-outline btn-sm btn-touch" onClick={() => runOperation('check', api.checkForUpdates)} disabled={busy}
                title="Check the followed source (GitHub or Forgejo) now">
                {operation === 'check' ? 'Checking...' : 'Check'}
              </button>
              <button className="btn btn-secondary btn-sm btn-touch"
                onClick={() => (peerSelected ? runPeerAction('download') : runOperation('download', api.downloadUpdate))}
                disabled={!downloadEnabled}
                title={peerSelected ? `Download from ${peer.label}` : 'Download from the followed source'}>
                <ButtonIcon name="download" /> {operation === 'download' ? 'Downloading...' : 'Download'}
              </button>
              <button className="btn btn-primary btn-sm btn-touch"
                onClick={() => (peerSelected ? runPeerAction('install') : runOperation('install', api.installUpdate))}
                disabled={!installEnabled}
                title={peerSelected ? `Install from ${peer.label} and restart FlowShift` : (update.blocked_reason || 'Install and restart FlowShift')}>
                <ButtonIcon name="install" /> {operation === 'install' ? 'Installing...' : 'Install'}
              </button>
              {peerCancellable && (
                <button className="btn btn-ghost btn-sm btn-touch" onClick={() => runPeerAction('cancel')} disabled={Boolean(operation)}
                  title="Cancel the update from the connected PC" aria-label="Cancel the update from the connected PC">
                  <ButtonIcon name="xmark" /> Cancel
                </button>
              )}
            </div>
          </div>

          <div className="update-history-box" data-testid="update-history">
            <h4>Update history</h4>
            {history && history.length > 0 ? (
              <ul>
                {history.map((entry, index) => (
                  <li key={`${entry.at}-${entry.event}-${index}`} data-event={entry.event}>
                    <span className="update-muted">{formatDate(entry.at)}</span>{' '}
                    {entry.text}
                  </li>
                ))}
              </ul>
            ) : (
              <span className="update-muted">No update steps recorded yet.</span>
            )}
          </div>

          {!update.development_mode && <PeerUpdatePanel />}

          <PeerUpdateStates />

          {update.channel === 'development' && !update.development_mode && <UsbPackagePanel />}
        </>
      )}
    </section>
  )
}
