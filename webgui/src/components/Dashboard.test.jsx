import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import Dashboard, { EdgeSwitchNotice, HotkeyValidity, WebGuiNotice, edgeRejectionText, previewCardText } from './Dashboard.jsx'
import * as api from '../api.js'

vi.mock('../api.js', () => ({
  getPeers: vi.fn(() => Promise.resolve({ peers: [] })),
  getHotkeys: vi.fn(() => Promise.resolve({ hotkeys: [] })),
  toggleForwarding: vi.fn(),
  requestPeerInstall: vi.fn(),
}))

const outdated = {
  ok: false,
  state: 'outdated',
  overlay_ready: true,
  app_version: '0.7.0-dev.23',
  webgui_version: '0.7.0-dev.22',
  message: 'The installed FlowShift WebGUI (0.7.0-dev.22) does not match the program (0.7.0-dev.23).',
  action: 'Run install_flowshift.bat (or FlowShift-Setup.exe) again; it updates the program and the WebGUI together and keeps your settings.',
}

describe('WebGuiNotice', () => {
  it('shows what is wrong and what to do when the WebGUI does not match', () => {
    render(<WebGuiNotice webgui={outdated} />)
    const notice = screen.getByTestId('webgui-notice')
    expect(notice).toHaveTextContent('WebGUI does not match FlowShift 0.7.0-dev.23')
    expect(notice).toHaveTextContent('(0.7.0-dev.22) does not match the program')
    expect(notice).toHaveTextContent('Run install_flowshift.bat')
  })

  it('stays hidden when program and WebGUI match or the runtime is older', () => {
    const { container, rerender } = render(<WebGuiNotice webgui={{ ok: true, state: 'ok' }} />)
    expect(container).toBeEmptyDOMElement()
    rerender(<WebGuiNotice webgui={undefined} />)
    expect(container).toBeEmptyDOMElement()
  })

  it('is rendered on the dashboard from the runtime status', () => {
    render(<Dashboard status={{ device_name: 'Laptop', peers: [], webgui: outdated }} onRefresh={() => {}} />)
    expect(screen.getByRole('alert')).toHaveTextContent('does not match the program')
  })
})

describe('Remote preview card', () => {
  it('shows a refused preview with its reason', () => {
    render(<Dashboard status={{ device_name: 'Laptop', peers: [], preview_state: 'rejected', preview_reason: 'pairing_required' }} onRefresh={() => {}} />)
    const card = screen.getByTestId('preview-card')
    expect(card).toHaveTextContent('Remote Preview')
    expect(card).toHaveTextContent('Rejected')
    expect(card).toHaveTextContent('pairing_required (devices are not paired yet)')
  })

  it('names an older other PC and uses the reason text of the runtime', () => {
    expect(previewCardText({ preview_state: 'rejected', preview_reason: 'preview_unavailable' }).sub)
      .toBe('preview_unavailable (the other PC runs an older FlowShift version without the picture)')
    expect(previewCardText({ preview_state: 'rejected', preview_reason: 'preview_disabled',
      preview: { reason_text: 'Remote Preview is switched off on the other PC' } }).sub)
      .toBe('preview_disabled (Remote Preview is switched off on the other PC)')
  })

  it('shows the picture rate while streaming', () => {
    expect(previewCardText({ preview_state: 'streaming', preview_reason: '',
      preview: { peer: 'PC-2', receiving: { frames: 9, fps: 14.7 } } }))
      .toEqual({ value: 'Streaming', sub: '14.7 fps from PC-2', warn: false })
    expect(previewCardText({ preview_state: 'streaming', preview: { peer: 'PC-2', receiving: { frames: 0 } } }).sub)
      .toBe('waiting for the first picture')
  })

  it('shows idle without a reason, also for an older runtime', () => {
    expect(previewCardText({ preview_state: 'idle', preview_reason: '' })).toEqual({ value: 'Idle', sub: '', warn: false })
    expect(previewCardText({})).toEqual({ value: 'Idle', sub: '', warn: false })
    expect(previewCardText({ preview_state: 'requested', preview_reason: '' }).value).toBe('Requested')
  })
})

describe('Edge rejection notice', () => {
  const rejection = { peer: 'Laptop-Bettina', edge: 'north', reason: 'invalid_target', at: '2026-11-26 10:39:38' }

  it('explains a refused screen edge in plain words on the dashboard', () => {
    render(<Dashboard status={{ device_name: 'PC', peers: [], edge_switching: { enabled: true, last_rejection: rejection } }} onRefresh={() => {}} />)
    const notice = screen.getByTestId('edge-rejection-notice')
    expect(notice).toHaveTextContent('Switching at the north edge to Laptop-Bettina did not work')
    expect(notice).toHaveTextContent('Connect both PCs once')
    expect(notice).toHaveTextContent('2026-11-26 10:39:38')
  })

  it('stays hidden without a rejection and names unknown reasons', () => {
    render(<Dashboard status={{ device_name: 'PC', peers: [], edge_switching: { enabled: true, last_rejection: null } }} onRefresh={() => {}} />)
    expect(screen.queryByTestId('edge-rejection-notice')).toBeNull()
    expect(edgeRejectionText({ peer: 'B', reason: 'odd_reason' })).toBe('Switching to B did not work: B refused it (odd_reason).')
  })
})

describe('Dashboard warnings only for active problems', () => {
  it('shows a hotkey without action as not assigned, not as a red error', () => {
    const { container, rerender } = render(<HotkeyValidity hotkey={{ label: 'New hotkey', action: '', display: 'Ctrl+Alt+?' }} />)
    expect(screen.getByTestId('hotkey-unassigned')).toHaveTextContent('not assigned')
    expect(container.querySelector('.fa-circle-xmark')).toBeNull()
    rerender(<HotkeyValidity hotkey={{ action: 'forward_peer:gone', valid: false }} />)
    expect(screen.getByRole('img', { name: 'target not found' })).toHaveClass('fa-circle-xmark')
    rerender(<HotkeyValidity hotkey={{ action: 'return_local' }} />)
    expect(screen.getByRole('img', { name: 'valid' })).toHaveClass('fa-circle-check')
  })

  it('shows no red hotkey banner when only the extra Ctrl+Win+V shortcut is taken', () => {
    const status = {
      device_name: 'Laptop', peers: [],
      overlay_hotkeys: { ok: false, entries: [
        { slot: 'clipboard_overlay', hotkey: 'Ctrl+Alt+V', active: true, message: '' },
        { slot: 'clipboard_ctrl_win_v', hotkey: 'Ctrl+Win+V', active: false, message: 'Ctrl+Win+V (Clipboard overlay) is already taken' },
        { slot: 'command_wheel', hotkey: 'Ctrl+Alt+Space', active: true, message: '' },
      ] },
    }
    render(<Dashboard status={status} onRefresh={() => {}} />)
    expect(screen.queryByTestId('hotkey-conflict-banner')).toBeNull()
    expect(screen.queryByRole('alert')).toBeNull()
    expect(screen.getByTestId('dashboard-overlay-hotkeys')).toHaveTextContent('Ctrl+Win+V (extra shortcut) is used by Windows')
  })
})

describe('Update of a connected PC', () => {
  const peer = (update) => ({ identity: 'device:cc33dd44', name: 'PC 2', host: '10.0.0.2', port: 45781, connected: true, update })

  it('shows the state of the peer in its row and in the notice', () => {
    render(<Dashboard status={{ device_name: 'PC 1', peers: [peer({ phase: 'transferring', text: 'Update is being transferred (42 %)', since: new Date().toISOString() })] }} onRefresh={() => {}} />)
    const state = screen.getByTestId('peer-update-state')
    expect(state).toHaveAttribute('data-phase', 'transferring')
    expect(state).toHaveTextContent('Update is being transferred (42 %)')
    expect(screen.getByTestId('peer-update-notice')).toHaveTextContent('PC 2: Update is being transferred (42 %)')
  })

  it('shows a failure with its reason as a warning', () => {
    render(<Dashboard status={{ device_name: 'PC 1', peers: [peer({ phase: 'failed', text: 'Update failed: pip install failed; runs on with 0.7.1-dev.2', since: new Date().toISOString() })] }} onRefresh={() => {}} />)
    const notice = screen.getByTestId('peer-update-notice')
    expect(notice).toHaveClass('warning')
    expect(notice).toHaveTextContent('runs on with 0.7.1-dev.2')
  })

  it('keeps an older version in the row only and hides an old "connected again"', () => {
    const old = new Date(Date.now() - 60 * 60 * 1000).toISOString()
    const { rerender } = render(<Dashboard status={{ device_name: 'PC 1', peers: [peer({ phase: 'older', text: 'Older version 0.7.1-dev.2', since: old })] }} onRefresh={() => {}} />)
    expect(screen.getByTestId('peer-update-state')).toHaveTextContent('Older version 0.7.1-dev.2')
    expect(screen.queryByTestId('peer-update-notice')).toBeNull()
    rerender(<Dashboard status={{ device_name: 'PC 1', peers: [peer({ phase: 'updated', text: 'Connected again, version 0.7.1-dev.3', since: old })] }} onRefresh={() => {}} />)
    expect(screen.getByTestId('peer-update-state')).toHaveTextContent('Connected again, version 0.7.1-dev.3')
    expect(screen.queryByTestId('peer-update-notice')).toBeNull()
  })

  it('shows why the other PC declined and offers no install button without its permission', () => {
    render(<Dashboard status={{ device_name: 'PC 1', peers: [peer({ phase: 'declined', remote_install: false, text: 'PC 2 did not take update 0.7.8-dev.3: it takes no development versions.', since: new Date().toISOString() })] }} onRefresh={() => {}} />)
    const state = screen.getByTestId('peer-update-state')
    expect(state).toHaveAttribute('data-phase', 'declined')
    expect(state).toHaveTextContent('takes no development versions')
    expect(screen.queryByTestId('peer-remote-install')).toBeNull()
  })

  it('installs on the other PC with one button once it allowed it (Viktor 28.11.)', async () => {
    api.requestPeerInstall.mockResolvedValue({ ok: true, status: 'requested' })
    const refresh = vi.fn(() => Promise.resolve())
    render(<Dashboard status={{ device_name: 'PC 1', peers: [peer({ phase: 'ready', remote_install: true, target_version: '0.7.8-dev.3', text: 'Update 0.7.8-dev.3 transferred to PC 2; ready to install from here', since: new Date().toISOString() })] }} onRefresh={refresh} />)
    const button = screen.getByTestId('peer-remote-install')
    expect(button).toHaveTextContent('Install update on PC 2 now')
    expect(button.querySelector('[data-icon="install"]')).not.toBeNull()
    fireEvent.click(button)
    await waitFor(() => expect(api.requestPeerInstall).toHaveBeenCalledWith('device:cc33dd44'))
    expect(await screen.findByTestId('peer-remote-install-message')).toHaveTextContent('Asked PC 2 to install FlowShift 0.7.8-dev.3')
    expect(refresh).toHaveBeenCalled()
  })
})

describe('EdgeSwitchNotice', () => {
  const failure = {
    reason: 'rejected',
    edge: 'north',
    peer: 'PC2',
    detail: 'invalid_target',
    message: 'Edge north: PC2 refused the switch: it did not recognise itself as the target.',
    at: 1000,
  }

  it('shows a dropped edge switch from the runtime status on the dashboard', () => {
    vi.spyOn(Date, 'now').mockReturnValue(1000 * 1000 + 5000)
    render(<Dashboard status={{ device_name: 'Laptop', peers: [], edge_switching: { enabled: true, last_failure: failure } }} onRefresh={() => {}} />)
    const notice = screen.getByTestId('edge-switch-notice')
    expect(notice).toHaveTextContent('Edge switch did not happen')
    expect(notice).toHaveTextContent('Edge north: PC2 refused the switch')
    expect(notice).toHaveAttribute('data-reason', 'rejected')
    vi.restoreAllMocks()
  })

  it('stays hidden without a failure, during a session or after two minutes', () => {
    const { container, rerender } = render(<EdgeSwitchNotice edgeSwitching={{ enabled: true, last_failure: null }} now={1000 * 1000} />)
    expect(container).toBeEmptyDOMElement()
    rerender(<EdgeSwitchNotice edgeSwitching={{ last_failure: failure, active_session: { role: 'source' } }} now={1000 * 1000} />)
    expect(container).toBeEmptyDOMElement()
    rerender(<EdgeSwitchNotice edgeSwitching={{ last_failure: failure }} now={1000 * 1000 + 3 * 60 * 1000} />)
    expect(container).toBeEmptyDOMElement()
  })
})
