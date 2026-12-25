# Tomato Live Backend — Architecture

Async real-time food delivery dispatch, payment webhook, and live tracking backend built with **FastAPI**, **PostgreSQL 17**, and **Redis 7**.

## 1. High-Level System Architecture

```text
Clients (Swagger / Web / Mobile / ping_simulator.py)
   │
   ├── REST & SSE (Bearer JWT) ──► FastAPI (app/main.py)
   │                                   │
   │        ┌──────────────────────────┼──────────────────────────┐
   │        ▼                          ▼                          ▼
   │  PostgreSQL 17              Redis 7                   dispatch_worker.py
   │  (Async SQLAlchemy)     (Geo, Queues, Pub/Sub,      (Queue consumer +
   │   - users, restaurants     NX EX locks, TTLs)          retry sweep loop)
   │   - orders, riders                ▲                          │
   │   - row locks (FOR UPDATE)        └─────── enqueue/ack ──────┘
   │
   └── Raw POST + HMAC-SHA256 ──► /webhooks/payments
