import asyncio
import hashlib
import hmac
import json
import os
import pathlib
import sys
import urllib.error
import urllib.request
from uuid import uuid4

import redis.asyncio as redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

DISPATCH_QUEUE_KEY = "tomato:dispatch:queue"


def load_env_value(key: str, default: str | None = None) -> str | None:
    value = os.environ.get(key)
    if value:
        return value
    env_path = pathlib.Path(".env")
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if line.startswith(f"{key}="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return default


def load_env_secret(key: str = "WEBHOOK_SECRET") -> str:
    secret = load_env_value(key)
    if secret:
        return secret
    raise RuntimeError(f"{key} not found in environment or .env")


def request_json(
    method: str,
    url: str,
    body_bytes: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, str]:
    req_headers = {"Content-Type": "application/json"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=body_bytes, method=method, headers=req_headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8")


async def read_webhook_state(
    engine,
    redis_client,
    event_id: str,
    order_id: int,
) -> tuple[int, int, int]:
    async with engine.connect() as connection:
        event_count = await connection.scalar(
            text(
                "SELECT COUNT(*) FROM payment_webhook_events "
                "WHERE provider = :provider AND event_id = :event_id"
            ),
            {"provider": "default", "event_id": event_id},
        )
        payment_count = await connection.scalar(
            text("SELECT COUNT(*) FROM payments WHERE order_id = :order_id"),
            {"order_id": order_id},
        )

    jobs = await redis_client.lrange(DISPATCH_QUEUE_KEY, 0, -1)
    order_jobs = 0
    for job in jobs:
        try:
            if str(json.loads(job).get("order_id")) == str(order_id):
                order_jobs += 1
        except (TypeError, json.JSONDecodeError):
            continue
    return int(event_count or 0), int(payment_count or 0), order_jobs


async def run_smoke_test() -> int:
    base_url = os.environ.get("API_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
    webhook_secret = load_env_secret("WEBHOOK_SECRET").encode("utf-8")
    order_id = int(os.environ.get("TEST_ORDER_ID", "1"))
    rider_token = os.environ.get("RIDER_TOKEN", "")
    restaurant_token = os.environ.get("RESTAURANT_TOKEN", "")
    tracking_token = (
        os.environ.get("TRACKING_TOKEN", "")
        or rider_token
        or restaurant_token
    )

    # 1. Health check
    status, body = request_json("GET", f"{base_url}/health")
    print(f"[health] {status} -> {body}")
    if status != 200:
        return 1

    # 2. Signed payment webhook + replay idempotency check
    event_id = f"evt_round2_{uuid4().hex}"
    payload = {
        "event_id": event_id,
        "event_type": "payment.succeeded",
        "order_id": str(order_id),
        "provider": "default",
        "currency": "INR",
    }
    raw_body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    sig = hmac.new(webhook_secret, raw_body, hashlib.sha256).hexdigest()
    idempotency_key = f"round2-{event_id}"
    sig_headers = {
        "X-Signature-256": sig,
        "Idempotency-Key": idempotency_key,
    }

    database_url = load_env_value("DATABASE_URL")
    if not database_url:
        raise RuntimeError("DATABASE_URL not found in environment or .env")
    engine = create_async_engine(database_url)
    redis_client = redis.from_url(
        load_env_value("REDIS_URL", "redis://localhost:6379/0"),
        decode_responses=True,
    )
    try:
        state_before = await read_webhook_state(engine, redis_client, event_id, order_id)
        status_1, body_1 = request_json(
            "POST", f"{base_url}/webhooks/payments", raw_body, sig_headers
        )
        print(f"[webhook first] {status_1} -> {body_1}")
        if status_1 != 200:
            return 1
        state_after_first = await read_webhook_state(
            engine, redis_client, event_id, order_id
        )
        if state_after_first[0] != state_before[0] + 1:
            print(f"[webhook first] expected one durable event row; got {state_after_first}")
            return 1

        status_2, body_2 = request_json(
            "POST", f"{base_url}/webhooks/payments", raw_body, sig_headers
        )
        print(f"[webhook replay] {status_2} -> {body_2}")
        state_after_replay = await read_webhook_state(
            engine, redis_client, event_id, order_id
        )
        if status_2 != 200 or json.loads(body_2).get("status") != "duplicate_ignored":
            print("[webhook replay] expected an idempotent duplicate response")
            return 1
        if state_after_replay != state_after_first:
            print(
                "[webhook replay] DB rows or dispatch jobs changed: "
                f"{state_after_first} -> {state_after_replay}"
            )
            return 1
    finally:
        await redis_client.aclose()
        await engine.dispose()

    # 3. Optional authenticated flow checks when tokens are supplied
    if restaurant_token:
        st, out = request_json(
            "POST",
            f"{base_url}/orders/{order_id}/ready",
            b"",
            {"Authorization": f"Bearer {restaurant_token}"},
        )
        print(f"[order ready] {st} -> {out}")

    if rider_token:
        r_hdr = {"Authorization": f"Bearer {rider_token}"}
        ping_body = json.dumps(
            {"lat": 17.4485, "lng": 77.6010, "heading": 90.0, "speed_mps": 6.5},
            separators=(",", ":"),
        ).encode("utf-8")
        print("[rider avail]", request_json("PATCH", f"{base_url}/riders/me/availability", b'{"is_available":true}', r_hdr))
        print("[rider ping]", request_json("POST", f"{base_url}/riders/me/ping", ping_body, r_hdr))
        print("[offer accept]", request_json("POST", f"{base_url}/riders/offers/{order_id}/accept", b"", r_hdr))

    # 4. Tracking snapshot check
    snapshot_url = f"{base_url}/tracking/orders/{order_id}/snapshot"
    st_unauth, out_unauth = request_json("GET", snapshot_url)
    print(f"[tracking without token] {st_unauth} -> {out_unauth}")
    if st_unauth != 401:
        return 1

    if tracking_token:
        st_snap, out_snap = request_json(
            "GET",
            snapshot_url,
            headers={"Authorization": f"Bearer {tracking_token}"},
        )
        print(f"[tracking snapshot] {st_snap} -> {out_snap}")
        if st_snap != 200:
            return 1
    else:
        print("[tracking snapshot] skipped: set TRACKING_TOKEN, RIDER_TOKEN, or RESTAURANT_TOKEN")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(run_smoke_test()))
