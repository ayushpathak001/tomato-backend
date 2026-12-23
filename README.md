# 🍅 Tomato Live Backend

> **Async real-time food delivery dispatch, rider geo-tracking, and live order streaming backend** built with FastAPI, PostgreSQL 17, and Redis 7.

Tomato Live is designed to handle high-frequency rider GPS pings (every 5 seconds), atomic order dispatching with strict capacity enforcement, and low-latency live order tracking over **Server-Sent Events (SSE)** and **WebSockets** — without hammering the relational database with GPS write amplification.

---

## ✨ Key Features

- **Async-First API (`FastAPI` + `AsyncSQLAlchemy`)** — Non-blocking I/O across PostgreSQL 17 and Redis 7.
- **Role-Based JWT Auth** — Secure registration, bcrypt password hashing, JWT access tokens, and role guards (`customer`, `restaurant`, `rider`, `admin`).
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
| **Auth & Security** | JWT (`python-jose`, HS256), `passlib[bcrypt]` |
| **Config Management** | Pydantic Settings (`.env`) |
| **Infrastructure** | Docker & Docker Compose |
| **Testing / Simulation** | `httpx` async simulator |

---

## 📂 Project Structure

```text
tomato-backend/
├── app/
│   ├── core/
│   │   ├── config.py          # Pydantic Settings & environment config
│   │   ├── database.py        # Async SQLAlchemy engine & session factory
│   │   ├── redis.py           # Async Redis client management
│   │   └── security.py        # Password hashing, JWT & role guards
│   ├── models/                # SQLAlchemy ORM models (User, Rider, Order, Restaurant)
│   ├── routers/
│   │   ├── auth.py            # /auth/register, /auth/login, /auth/me
│   │   ├── orders.py          # Order lifecycle endpoints
│   │   ├── riders.py          # /riders/me, availability & /riders/me/ping
│   │   └── tracking.py        # Snapshot, SSE stream & WebSocket live tracking
│   ├── schemas/               # Pydantic request/response schemas
│   ├── services/
│   │   └── geo_eta.py         # Haversine ETA, Redis Geo storage & Pub/Sub fan-out
│   ├── workers/
│   │   └── dispatch_worker.py # Async Redis dispatch worker
│   └── main.py                # FastAPI app entry point & router wiring
├── simulator/
│   └── ping_simulator.py      # Multi-rider 5s GPS ping & order simulator
├── docker-compose.yml         # PostgreSQL 17 & Redis 7 services
├── .env.example               # Environment variable template
└── requirements.txt           # Python dependencies
