import { useEffect, useRef, useState } from 'react'
import * as api from '../api.js'

// Software Update > Update state of the other PCs (Viktor 28.11.): each
// paired PC sends how its own updates stand over the connection, so nobody
// has to walk to the other PC to read its Software Update page. FlowShift
// words the problem itself (peers[].update_diagnosis.text).
const CHANNEL = { stable: 'Stable (GitHub)', development: 'Development (Forgejo)' }
const VARIANT = { installed: 'installed', usb: 'installed from a USB package', source: 'not installed' }
// Where that PC got its running version (update history, since 0.7.9).
const SOURCE = {
  github: 'GitHub (Stable)',
  forgejo: 'Forgejo (Development)',
  peer: 'the other PC',
  manual: 'an installation by hand',
}
const POLICY = {
  notify: 'notify only',
  download: 'download automatically',
  install: 'download and install automatically',
}

function formatTime(value) {
  if (!value) return 'never'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString()
}

function automaticText(item) {
  if (item.automatic === false) return 'off'
  return POLICY[item.policy] || '–'
}

export default function PeerUpdateStates() {
  const [peers, setPeers] = useState(null)
  const mountedRef = useRef(false)

  useEffect(() => {
    mountedRef.current = true
    const load = async () => {
      try {
        const status = await api.getStatus()
        if (mountedRef.current) setPeers(Array.isArray(status?.peers) ? status.peers : [])
      } catch {
        if (mountedRef.current) setPeers((current) => current || [])
      }
    }
    load()
    const timer = window.setInterval(load, 10000)
    return () => {
      mountedRef.current = false
      window.clearInterval(timer)
    }
  }, [])

  const rows = (peers || []).filter((p) => p?.update_diagnosis)
  return (
    <div className="update-notice" data-testid="peer-update-states">
      <strong>Update state of the other PCs</strong>
      {peers === null && <span>Loading...</span>}
      {peers !== null && rows.length === 0 && (
        <span className="update-muted">
          No connected PC has reported its update state yet. A paired PC reports it as soon as it is connected.
        </span>
      )}
      {rows.map((p) => {
        const item = p.update_diagnosis
        return (
          <div key={p.identity} className="update-peer-state" data-testid="peer-update-state-row">
            <span>
              <strong>{p.name}</strong>
              {item.version ? `: FlowShift ${item.version}` : ''}
              {item.available && item.variant ? ` (${VARIANT[item.variant] || item.variant})` : ''}
              {!item.connected ? ' – last report, not connected now' : ''}
            </span>
            {item.available && (
              <span className="update-muted">
                Channel {CHANNEL[item.channel] || item.channel || '–'}; automatic updates {automaticText(item)};
                last check {formatTime(item.last_check_at)}
                {item.latest_version ? `; newest version found ${item.latest_version}` : ''}.
              </span>
            )}
            {item.available && item.last_installed && (
              <span className="update-muted" data-testid="peer-update-last-installed">
                Last installed there: {item.last_installed.version} on {formatTime(item.last_installed.at)} from{' '}
                {SOURCE[item.last_installed.source] || 'an unknown source'}
                {item.last_installed.source === 'peer' && item.last_installed.peer ? ` ${item.last_installed.peer}` : ''}.
              </span>
            )}
            {item.text && (
              <span className={`msg-box ${item.problem ? 'error' : 'info'}`}
                data-testid="peer-update-state-text">
                {item.text}
                {item.error?.at ? ` (${formatTime(item.error.at)})` : ''}
              </span>
            )}
          </div>
        )
      })}
    </div>
  )
}
