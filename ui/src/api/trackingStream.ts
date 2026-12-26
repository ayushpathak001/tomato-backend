import {
  ApiError,
  api,
  apiUrl,
  getStoredAuthToken,
  publishApiLog,
  type TrackingSnapshot,
} from './client'

export type TrackingConnection =
  | 'loading'
  | 'connecting'
  | 'live'
  | 'reconnecting'
  | 'error'
  | 'closed'
export type TrackingTransport = 'sse' | 'websocket'

export interface TrackingEvent {
  event: string
  data: unknown
  receivedAt: string
}

export interface TrackingCallbacks {
  onSnapshot: (snapshot: TrackingSnapshot) => void
  onEvent: (event: TrackingEvent) => void
  onConnection: (connection: TrackingConnection, message?: string) => void
  onError: (error: Error) => void
}

const MAX_BACKOFF_MS = 30_000

function parseEventData(data: string): unknown {
  try {
    return JSON.parse(data) as unknown
  } catch {
    return data
  }
}

function abortableDelay(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    if (signal.aborted) {
      resolve()
      return
    }
    const timeout = window.setTimeout(resolve, ms)
    signal.addEventListener(
      'abort',
      () => {
        window.clearTimeout(timeout)
        resolve()
      },
      { once: true },
    )
  })
}

function recordTrackingEvent(
  callbacks: TrackingCallbacks,
  eventName: string,
  rawData: string,
  kind: 'sse' | 'websocket',
): void {
  const data = parseEventData(rawData)
  const receivedAt = new Date().toISOString()
  callbacks.onEvent({ event: eventName, data, receivedAt })
  if (eventName === 'snapshot' && data && typeof data === 'object' && 'order_id' in data) {
    callbacks.onSnapshot(data as TrackingSnapshot)
  }
  publishApiLog({
    kind,
    method: kind === 'sse' ? 'EVENT' : 'MESSAGE',
    url: 'tracking stream',
    status: 200,
    latencyMs: 0,
    eventName,
    responseBody: data,
  })
}

async function runSse(
  orderId: string | number,
  callbacks: TrackingCallbacks,
  signal: AbortSignal,
): Promise<void> {
  let backoffMs = 1_000
  let lastHeartbeatLog = 0

  while (!signal.aborted) {
    callbacks.onConnection(backoffMs === 1_000 ? 'connecting' : 'reconnecting')
    const startedAt = performance.now()
    try {
      const path = `/tracking/orders/${orderId}/stream`
      const token = getStoredAuthToken()
      const response = await fetch(apiUrl(path), {
        headers: {
          Accept: 'text/event-stream',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        signal,
      })
      if (!response.ok) {
        const bodyText = await response.text()
        let body: unknown = bodyText
        try {
          body = JSON.parse(bodyText) as unknown
        } catch {
          // Keep a plain-text API error readable.
        }
        const detail =
          body && typeof body === 'object' && 'detail' in body ? body.detail : body
        publishApiLog({
          kind: 'sse',
          method: 'GET',
          url: path,
          status: response.status,
          latencyMs: Math.round(performance.now() - startedAt),
          responseBody: body,
        })
        throw new ApiError(response.status, detail)
      }
      publishApiLog({
        kind: 'sse',
        method: 'GET',
        url: path,
        status: response.status,
        latencyMs: Math.round(performance.now() - startedAt),
        note: 'SSE stream connected',
      })
      if (!response.body) throw new Error('The API opened an empty tracking stream.')

      callbacks.onConnection('live')
      backoffMs = 1_000
      const reader = response.body.getReader()
      const decoder = new TextDecoder()
      let buffer = ''
      let eventName = 'message'
      let dataLines: string[] = []

      const dispatch = () => {
        if (dataLines.length) recordTrackingEvent(callbacks, eventName, dataLines.join('\n'), 'sse')
        eventName = 'message'
        dataLines = []
      }
      const consumeLine = (line: string) => {
        if (line === '') {
          dispatch()
        } else if (line.startsWith(':')) {
          callbacks.onConnection('live')
          const now = Date.now()
          if (now - lastHeartbeatLog > 30_000) {
            lastHeartbeatLog = now
            publishApiLog({
              kind: 'sse',
              method: 'HEARTBEAT',
              url: `/tracking/orders/${orderId}/stream`,
              status: 200,
              latencyMs: 0,
              note: line.slice(1).trim() || 'heartbeat',
            })
          }
        } else {
          const separator = line.indexOf(':')
          const field = separator < 0 ? line : line.slice(0, separator)
          const value = separator < 0 ? '' : line.slice(separator + 1).replace(/^ /, '')
          if (field === 'event') eventName = value
          if (field === 'data') dataLines.push(value)
        }
      }

      while (!signal.aborted) {
        const { value, done } = await reader.read()
        if (done) break
        buffer += decoder.decode(value, { stream: true })
        let newline = buffer.indexOf('\n')
        while (newline >= 0) {
          consumeLine(buffer.slice(0, newline).replace(/\r$/, ''))
          buffer = buffer.slice(newline + 1)
          newline = buffer.indexOf('\n')
        }
      }
      if (buffer) consumeLine(buffer.replace(/\r$/, ''))
      dispatch()
      if (!signal.aborted) throw new Error('Tracking stream ended; reconnecting.')
    } catch (error) {
      if (signal.aborted) break
      const normalized = error instanceof Error ? error : new Error('Tracking stream failed.')
      callbacks.onError(normalized)
      if (error instanceof ApiError && [401, 403, 404, 422].includes(error.status)) {
        callbacks.onConnection('error', error.message)
        return
      }
      callbacks.onConnection('reconnecting', normalized.message)
      publishApiLog({
        kind: 'sse',
        method: 'RECONNECT',
        url: `/tracking/orders/${orderId}/stream`,
        status: error instanceof ApiError ? error.status : null,
        latencyMs: 0,
        note: normalized.message,
      })
      await abortableDelay(backoffMs, signal)
      backoffMs = Math.min(backoffMs * 2, MAX_BACKOFF_MS)
    }
  }
}

function openWebSocket(
  orderId: string | number,
  token: string,
  callbacks: TrackingCallbacks,
  signal: AbortSignal,
): Promise<void> {
  return new Promise((resolve) => {
    const socketUrl = new URL(apiUrl(`/tracking/ws/orders/${orderId}`).replace(/^http/, 'ws'))
    socketUrl.searchParams.set('token', token)
    const socket = new WebSocket(socketUrl)
    let settled = false
    const finish = () => {
      if (settled) return
      settled = true
      resolve()
    }
    const close = () => {
      socket.close()
      finish()
    }
    signal.addEventListener('abort', close, { once: true })
    socket.onopen = () => {
      callbacks.onConnection('live')
      publishApiLog({
        kind: 'websocket',
        method: 'CONNECT',
        url: `/tracking/ws/orders/${orderId}`,
        status: 101,
        latencyMs: 0,
        note: 'WebSocket connected',
      })
    }
    socket.onmessage = (message) => {
      const event = parseEventData(String(message.data))
      if (event && typeof event === 'object' && 'type' in event) {
        const frame = event as { type: string; data?: unknown }
        if (frame.type === 'snapshot' && frame.data && typeof frame.data === 'object') {
          callbacks.onSnapshot(frame.data as TrackingSnapshot)
        }
        if (frame.type !== 'ping') {
          callbacks.onEvent({
            event: frame.type,
            data: frame.data ?? event,
            receivedAt: new Date().toISOString(),
          })
        }
      } else {
        callbacks.onEvent({
          event: 'message',
          data: event,
          receivedAt: new Date().toISOString(),
        })
      }
      publishApiLog({
        kind: 'websocket',
        method: 'MESSAGE',
        url: `/tracking/ws/orders/${orderId}`,
        status: 200,
        latencyMs: 0,
        responseBody: event,
      })
    }
    socket.onerror = () => {
      callbacks.onError(new Error('The tracking WebSocket failed.'))
      callbacks.onConnection('error', 'The tracking WebSocket failed.')
    }
    socket.onclose = (event) => {
      callbacks.onConnection(signal.aborted ? 'closed' : 'error', `Socket closed (${event.code}).`)
      publishApiLog({
        kind: 'websocket',
        method: 'CLOSE',
        url: `/tracking/ws/orders/${orderId}`,
        status: event.code,
        latencyMs: 0,
        note: event.reason || `Socket closed (${event.code})`,
      })
      finish()
    }
    if (signal.aborted) close()
  })
}

export function startTracking(
  orderId: string | number,
  transport: TrackingTransport,
  callbacks: TrackingCallbacks,
): () => void {
  const controller = new AbortController()
  void (async () => {
    callbacks.onConnection('loading')
    try {
      const snapshot = await api.tracking.snapshot(orderId)
      if (controller.signal.aborted) return
      callbacks.onSnapshot(snapshot)
      if (transport === 'sse') {
        await runSse(orderId, callbacks, controller.signal)
        if (controller.signal.aborted) callbacks.onConnection('closed')
      } else {
        const token = getStoredAuthToken()
        if (!token) throw new ApiError(401, 'Missing bearer token')
        callbacks.onConnection('connecting')
        await openWebSocket(orderId, token, callbacks, controller.signal)
      }
    } catch (error) {
      if (controller.signal.aborted) return
      const normalized = error instanceof Error ? error : new Error('Tracking failed.')
      callbacks.onError(normalized)
      callbacks.onConnection('error', normalized.message)
    }
  })()
  return () => controller.abort()
}
