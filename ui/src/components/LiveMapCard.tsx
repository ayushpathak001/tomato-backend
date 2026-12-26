import { Activity, Compass, MapPin, Radio, Wifi, WifiOff } from 'lucide-react'
import type { TrackingConnection, TrackingTransport } from '../api/trackingStream'
import type { TrackingSnapshot } from '../api/client'

export interface RiderTelemetry {
  lat: number
  lng: number
  heading_deg?: number | null
  speed_mps?: number | null
  timestamp?: string | null
}

function plot(points: RiderTelemetry[]): string {
  if (points.length < 2) return ''
  const minLat = Math.min(...points.map((point) => point.lat))
  const maxLat = Math.max(...points.map((point) => point.lat))
  const minLng = Math.min(...points.map((point) => point.lng))
  const maxLng = Math.max(...points.map((point) => point.lng))
  const latRange = Math.max(maxLat - minLat, 0.001)
  const lngRange = Math.max(maxLng - minLng, 0.001)
  return points
    .map((point) => {
      const x = 12 + ((point.lng - minLng) / lngRange) * 76
      const y = 88 - ((point.lat - minLat) / latRange) * 76
      return `${x},${y}`
    })
    .join(' ')
}

const connectionLabel: Record<TrackingConnection, string> = {
  loading: 'Hydrating snapshot',
  connecting: 'Connecting',
  live: 'Live',
  reconnecting: 'Reconnecting',
  error: 'Connection error',
  closed: 'Disconnected',
}

export function LiveMapCard({
  snapshot,
  telemetry,
  points,
  connection,
  transport,
  error,
  onTransportChange,
  onToggle,
}: {
  snapshot: TrackingSnapshot | null
  telemetry: RiderTelemetry | null
  points: RiderTelemetry[]
  connection: TrackingConnection
  transport: TrackingTransport
  error?: string | null
  onTransportChange: (transport: TrackingTransport) => void
  onToggle: () => void
}) {
  const active = connection === 'live' || connection === 'connecting' || connection === 'reconnecting'
  const marker = telemetry
    ? {
        x: points.length > 1 ? Number(plot(points).split(' ').at(-1)?.split(',')[0]) : 50,
        y: points.length > 1 ? Number(plot(points).split(' ').at(-1)?.split(',')[1]) : 50,
      }
    : null

  return (
    <section className="live-card">
      <div className="section-heading live-heading">
        <div>
          <span className="eyebrow">Live tracking</span>
          <h3>Rider signal</h3>
        </div>
        <span className={`connection-pill ${connection}`}>
          {connection === 'live' ? <Wifi size={14} /> : <WifiOff size={14} />}
          {connectionLabel[connection]}
        </span>
      </div>

      <div className="tracking-map" aria-label="Schematic rider track">
        <div className="map-label map-label-one">LIVE FEED</div>
        <div className="map-label map-label-two">TOMATO · TRACK</div>
        <div className="map-pin pickup-pin"><MapPin size={14} /></div>
        <div className="map-pin drop-pin">◎</div>
        <svg className="track-svg" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
          {points.length > 1 && <polyline points={plot(points)} />}
          {marker && (
            <g transform={`translate(${marker.x} ${marker.y})`}>
              <circle className="marker-halo" r="7" />
              <circle className="marker-core" r="3.1" />
            </g>
          )}
        </svg>
        {!telemetry && (
          <div className="map-empty">
            <Radio size={17} />
            <span>Waiting for the rider’s first location ping</span>
          </div>
        )}
        <span className="map-scale">Schematic view · not a navigation map</span>
      </div>

      <div className="telemetry-grid">
        <div className="telemetry-cell">
          <MapPin size={15} />
          <div><span>Coordinates</span><strong>{telemetry ? `${telemetry.lat.toFixed(5)}, ${telemetry.lng.toFixed(5)}` : '—'}</strong></div>
        </div>
        <div className="telemetry-cell">
          <Compass size={15} />
          <div><span>Heading</span><strong>{telemetry?.heading_deg == null ? '—' : `${Math.round(telemetry.heading_deg)}°`}</strong></div>
        </div>
        <div className="telemetry-cell">
          <Activity size={15} />
          <div><span>Speed</span><strong>{telemetry?.speed_mps == null ? '—' : `${telemetry.speed_mps.toFixed(1)} m/s`}</strong></div>
        </div>
        <div className="telemetry-cell">
          <Radio size={15} />
          <div><span>ETA</span><strong>{snapshot?.eta_seconds == null ? '—' : `${Math.ceil(snapshot.eta_seconds / 60)} min`}</strong></div>
        </div>
      </div>
      <div className="live-controls">
        <label className="select-compact">
          <span className="sr-only">Tracking transport</span>
          <select value={transport} onChange={(event) => onTransportChange(event.target.value as TrackingTransport)}>
            <option value="sse">Server-sent events</option>
            <option value="websocket">WebSocket</option>
          </select>
        </label>
        <button className={`button ${active ? 'button-quiet' : 'button-primary'} button-small`} onClick={onToggle}>
          {active ? 'Disconnect' : 'Connect live'}
        </button>
      </div>
      <p className="last-updated">
        Last update: {telemetry?.timestamp ? new Date(telemetry.timestamp).toLocaleTimeString() : 'No telemetry yet'}
      </p>
      {error && <p className="inline-error">{error}</p>}
    </section>
  )
}
