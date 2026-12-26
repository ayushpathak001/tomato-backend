export type UserRole = 'customer' | 'restaurant' | 'rider' | 'admin'
export type SupportRole = 'customer' | 'rider' | 'owner' | null
export type RegisterRole = Exclude<UserRole, 'admin'>
export type OrderStatus =
  | 'pending_payment'
  | 'created'
  | 'placed'
  | 'accepted'
  | 'preparing'
  | 'ready'
  | 'ready_for_dispatch'
  | 'dispatching'
  | 'assigned'
  | 'picked_up'
  | 'delivered'
  | 'cancelled'

export interface UserResponse {
  id: number
  email: string
  full_name: string | null
  role: UserRole
  is_active: boolean
  created_at: string | null
}

export interface LoginResponse {
  access_token: string
  token_type: string
  expires_in_seconds: number
  role: UserRole
}

export interface Restaurant {
  id: number
  user_id: number
  name: string
  lat: number
  lng: number
  is_active: boolean
  created_at: string | null
  updated_at: string | null
}

export interface RestaurantInput {
  name: string
  lat: number
  lng: number
  is_active?: boolean
}

export interface RestaurantPatch {
  name?: string | null
  lat?: number | null
  lng?: number | null
  is_active?: boolean | null
}

export interface OrderItemInput {
  item_id: string
  name: string
  quantity: number
  unit_price_cents: number
}

export interface OrderCreateInput {
  restaurant_id: number
  items: OrderItemInput[]
  dropoff: { lat: number; lng: number }
  idempotency_key?: string
}

export interface OrderResponse {
  id: number
  customer_id: number
  restaurant_id: number
  rider_id: number | null
  status: OrderStatus
  total_cents: number
  dropoff_lat: number
  dropoff_lng: number
  created_at: string | null
  updated_at: string | null
}

export interface Rider {
  id: number
  user_id: number
  status: 'offline' | 'available' | 'busy'
  is_online: boolean
  active_orders: number
  max_active_orders: number
  lat: number | null
  lng: number | null
  last_ping_at: string | null
}

export interface RiderPingAck {
  rider_id: number
  accepted: boolean
  stored_in_redis: boolean
  active_orders: number
  max_active_orders: number
}

export interface OfferDecision {
  order_id: string
  status: string
  rider_id: string | null
  requeued: boolean
}

export interface TrackingSnapshot {
  order_id: string
  status: OrderStatus | string
  rider_id: string | null
  rider_location: { lat: number; lng: number } | null
  distance_km: number | null
  eta_seconds: number | null
  updated_at: string
}

export interface HealthResponse {
  status: string
  database: string
  redis: string
}

export interface ApiLogEntry {
  id: string
  kind: 'http' | 'sse' | 'websocket'
  method: string
  url: string
  status: number | null
  latencyMs: number
  timestamp: string
  requestBody?: unknown
  responseBody?: unknown
  idempotencyKey?: string
  eventName?: string
  note?: string
}

export type ApiErrorKind =
  | 'unauthorized'
  | 'forbidden'
  | 'not-found'
  | 'conflict'
  | 'validation'
  | 'unavailable'
  | 'network'
  | 'request'

const TOKEN_STORAGE_KEY = 'tomato-live.access-token'
const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || 'https://tomato-backend-1-4su3.onrender.com').replace(
  /\/+$/,
  '',
)

const logListeners = new Set<(entry: ApiLogEntry) => void>()
const recentLogs: ApiLogEntry[] = []
const MAX_LOGS = 200

export function apiUrl(path: string): string {
  return `${API_BASE_URL}${path.startsWith('/') ? path : `/${path}`}`
}

export function getApiBaseUrl(): string {
  return API_BASE_URL
}

export function getStoredAuthToken(): string | null {
  return typeof localStorage === 'undefined' ? null : localStorage.getItem(TOKEN_STORAGE_KEY)
}

export function storeAuthToken(token: string | null): void {
  if (typeof localStorage === 'undefined') return
  if (token) localStorage.setItem(TOKEN_STORAGE_KEY, token)
  else localStorage.removeItem(TOKEN_STORAGE_KEY)
}

export function subscribeApiLog(listener: (entry: ApiLogEntry) => void): () => void {
  logListeners.add(listener)
  return () => logListeners.delete(listener)
}

export function getRecentApiLogs(): ApiLogEntry[] {
  return [...recentLogs]
}

export function clearApiLogs(): void {
  recentLogs.splice(0, recentLogs.length)
  emitLog({
    id: crypto.randomUUID(),
    kind: 'http',
    method: 'LOG',
    url: 'client',
    status: null,
    latencyMs: 0,
    timestamp: new Date().toISOString(),
    note: 'Request log cleared',
  })
}

export function publishApiLog(entry: Omit<ApiLogEntry, 'id' | 'timestamp'>): void {
  emitLog({ ...entry, id: crypto.randomUUID(), timestamp: new Date().toISOString() })
}

function emitLog(entry: ApiLogEntry): void {
  recentLogs.unshift(entry)
  if (recentLogs.length > MAX_LOGS) recentLogs.length = MAX_LOGS
  for (const listener of logListeners) listener(entry)
}

function errorKind(status: number): ApiErrorKind {
  if (status === 401) return 'unauthorized'
  if (status === 403) return 'forbidden'
  if (status === 404) return 'not-found'
  if (status === 409) return 'conflict'
  if (status === 422) return 'validation'
  if (status >= 500) return 'unavailable'
  return 'request'
}

export function detailMessage(detail: unknown): string {
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    return detail
      .map((item) => {
        if (!item || typeof item !== 'object') return String(item)
        const error = item as { loc?: unknown[]; msg?: unknown }
        const location = error.loc?.filter((part) => part !== 'body').join('.')
        return `${location ? `${location}: ` : ''}${String(error.msg ?? 'Invalid value')}`
      })
      .join('\n')
  }
  if (detail && typeof detail === 'object') return JSON.stringify(detail, null, 2)
  return 'The request could not be completed.'
}

export class ApiError extends Error {
  readonly kind: ApiErrorKind
  readonly detail: unknown
  readonly status: number

  constructor(status: number, detail: unknown, message?: string) {
    super(message || detailMessage(detail))
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
    this.kind = status === 0 ? 'network' : errorKind(status)
  }
}

interface RequestOptions extends Omit<RequestInit, 'body'> {
  body?: unknown
  rawBody?: string
  idempotencyKey?: string
  auth?: boolean
  logBody?: boolean
  timeoutMs?: number
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const {
    body,
    rawBody,
    idempotencyKey,
    auth = true,
    logBody = true,
    timeoutMs,
    headers: initialHeaders,
    ...init
  } = options
  const headers = new Headers(initialHeaders)
  headers.set('Accept', 'application/json')

  const token = auth ? getStoredAuthToken() : null
  if (token) headers.set('Authorization', `Bearer ${token}`)
  if (idempotencyKey) headers.set('Idempotency-Key', idempotencyKey)

  let requestBody: BodyInit | undefined
  if (rawBody !== undefined) {
    headers.set('Content-Type', 'application/json')
    requestBody = rawBody
  } else if (body !== undefined) {
    headers.set('Content-Type', 'application/json')
    requestBody = JSON.stringify(body)
  }

  const startedAt = performance.now()
  let response: Response
  const requestSignal =
    timeoutMs === undefined
      ? init.signal
      : AbortSignal.timeout(timeoutMs)
  try {
    response = await fetch(apiUrl(path), {
      ...init,
      headers,
      body: requestBody,
      signal: requestSignal,
    })
  } catch (error) {
    publishApiLog({
      kind: 'http',
      method: init.method || 'GET',
      url: path,
      status: 0,
      latencyMs: Math.round(performance.now() - startedAt),
      requestBody: logBody ? rawBody ?? body : undefined,
      idempotencyKey,
      note: error instanceof Error ? error.message : 'Network request failed',
    })
    if (error instanceof DOMException && error.name === 'TimeoutError') {
      throw new ApiError(0, null, 'AI Support timed out. Please try again.')
    }
    throw new ApiError(0, null, 'Could not reach the Tomato Live API.')
  }

  const responseText = await response.text()
  let responseBody: unknown = responseText
  if (responseText) {
    try {
      responseBody = JSON.parse(responseText) as unknown
    } catch {
      responseBody = responseText
    }
  }
  publishApiLog({
    kind: 'http',
    method: init.method || 'GET',
    url: path,
    status: response.status,
    latencyMs: Math.round(performance.now() - startedAt),
    requestBody: logBody ? rawBody ?? body : undefined,
    responseBody: logBody ? responseBody : undefined,
    idempotencyKey,
  })

  if (!response.ok) {
    const detail =
      responseBody && typeof responseBody === 'object' && 'detail' in responseBody
        ? responseBody.detail
        : responseBody
    throw new ApiError(response.status, detail)
  }
  if (response.status === 204 || responseText.length === 0) return undefined as T
  return responseBody as T
}

function newIdempotencyKey(): string {
  if (!globalThis.crypto?.randomUUID) {
    throw new Error('This browser cannot generate a secure UUID for order submission.')
  }
  return crypto.randomUUID()
}

export const api = {
  root: () => request<{ message: string; status: string }>('/'),
  openapi: () => request<Record<string, unknown>>('/openapi.json', { auth: false }),
  health: () => request<HealthResponse>('/health'),
  support: {
    chat: (payload: {
      message: string
      role: SupportRole
      order_id: number | null
      history: Array<{ role: 'user' | 'assistant'; content: string }>
    }) =>
      request<{ reply: string; model: string }>('/support/chat', {
        method: 'POST',
        body: payload,
        logBody: false,
        timeoutMs: 30_000,
      }),
  },
  auth: {
    register: (payload: {
      email: string
      password: string
      full_name: string
      role: RegisterRole
    }) => request<UserResponse>('/auth/register', { method: 'POST', body: payload, auth: false }),
    login: (payload: { email: string; password: string }) =>
      request<LoginResponse>('/auth/login', { method: 'POST', body: payload, auth: false }),
    me: () => request<UserResponse>('/auth/me'),
  },
  restaurants: {
    list: (params: { active_only?: boolean; limit?: number; offset?: number } = {}) => {
      const query = new URLSearchParams()
      if (params.active_only !== undefined) query.set('active_only', String(params.active_only))
      if (params.limit !== undefined) query.set('limit', String(params.limit))
      if (params.offset !== undefined) query.set('offset', String(params.offset))
      const search = query.toString()
      return request<Restaurant[]>(`/restaurants${search ? `?${search}` : ''}`)
    },
    mine: () => request<Restaurant>('/restaurants/me'),
    get: (id: number) => request<Restaurant>(`/restaurants/${id}`),
    create: (payload: RestaurantInput) =>
      request<Restaurant>('/restaurants', { method: 'POST', body: payload }),
    update: (id: number, payload: RestaurantPatch) =>
      request<Restaurant>(`/restaurants/${id}`, { method: 'PATCH', body: payload }),
  },
  orders: {
    create: async (payload: OrderCreateInput) => {
      const idempotencyKey = newIdempotencyKey()
      const order = await request<OrderResponse>('/orders', {
        method: 'POST',
        body: payload,
        idempotencyKey,
      })
      return { order, idempotencyKey }
    },
    get: (id: number | string) => request<OrderResponse>(`/orders/${id}`),
    ready: (id: number | string) =>
      request<OrderResponse>(`/orders/${id}/ready`, { method: 'POST' }),
    updateStatus: (id: number | string, status: OrderStatus, reason?: string) =>
      request<OrderResponse>(`/orders/${id}/status`, {
        method: 'PATCH',
        body: { status, ...(reason ? { reason } : {}) },
      }),
  },
  riders: {
    me: () => request<Rider>('/riders/me'),
    availability: (is_online: boolean, max_active_orders: number) =>
      request<Rider>('/riders/me/availability', {
        method: 'PATCH',
        body: { is_online, max_active_orders },
      }),
    ping: (payload: {
      lat: number
      lng: number
      heading_deg?: number | null
      speed_mps?: number | null
      recorded_at?: string
    }) => request<RiderPingAck>('/riders/me/ping', { method: 'POST', body: payload }),
  },
  offers: {
    accept: (orderId: string | number) =>
      request<OfferDecision>(`/riders/offers/${orderId}/accept`, { method: 'POST' }),
    reject: (orderId: string | number) =>
      request<OfferDecision>(`/riders/offers/${orderId}/reject`, { method: 'POST' }),
  },
  tracking: {
    snapshot: (orderId: string | number) =>
      request<TrackingSnapshot>(`/tracking/orders/${orderId}/snapshot`),
  },
  webhooks: {
    payment: (rawBody: string, signature: string, idempotencyKey: string) =>
      request<{
        status: string
        event_id?: string
        order_id?: string
        dispatch_enqueued?: boolean
      }>('/webhooks/payments', {
        method: 'POST',
        rawBody,
        auth: false,
        headers: { 'X-Signature-256': signature },
        idempotencyKey,
      }),
  },
}
