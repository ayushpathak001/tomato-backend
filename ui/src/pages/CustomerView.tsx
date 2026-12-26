import {
  ArrowRight,
  Clock3,
  MapPin,
  Plus,
  RefreshCw,
  Search,
  ShoppingBag,
  Store,
} from 'lucide-react'
import { useEffect, useState, type FormEvent } from 'react'
import {
  api,
  ApiError,
  type OrderCreateInput,
  type OrderItemInput,
  type OrderResponse,
  type Restaurant,
  type TrackingSnapshot,
} from '../api/client'
import { startTracking, type TrackingConnection, type TrackingEvent, type TrackingTransport } from '../api/trackingStream'
import { useAuth } from '../auth/AuthContext'
import { ErrorBanner } from '../components/ErrorBanner'
import { LiveMapCard, type RiderTelemetry } from '../components/LiveMapCard'
import { OrderTimeline } from '../components/OrderTimeline'

const RECENT_ORDERS_KEY = 'tomato-live.recent-orders'

function readRecentOrders(): string[] {
  try {
    const saved = localStorage.getItem(RECENT_ORDERS_KEY)
    const parsed: unknown = saved ? JSON.parse(saved) : []
    return Array.isArray(parsed) ? parsed.filter((id): id is string => typeof id === 'string') : []
  } catch {
    return []
  }
}

function saveRecentOrder(id: string): void {
  const next = [id, ...readRecentOrders().filter((item) => item !== id)].slice(0, 8)
  localStorage.setItem(RECENT_ORDERS_KEY, JSON.stringify(next))
}

function numberValue(value: string, fallback = 0): number {
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : fallback
}

export function CustomerView() {
  const { role } = useAuth()
  const [restaurants, setRestaurants] = useState<Restaurant[]>([])
  const [restaurantQuery, setRestaurantQuery] = useState('')
  const [selectedRestaurant, setSelectedRestaurant] = useState<Restaurant | null>(null)
  const [cart, setCart] = useState<OrderItemInput[]>([
    { item_id: 'meal-1', name: 'Tomato house bowl', quantity: 1, unit_price_cents: 12900 },
  ])
  const [dropLat, setDropLat] = useState('17.4485')
  const [dropLng, setDropLng] = useState('78.3908')
  const [restaurantId, setRestaurantId] = useState('')
  const [orderIdInput, setOrderIdInput] = useState('')
  const [order, setOrder] = useState<OrderResponse | null>(null)
  const [idempotencyKey, setIdempotencyKey] = useState<string | null>(null)
  const [recentOrders, setRecentOrders] = useState<string[]>(readRecentOrders)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const [trackingActive, setTrackingActive] = useState(false)
  const [trackingConnection, setTrackingConnection] = useState<TrackingConnection>('closed')
  const [trackingTransport, setTrackingTransport] = useState<TrackingTransport>('sse')
  const [snapshot, setSnapshot] = useState<TrackingSnapshot | null>(null)
  const [telemetry, setTelemetry] = useState<RiderTelemetry | null>(null)
  const [trackPoints, setTrackPoints] = useState<RiderTelemetry[]>([])
  const [trackingError, setTrackingError] = useState<string | null>(null)
  const [events, setEvents] = useState<TrackingEvent[]>([])

  useEffect(() => {
    void api.restaurants.list({ active_only: true, limit: 100, offset: 0 })
      .then(setRestaurants)
      .catch(setError)
  }, [])

  useEffect(() => {
    if (!trackingActive || !order) return
    setTrackingError(null)
    const stop = startTracking(order.id, trackingTransport, {
      onSnapshot: (next) => {
        setSnapshot(next)
        if (next.rider_location) {
          const point = { ...next.rider_location, timestamp: next.updated_at }
          setTelemetry((previous) => previous ?? point)
          setTrackPoints((previous) => (previous.length ? previous : [point]))
        }
      },
      onEvent: (event) => {
        setEvents((previous) => [event, ...previous].slice(0, 12))
        const data = event.data
        if (!data || typeof data !== 'object' || !('rider_location' in data)) return
        const location = data.rider_location
        if (!location || typeof location !== 'object' || !('lat' in location) || !('lng' in location)) return
        const record = data as {
          rider_location: { lat: number; lng: number; heading_deg?: number | null; speed_mps?: number | null }
          updated_at?: string
        }
        const point: RiderTelemetry = {
          ...record.rider_location,
          timestamp: record.updated_at ?? event.receivedAt,
        }
        setTelemetry(point)
        setTrackPoints((previous) => [...previous, point].slice(-24))
      },
      onConnection: (connection, message) => {
        setTrackingConnection(connection)
        if (message && connection === 'error') setTrackingError(message)
      },
      onError: (trackingFailure) => setTrackingError(trackingFailure.message),
    })
    return () => stop()
  }, [trackingActive, trackingTransport, order])

  const filteredRestaurants = restaurants.filter((restaurant) =>
    restaurant.name.toLowerCase().includes(restaurantQuery.trim().toLowerCase()),
  )
  const totalCents = cart.reduce((sum, item) => sum + item.quantity * item.unit_price_cents, 0)

  const loadOrder = async (id: string) => {
    if (!id.trim()) return
    setBusy(true)
    setError(null)
    try {
      const nextOrder = await api.orders.get(id.trim())
      setOrder(nextOrder)
      setOrderIdInput(String(nextOrder.id))
      setRestaurantId(String(nextOrder.restaurant_id))
      setIdempotencyKey(null)
      saveRecentOrder(String(nextOrder.id))
      setRecentOrders(readRecentOrders())
      setSnapshot(null)
      setTelemetry(null)
      setTrackPoints([])
    } catch (requestError) {
      setError(requestError)
    } finally {
      setBusy(false)
    }
  }

  const submitOrder = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    setError(null)
    setBusy(true)
    try {
      const payload: OrderCreateInput = {
        restaurant_id: numberValue(restaurantId),
        items: cart,
        dropoff: { lat: numberValue(dropLat), lng: numberValue(dropLng) },
      }
      const result = await api.orders.create(payload)
      setOrder(result.order)
      setOrderIdInput(String(result.order.id))
      setIdempotencyKey(result.idempotencyKey)
      saveRecentOrder(String(result.order.id))
      setRecentOrders(readRecentOrders())
      setSnapshot(null)
      setTelemetry(null)
      setTrackPoints([])
    } catch (requestError) {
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
      const updated = await api.orders.updateStatus(order.id, status)
      setOrder(updated)
    } catch (requestError) {
      setError(requestError)
    } finally {
      setBusy(false)
    }
  }

  const inspectRestaurant = async (id: number) => {
    setError(null)
    try {
      setSelectedRestaurant(await api.restaurants.get(id))
      setRestaurantId(String(id))
    } catch (requestError) {
      setError(requestError)
    }
  }

  const refreshRestaurants = async () => {
    setError(null)
    try {
      setRestaurants(await api.restaurants.list({ active_only: true, limit: 100, offset: 0 }))
    } catch (requestError) {
      setError(requestError)
    }
  }

  const patchCartItem = (index: number, patch: Partial<OrderItemInput>) => {
    setCart((items) => items.map((item, position) => position === index ? { ...item, ...patch } : item))
  }

  const addCartItem = () => {
    setCart((items) => [
      ...items,
      { item_id: `meal-${items.length + 1}`, name: '', quantity: 1, unit_price_cents: 0 },
    ])
  }

  const cancelTracking = () => {
    setTrackingActive((active) => !active)
    if (trackingActive) setTrackingConnection('closed')
  }

  const conflict = error instanceof ApiError && error.status === 409

  return (
    <div className="workspace customer-workspace">
      <header className="workspace-heading">
        <div>
          <span className="eyebrow">Customer workspace</span>
          <h1>Good food, <em>right on time.</em></h1>
          <p>Browse active restaurants, place an order and follow its live journey.</p>
        </div>
        <div className="heading-stat">
          <span className="stat-icon"><ShoppingBag size={18} /></span>
          <div><strong>{recentOrders.length}</strong><span>recent orders on this device</span></div>
        </div>
      </header>

      <ErrorBanner error={error} onDismiss={() => setError(null)} />

      <div className="customer-grid">
        <section className="surface restaurant-panel">
          <div className="section-heading">
            <div><span className="eyebrow">Discover</span><h2>Nearby restaurants</h2></div>
            <button className="icon-button" onClick={() => void refreshRestaurants()} title="Refresh restaurants" type="button"><RefreshCw size={16} /></button>
          </div>
          <label className="search-field">
            <Search size={16} />
            <input onChange={(event) => setRestaurantQuery(event.target.value)} placeholder="Search restaurant name" value={restaurantQuery} />
          </label>
          <div className="restaurant-list">
            {filteredRestaurants.map((restaurant) => (
              <article className={`restaurant-tile ${String(restaurant.id) === restaurantId ? 'selected' : ''}`} key={restaurant.id}>
                <div className="restaurant-avatar"><Store size={18} /></div>
                <div className="restaurant-meta">
                  <strong>{restaurant.name}</strong>
                  <span><MapPin size={12} /> {restaurant.lat.toFixed(3)}, {restaurant.lng.toFixed(3)}</span>
                </div>
                <button
                  aria-label={`Select ${restaurant.name}`}
                  className="round-action"
                  onClick={() => void inspectRestaurant(restaurant.id)}
                  type="button"
                ><ArrowRight size={15} /></button>
              </article>
            ))}
            {!filteredRestaurants.length && <div className="empty-state">No active restaurants match this search.</div>}
          </div>
          {selectedRestaurant && (
            <div className="restaurant-detail">
              <span className="eyebrow">Restaurant profile · #{selectedRestaurant.id}</span>
              <strong>{selectedRestaurant.name}</strong>
              <span>{selectedRestaurant.is_active ? 'Accepting orders' : 'Currently inactive'}</span>
            </div>
          )}
          <div className="notice-inline">
            <span className="notice-dot" />
            The API has no menu endpoint. Add menu items manually to the order builder.
          </div>
        </section>

        <section className="surface order-builder">
          <div className="section-heading">
            <div><span className="eyebrow">Build an order</span><h2>Your basket</h2></div>
            <span className="soft-chip">{cart.length} {cart.length === 1 ? 'item' : 'items'}</span>
          </div>
          <form onSubmit={(event) => void submitOrder(event)}>
            <label className="field-label">Restaurant ID
              <input min="1" onChange={(event) => setRestaurantId(event.target.value)} placeholder="Choose a restaurant above" required type="number" value={restaurantId} />
            </label>
            <div className="cart-head"><span>ITEM DETAILS</span><span>QTY</span><span>PRICE · CENTS</span></div>
            <div className="cart-items">
              {cart.map((item, index) => (
                <div className="cart-row" key={`${item.item_id}-${index}`}>
                  <div className="cart-name-fields">
                    <input aria-label="Item ID" onChange={(event) => patchCartItem(index, { item_id: event.target.value })} placeholder="item-id" required value={item.item_id} />
                    <input aria-label="Item name" onChange={(event) => patchCartItem(index, { name: event.target.value })} placeholder="Dish name" required value={item.name} />
                  </div>
                  <input aria-label="Quantity" max="50" min="1" onChange={(event) => patchCartItem(index, { quantity: numberValue(event.target.value, 1) })} required type="number" value={item.quantity} />
                  <input aria-label="Unit price in cents" min="0" onChange={(event) => patchCartItem(index, { unit_price_cents: numberValue(event.target.value) })} required type="number" value={item.unit_price_cents} />
                  {cart.length > 1 && <button aria-label="Remove item" className="cart-remove" onClick={() => setCart((items) => items.filter((_, position) => position !== index))} type="button">×</button>}
                </div>
              ))}
            </div>
            <button className="add-item-link" onClick={addCartItem} type="button"><Plus size={14} /> Add another item</button>
            <div className="dropoff-fields">
              <label className="field-label">Drop-off latitude<input max="90" min="-90" onChange={(event) => setDropLat(event.target.value)} required step="any" type="number" value={dropLat} /></label>
              <label className="field-label">Drop-off longitude<input max="180" min="-180" onChange={(event) => setDropLng(event.target.value)} required step="any" type="number" value={dropLng} /></label>
            </div>
            <div className="order-total"><span>Order total</span><strong>₹{(totalCents / 100).toFixed(2)}</strong></div>
            <button className="button button-primary button-wide" disabled={busy} type="submit">
              <ShoppingBag size={16} /> {busy ? 'Placing order…' : 'Place order'}
            </button>
          </form>
        </section>
      </div>

      <div className="customer-bottom-grid">
        <section className="surface order-lookup">
          <div className="section-heading">
            <div><span className="eyebrow">Order lookup</span><h2>Track an order</h2></div>
            <Clock3 size={18} className="subtle-icon" />
          </div>
          <form className="lookup-row" onSubmit={(event: FormEvent<HTMLFormElement>) => { event.preventDefault(); void loadOrder(orderIdInput) }}>
            <input aria-label="Order ID" onChange={(event) => setOrderIdInput(event.target.value)} placeholder="Enter order ID" value={orderIdInput} />
            <button className="button button-secondary button-small" disabled={busy} type="submit"><Search size={14} /> Find</button>
          </form>
          {recentOrders.length > 0 && (
            <div className="recent-order-list">
              <span className="eyebrow">Recent on this device</span>
              {recentOrders.map((id) => (
                <button className="recent-order-button" key={id} onClick={() => { setOrderIdInput(id); void loadOrder(id) }} type="button">
                  Order #{id}<ArrowRight size={13} />
                </button>
              ))}
            </div>
          )}
          <p className="muted-copy">The backend exposes order lookup by ID, not a complete order-history endpoint.</p>
        </section>

        {order ? (
          <div className="order-status-column">
            <OrderTimeline order={order} role={role} onTransition={busy ? undefined : (status) => void transitionOrder(status)} conflict={conflict} />
            {idempotencyKey && (
              <div className="idempotency-callout">
                <span>ORDER IDEMPOTENCY KEY</span>
                <code>{idempotencyKey}</code>
                <p>Keep this UUID to correlate or safely replay the original submission.</p>
              </div>
            )}
            <LiveMapCard
              connection={trackingConnection}
              error={trackingError}
              onToggle={cancelTracking}
              onTransportChange={(next) => { setTrackingActive(false); setTrackingTransport(next); setTrackingConnection('closed') }}
              points={trackPoints}
              snapshot={snapshot}
              telemetry={telemetry}
              transport={trackingTransport}
            />
            {events.length > 0 && (
              <div className="stream-event-strip">
                <span className="eyebrow">Latest stream event</span>
                <span>{events[0].event} · {new Date(events[0].receivedAt).toLocaleTimeString()}</span>
              </div>
            )}
          </div>
        ) : (
          <div className="empty-order-card">
            <div className="empty-order-icon"><ShoppingBag size={22} /></div>
            <span className="eyebrow">Your order appears here</span>
            <h3>Ready when you are.</h3>
            <p>Place an order or look one up by ID to see status steps and live rider tracking.</p>
            <span className="empty-order-arrow"><ArrowRight size={18} /></span>
          </div>
        )}
      </div>
    </div>
  )
}
