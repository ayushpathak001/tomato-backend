import { Activity, Code2, HeartPulse, RefreshCw, Search, ShieldCheck, TerminalSquare } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { api, getApiBaseUrl, type HealthResponse, type OrderResponse } from '../api/client'
import { useAuth } from '../auth/AuthContext'
import { ErrorBanner } from '../components/ErrorBanner'
import { OrderTimeline } from '../components/OrderTimeline'

function openApiOperationCount(schema: Record<string, unknown>): number {
  const paths = schema.paths
  if (!paths || typeof paths !== 'object') return 0
  return Object.values(paths).reduce((total, path) => {
    if (!path || typeof path !== 'object') return total
    return total + Object.keys(path).filter((method) =>
      ['get', 'post', 'put', 'patch', 'delete'].includes(method.toLowerCase()),
    ).length
  }, 0)
}

export function OpsDrawer() {
  const { role } = useAuth()
  const [health, setHealth] = useState<HealthResponse | null>(null)
  const [orderId, setOrderId] = useState('')
  const [order, setOrder] = useState<OrderResponse | null>(null)
  const [schemaCount, setSchemaCount] = useState<number | null>(null)
  const [webhookBody, setWebhookBody] = useState(() => JSON.stringify({
    event_id: 'evt_manual_replace_me',
    event_type: 'payment.succeeded',
    order_id: '1',
    provider: 'default',
  }, null, 2))
  const [signature, setSignature] = useState('')
  const [idempotencyKey, setIdempotencyKey] = useState('')
  const [webhookResult, setWebhookResult] = useState<unknown>(null)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)

  const runHealth = async () => {
    setError(null)
    setBusy(true)
    try {
      setHealth(await api.health())
    } catch (requestError) {
      setHealth(null)
      setError(requestError)
    } finally {
      setBusy(false)
    }
  }

  const loadOpenApi = async () => {
    setError(null)
    setBusy(true)
    try {
      setSchemaCount(openApiOperationCount(await api.openapi()))
    } catch (requestError) {
      setError(requestError)
    } finally {
      setBusy(false)
    }
  }

  const findOrder = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    setError(null)
    setBusy(true)
    try {
      setOrder(await api.orders.get(orderId.trim()))
    } catch (requestError) {
      setOrder(null)
      setError(requestError)
    } finally {
      setBusy(false)
    }
  }

  const submitWebhook = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    setError(null)
    setBusy(true)
    try {
      const response = await api.webhooks.payment(webhookBody, signature.trim(), idempotencyKey.trim())
      setWebhookResult(response)
    } catch (requestError) {
      setWebhookResult(null)
      setError(requestError)
    } finally {
      setBusy(false)
    }
  }

  const transitionOrder = async (status: OrderResponse['status']) => {
    if (!order) return
    setError(null)
    setBusy(true)
    try {
      setOrder(await api.orders.updateStatus(order.id, status))
    } catch (requestError) {
      setError(requestError)
    } finally {
      setBusy(false)
    }
  }

  if (role !== 'admin') return null
  const isDevelopment = import.meta.env.DEV

  return (
    <div className="workspace">
      <header className="workspace-heading">
        <div>
          <span className="eyebrow">Operations console</span>
          <h1>See the <em>whole system.</em></h1>
          <p>Readiness, order lookup and backend contract tools for administrators.</p>
        </div>
        <div className="heading-stat">
          <span className="stat-icon"><ShieldCheck size={18} /></span>
          <div><strong>ADMIN</strong><span>elevated workspace</span></div>
        </div>
      </header>

      <ErrorBanner error={error} onDismiss={() => setError(null)} />
      <div className="ops-grid">
        <section className="surface health-panel">
          <div className="section-heading">
            <div><span className="eyebrow">Runtime</span><h2>Service readiness</h2></div>
            <HeartPulse size={19} className="subtle-icon" />
          </div>
          <p className="muted-copy">Health checks PostgreSQL and Redis. A dependency outage returns HTTP 503.</p>
          <button className="button button-primary" disabled={busy} onClick={() => void runHealth()} type="button"><RefreshCw size={15} />Check health</button>
          {health && (
            <div className="health-services">
              <div><span className="health-led" /><span>PostgreSQL</span><strong>{health.database}</strong></div>
              <div><span className="health-led" /><span>Redis</span><strong>{health.redis}</strong></div>
              <div className="health-overall"><Activity size={15} />{health.status}</div>
            </div>
          )}
          <div className="ops-doc-links">
            <a href={`${getApiBaseUrl()}/docs`} rel="noreferrer" target="_blank"><Code2 size={14} />Swagger UI</a>
            <a href={`${getApiBaseUrl()}/redoc`} rel="noreferrer" target="_blank"><Code2 size={14} />ReDoc</a>
            <button onClick={() => void loadOpenApi()} type="button"><TerminalSquare size={14} />Inspect OpenAPI</button>
          </div>
          {schemaCount !== null && <p className="muted-copy">OpenAPI declares {schemaCount} HTTP operations; tracking also has one WebSocket route.</p>}
        </section>

        <section className="surface ops-order-panel">
          <div className="section-heading">
            <div><span className="eyebrow">Lookup</span><h2>Order operations</h2></div>
            <span className="soft-chip">owner check bypassed for admin</span>
          </div>
          <form className="lookup-row" onSubmit={(event) => void findOrder(event)}>
            <input aria-label="Order ID" onChange={(event) => setOrderId(event.target.value)} placeholder="Enter order ID" value={orderId} />
            <button className="button button-secondary button-small" disabled={busy || !orderId} type="submit"><Search size={14} />Find order</button>
          </form>
          {order && (
            <div className="ops-order-result">
              <div className="order-card-top">
                <div><span className="eyebrow">Order #{order.id}</span><strong>{order.status.replaceAll('_', ' ')}</strong></div>
                <span className="status-tag">₹{(order.total_cents / 100).toFixed(2)}</span>
              </div>
              <OrderTimeline order={order} role={role} onTransition={busy ? undefined : (status) => void transitionOrder(status)} />
            </div>
          )}
          <p className="muted-copy">Admin order access is available through `GET /orders/{'{order_id}'}` and the lifecycle status API.</p>
        </section>

        {isDevelopment ? (
          <section className="surface webhook-panel">
            <div className="section-heading">
              <div><span className="eyebrow">Development only</span><h2>Signed webhook simulator</h2></div>
              <span className="dev-stamp">DEV</span>
            </div>
            <div className="security-note"><ShieldCheck size={16} /><p>Paste the signature computed outside this browser. This UI never stores a webhook secret or signs requests.</p></div>
            <form className="stack-form" onSubmit={(event) => void submitWebhook(event)}>
              <label className="field-label">Raw JSON body
                <textarea className="code-input" onChange={(event) => setWebhookBody(event.target.value)} rows={8} spellCheck={false} value={webhookBody} />
              </label>
              <label className="field-label">X-Signature-256
                <input autoComplete="off" onChange={(event) => setSignature(event.target.value)} placeholder="sha256=<precomputed digest>" value={signature} />
              </label>
              <div className="lookup-row">
                <label className="field-label grow-field">Idempotency-Key
                  <input onChange={(event) => setIdempotencyKey(event.target.value)} placeholder="paste or generate key" value={idempotencyKey} />
                </label>
                <button className="button button-quiet button-small key-button" onClick={() => setIdempotencyKey(crypto.randomUUID())} type="button">Generate UUID</button>
              </div>
              <button className="button button-dark" disabled={busy || !signature.trim() || !idempotencyKey.trim()} type="submit">
                <TerminalSquare size={15} />{busy ? 'Sending…' : 'Send signed request'}
              </button>
            </form>
            {webhookResult !== null && <pre className="result-json">{JSON.stringify(webhookResult, null, 2)}</pre>}
          </section>
        ) : (
          <section className="surface production-note">
            <ShieldCheck size={20} />
            <div><span className="eyebrow">Webhook simulator disabled</span><h2>Production-safe by default</h2><p>The signature paste tool is available only in Vite development builds. The API endpoint remains protected by raw-body HMAC verification.</p></div>
          </section>
        )}
      </div>
    </div>
  )
}
