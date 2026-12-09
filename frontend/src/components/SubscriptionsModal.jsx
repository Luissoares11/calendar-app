import { useEffect, useState } from 'react'
import { addSubscription, fetchSubscriptions, removeSubscription, syncSubscription } from '../api/calendarClient'

function formatFetched(value) {
  if (!value) return 'never'
  return new Date(value).toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
}

// Lets the user import match schedules (e.g. VLR iCal links) as Valorant events
export default function SubscriptionsModal({ onClose, onChanged }) {
  const [subscriptions, setSubscriptions] = useState([])
  const [url, setUrl] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')

  const load = async () => {
    try {
      setSubscriptions(await fetchSubscriptions())
    } catch (err) {
      setError(err.message)
    }
  }

  useEffect(() => {
    load()
  }, [])

  // Runs an action, then reloads the list and tells the parent so the calendar refreshes
  const run = async (action, successText) => {
    setBusy(true)
    setError('')
    setMessage('')
    try {
      const result = await action()
      if (result && result.success === false) {
        setError(result.sync?.message || result.message || 'Sync failed')
      } else if (successText) {
        setMessage(successText(result))
      }
      await load()
      onChanged?.()
      return result
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  const handleAdd = async (e) => {
    e.preventDefault()
    const trimmed = url.trim()
    if (!trimmed) return
    const result = await run(
      () => addSubscription(trimmed),
      (r) => r.sync?.message || 'Calendar added'
    )
    if (result?.success) setUrl('')
  }

  const handleSync = (sub) => run(
    () => syncSubscription(sub.id),
    (r) => r.message
  )

  const handleRemove = (sub) => {
    if (!window.confirm(`Remove "${sub.name || sub.url}" and its ${sub.event_count} events?`)) return
    run(
      () => removeSubscription(sub.id),
      (r) => r.message
    )
  }

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card" onClick={(e) => e.stopPropagation()}>
        <div className="form-header" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '1.5rem' }}>
          <h2>Match calendars</h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            title="Close"
            style={{ background: 'transparent', border: 'none', color: 'var(--text-secondary)', fontSize: '1.5rem', lineHeight: 1, padding: 0, cursor: 'pointer' }}
          >
            ×
          </button>
        </div>

        <form onSubmit={handleAdd}>
          <div className="form-group">
            <label className="form-label">VLR iCal link</label>
            <input
              className="form-input"
              type="url"
              placeholder="https://www.vlr.gg/event/ical/3207"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              disabled={busy}
            />
          </div>
          <button type="submit" className="btn btn-primary" disabled={busy || !url.trim()} style={{ width: '100%' }}>
            {busy ? 'Working…' : 'Add and import'}
          </button>
        </form>

        {error && <div className="error-message" style={{ marginTop: '1rem' }}>{error}</div>}
        {message && <div style={{ marginTop: '1rem', fontSize: '0.9rem' }}>{message}</div>}

        <div style={{ marginTop: '1.5rem', display: 'flex', flexDirection: 'column', gap: '1rem' }}>
          {subscriptions.length === 0 && (
            <p style={{ opacity: 0.7, fontSize: '0.9rem' }}>No match calendars yet.</p>
          )}
          {subscriptions.map(sub => (
            <div key={sub.id} className="form-group" style={{ borderTop: '1px solid var(--border-color)', paddingTop: '0.75rem' }}>
              <div style={{ fontWeight: 600 }}>{sub.name || sub.url}</div>
              <div style={{ fontSize: '0.8rem', opacity: 0.7 }}>
                {sub.event_count} events · last fetched {formatFetched(sub.last_fetched_at)}
              </div>
              {sub.last_status && sub.last_status !== 'ok' && (
                <div className="error-message" style={{ marginTop: '0.25rem' }}>{sub.last_status}</div>
              )}
              <div style={{ display: 'flex', gap: '0.5rem', marginTop: '0.5rem' }}>
                <button type="button" className="btn btn-secondary" disabled={busy} onClick={() => handleSync(sub)}>
                  Sync now
                </button>
                <button type="button" className="btn btn-danger" disabled={busy} onClick={() => handleRemove(sub)}>
                  Remove
                </button>
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}
