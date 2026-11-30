import { useState } from 'react'
import * as api from '../api.js'

// A peer whose own Display Layout does not mirror this PC's (status
// edge_switching.arrangement_mismatches): one hint per peer, with
// "Mirror arrangement" when that peer has this PC at an edge. Switching stays
// safe unmirrored; the button only makes both pages agree.
export default function ArrangementHints({ mismatches, onMirrored }) {
  const [busy, setBusy] = useState(null)
  const [result, setResult] = useState(null)
  const rows = Array.isArray(mismatches) ? mismatches : []
  if (rows.length === 0 && !result) return null

  const mirror = async (row) => {
    setBusy(row.peer_identity)
    setResult(null)
    try {
      const res = await api.mirrorArrangement(row.peer_identity)
      setResult({ type: 'success', text: `${row.peer_name} now sits ${(res.placed || []).join(' and ')} here.` })
      if (onMirrored) await onMirrored(res)
    } catch (e) {
      setResult({ type: 'error', text: e.detail || e.message })
    } finally {
      setBusy(null)
    }
  }

  return (
    <>
      {rows.map((row) => (
        <div key={row.peer_identity} className="msg-box info" data-testid="arrangement-mismatch">
          <i className="fas fa-arrows-left-right-to-line" aria-hidden="true" />
          <span>{row.message}</span>
          {row.can_mirror && (
            <button className="btn btn-secondary btn-sm" style={{ marginLeft: 'auto' }}
              onClick={() => mirror(row)} disabled={busy !== null}
              title={`Put ${row.peer_name} where its own layout says this PC sits`}>
              <i className={`fas ${busy === row.peer_identity ? 'fa-spinner fa-spin' : 'fa-right-left'}`} />
              {' '}Mirror arrangement
            </button>
          )}
        </div>
      ))}
      {result && (
        <div className={`msg-box ${result.type}`} data-testid="arrangement-result">
          <i className={`fas ${result.type === 'error' ? 'fa-circle-exclamation' : 'fa-circle-check'}`} />
          {result.text}
        </div>
      )}
    </>
  )
}
