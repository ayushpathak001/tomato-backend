# 🍅 Tomato Live Backend

> **Async real-time food delivery dispatch, rider geo-tracking, and live order streaming backend** built with FastAPI, PostgreSQL 17, and Redis 7.

Tomato Live is designed to handle high-frequency rider GPS pings (every 5 seconds), atomic order dispatching with strict capacity enforcement, HMAC-verified payment webhooks, and low-latency live order tracking over **Server-Sent Events (SSE)** and **WebSockets** — without hammering the relational database with GPS write amplification.

---

## ✨ Key Features

- **Async-First API (`FastAPI` + `AsyncSQLAlchemy`)** — Non-blocking I/O across PostgreSQL 17 and Redis 7.
- **Role-Based JWT Auth** — Secure registration, bcrypt password hashing, JWT access tokens, and role guards (`customer`, `restaurant`, `rider`, `admin`).
- **Hardened Order Lifecycle** — Explicit state transition guards, `Idempotency-Key` support on `POST /orders`, rollback-safe SQLAlchemy error handling (`409` / `503`), and safe dispatch enqueueing.
- **Atomic Rider Offers & Capacity Control** — `SELECT ... FOR UPDATE` rider locking, `max_active_orders` enforcement, conditional `UPDATE ... WHERE rider_id IS NULL` to prevent double assignment, and rejection cooldown keys (`tomato:offer:rejected:{order_id}:{rider_id}`).
- **HMAC Payment Webhooks & Idempotency** — Raw-body SHA-256 HMAC verification (`X-Signature-256`) with `hmac.compare_digest` plus Redis `SET ... NX EX` deduplication.
- **Dispatch Retry / Outbox Sweep** — Background sweep in `dispatch_worker.py` that re-enqueues stuck `ready_for_dispatch` orders (`rider_id IS NULL`) using Redis lock guards.
- **Redis Geo & Low-Latency Pings** — Stores live rider coordinates in `tomato:geo:riders` (`GEOADD`) and metadata (heading, speed, timestamp) in expiring Redis hashes (`HSET` + TTL) instead of writing every 5s ping to Postgres.
- **Live Order Tracking (SSE + WebSockets)** — Publishes real-time location events over Redis Pub/Sub (`tomato:tracking:order:{order_id}`) with initial snapshot hydration and keepalive heartbeats.
- **ETA Calculation** — Uses Haversine distance with an urban road-factor multiplier (`1.35x`) and pickup buffer to calculate live ETAs dynamically based on order status (`assigned` vs. `picked_up`).
- **Atomic Concurrency Control** — Prevents double rider assignment and enforces `max_active_orders` capacity limits using atomic database/Redis locking patterns.
- **Built-In Load & GPS Simulator** — `simulator/ping_simulator.py` spins up multiple virtual riders moving along realistic routes, sending 5-second pings and creating test orders.

---

## 🏗️ Tech Stack

| Layer | Technology |
| :--- | :--- |
| **API Framework** | FastAPI (Python 3.11+) |
| **Database** | PostgreSQL 17 (`asyncpg` + SQLAlchemy 2.0 Async) |
| **Cache / Geo / PubSub** | Redis 7 (`redis-py` async) |
| **Auth & Security** | JWT (`python-jose`, HS256), `passlib[bcrypt]`, HMAC-SHA256 webhooks |
| **Config Management** | Pydantic Settings (`.env`) |
| **Infrastructure** | Docker & Docker Compose |
| **Testing / Simulation** | `pytest`, `pytest-asyncio`, `httpx` async simulator |

---

## Database setup

After configuring `.env` and starting PostgreSQL/Redis with `docker compose up -d`,
run `python -m app.init_db` to create or upgrade the database schema. Restart the API
and dispatch worker after applying schema changes.

### Environment

Copy `.env.example` to `.env` in the repository root, then replace the placeholder
secrets:

```dotenv
DATABASE_URL=postgresql+asyncpg://tomato_user:tomato_password@localhost:5432/tomato_db
REDIS_URL=redis://localhost:6379/0
JWT_SECRET=replace-with-at-least-32-random-characters
JWT_ALGORITHM=HS256
ACCESS_TOKEN_EXPIRE_MINUTES=1440
WEBHOOK_SECRET=replace-with-a-long-random-webhook-secret
ENABLE_EVAL_ACTORS=true
GROQ_API_KEY=replace-with-your-provider-key
GROQ_MODEL=openai/gpt-oss-120b
```

`DATABASE_URL` and `JWT_SECRET` are required to start the API. `WEBHOOK_SECRET` is
required to process payment webhooks; `REDIS_URL`, `JWT_ALGORITHM`,
`ACCESS_TOKEN_EXPIRE_MINUTES`, and `ENABLE_EVAL_ACTORS` have defaults. `JWT_SECRET`
must contain at least 32 characters. Keep real secrets out of source control.
AI support uses `GROQ_API_KEY` and `GROQ_MODEL` by default. The default model is
`openai/gpt-oss-120b`; configure a supported model ID if you override it. Alternatively, set
`AI_SUPPORT_API_KEY`, `AI_SUPPORT_MODEL`, and `AI_SUPPORT_BASE_URL` to use another
OpenAI-compatible provider. For xAI, use `XAI_API_KEY`, `XAI_BASE_URL=https://api.x.ai/v1`,
and `AI_SUPPORT_MODEL` with a model supported by that provider.

### Run API, worker, and smoke test

In PowerShell, start dependencies and initialize the schema:

```powershell
docker compose up -d
python -m app.init_db
```

Run the API and dispatch worker in separate terminals from the repository root:

```powershell
python -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
python -m app.workers.dispatch_worker
```

The payment webhook accepts `event_id` (3-255 character string), `event_type`
(string), and `order_id` (a positive 32-bit integer encoded as a string). `order_id`
must identify an existing order. Supported `event_type` values are
`payment.succeeded`, `payment.captured`, `captured`, `payment.failed`, `failed`,
`refund.processed`, and `refund.succeeded`. Optional fields are `provider` (string,
defaults to `default`), `amount_cents` (integer), `currency` (defaults to `INR`), and
`provider_payment_id` (string); there is no `status` payload field. Sign the exact
UTF-8 request-body bytes with HMAC-SHA256 using `WEBHOOK_SECRET`; send the lowercase
hex digest in `X-Signature-256` (optionally prefixed with `sha256=`). Send
`Idempotency-Key` for request retries. PostgreSQL persists the unique
`(provider, event_id)` independently of Redis so replay protection survives Redis
restarts.

Set `TEST_ORDER_ID` to an existing order. For the authenticated tracking check, set
`TRACKING_TOKEN`, or let the script fall back to `RIDER_TOKEN` or
`RESTAURANT_TOKEN`. Then run:

```powershell
python scripts/round2_smoke_test.py
```

The smoke test checks service health, signs and replays the same webhook request,
compares persisted event/payment rows and dispatch queue jobs across the replay,
and verifies unauthenticated tracking rejection and the authenticated snapshot when
a token is provided.

The initializer adds application-owned columns idempotently, converts string-backed
enum columns only when every stored value matches the model, and checks mapped columns,
enum types, and integer ID types. It stops with an actionable error rather than
attempting a destructive conversion if an existing database uses incompatible UUID
key columns; migrate that data explicitly before starting the service.

---

## 📂 Project Structure

```text
tomato-backend/
├── app/
│   ├── core/
│   │   ├── config.py                  # Pydantic Settings & environment config
│   │   ├── database.py                # Async SQLAlchemy engine & session factory
│   │   ├── redis.py                   # Async Redis client management & dispatch queue helper
│   │   └── security.py                # Password hashing, JWT & role guards
│   ├── models/                        # SQLAlchemy ORM models (User, Rider, Order, Restaurant)
│   ├── routers/
│   │   ├── auth.py                    # /auth/register, /auth/login, /auth/me
│   │   ├── orders.py                  # Order lifecycle endpoints (/orders, /ready, /status)
│   │   ├── offers.py                  # Rider offer accept/reject & atomic assignment
│   │   ├── riders.py                  # /riders/me, availability & /riders/me/ping
│   │   ├── tracking.py                # Snapshot, SSE stream & WebSocket live tracking
│   │   └── webhooks.py                # POST /webhooks/payments (HMAC + Redis idempotency)
│   ├── schemas/                       # Pydantic request/response schemas & OrderStatus enum
│   ├── services/
│   │   └── geo_eta.py                 # Haversine ETA, Redis Geo storage & Pub/Sub fan-out
│   ├── workers/
│   │   └── dispatch_worker.py         # Async Redis dispatch worker + stuck-order retry sweep
│   ├── init_db.py                     # Schema initialization script
│   ├── test_db.py                     # Database connectivity smoke test
│   └── main.py                        # FastAPI app entry point & router wiring
├── simulator/
│   └── ping_simulator.py              # Multi-rider 5s GPS ping & order simulator
├── tests/
│   ├── conftest.py                    # Async pytest fixtures, FakeRedis & auth token helpers
│   └── test_concurrency_and_webhooks.py # Race, capacity, HMAC/idempotency & transition tests
├── docker-compose.yml                 # PostgreSQL 17 & Redis 7 services
├── .env.example                    # Environment variable template
└── requirements.txt                   # Python dependencies




# Tomato Live Backend — Runbook & Key Execution Points

Quick operational reference for running, testing, and verifying every file in `tomato-backend`.

## Key Execution Rules
- **Always use `venv`:** Activate `.venv` or `venv` before running any Python/Uvicorn/Pytest command.
- **Prefer `python -m` on Windows PowerShell:** Keeps the repository root on `sys.path` so `app` and `tests/conftest.py` import cleanly.
- **Separate concerns across terminals:** Run PostgreSQL/Redis in Docker, API in Terminal 1, dispatch worker in Terminal 2, and GPS/order simulator in Terminal 3.
- **DB-first, Redis-second:** Commit durable PostgreSQL order/offer transitions before Redis enqueueing or key cleanup; never let Redis hiccups return opaque `500`s.
- **Raw bytes for webhooks:** Sign the exact raw request body with HMAC-SHA256 (`X-Signature-256`) and verify idempotency via `event_id` / `Idempotency-Key`.

## File-by-File Run Matrix

| File / Module | Command | Purpose & Key Notes |
| :--- | :--- | :--- |
| `docker-compose.yml` | `docker compose up -d` | Starts PostgreSQL 17 and Redis 7 in the background. |
| `.env.example` | `Copy-Item .env.example .env` | Template for database, Redis, JWT, and payment webhook signing. |
| `app/init_db.py` | `python -m app.init_db` | Creates/upgrades tables; re-run after ORM changes, then restart API and worker. |
| `app/test_db.py` | `python -m pytest -v app/test_db.py` | Smoke-tests PostgreSQL connectivity before running API/concurrency tests. |
| `app/main.py` | `python -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000` | Starts FastAPI, wires `/auth`, `/orders`, `/restaurants`, `/riders`, `/riders/offers`, `/tracking`, and `/webhooks`, plus `/` and `/health`; exposes `/docs`. |
| `app/workers/dispatch_worker.py` | `python -m app.workers.dispatch_worker` | Consumes Redis dispatch queue, respects offer rejection cooldowns, runs periodic stuck-order sweep. |
| `simulator/ping_simulator.py` | `python -m simulator.ping_simulator` | Simulates multi-rider 5s GPS pings and test orders to exercise Redis Geo, ETA, and SSE/WebSockets. |
| `tests/conftest.py` | *(auto-loaded by pytest)* | Supplies `FakeRedis`, JWT auth headers, ID fixtures, and dependency overrides; never run directly. |
| `tests/test_concurrency_and_webhooks.py` | `python -m pytest -v tests/test_concurrency_and_webhooks.py` | Validates double-assignment `409`, `max_active_orders`, HMAC `401`, webhook idempotency, and transitions. |

## Core Redis Keys to Watch
- `tomato:geo:riders` — Live rider `GEOADD` coordinates.
- `tomato:tracking:order:{order_id}` — Pub/Sub channel for SSE and WebSocket streams.
- `tomato:offer:{order_id}:{rider_id}` — Active offer key cleared on accept/reject.
- `tomato:offer:rejected:{order_id}:{rider_id}` — Cooldown TTL preventing immediate re-offers.
- `tomato:webhook:payment:{event_id}` — `SET ... NX EX` deduplication guard for payment retries.
- `tomato:dispatch:sweep:{order_id}` — Short lock guarding the background retry sweep.

## Fast Verification Sequence
```powershell
cd C:\Users\AVADH TECHNO\OneDrive\Documents\GitHub\tomato-backend
.\venv\Scripts\Activate.ps1
docker compose up -d
python -m app.init_db
python -m pytest -v
