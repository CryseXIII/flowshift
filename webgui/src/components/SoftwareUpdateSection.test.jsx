import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import SoftwareUpdateSection from './SoftwareUpdateSection.jsx'
import * as api from '../api.js'

vi.mock('../api.js', () => ({
  getUpdateStatus: vi.fn(),
  checkForUpdates: vi.fn(),
  downloadUpdate: vi.fn(),
  installUpdate: vi.fn(),
  saveUpdateSettings: vi.fn(),
  saveDevelopmentAccess: vi.fn(),
  getUsbPackage: vi.fn(),
  createUsbPackage: vi.fn(),
  getPeerUpdate: vi.fn(),
  savePeerUpdateSettings: vi.fn(),
  peerUpdateAction: vi.fn(),
  getStatus: vi.fn(),
}))

function update(overrides = {}) {
  return {
    state: 'update_available',
    current_version: '0.4.0',
    latest_version: '0.5.0',
    channel: 'stable',
    policy: 'notify',
    enabled: true,
    check_on_start: true,
    last_check_at: '2026-07-21T10:00:00Z',
    last_successful_check_at: '2026-07-21T10:00:00Z',
    release_notes: '<b>Security fixes</b>\nSecond line',
    release_url: 'https://github.com/CryseXIII/flowshift/releases/tag/v0.5.0',
    downloaded_asset: null,
    progress: {
      bytes_downloaded: 0,
      bytes_total: 2097152,
      percentage: 0,
      bytes_per_second: 0,
      eta_seconds: null,
    },
    can_install: false,
    operation_active: false,
    blocked_reason: 'update_not_downloaded',
    development_mode: false,
    last_error: null,
    last_update_result: null,
    recovery_notices: [],
    ...overrides,
  }
}

function response(overrides) {
  return { ok: true, update: update(overrides) }
}

describe('SoftwareUpdateSection', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    api.getUpdateStatus.mockResolvedValue(response())
    api.checkForUpdates.mockResolvedValue({ status: 'queued', message: 'Check queued' })
    api.downloadUpdate.mockResolvedValue({ status: 'queued', message: 'Download queued' })
    api.installUpdate.mockResolvedValue({ status: 'queued', message: 'Install queued' })
    api.saveUpdateSettings.mockResolvedValue({ ok: true })
    api.getPeerUpdate.mockResolvedValue({ ok: true, peer_update: { state: 'idle', policy: 'notify', allow_development: false, channel: 'stable', installed_version: '0.4.0', offer: null, log: [] } })
    api.getStatus.mockResolvedValue({ peers: [] })
  })

  it('tells an unpacked USB package apart from a development checkout', async () => {
    api.getUpdateStatus.mockResolvedValue(response({
      development_mode: true,
      runtime_layout: 'unpacked_package',
      blocked_reason: 'development_checkout',
    }))
    render(<SoftwareUpdateSection />)

    expect(await screen.findByTestId('update-unpacked-package')).toHaveTextContent('double-click install_flowshift.bat once')
    expect(screen.queryByText('Development checkout')).toBeNull()
  })

  it('warns before the first install when FlowShift has no administrator rights', async () => {
    api.getUpdateStatus.mockResolvedValue(response({ elevated: false }))
    render(<SoftwareUpdateSection />)

    expect(await screen.findByTestId('update-not-elevated')).toHaveTextContent('no administrator rights')
  })

  it('shows the update state another PC reported, and why an old PC reports none', async () => {
    api.getStatus.mockResolvedValue({
      peers: [
        {
          identity: 'device:aa', name: 'LAPTOP-K85O4NIN',
          update_diagnosis: {
            available: true, connected: true, version: '0.7.8', variant: 'usb', channel: 'stable',
            automatic: true, policy: 'install', last_check_at: '2026-11-28T18:55:00Z',
            latest_version: '0.7.9', problem: 'x',
            text: 'The last install failed: FlowShift runs there without administrator rights, so it cannot install.',
            error: { code: 'not_elevated', operation: 'install', at: '2026-11-28T18:55:10Z' },
          },
        },
        {
          identity: 'device:bb', name: 'OLD-PC',
          update_diagnosis: {
            available: false, connected: true, version: '0.7.1-dev.6',
            text: 'FlowShift 0.7.1-dev.6 on that PC does not report its update state over the connection yet',
          },
        },
        { identity: 'device:cc', name: 'NOT-CONNECTED', update_diagnosis: null },
      ],
    })
    render(<SoftwareUpdateSection />)

    const rows = await screen.findAllByTestId('peer-update-state-row')
    expect(rows).toHaveLength(2)
    expect(rows[0]).toHaveTextContent('LAPTOP-K85O4NIN: FlowShift 0.7.8 (installed from a USB package)')
    expect(rows[0]).toHaveTextContent('Channel Stable (GitHub); automatic updates download and install automatically')
    expect(rows[0]).toHaveTextContent('without administrator rights')
    expect(rows[1]).toHaveTextContent('OLD-PC: FlowShift 0.7.1-dev.6')
    expect(rows[1]).toHaveTextContent('does not report its update state')
    expect(screen.queryByText(/NOT-CONNECTED/)).toBeNull()
  })

  it('shows last installed with source, the update history, and the other PC\'s last install', async () => {
    api.getUpdateStatus.mockResolvedValue(response({
      state: 'up_to_date',
      latest_version: '0.4.0',
      last_installed: {
        version: '0.4.0', at: '2026-11-29T11:54:00Z', event: 'installed', source: 'peer', peer: 'BOOK-Viktor',
        source_label: 'the other PC BOOK-Viktor',
      },
      history: [
        { at: '2026-11-29T11:54:00Z', event: 'installed', text: 'Installed 0.4.0 (was 0.3.9) from the other PC BOOK-Viktor.' },
        { at: '2026-11-29T11:50:00Z', event: 'offer_received', text: 'BOOK-Viktor offered FlowShift 0.4.0.' },
      ],
    }))
    api.getStatus.mockResolvedValue({
      peers: [{
        identity: 'device:aa', name: 'LAPTOP-K85O4NIN',
        update_diagnosis: {
          available: true, connected: true, version: '0.4.0', variant: 'usb', channel: 'stable',
          automatic: true, policy: 'install', text: 'Up to date.', problem: '',
          last_installed: { version: '0.4.0', at: '2026-11-29T11:54:00Z', source: 'manual', peer: null },
        },
      }],
    })
    render(<SoftwareUpdateSection />)

    const last = await screen.findByTestId('update-last-installed')
    expect(last).toHaveTextContent('0.4.0')
    expect(last).toHaveTextContent('the other PC BOOK-Viktor')
    const history = screen.getByTestId('update-history')
    expect(history).toHaveTextContent('Update history')
    expect(history.querySelectorAll('li')).toHaveLength(2)
    expect(history.querySelector('li[data-event="offer_received"]')).toHaveTextContent('BOOK-Viktor offered FlowShift 0.4.0.')
    expect(await screen.findByTestId('peer-update-last-installed')).toHaveTextContent('from an installation by hand')
  })

  it('names the kind of network failure, the address and the automatic re-check', async () => {
    api.getUpdateStatus.mockResolvedValue(response({
      state: 'error',
      latest_version: null,
      network_retry_seconds: 300,
      last_error: {
        code: 'dns_error', operation: 'check', host: 'api.github.com', at: '2026-11-29T11:55:16Z',
        message: 'DNS: the DNS server did not answer for api.github.com (no internet yet, or the DNS server of the network is off; at home: is the Pi-hole running?)',
      },
    }))
    render(<SoftwareUpdateSection />)

    const box = await screen.findByText(/The DNS lookup failed/)
    expect(box).toHaveTextContent('Pi-hole')
    expect(box).toHaveTextContent('Details: DNS: the DNS server did not answer for api.github.com')
    const retry = screen.getByTestId('update-network-retry')
    expect(retry).toHaveTextContent('checks again by itself in about 5 minutes')
    // The hint stands at the source whose check failed, under its error.
    expect(retry.closest('[data-testid="update-source-row"]')).toHaveAttribute('data-source', 'github')
    expect(screen.getByTestId('update-last-installed')).toHaveTextContent('not recorded yet')
  })

  it('renders installed/latest status, controls, and plaintext release notes', async () => {
    render(<SoftwareUpdateSection />)

    expect(await screen.findByText('0.4.0')).toBeVisible()
    expect(screen.getByText('0.5.0')).toBeVisible()
    expect(screen.getByText('Update available')).toBeVisible()
    expect(screen.getByTestId('update-channel')).toHaveTextContent('Stable')
    expect(screen.getByLabelText('Policy')).toHaveValue('notify')
    expect(screen.getByText('<b>Security fixes</b>', { exact: false })).toBeVisible()
    expect(document.querySelector('.update-release-notes b')).toBeNull()
  })

  it('shows status API errors', async () => {
    api.getUpdateStatus.mockRejectedValueOnce(new Error('runtime unavailable'))
    render(<SoftwareUpdateSection />)

    expect(await screen.findByText('Could not load update status: runtime unavailable')).toBeVisible()
  })

  it('enables only state-valid operation buttons', async () => {
    render(<SoftwareUpdateSection />)
    await screen.findByText('Update available')

    expect(screen.getByRole('button', { name: 'Check' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Download' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Install' })).toBeDisabled()
  })

  it('keeps controls disabled while the manager has admitted an operation', async () => {
    api.getUpdateStatus.mockResolvedValue(response({ operation_active: true }))
    render(<SoftwareUpdateSection />)
    await screen.findByText('Update available')

    expect(screen.getByRole('button', { name: 'Check' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Download' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Install' })).toBeDisabled()
  })

  it('does not submit duplicate download requests', async () => {
    let resolveDownload
    api.downloadUpdate.mockReturnValue(new Promise((resolve) => { resolveDownload = resolve }))
    render(<SoftwareUpdateSection />)
    const button = await screen.findByRole('button', { name: 'Download' })

    fireEvent.click(button)
    fireEvent.click(button)
    expect(api.downloadUpdate).toHaveBeenCalledTimes(1)

    resolveDownload({ status: 'queued', message: 'Download queued' })
    await screen.findByText('Download queued')
  })

  it('renders real byte progress, percentage, speed, and ETA', async () => {
    api.getUpdateStatus.mockResolvedValue(response({
      state: 'downloading',
      progress: {
        bytes_downloaded: 1048576,
        bytes_total: 2097152,
        percentage: 50,
        bytes_per_second: 524288,
        eta_seconds: 3.2,
      },
    }))
    render(<SoftwareUpdateSection />)

    expect(await screen.findByText('1.0 MB / 2.0 MB')).toBeVisible()
    expect(screen.getByText('50.0%')).toBeVisible()
    expect(screen.getByText('0.5 MB/s')).toBeVisible()
    expect(screen.getByText('ETA 4s')).toBeVisible()
  })

  it('clearly renders waiting_for_idle and disables operations', async () => {
    api.getUpdateStatus.mockResolvedValue(response({ state: 'waiting_for_idle' }))
    render(<SoftwareUpdateSection />)

    expect((await screen.findAllByText('Waiting for idle')).length).toBeGreaterThan(0)
    expect(screen.getByText('Update downloaded. Installation will start when FlowShift is idle.')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Check' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Download' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Install' })).toBeDisabled()
  })

  it('explains development mode and keeps install disabled', async () => {
    api.getUpdateStatus.mockResolvedValue(response({
      state: 'downloaded',
      downloaded_asset: { version: '0.5.0' },
      development_mode: true,
      blocked_reason: 'development_checkout',
      can_install: false,
    }))
    render(<SoftwareUpdateSection />)

    expect(await screen.findByText('Development checkout')).toBeVisible()
    expect(screen.getByText(/Automatic installation unavailable in development checkout/)).toBeVisible()
    expect(screen.getByRole('button', { name: 'Install' })).toBeDisabled()
  })

  it('saves the complete validated settings object explicitly', async () => {
    render(<SoftwareUpdateSection />)
    await screen.findByText('Update available')

    fireEvent.click(screen.getByLabelText('Enable automatic updates'))
    fireEvent.click(screen.getByLabelText('Check on start'))
    fireEvent.change(screen.getByLabelText('Policy'), { target: { value: 'install' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save Update Settings' }))

    await waitFor(() => expect(api.saveUpdateSettings).toHaveBeenCalledWith({
      enabled: false,
      check_on_start: false,
      channel: 'stable',
      policy: 'install',
    }))
    expect(await screen.findByText('Update settings saved.')).toBeVisible()
  })

  it('shows channel, source and last check and stores the Forgejo access write-only', async () => {
    api.getUpdateStatus.mockResolvedValue(response({
      channel: 'development',
      state: 'error',
      source: { source: 'forgejo', label: 'Forgejo private-platform/flowshift', url: 'http://forgejo.thegoodhunter.vps/private-platform/flowshift/releases' },
      development_access: { configured: false, secure_store: true, error: null },
      last_error: { code: 'source_unreachable', message: 'raw' },
    }))
    api.saveDevelopmentAccess.mockResolvedValue({ ok: true })
    render(<SoftwareUpdateSection />)

    expect(await screen.findByTestId('update-channel')).toHaveTextContent('Development')
    expect(screen.getByTestId('update-source')).toHaveTextContent('Forgejo private-platform/flowshift')
    expect(screen.getByText('Last successful check')).toBeVisible()
    expect(screen.getByText(/needs your own network or VPN/)).toBeVisible()
    expect(screen.getByText('Forgejo access (missing)')).toBeVisible()

    fireEvent.change(screen.getByLabelText('Forgejo access token'), { target: { value: 'attrappe-zugang' } })
    const saveAccessButton = screen.getByRole('button', { name: 'Save access' })
    expect(saveAccessButton).toHaveAttribute('aria-label', 'Save access')
    expect(saveAccessButton).toHaveAttribute('title', 'Save access')
    // Drawn inline: stays visible when the Font Awesome stylesheet is missing.
    expect(saveAccessButton.querySelector('svg.button-icon[data-icon="save"]')).not.toBeNull()
    expect(saveAccessButton).toHaveTextContent('')
    expect(screen.queryByRole('button', { name: 'Remove access' })).toBeNull()
    fireEvent.click(saveAccessButton)
    await waitFor(() => expect(api.saveDevelopmentAccess).toHaveBeenCalledWith('attrappe-zugang'))
    expect(await screen.findByText('Forgejo access stored securely.')).toBeVisible()
    expect(screen.getByLabelText('Forgejo access token')).toHaveValue('')
  })

  it('explains that another installation was running and nothing was changed', async () => {
    api.getUpdateStatus.mockResolvedValue(response({
      channel: 'development',
      state: 'error',
      latest_version: '0.7.0-dev.35',
      source: { source: 'forgejo', label: 'Forgejo private-platform/flowshift (main)', url: 'http://forgejo.thegoodhunter.vps/private-platform/flowshift/src/branch/main' },
      development_access: { configured: true, secure_store: true, error: null },
      last_error: { code: 'install_busy', message: 'raw' },
    }))
    render(<SoftwareUpdateSection />)

    expect(await screen.findByText(/Another FlowShift installation or update was running, so nothing was changed/)).toBeVisible()
  })

  it('explains a missing Node.js and a held automatic install of a failed version', async () => {
    api.getUpdateStatus.mockResolvedValue(response({
      channel: 'development',
      state: 'error',
      latest_version: '0.7.0-dev.30',
      source: { source: 'forgejo', label: 'Forgejo private-platform/flowshift (main)', url: 'http://forgejo.thegoodhunter.vps/private-platform/flowshift/src/branch/main' },
      development_access: { configured: true, secure_store: true, error: null },
      last_error: { code: 'node_missing', message: 'raw' },
      automatic_install_held: true,
    }))
    render(<SoftwareUpdateSection />)

    expect(await screen.findByText(/Install Node.js LTS/)).toBeVisible()
    expect(screen.getByTestId('update-held')).toHaveTextContent('0.7.0-dev.30')
    expect(screen.getByTestId('update-source')).toHaveTextContent('(main)')
    const removeAccessButton = screen.getByRole('button', { name: 'Remove access' })
    expect(removeAccessButton).toHaveAttribute('title', 'Remove access')
    expect(removeAccessButton.querySelector('svg.button-icon[data-icon="trash"]')).not.toBeNull()
    expect(removeAccessButton).toHaveTextContent('')
  })

  it('explains a failed install in plain words and hides updater bookkeeping', async () => {
    api.getUpdateStatus.mockResolvedValue(response({
      channel: 'development',
      state: 'error',
      current_version: '0.7.0-dev.29',
      latest_version: '0.7.0-dev.30',
      last_error: { code: 'update_install_failed', message: 'raw', cause: 'program_folder_in_use' },
      last_install: {
        from_version: '0.7.0-dev.29',
        to_version: '0.7.0-dev.30',
        result: 'failed',
        finished_at: '2026-11-20T15:56:13Z',
        installed: false,
        cause: 'program_folder_in_use',
      },
      recovery_notices: [
        { code: 'update_result_present', message: 'An updater result file is present' },
        { code: 'interrupted_operation', message: 'Recovered interrupted update state: installing' },
      ],
    }))
    render(<SoftwareUpdateSection />)

    const box = await screen.findByTestId('update-last-install')
    expect(box).toHaveTextContent('Update to 0.7.0-dev.30 was not installed')
    expect(box).toHaveTextContent('program folder')
    expect(box).toHaveTextContent('FlowShift 0.7.0-dev.29 keeps running as before.')
    expect(box).toHaveTextContent('What to do:')
    expect(screen.queryByText('raw')).toBeNull()
    expect(screen.queryByText(/An updater result file is present/)).toBeNull()
    expect(screen.queryByText(/Recovered interrupted update state/)).toBeNull()
  })

  it('shows check, download and install as three steps with a plain stable error', async () => {
    api.getUpdateStatus.mockResolvedValue(response({
      state: 'error',
      latest_version: null,
      source: { source: 'github', label: 'GitHub CryseXIII/flowshift', url: 'https://github.com/CryseXIII/flowshift/releases' },
      last_error: { code: 'offline', message: 'raw', operation: 'check', at: '2026-11-24T10:00:00Z' },
    }))
    render(<SoftwareUpdateSection />)

    expect(await screen.findByText(/No internet connection/)).toBeVisible()
    const steps = screen.getByTestId('update-steps').querySelectorAll('li')
    expect([...steps].map((step) => step.dataset.status)).toEqual(['failed', 'idle', 'idle'])
    expect(steps[0]).toHaveTextContent('Check failed')
    expect(screen.queryByText('raw')).toBeNull()
    expect(screen.queryByText(/Forgejo/)).toBeNull()
  })

  it('reports the result of a clicked check once it has finished', async () => {
    api.getUpdateStatus
      .mockResolvedValueOnce(response({ state: 'up_to_date', latest_version: '0.4.0', last_check_at: '2026-07-20T08:00:00Z' }))
      .mockResolvedValue(response())
    render(<SoftwareUpdateSection />)
    fireEvent.click(await screen.findByRole('button', { name: 'Check' }))

    expect(await screen.findByText('Check finished: FlowShift 0.5.0 is available. Next step: Download.')).toBeVisible()
    const steps = screen.getByTestId('update-steps').querySelectorAll('li')
    expect([...steps].map((step) => step.dataset.status)).toEqual(['done', 'next', 'idle'])
    expect(steps[0]).toHaveTextContent('Found 0.5.0')
  })

  it('reports a failed download with what to do', async () => {
    api.getUpdateStatus
      .mockResolvedValueOnce(response())
      .mockResolvedValue(response({
        state: 'error',
        last_error: { code: 'hash_mismatch', message: 'raw', operation: 'download', at: '2026-11-24T10:01:00Z' },
      }))
    render(<SoftwareUpdateSection />)
    fireEvent.click(await screen.findByRole('button', { name: 'Download' }))

    expect(await screen.findByText(/^Download failed: The downloaded installer did not match the published checksum/)).toBeVisible()
    expect(screen.getByTestId('update-steps').querySelectorAll('li')[1].dataset.status).toBe('failed')
  })

  it('says that FlowShift restarts after a clicked install', async () => {
    const ready = { state: 'downloaded', downloaded_asset: { version: '0.5.0' }, can_install: true, blocked_reason: null }
    api.getUpdateStatus
      .mockResolvedValueOnce(response(ready))
      .mockResolvedValueOnce(response({ ...ready, state: 'installing', can_install: false }))
      .mockRejectedValue(new Error('Failed to fetch'))
    render(<SoftwareUpdateSection />)
    fireEvent.click(await screen.findByRole('button', { name: 'Install' }))

    expect(await screen.findByText(/^Installing FlowShift 0.5.0: FlowShift closes now/)).toBeVisible()
    expect(await screen.findByText('FlowShift is restarting for the update. This page reconnects by itself.', {}, { timeout: 3000 })).toBeVisible()
  })

  it('shows no install failure once the new version runs', async () => {
    api.getUpdateStatus.mockResolvedValue(response({
      state: 'up_to_date',
      current_version: '0.7.0-dev.31',
      latest_version: '0.7.0-dev.31',
      last_install: {
        from_version: '0.7.0-dev.29',
        to_version: '0.7.0-dev.31',
        result: 'success',
        finished_at: '2026-11-21T10:00:00Z',
        installed: true,
        cause: null,
      },
    }))
    render(<SoftwareUpdateSection />)

    expect(await screen.findByText('Up to date')).toBeVisible()
    expect(screen.queryByTestId('update-last-install')).toBeNull()
    expect(screen.getByTestId('update-last-install-ok')).toHaveTextContent('FlowShift 0.7.0-dev.31 was installed')
  })

  it('explains on stable that a newer installed version needs nothing and offers no USB package', async () => {
    api.getUpdateStatus.mockResolvedValue(response({
      state: 'up_to_date',
      current_version: '0.7.0-dev.53',
      latest_version: '0.6.3',
    }))
    render(<SoftwareUpdateSection />)

    const note = await screen.findByTestId('update-no-downgrade')
    expect(note).toHaveTextContent('newer than the latest GitHub version')
    expect(note).toHaveTextContent('nothing to do')
    expect(screen.getByRole('button', { name: 'Download' })).toBeDisabled()
    expect(screen.queryByTestId('usb-package')).toBeNull()
    expect(screen.queryByTestId('development-access')).toBeNull()
    expect(document.querySelector('.update-error')).toBeNull()
    expect(api.getUsbPackage).not.toHaveBeenCalled()
  })

  it('creates the USB package on the development channel and shows where it was saved', async () => {
    api.getUpdateStatus.mockResolvedValue(response({ channel: 'development', state: 'up_to_date' }))
    api.getUsbPackage
      .mockResolvedValueOnce({ ok: true, available: true, blocked_reason: null, package: { state: 'idle' } })
      .mockResolvedValue({
        ok: true,
        available: true,
        blocked_reason: null,
        package: {
          state: 'done',
          path: 'C:\\Users\\Viktor\\Downloads\\FlowShift-0.7.0-dev.53-usb.zip',
          file_name: 'FlowShift-0.7.0-dev.53-usb.zip',
          size: 73400320,
        },
      })
    api.createUsbPackage.mockResolvedValue({
      ok: true,
      available: true,
      blocked_reason: null,
      package: { state: 'running', step: 'Downloading Python 3.15.1 from python.org' },
    })
    render(<SoftwareUpdateSection />)

    const button = await screen.findByRole('button', { name: /Create USB package/ })
    await waitFor(() => expect(button).toBeEnabled())
    expect(screen.queryByTestId('update-no-downgrade')).toBeNull()
    fireEvent.click(button)

    expect(await screen.findByText('Downloading Python 3.15.1 from python.org...')).toBeVisible()
    expect(api.createUsbPackage).toHaveBeenCalledTimes(1)
    const done = await screen.findByTestId('usb-package-done', {}, { timeout: 4000 })
    expect(done).toHaveTextContent('FlowShift-0.7.0-dev.53-usb.zip')
    expect(done).toHaveTextContent('70 MB')
  })

  // Viktor 30.11.: BOOK-Viktor runs 0.7.8-dev.5 on Development, the laptop
  // (Stable, 0.7.8) offers 0.7.8. One list of sources, one flow.
  const OVERVIEW = {
    installed: {
      version: '0.7.8-dev.5', kind: 'development', target: '0.7.8',
      text: 'Development state 5 on the way to 0.7.8', channel: 'development',
      follows_text: 'This PC follows Development (Forgejo): every merged version, own network or VPN only.',
    },
    last_installed: null,
    best: 'peer',
    rule_text: 'Versions count up like this: 0.7.8-dev.1, 0.7.8-dev.2 ... are development states on the way to 0.7.8.',
    sources: [
      {
        id: 'forgejo', label: 'Forgejo', channel: 'development', channel_label: 'Development', followed: true,
        takes_development: true, offered_version: '0.7.8-dev.5', offered: { text: 'Development state 5 on the way to 0.7.8' },
        comparison: { result: 'same', text: '0.7.8-dev.5 is the installed version.' },
        status: 'up_to_date', status_text: 'Nothing newer: the installed version is the newest here.',
        last_check_at: '2026-11-30T05:40:00Z', last_successful_check_at: '2026-11-30T05:40:00Z',
        last_error: null, selectable: false, channel_after: null, policy: 'install', best: false,
      },
      {
        id: 'github', label: 'GitHub', channel: 'stable', channel_label: 'Stable', followed: false,
        takes_development: false, offered_version: null, offered: null, comparison: null,
        status: 'not_followed', status_text: 'Not checked: this PC follows Development (Forgejo). Click Follow to check this source instead (FlowShift then checks it right away).',
        last_check_at: null, last_error: null, selectable: false, channel_after: null, policy: null, best: false,
      },
      {
        id: 'peer', label: 'LAPTOP-K85O4NIN (connected PC)', channel: null, channel_label: null, followed: true,
        takes_development: true, offered_version: '0.7.8', offered: { text: 'Release 0.7.8' },
        comparison: { result: 'newer', text: 'Newer: 0.7.8 is the finished release; 0.7.8-dev.5 is a development state on the way to it (development states come before their release).' },
        status: 'offers_newer', status_text: 'LAPTOP-K85O4NIN offers 0.7.8, newer than the installed version.',
        last_check_at: '2026-11-30T05:45:00Z', last_error: null, selectable: true,
        channel_after: 'This PC stays on Development after the install: it then takes the next Forgejo version newer than 0.7.8 (for example 0.7.9-dev.1 and up).',
        policy: 'notify', allow_development: false, peer_name: 'LAPTOP-K85O4NIN', peer_state: 'available', best: true,
      },
    ],
  }

  function bookViktor(overrides = {}) {
    return response({
      channel: 'development', checked_channel: 'development', state: 'up_to_date',
      current_version: '0.7.8-dev.5', latest_version: '0.7.8-dev.5', policy: 'install',
      source: { source: 'forgejo', label: 'Forgejo private-platform/flowshift (main)', url: 'http://forgejo.thegoodhunter.vps/private-platform/flowshift/src/branch/main' },
      development_access: { configured: true, secure_store: true, error: null },
      overview: OVERVIEW,
      history: [
        { at: '2026-11-30T05:45:00Z', event: 'offer_received', version: '0.7.8', text: 'LAPTOP-K85O4NIN offered FlowShift 0.7.8.' },
      ],
      ...overrides,
    })
  }

  it('explains the installed version and lists every source side by side (Viktor 30.11.)', async () => {
    api.getUpdateStatus.mockResolvedValue(bookViktor())
    render(<SoftwareUpdateSection />)

    expect(await screen.findByTestId('update-installed-text')).toHaveTextContent('Development state 5 on the way to 0.7.8')
    const rows = screen.getAllByTestId('update-source-row')
    expect(rows.map((row) => row.dataset.source)).toEqual(['forgejo', 'github', 'peer'])
    expect(rows[0]).toHaveTextContent('Followed by this PC')
    expect(rows[1]).toHaveTextContent('Not checked: this PC follows Development')
    expect(rows[2]).toHaveTextContent('0.7.8 is the finished release; 0.7.8-dev.5 is a development state on the way to it')
    expect(rows[2]).toHaveTextContent('stays on Development')
    expect(rows[2]).toHaveTextContent('Best offer')
    expect(screen.getByLabelText('Use LAPTOP-K85O4NIN (connected PC) for Download and Install')).toBeChecked()
    expect(screen.getByTestId('update-selected-source')).toHaveTextContent('take 0.7.8 from LAPTOP-K85O4NIN (connected PC)')
    // Setting at its source: policy of the followed channel, own setting of the connected PCs.
    expect(screen.getByLabelText('Policy')).toHaveValue('install')
    expect(screen.getByTestId('peer-update-policy')).toHaveValue('notify')
    expect(screen.getByTestId('update-history')).toHaveTextContent('LAPTOP-K85O4NIN offered FlowShift 0.7.8.')
    expect(screen.getByTestId('update-version-rule')).toHaveTextContent('development states on the way to 0.7.8')
  })

  it('installs the offer of the connected PC with the same Install button', async () => {
    api.getUpdateStatus.mockResolvedValue(bookViktor())
    api.peerUpdateAction.mockResolvedValue({ ok: true, status: 'started' })
    render(<SoftwareUpdateSection />)

    const install = await screen.findByRole('button', { name: 'Install' })
    await waitFor(() => expect(install).toBeEnabled())
    expect(install.querySelector('svg.button-icon[data-icon="install"]')).not.toBeNull()
    expect(screen.getByRole('button', { name: 'Download' })).toBeEnabled()
    fireEvent.click(install)
    await waitFor(() => expect(api.peerUpdateAction).toHaveBeenCalledWith('install'))
    expect(api.installUpdate).not.toHaveBeenCalled()
  })

  it('follows the other channel from its row and checks it at once', async () => {
    api.getUpdateStatus.mockResolvedValue(bookViktor())
    render(<SoftwareUpdateSection />)

    const follow = await screen.findByRole('button', { name: 'Follow GitHub (Stable)' })
    expect(follow).toHaveTextContent('Follow GitHub')
    fireEvent.click(follow)
    await waitFor(() => expect(api.saveUpdateSettings).toHaveBeenCalledWith({
      enabled: true, check_on_start: true, channel: 'stable', policy: 'install',
    }))
    await waitFor(() => expect(api.checkForUpdates).toHaveBeenCalledTimes(1))
  })

  it('saves the setting of the connected PCs at their row', async () => {
    api.getUpdateStatus.mockResolvedValue(bookViktor())
    render(<SoftwareUpdateSection />)

    fireEvent.click(await screen.findByTestId('peer-update-development'))
    await waitFor(() => expect(api.savePeerUpdateSettings).toHaveBeenCalledWith({ policy: 'notify', allow_development: true }))
  })

  it('offers the browser-saved Python installer after a failed python.org download', async () => {
    api.getUpdateStatus.mockResolvedValue(response({ channel: 'development', state: 'up_to_date' }))
    api.getUsbPackage.mockResolvedValue({
      ok: true,
      available: true,
      blocked_reason: null,
      package: {
        state: 'failed',
        error_code: 'python_checksum',
        message: 'The Python 3.15.1 installer from python.org was not right twice; nothing was packed. '
          + 'Cause: the download stopped early. Details: C:\\ProgramData\\FlowShift\\flowshift.log',
        python_fallback: {
          file: 'python-3.15.1-amd64.exe',
          url: 'https://www.python.org/ftp/python/3.15.1/python-3.15.1-amd64.exe',
          folder: 'C:\\Users\\Viktor\\Downloads',
        },
      },
    })
    api.createUsbPackage.mockResolvedValue({
      ok: true,
      available: true,
      blocked_reason: null,
      package: { state: 'running', step: 'Checking python-3.15.1-amd64.exe in C:\\Users\\Viktor\\Downloads' },
    })
    render(<SoftwareUpdateSection />)

    const fallback = await screen.findByTestId('usb-package-python-fallback')
    expect(screen.getByText(/the download stopped early/)).toHaveTextContent('flowshift.log')
    expect(fallback.querySelector('a')).toHaveAttribute(
      'href', 'https://www.python.org/ftp/python/3.15.1/python-3.15.1-amd64.exe')
    const button = screen.getByRole('button', { name: /Use downloaded Python installer/ })
    await waitFor(() => expect(button).toBeEnabled())
    fireEvent.click(button)
    await waitFor(() => expect(api.createUsbPackage).toHaveBeenCalledWith({ pythonInstaller: 'downloads' }))
  })
})
