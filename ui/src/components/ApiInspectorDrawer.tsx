import { Activity, ChevronDown, ChevronUp, Trash2, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import {
  clearApiLogs,
  getRecentApiLogs,
  subscribeApiLog,
  type ApiLogEntry,
} from '../api/client'

function shortBody(body: unknown): string {
  if (body === undefined) return ''
  const raw = typeof body === 'string' ? body : JSON.stringify(body, null, 2)
  return raw.length > 900 ? `${raw.slice(0, 900)}…` : raw
}

function statusClass(status: number | null): string {
  if (status === null) return 'log-status neutral'
  if (status >= 500 || status === 0) return 'log-status bad'
  if (status >= 400) return 'log-status warn'
  return 'log-status good'
}

function LogRow({ entry }: { entry: ApiLogEntry }) {
  const [expanded, setExpanded] = useState(false)
  return (
    <article className="log-row">
      <button className="log-row-toggle" onClick={() => setExpanded((value) => !value)} type="button">
        <span className={statusClass(entry.status)}>{entry.status ?? '—'}</span>
        <span className="log-method">{entry.method}</span>
        <span className="log-url">{entry.url}</span>
        <span className="log-time">{entry.latencyMs}ms</span>
        {expanded ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
      </button>
      {expanded && (
        <div className="log-detail">
          <div className="log-detail-line"><span>Kind</span><strong>{entry.kind}{entry.eventName ? ` · ${entry.eventName}` : ''}</strong></div>
          <div className="log-detail-line"><span>Time</span><strong>{new Date(entry.timestamp).toLocaleString()}</strong></div>
          {entry.idempotencyKey && (
            <div className="log-detail-line"><span>Idempotency-Key</span><code>{entry.idempotencyKey}</code></div>
          )}
          {entry.note && <p className="log-note">{entry.note}</p>}
          {entry.requestBody !== undefined && <><span className="log-label">Request</span><pre>{shortBody(entry.requestBody)}</pre></>}
          {entry.responseBody !== undefined && <><span className="log-label">Response / event</span><pre>{shortBody(entry.responseBody)}</pre></>}
        </div>
      )}
    </article>
  )
}

export function ApiInspectorDrawer() {
  const [open, setOpen] = useState(false)
  const [entries, setEntries] = useState<ApiLogEntry[]>(getRecentApiLogs)

  useEffect(
    () =>
      subscribeApiLog((entry) =>
        setEntries((current) => [entry, ...current].slice(0, 200)),
      ),
    [],
  )

  return (
    <aside className={`inspector ${open ? 'open' : ''}`}>
      <button className="inspector-handle" onClick={() => setOpen((value) => !value)} type="button">
        <Activity size={16} />
        <span>API inspector</span>
        <span className="inspector-count">{entries.length}</span>
        {open ? <X size={15} /> : <ChevronUp size={15} />}
      </button>
      {open && (
        <div className="inspector-panel">
          <div className="inspector-toolbar">
            <div><strong>Request & stream log</strong><span>Latest activity appears first</span></div>
            <button className="button button-quiet button-small" onClick={clearApiLogs} type="button">
              <Trash2 size={14} /> Clear
            </button>
          </div>
          {entries.length ? (
            <div className="log-list">{entries.map((entry) => <LogRow entry={entry} key={entry.id} />)}</div>
          ) : (
            <div className="empty-state compact-empty">No API activity yet.</div>
          )}
        </div>
      )}
    </aside>
  )
}
