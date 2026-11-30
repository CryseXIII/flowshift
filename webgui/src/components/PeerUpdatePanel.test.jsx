import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import PeerUpdatePanel from './PeerUpdatePanel.jsx'
import * as api from '../api.js'

vi.mock('../api.js', () => ({
  getPeerUpdate: vi.fn(),
  savePeerUpdateSettings: vi.fn(),
  peerUpdateAction: vi.fn(),
  trustPeerUpdates: vi.fn(),
}))

function status(overrides = {}) {
  return {
    ok: true,
    peer_update: {
      state: 'idle',
      installed_version: '0.7.0-dev.40',
      channel: 'stable',
      policy: 'notify',
      allow_development: false,
      automatic_enabled: true,
      development_mode: false,
      offer: null,
      progress: null,
      install_at: null,
      wait_reason: null,
      error: null,
      last: null,
      log: [],
      ...overrides,
    },
  }
}

const OFFER = { version: '0.7.0-dev.90', size: 5 * 1024 * 1024, peer_name: 'Viktor-PC', development: true, received_at: '2026-11-25T16:00:00Z' }

describe('PeerUpdatePanel', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    api.getPeerUpdate.mockResolvedValue(status())
    api.savePeerUpdateSettings.mockResolvedValue({ ok: true })
  })

  it('shows the offer as details; buttons and setting live in the list of sources (Viktor 30.11.)', async () => {
    api.getPeerUpdate.mockResolvedValue(status({ state: 'available', offer: OFFER }))
    render(<PeerUpdatePanel />)
    expect(await screen.findByTestId('peer-update-offer')).toHaveTextContent('Viktor-PC offers FlowShift 0.7.0-dev.90')
    expect(screen.getByText('Connected PCs: details')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Download' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Install' })).toBeNull()
    expect(screen.queryByTestId('peer-update-policy')).toBeNull()
    expect(api.peerUpdateAction).not.toHaveBeenCalled()
  })

  it('explains the idle state without buttons', async () => {
    render(<PeerUpdatePanel />)
    expect(await screen.findByTestId('peer-update-state')).toHaveTextContent('No connected device has a newer version.')
    expect(screen.queryAllByRole('button')).toHaveLength(0)
  })

  it('explains a refused package and the last result', async () => {
    api.getPeerUpdate.mockResolvedValue(status({
      state: 'failed',
      offer: OFFER,
      error: { code: 'file_damaged', message: 'x' },
      last: { from_version: '0.7.0-dev.30', to_version: '0.7.0-dev.40', peer_name: 'Viktor-PC', handed_off_at: '2026-11-24T10:00:00Z', installed: true, result: 'success' },
      log: [{ at: '2026-11-25T16:00:00Z', level: 'WARN', text: 'stopped: file_damaged' }],
    }))
    render(<PeerUpdatePanel />)
    expect(await screen.findByTestId('peer-update-error')).toHaveTextContent('nothing was installed')
    expect(screen.getByTestId('peer-update-last')).toHaveTextContent('installed and running')
    expect(screen.getByText(/What happened \(1\)/)).toBeInTheDocument()
  })

  it('allows updates from the offering PC once and lists it with Stop (Viktor 28.11.)', async () => {
    const after = status({
      state: 'downloaded', offer: { ...OFFER, peer_device_id: 'aa11bb22', trusted: true },
      trusted_devices: [{ device_id: 'aa11bb22', name: 'Viktor-PC', allow_development: true }] })
    api.getPeerUpdate
      .mockResolvedValueOnce(status({ state: 'available', offer: { ...OFFER, peer_device_id: 'aa11bb22', trusted: false } }))
      .mockResolvedValue(after)
    api.trustPeerUpdates.mockResolvedValue({ ok: true, trusted_devices: after.peer_update.trusted_devices, peer_update: after.peer_update })
    render(<PeerUpdatePanel />)
    const button = await screen.findByLabelText('Always accept updates from Viktor-PC')
    expect(button).toHaveTextContent('Always accept updates from Viktor-PC')
    fireEvent.click(button)
    await waitFor(() => expect(api.trustPeerUpdates).toHaveBeenCalledWith('aa11bb22', true, true))
    expect(await screen.findByTestId('peer-update-trusted')).toHaveTextContent('Updates from Viktor-PC are accepted by themselves')
    expect(screen.queryByTestId('peer-update-trust')).toBeNull()
    expect(screen.getByLabelText('Stop accepting updates from Viktor-PC')).toBeEnabled()
  })

  it('shows a declined development version with the one-time permission', async () => {
    api.getPeerUpdate.mockResolvedValue(status({
      declined_offer: { peer_name: 'BOOK-Viktor', version: '0.7.8-dev.3', reason: 'development_version_not_allowed', peer_device_id: 'aa11bb22' } }))
    render(<PeerUpdatePanel />)
    expect(await screen.findByTestId('peer-update-declined')).toHaveTextContent('BOOK-Viktor offers FlowShift 0.7.8-dev.3')
    expect(screen.getByLabelText('Always accept updates from BOOK-Viktor')).toBeEnabled()
  })
})
