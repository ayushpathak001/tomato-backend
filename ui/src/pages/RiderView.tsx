import { Check, CircleHelp, LocateFixed, MapPin, Radio, RefreshCw, Send, Smartphone, Truck } from 'lucide-react'
import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { api, type OfferDecision, type Rider, type RiderPingAck } from '../api/client'
import { ErrorBanner } from '../components/ErrorBanner'

interface Coordinates {
  lat: number
  lng: number
}

function getBrowserLocation(): Promise<Coordinates> {
  return new Promise((resolve, reject) => {
    if (!navigator.geolocation) {
      reject(new Error('This browser does not provide geolocation. Enter coordinates and send a manual ping.'))
      return
    }
    navigator.geolocation.getCurrentPosition(
      (position) => resolve({ lat: position.coords.latitude, lng: position.coords.longitude }),
      (failure) => reject(new Error(`Location permission failed: ${failure.message}`)),
      { enableHighAccuracy: true, timeout: 8_000, maximumAge: 2_000 },
    )
  })
}

export function RiderView() {
  const [rider, setRider] = useState<Rider | null>(null)
  const [online, setOnline] = useState(false)
  const [maxOrders, setMaxOrders] = useState(2)
  const [lat, setLat] = useState('17.4485')
  const [lng, setLng] = useState('78.3908')
  const [autoPing, setAutoPing] = useState(false)
  const [offerOrderId, setOfferOrderId] = useState('')
  const [offerResult, setOfferResult] = useState<OfferDecision | null>(null)
  const [pingAck, setPingAck] = useState<RiderPingAck | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const sendAutoPing = useRef<() => Promise<void>>(async () => undefined)

  const refreshRider = useCallback(async () => {
    setError(null)
    try {
      const profile = await api.riders.me()
      setRider(profile)
      setOnline(profile.is_online)
      setMaxOrders(profile.max_active_orders)
      if (profile.lat != null && profile.lng != null) {
        setLat(String(profile.lat))
        setLng(String(profile.lng))
      }
    } catch (requestError) {
      setError(requestError)
    }
  }, [])

  useEffect(() => {
    void refreshRider()
  }, [refreshRider])

  const sendPing = async (useGps: boolean) => {
    setBusy(true)
    setError(null)
    try {
      const position = useGps ? await getBrowserLocation() : { lat: Number(lat), lng: Number(lng) }
      setLat(String(position.lat))
      setLng(String(position.lng))
      const ack = await api.riders.ping({
        ...position,
        heading_deg: null,
        speed_mps: null,
        recorded_at: new Date().toISOString(),
      })
      setPingAck(ack)
      setNotice(`Location accepted · rider ${ack.rider_id}`)
    } catch (requestError) {
      setError(requestError)
      if (useGps) setAutoPing(false)
    } finally {
      setBusy(false)
    }
  }

  sendAutoPing.current = () => sendPing(true)

  useEffect(() => {
    if (!autoPing) return
    let inFlight = false
    const ping = async () => {
      if (inFlight) return
      inFlight = true
      try {
        await sendAutoPing.current()
      } finally {
        inFlight = false
      }
    }
    void ping()
    const timer = window.setInterval(() => void ping(), 5_000)
    return () => window.clearInterval(timer)
  }, [autoPing])

  const updateAvailability = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const updated = await api.riders.availability(online, maxOrders)
      setRider(updated)
      setNotice(online ? 'You are now available for dispatch offers.' : 'You are now offline.')
    } catch (requestError) {
      setError(requestError)
    } finally {
      setBusy(false)
    }
  }

  const decideOffer = async (action: 'accept' | 'reject') => {
    if (!offerOrderId.trim()) return
    setBusy(true)
    setError(null)
    setOfferResult(null)
    try {
      const result = action === 'accept'
        ? await api.offers.accept(offerOrderId.trim())
        : await api.offers.reject(offerOrderId.trim())
      setOfferResult(result)
      setNotice(action === 'accept' ? 'Offer accepted; order assignment confirmed.' : 'Offer rejected and returned to dispatch.')
      await refreshRider()
    } catch (requestError) {
      setError(requestError)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="workspace">
      <header className="workspace-heading">
        <div>
          <span className="eyebrow">Rider workspace</span>
          <h1>Out there, <em>in real time.</em></h1>
          <p>Manage your shift, publish GPS pings and respond to dispatch offers.</p>
        </div>
        <div className="heading-stat">
          <span className="stat-icon"><Truck size={18} /></span>
          <div><strong>{rider ? `#${rider.id}` : '—'}</strong><span>rider profile</span></div>
        </div>
      </header>

      <ErrorBanner error={error} onDismiss={() => setError(null)} />
      {notice && <div className="success-note"><Check size={16} />{notice}</div>}

      <div className="rider-grid">
        <div className="rider-left-column">
          <section className="surface">
            <div className="section-heading">
              <div><span className="eyebrow">Shift controls</span><h2>Availability</h2></div>
              <button className="icon-button" onClick={() => void refreshRider()} title="Refresh rider profile" type="button"><RefreshCw size={16} /></button>
            </div>
            {rider ? (
              <>
                <div className="rider-profile-line">
                  <div className="rider-avatar"><Truck size={20} /></div>
                  <div><strong>Rider #{rider.id}</strong><span>{rider.active_orders} active · max {rider.max_active_orders} orders</span></div>
                  <span className={`online-indicator ${rider.is_online ? 'online' : ''}`}>{rider.is_online ? 'ONLINE' : 'OFFLINE'}</span>
                </div>
                <form className="stack-form" onSubmit={(event) => void updateAvailability(event)}>
                  <label className="toggle-row">
                    <span><strong>Available for deliveries</strong><small>Only online riders receive offers.</small></span>
                    <input checked={online} onChange={(event) => setOnline(event.target.checked)} type="checkbox" />
                  </label>
                  <label className="field-label">Maximum active orders
                    <input max="10" min="1" onChange={(event) => setMaxOrders(Number(event.target.value))} type="number" value={maxOrders} />
                  </label>
                  <button className="button button-primary" disabled={busy} type="submit"><Check size={15} />Save availability</button>
                </form>
              </>
            ) : (
              <div className="empty-state">No rider profile is available for this token. Sign in as a rider or refresh after account provisioning.</div>
            )}
          </section>

          <section className="surface">
            <div className="section-heading">
              <div><span className="eyebrow">Location service</span><h2>GPS pings</h2></div>
              <span className={`soft-chip ${autoPing ? 'chip-live' : ''}`}><Radio size={13} />{autoPing ? 'AUTO · 5 SEC' : 'MANUAL'}</span>
            </div>
            <p className="muted-copy">Pings update rider coordinates and fan out tracking events for assigned orders.</p>
            <div className="two-fields">
              <label className="field-label">Latitude<input max="90" min="-90" onChange={(event) => setLat(event.target.value)} step="any" type="number" value={lat} /></label>
              <label className="field-label">Longitude<input max="180" min="-180" onChange={(event) => setLng(event.target.value)} step="any" type="number" value={lng} /></label>
            </div>
            <div className="button-row">
              <button className="button button-secondary" disabled={busy || autoPing} onClick={() => void sendPing(false)} type="button"><Send size={15} />Send single ping</button>
              <button className={`button ${autoPing ? 'button-danger' : 'button-dark'}`} disabled={busy && !autoPing} onClick={() => setAutoPing((value) => !value)} type="button">
                {autoPing ? <Radio size={15} /> : <LocateFixed size={15} />}{autoPing ? 'Stop auto ping' : 'Auto GPS ping'}
              </button>
            </div>
            {pingAck && <div className="ping-ack"><Check size={14} />Accepted · {pingAck.active_orders}/{pingAck.max_active_orders} active orders · Redis stored</div>}
            <p className="form-footnote"><Smartphone size={13} />Browser location permission is requested only when auto ping starts.</p>
          </section>
        </div>

        <div className="rider-right-column">
          <section className="surface offer-panel">
            <div className="section-heading">
              <div><span className="eyebrow">Dispatch inbox</span><h2>Respond to an offer</h2></div>
              <span className="offer-count"><CircleHelp size={14} /> Manual ID</span>
            </div>
            <div className="notice-inline">
              <span className="notice-dot" />
              The backend has no offer-list endpoint. Enter the order ID from your dispatch notification.
            </div>
            <label className="field-label">Offered order ID
              <input min="1" onChange={(event) => setOfferOrderId(event.target.value)} placeholder="e.g. 1042" type="number" value={offerOrderId} />
            </label>
            <div className="button-row offer-actions">
              <button className="button button-primary" disabled={busy || !offerOrderId} onClick={() => void decideOffer('accept')} type="button"><Check size={15} />Accept offer</button>
              <button className="button button-danger-light" disabled={busy || !offerOrderId} onClick={() => void decideOffer('reject')} type="button">Reject &amp; re-dispatch</button>
            </div>
            {offerResult && (
              <div className={`offer-result ${offerResult.status === 'assigned' ? 'accepted' : ''}`}>
                <span>Order #{offerResult.order_id}</span>
                <strong>{offerResult.status.replaceAll('_', ' ')}</strong>
                {offerResult.requeued && <small>Returned to dispatch queue</small>}
              </div>
            )}
            <p className="conflict-helper">If another rider accepts first, the API returns <strong>409 Conflict</strong> and this page will explain that the offer is no longer available.</p>
          </section>

          <section className="dispatch-note">
            <span className="dispatch-note-icon"><MapPin size={17} /></span>
            <div><strong>Keep location live while on shift</strong><p>Location streams are protected by order ownership. Customers and restaurants only see tracking for their own orders.</p></div>
          </section>
        </div>
      </div>
    </div>
  )
}
