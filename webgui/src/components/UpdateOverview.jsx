import ButtonIcon from './ButtonIcon.jsx'

// Settings > Software Update, top (Viktor 30.11.): which version runs here, in
// plain words, and every update source side by side in ONE list: GitHub
// (Stable), Forgejo (Development) and the connected PCs. Each row says what
// the source offers, whether that is newer and why, its last check and last
// error, and carries its own setting. The source chosen here is the one the
// single Check / Download / Install row below works with
// (web_api /api/update/status "overview", update_overview.py).

const POLICY_OPTIONS = [
  ['notify', 'Notify only'],
  ['download', 'Download automatically'],
  ['install', 'Download and install automatically'],
]

function formatDate(value) {
  if (!value) return 'Never'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString()
}

// After a failed check of the followed channel the runtime checks again by
// itself (update status "network_retry_seconds"); the hint stands under the
// error at its source.
export function formatRetry(seconds) {
  if (typeof seconds !== 'number' || seconds < 0) return null
  if (seconds < 90) return 'in about a minute'
  return `in about ${Math.round(seconds / 60)} minutes`
}

// Without the overview (older runtime) the followed channel still shows as
// one row from the plain status fields.
export function overviewSources(update) {
  if (Array.isArray(update?.overview?.sources) && update.overview.sources.length > 0) return update.overview.sources
  const development = update?.channel === 'development'
  const checked = !update?.checked_channel || update.checked_channel === update?.channel
  const latest = checked ? update?.latest_version : null
  return [{
    id: development ? 'forgejo' : 'github',
    label: development ? 'Forgejo' : 'GitHub',
    channel: update?.channel,
    channel_label: development ? 'Development' : 'Stable',
    followed: true,
    offered_version: latest || null,
    offered: null,
    comparison: null,
    status: latest ? 'checked' : 'not_checked',
    status_text: null,
    last_check_at: update?.last_check_at,
    last_successful_check_at: update?.last_successful_check_at,
    last_error: update?.last_error || null,
    selectable: false,
    policy: update?.policy,
  }]
}

export default function UpdateOverview({
  update, stateLabel, sources, selected, onSelect, draft, onChangeSetting, onFollow,
  onSavePeerSetting, busy, errorText, peerErrorText,
}) {
  const overview = update.overview
  const installed = overview?.installed
  const lastInstalled = overview?.last_installed || update.last_installed
  const source = update.source

  return (
    <div className="update-overview" data-testid="update-overview">
      <div className="update-installed" data-testid="update-installed">
        <span className="update-muted">Installed on this PC</span>
        <strong className="update-installed-version">{update.current_version || 'Unknown'}</strong>
        {installed?.text && <span data-testid="update-installed-text">{installed.text}</span>}
        {installed?.follows_text && <span className="update-muted">{installed.follows_text}</span>}
        <span data-testid="update-last-installed">
          Last installed:{' '}
          {lastInstalled
            ? `${lastInstalled.version} · ${formatDate(lastInstalled.at)} · ${lastInstalled.source_label || 'unknown source'}`
            : 'not recorded yet'}
        </span>
        <span>Status: <strong>{stateLabel}</strong></span>
      </div>

      <ul className="update-sources" data-testid="update-sources" aria-label="Update sources">
        {sources.map((entry) => {
          const isSelected = entry.id === selected
          const channelSource = entry.id === 'github' || entry.id === 'forgejo'
          // A failed check belongs to its source; download and install errors
          // stay in the message box under the list.
          const error = !entry.last_error ? null
            : channelSource
              ? (entry.last_error.operation === 'check' ? errorText(entry.last_error) : null)
              : peerErrorText(entry.last_error)
          return (
            <li
              key={entry.id}
              className={`update-source${isSelected ? ' selected' : ''}${entry.followed && channelSource ? ' followed' : ''}`}
              data-testid="update-source-row"
              data-source={entry.id}
              data-status={entry.status}
            >
              <div className="update-source-head">
                {entry.selectable ? (
                  <label className="update-source-pick">
                    <input
                      type="radio"
                      name="update-source"
                      checked={isSelected}
                      onChange={() => onSelect(entry.id)}
                      disabled={busy}
                      aria-label={`Use ${entry.label} for Download and Install`}
                    />
                    <span className="update-source-name">{entry.label}</span>
                  </label>
                ) : (
                  <span className="update-source-name">{entry.label}</span>
                )}
                {entry.channel_label && (
                  <span className="update-source-channel" data-testid={entry.followed && channelSource ? 'update-channel' : undefined}>
                    {entry.channel_label}
                  </span>
                )}
                {entry.followed && channelSource && <span className="update-badge">Followed by this PC</span>}
                {entry.best && <span className="update-badge best" data-testid="update-source-best">Best offer</span>}
              </div>

              {entry.followed && channelSource && (
                <span className="update-muted">
                  Source:{' '}
                  <span data-testid="update-source">
                    {source?.url ? <a href={source.url} target="_blank" rel="noreferrer">{source.label}</a> : (source?.label || entry.label)}
                  </span>
                </span>
              )}

              <div className="update-source-offer">
                <span>Offers</span>
                {entry.offered_version ? <strong>{entry.offered_version}</strong> : <strong>Nothing known</strong>}
                {entry.offered?.text && <span className="update-muted">({entry.offered.text})</span>}
              </div>
              {entry.comparison?.text && entry.comparison.result !== 'same' && (
                <span className={`update-source-compare ${entry.comparison.result}`} data-testid="update-source-compare">
                  {entry.comparison.text}
                </span>
              )}
              {entry.status_text && <span data-testid="update-source-status">{entry.status_text}</span>}
              {entry.channel_after && <span className="update-muted" data-testid="update-source-channel-after">{entry.channel_after}</span>}

              <div className="update-source-meta">
                {channelSource && entry.followed && (
                  <>
                    <span>Last check</span><strong>{formatDate(entry.last_check_at)}</strong>
                    <span>Last successful check</span><strong>{formatDate(entry.last_successful_check_at)}</strong>
                  </>
                )}
                {!channelSource && entry.last_check_at && (
                  <><span>Offered at</span><strong>{formatDate(entry.last_check_at)}</strong></>
                )}
              </div>
              {error && (
                <span className="msg-box error update-source-error" data-testid="update-source-error">
                  Last error: {error}
                </span>
              )}
              {error && channelSource && entry.followed && formatRetry(update.network_retry_seconds) && (
                <span className="update-recovery" data-testid="update-network-retry">
                  FlowShift checks again by itself {formatRetry(update.network_retry_seconds)}.
                </span>
              )}

              {channelSource && entry.followed && (
                <div className="update-source-setting">
                  <label>
                    <span>Policy</span>
                    <select value={draft.policy} onChange={(event) => onChangeSetting('policy', event.target.value)}>
                      {POLICY_OPTIONS.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
                    </select>
                  </label>
                  <span className="update-muted">
                    {entry.takes_development || entry.id === 'forgejo'
                      ? 'Takes development versions (every merged version).'
                      : 'Takes published releases only.'}
                  </span>
                </div>
              )}
              {channelSource && !entry.followed && (
                <div className="update-source-setting">
                  <button
                    type="button"
                    className="btn btn-outline btn-sm btn-touch"
                    onClick={() => onFollow(entry)}
                    disabled={busy}
                    title={`Follow ${entry.label} (${entry.channel_label}) and check it now`}
                    aria-label={`Follow ${entry.label} (${entry.channel_label})`}
                  >
                    <ButtonIcon name="check" /> Follow {entry.label}
                  </button>
                </div>
              )}
              {entry.id === 'peer' && entry.status !== 'unavailable' && (
                <div className="update-source-setting">
                  <label>
                    <span>Updates from connected PCs</span>
                    <select
                      value={entry.policy || 'notify'}
                      onChange={(event) => onSavePeerSetting({ policy: event.target.value, allow_development: Boolean(entry.allow_development) })}
                      disabled={busy}
                      data-testid="peer-update-policy"
                    >
                      <option value="notify">Notify only (recommended)</option>
                      <option value="download">Download automatically</option>
                      <option value="install">Download, install and restart automatically</option>
                    </select>
                  </label>
                  <label className="update-checkbox">
                    <input
                      type="checkbox"
                      checked={Boolean(entry.allow_development)}
                      onChange={(event) => onSavePeerSetting({ policy: entry.policy || 'notify', allow_development: event.target.checked })}
                      disabled={busy}
                      data-testid="peer-update-development"
                    />
                    <span>Also accept development versions (only for your own PCs)</span>
                  </label>
                  {update.channel === 'development' && (
                    <span className="update-muted">This PC follows Development, so development versions are accepted anyway.</span>
                  )}
                </div>
              )}
            </li>
          )
        })}
      </ul>

      {overview?.rule_text && (
        <p className="update-muted" data-testid="update-version-rule">{overview.rule_text}</p>
      )}
    </div>
  )
}
