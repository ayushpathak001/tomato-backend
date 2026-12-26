import { Check, MapPin, RefreshCw, Save, Store } from 'lucide-react'
import { useEffect, useState, type FormEvent } from 'react'
import {
  api,
  ApiError,
  type OrderResponse,
  type OrderStatus,
  type Restaurant,
} from '../api/client'
import { useAuth } from '../auth/AuthContext'
import { ErrorBanner } from '../components/ErrorBanner'
import { OrderTimeline } from '../components/OrderTimeline'

export function RestaurantView() {
  const { role } = useAuth()
  const [restaurant, setRestaurant] = useState<Restaurant | null>(null)
  const [restaurantId, setRestaurantId] = useState('')
  const [name, setName] = useState('')
  const [lat, setLat] = useState('17.4485')
  const [lng, setLng] = useState('78.3908')
  const [active, setActive] = useState(true)
  const [orderId, setOrderId] = useState('')
  const [order, setOrder] = useState<OrderResponse | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)

  const applyRestaurant = (value: Restaurant) => {
    setRestaurant(value)
    setRestaurantId(String(value.id))
    setName(value.name)
    setLat(String(value.lat))
    setLng(String(value.lng))
    setActive(value.is_active)
  }

  const loadRestaurant = async () => {
    setError(null)
    try {
      applyRestaurant(await api.restaurants.mine())
    } catch (requestError) {
      if (requestError instanceof ApiError && requestError.status === 404) {
        setRestaurant(null)
        setNotice('No restaurant profile is attached to this account yet.')
        return
      }
      setError(requestError)
    }
  }

  useEffect(() => {
    void loadRestaurant()
  }, [])

  const saveRestaurant = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    setBusy(true)
    setError(null)
    setNotice('')
    try {
      const location = { name, lat: Number(lat), lng: Number(lng), is_active: active }
      const saved = restaurant
        ? await api.restaurants.update(Number(restaurantId), location)
        : await api.restaurants.create(location)
      applyRestaurant(saved)
      setNotice(restaurant ? 'Restaurant profile updated.' : 'Restaurant profile created.')
    } catch (requestError) {
      setError(requestError)
    } finally {
      setBusy(false)
    }
  }

  const findOrder = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (!orderId.trim()) return
    setBusy(true)
    setError(null)
    setNotice('')
    try {
      const next = await api.orders.get(orderId.trim())
      setOrder(next)
      setOrderId(String(next.id))
    } catch (requestError) {
      setError(requestError)
    } finally {
      setBusy(false)
    }
  }

  const markReady = async () => {
    if (!order) return
    setBusy(true)
    setError(null)
    try {
      setOrder(await api.orders.ready(order.id))
      setNotice('Order moved to dispatch readiness.')
    } catch (requestError) {
      setError(requestError)
    } finally {
      setBusy(false)
    }
  }

  const updateStatus = async (status: OrderStatus) => {
    if (!order) return
    setBusy(true)
    setError(null)
    try {
      setOrder(await api.orders.updateStatus(order.id, status))
    } catch (requestError) {
      setError(requestError)
    } finally {
      setBusy(false)
    }
  }

  const conflict = error instanceof ApiError && error.status === 409

  return (
    <div className="workspace">
      <header className="workspace-heading">
        <div>
          <span className="eyebrow">Restaurant workspace</span>
          <h1>Your kitchen, <em>in control.</em></h1>
          <p>Maintain your restaurant profile and advance verified orders through the lifecycle.</p>
        </div>
        <div className="heading-stat">
          <span className="stat-icon"><Store size={18} /></span>
          <div><strong>{restaurant?.is_active ? 'Open' : restaurant ? 'Paused' : '—'}</strong><span>restaurant status</span></div>
        </div>
      </header>

      <ErrorBanner error={error} onDismiss={() => setError(null)} />
      {notice && <div className="success-note"><Check size={16} />{notice}</div>}

      <div className="restaurant-work-grid">
        <section className="surface">
          <div className="section-heading">
            <div><span className="eyebrow">Profile</span><h2>{restaurant ? 'Restaurant details' : 'Create your profile'}</h2></div>
            <button className="icon-button" onClick={() => void loadRestaurant()} title="Refresh profile" type="button"><RefreshCw size={16} /></button>
          </div>
          {restaurant && <div className="profile-id"><span>RESTAURANT ID</span><code>#{restaurant.id}</code></div>}
          <form className="stack-form" onSubmit={(event) => void saveRestaurant(event)}>
            <label className="field-label">Restaurant name
              <input maxLength={150} minLength={2} onChange={(event) => setName(event.target.value)} required value={name} />
            </label>
            <div className="two-fields">
              <label className="field-label">Latitude<input max={90} min={-90} onChange={(event) => setLat(event.target.value)} required step="any" type="number" value={lat} /></label>
              <label className="field-label">Longitude<input max={180} min={-180} onChange={(event) => setLng(event.target.value)} required step="any" type="number" value={lng} /></label>
            </div>
            <label className="toggle-row">
              <span><strong>Accepting orders</strong><small>Active restaurants appear in customer search.</small></span>
              <input checked={active} onChange={(event) => setActive(event.target.checked)} type="checkbox" />
            </label>
            <button className="button button-primary" disabled={busy} type="submit"><Save size={15} />{busy ? 'Saving…' : restaurant ? 'Save profile' : 'Create restaurant'}</button>
          </form>
          {restaurant && <p className="form-footnote"><MapPin size={13} /> Profile updates are restricted to its owner or an administrator.</p>}
        </section>

        <section className="surface order-management">
          <div className="section-heading">
            <div><span className="eyebrow">Order operations</span><h2>Find an order</h2></div>
            <span className="soft-chip">owner-checked</span>
          </div>
          <form className="lookup-row" onSubmit={(event) => void findOrder(event)}>
            <input aria-label="Order ID" onChange={(event) => setOrderId(event.target.value)} placeholder="Enter order ID" value={orderId} />
            <button className="button button-secondary button-small" disabled={busy} type="submit"><SearchIcon /> Lookup</button>
          </form>
          <p className="muted-copy">The backend has no restaurant order-list endpoint; use an order ID to fetch and refresh an order.</p>
          {order && (
            <div className="restaurant-order-card">
              <div className="order-card-top">
                <div><span className="eyebrow">Order #{order.id}</span><strong>₹{(order.total_cents / 100).toFixed(2)}</strong></div>
                <span className={`status-tag status-${order.status}`}>{order.status.replaceAll('_', ' ')}</span>
              </div>
              <button className="button button-primary button-small" disabled={busy} onClick={() => void markReady()} type="button">
                <Check size={14} /> Mark ready for dispatch
              </button>
              <OrderTimeline order={order} role={role} onTransition={busy ? undefined : (status) => void updateStatus(status)} conflict={conflict} />
            </div>
          )}
        </section>
      </div>
    </div>
  )
}

function SearchIcon() {
  return <span aria-hidden="true" className="search-glyph">⌕</span>
}
