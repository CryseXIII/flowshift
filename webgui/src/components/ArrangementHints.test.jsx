import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import ArrangementHints from './ArrangementHints.jsx'
import * as api from '../api.js'

vi.mock('../api.js', () => ({
  mirrorArrangement: vi.fn(() => Promise.resolve({ ok: true, placed: ['west'], layout: {} })),
}))

const different = {
  peer_identity: 'device:bbbb2222',
  peer_name: 'LAPTOP',
  kind: 'different',
  own_edges: ['north'],
  remote_edges: ['east'],
  mirror_edges: ['west'],
  can_mirror: true,
  message: 'Here LAPTOP sits north, but LAPTOP has BOOK east.',
}

describe('ArrangementHints', () => {
  it('shows nothing when both PCs agree', () => {
    const { container } = render(<ArrangementHints mismatches={[]} />)
    expect(container).toBeEmptyDOMElement()
  })

  it('mirrors the arrangement of the other PC on click', async () => {
    const onMirrored = vi.fn()
    render(<ArrangementHints mismatches={[different]} onMirrored={onMirrored} />)
    expect(screen.getByTestId('arrangement-mismatch')).toHaveTextContent('LAPTOP has BOOK east')
    fireEvent.click(screen.getByRole('button', { name: /Mirror arrangement/ }))
    await waitFor(() => expect(onMirrored).toHaveBeenCalled())
    expect(api.mirrorArrangement).toHaveBeenCalledWith('device:bbbb2222')
    expect(screen.getByTestId('arrangement-result')).toHaveTextContent('LAPTOP now sits west here.')
  })

  it('has no button when the other PC has this PC at no edge', () => {
    render(<ArrangementHints mismatches={[{ ...different, kind: 'missing_there', can_mirror: false }]} />)
    expect(screen.queryByRole('button', { name: /Mirror arrangement/ })).toBeNull()
  })
})
