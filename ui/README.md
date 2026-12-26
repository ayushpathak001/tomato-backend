# Tomato Live UI

Role-aware React + Vite + TypeScript + Tailwind workspace for the Tomato Live backend.

## Run locally

```powershell
Copy-Item .env.example .env
npm install
npm run dev
```

The default API URL is `http://127.0.0.1:8000`. Override it with
`VITE_API_BASE_URL` in `ui/.env`. The backend must be running and its CORS policy
must allow the Vite origin.

```powershell
npm run build
npm run preview
```

Login/register use the backend directly. JWTs are stored in browser local storage
and attached as `Authorization: Bearer ...` by the typed API client. The header's
token switcher supports testing a second role; an admin account must be provisioned
by an administrator because public admin registration is forbidden.

## Backend endpoint coverage

Every application HTTP operation, the tracking WebSocket, and FastAPI's developer
documentation endpoints are surfaced as an in-app control, request, or direct docs
link. The WebSocket route is listed from router source because FastAPI omits it from
the generated OpenAPI document.

| Backend operation | Auth | UI coverage |
|---|---|---|
| `GET /` | Public | Shell calls the API root and shows the service greeting. |
| `GET /health` | Public | Shell readiness indicator and Ops service readiness panel. |
| `GET /openapi.json` | Public | Ops “Inspect OpenAPI” action reports declared HTTP operation count. |
| `GET /docs`, `GET /redoc` | Public | API docs links in the workspace navigation and Ops console. |
| `GET /docs/oauth2-redirect` | Public | Swagger UI's built-in redirect helper is reached through the `/docs` link. |
| `POST /auth/register` | Public; admin role is rejected | Sign-in screen registration form (customer, restaurant, rider). |
| `POST /auth/login` | Public | Sign-in screen; returned JWT and role are stored. |
| `GET /auth/me` | Bearer | Auth context verifies pasted/saved tokens and displays the returned identity. |
| `POST /restaurants` | Restaurant/admin | Restaurant profile create form. |
| `GET /restaurants` | Bearer | Customer restaurant search/list; supports active, limit, and offset query filters. |
| `GET /restaurants/me` | Restaurant/admin | Restaurant workspace profile load and refresh. |
| `GET /restaurants/{restaurant_id}` | Bearer | Customer restaurant detail/selection action. |
| `PATCH /restaurants/{restaurant_id}` | Restaurant/admin; backend checks owner | Restaurant profile editor. |
| `POST /orders` | Customer/admin | Customer basket submits the backend payload and always generates a UUID `Idempotency-Key`; the key is shown after creation and in the inspector. |
| `GET /orders/{order_id}` | Bearer; backend checks order access | Customer, restaurant, and Ops order-ID lookup and refresh. |
| `POST /orders/{order_id}/ready` | Restaurant/admin; backend checks owner | Restaurant “Mark ready for dispatch” action. |
| `PATCH /orders/{order_id}/status` | Bearer; backend checks role, ownership, and transition | Customer cancellation, restaurant/rider timeline actions, and admin timeline actions. |
| `GET /riders/me` | Rider/admin | Rider profile load and refresh. |
| `PATCH /riders/me/availability` | Rider/admin | Rider shift availability and capacity form. |
| `POST /riders/me/ping` | Rider/admin | Rider single ping and opt-in five-second browser GPS ping. |
| `POST /riders/offers/{order_id}/accept` | Rider | Rider offer accept action; 409 race/capacity errors are explicit. |
| `POST /riders/offers/{order_id}/reject` | Rider | Rider offer reject/re-dispatch action; result and 409 errors are shown. |
| `GET /tracking/orders/{order_id}/snapshot` | Bearer; backend checks order access | Snapshot-first order tracking hydration. |
| `GET /tracking/orders/{order_id}/stream` | Bearer; backend checks order access | Fetch-based SSE with auth header, reconnect/backoff, heartbeat handling, and logged events. |
| `WebSocket /tracking/ws/orders/{order_id}?token=...` | JWT query token; backend checks order access | Selectable WebSocket transport in the live tracking card. |
| `POST /webhooks/payments` | HMAC signature header; no bearer required | Development-only Ops simulator accepts raw JSON, a precomputed signature, and idempotency key. It contains no webhook secret or signing code. |

The API intentionally has no restaurant menu, customer order-history, restaurant
order-list, or rider-offer-list route. Accordingly, the customer enters menu items
manually, order history is a per-browser list of previously viewed/created IDs, and
restaurant/rider workspaces use order IDs supplied by the backend dispatch workflow.
The UI does not fabricate those missing endpoints.

## Backend CORS

The backend allows Vite development origins `http://localhost:5173` and
`http://127.0.0.1:5173`, plus preview origins on port `4173`. It permits
`Authorization`, `Content-Type`, `Idempotency-Key`, and `X-Signature-256` request
headers.

## Security notes

- No payment signing secret or HMAC implementation is present in this frontend.
- The dev-only webhook simulator transmits the pasted raw body and precomputed
  `X-Signature-256` unchanged.
- Tracking hydrates from the authenticated REST snapshot before opening SSE or
  WebSocket delivery.
- JWTs are kept in local storage for this submission/testing UI. Use an
  appropriately hardened session strategy before production deployment.
