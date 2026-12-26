import asyncio
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
import pytest
from httpx import ASGITransport, AsyncClient
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import get_db
from app.core.security import create_access_token
from app.main import app
from app.models.offer import DeliveryOffer, OfferStatus
from app.models.order import Order, OrderStatus
from app.models.payment import Payment, PaymentWebhookEvent
from app.models.rider import Rider


def _sign_hmac(secret: str, body_bytes: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), body_bytes, hashlib.sha256).hexdigest()


@pytest.mark.asyncio
async def test_concurrent_offer_accept_prevents_double_assignment(
    auth_headers_rider_a: dict[str, str],
    auth_headers_rider_b: dict[str, str],
    ready_order_id: str,
) -> None:
    """Only one rider may win an atomic accept race; the other must get 409."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res_a, res_b = await asyncio.gather(
            client.post(
                f"/riders/offers/{ready_order_id}/accept", headers=auth_headers_rider_a
            ),
            client.post(
                f"/riders/offers/{ready_order_id}/accept", headers=auth_headers_rider_b
            ),
        )

    statuses = sorted([res_a.status_code, res_b.status_code])
    assert statuses == [200, 409]

    winner = res_a.json() if res_a.status_code == 200 else res_b.json()
    assert winner["order_id"] == ready_order_id
    assert winner["status"] == "assigned"
    assert winner["rider_id"] is not None


@pytest.mark.asyncio
async def test_rider_capacity_limit_enforced(
    auth_headers_rider_a: dict[str, str],
    second_ready_order_id: str,
    test_session_factory,
) -> None:
    async with test_session_factory() as db:
        rider = await db.get(Rider, 11)
        assert rider is not None
        rider.max_active_orders = 1
        db.add(
            Order(
                id=105,
                customer_id=4,
                restaurant_id=21,
                rider_id=11,
                status=OrderStatus.ASSIGNED,
                total=250,
                delivery_lat=12.9716,
                delivery_lng=77.5946,
            )
        )
        await db.commit()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post(
            f"/riders/offers/{second_ready_order_id}/accept",
            headers=auth_headers_rider_a,
        )

    assert resp.status_code == 409
    assert "capacity" in resp.json()["detail"].lower()


@pytest.mark.asyncio
async def test_payment_webhook_hmac_and_idempotency(
    monkeypatch: pytest.MonkeyPatch,
    pending_payment_order_id: str,
    fake_redis,
    test_session_factory,
) -> None:
    secret = "test-webhook-secret"
    monkeypatch.setattr("app.routers.webhooks._get_webhook_secret", lambda: secret)

    payload = {
        "event_id": "evt_test_1001",
        "event_type": "payment.succeeded",
        "order_id": pending_payment_order_id,
        "amount_cents": 25000,
        "currency": "INR",
        "provider_payment_id": "pay_test_1001",
    }
    raw_body = json.dumps(payload).encode("utf-8")

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Forged signature must be rejected
        bad_resp = await client.post(
            "/webhooks/payments",
            content=raw_body,
            headers={"Content-Type": "application/json", "X-Signature-256": "sha256=deadbeef"},
        )
        assert bad_resp.status_code == 401

        # 2. Valid signature processes once
        sig = _sign_hmac(secret, raw_body)
        ok_resp = await client.post(
            "/webhooks/payments",
            content=raw_body,
            headers={
                "Content-Type": "application/json",
                "X-Signature-256": sig,
                "Idempotency-Key": "test-payment-1001",
            },
        )
        assert ok_resp.status_code == 200
        assert ok_resp.json()["status"] == "processed"

        # 3. Duplicate retry is ignored idempotently
        dup_resp = await client.post(
            "/webhooks/payments",
            content=raw_body,
            headers={
                "Content-Type": "application/json",
                "X-Signature-256": sig,
                "Idempotency-Key": "test-payment-1001",
            },
        )
        assert dup_resp.status_code == 200
        assert dup_resp.json()["status"] == "duplicate_ignored"

        # Durable DB event identity still protects retries after Redis loses its keys.
        fake_redis._store.clear()
        restarted_resp = await client.post(
            "/webhooks/payments",
            content=raw_body,
            headers={
                "Content-Type": "application/json",
                "X-Signature-256": sig,
                "Idempotency-Key": "test-payment-1001-restarted",
            },
        )
        assert restarted_resp.status_code == 200
        assert restarted_resp.json()["status"] == "duplicate_ignored"

    async with test_session_factory() as db:
        events = (
            await db.execute(
                select(PaymentWebhookEvent).where(
                    PaymentWebhookEvent.provider == "default",
                    PaymentWebhookEvent.event_id == "evt_test_1001",
                )
            )
        ).scalars().all()
        payments = (
            await db.execute(
                select(Payment).where(Payment.order_id == int(pending_payment_order_id))
            )
        ).scalars().all()
        assert len(events) == 1
        assert len(payments) == 1
        assert payments[0].status.value == "SUCCEEDED"

@pytest.mark.asyncio
async def test_invalid_order_transition_returns_409(
    auth_headers_restaurant: dict[str, str],
    delivered_order_id: str,
) -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.patch(
            f"/orders/{delivered_order_id}/status",
            json={"status": "ready_for_dispatch"},
            headers=auth_headers_restaurant,
        )
    assert resp.status_code == 409


@pytest.mark.asyncio
async def test_order_access_denied_to_nonowner(
    auth_headers_rider_a: dict[str, str],
    auth_headers_restaurant: dict[str, str],
    ready_order_id: str,
) -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        ownership_response = await client.get(
            f"/orders/{ready_order_id}",
            headers=auth_headers_rider_a,
        )
        role_response = await client.patch(
            f"/orders/{ready_order_id}/status",
            json={"status": "delivered"},
            headers=auth_headers_restaurant,
        )

    assert ownership_response.status_code == 403
    assert role_response.status_code == 403


@pytest.mark.asyncio
async def test_uuid_ids_are_rejected_for_integer_routes(
    auth_headers_rider_a: dict[str, str],
    auth_headers_restaurant: dict[str, str],
) -> None:
    uuid_id = "123e4567-e89b-12d3-a456-426614174000"
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        order = await client.get(
            f"/orders/{uuid_id}",
            headers=auth_headers_restaurant,
        )
        offer = await client.post(
            f"/riders/offers/{uuid_id}/accept",
            headers=auth_headers_rider_a,
        )
        tracking = await client.get(
            f"/tracking/orders/{uuid_id}/snapshot",
            headers=auth_headers_restaurant,
        )
        out_of_range = await client.get(
            "/orders/2147483648",
            headers=auth_headers_restaurant,
        )

    assert order.status_code == 422
    assert offer.status_code == 422
    assert tracking.status_code == 422
    assert out_of_range.status_code == 422


@pytest.mark.asyncio
async def test_static_profile_and_health_routes_are_available(
    auth_headers_rider_a: dict[str, str],
    auth_headers_restaurant: dict[str, str],
) -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        health = await client.get("/health")
        rider = await client.get("/riders/me", headers=auth_headers_rider_a)
        restaurant = await client.get("/restaurants/me", headers=auth_headers_restaurant)

    assert health.status_code == 200
    assert health.json()["database"] == "ok"
    assert health.json()["redis"] == "ok"
    assert rider.status_code == 200
    assert restaurant.status_code == 200


@pytest.mark.asyncio
async def test_health_returns_503_when_either_dependency_is_unavailable(
    fake_redis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        async def unavailable_ping() -> None:
            raise RedisError("unavailable")

        monkeypatch.setattr(fake_redis, "ping", unavailable_ping)
        redis_response = await client.get("/health")
        assert redis_response.status_code == 503

        previous_db_override = app.dependency_overrides[get_db]

        async def unavailable_db():
            raise SQLAlchemyError("unavailable")
            yield

        app.dependency_overrides[get_db] = unavailable_db
        try:
            database_response = await client.get("/health")
        finally:
            app.dependency_overrides[get_db] = previous_db_override

    assert database_response.status_code == 503


@pytest.mark.asyncio
async def test_cors_preflight_allows_ui_auth_and_idempotency_headers() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.options(
            "/orders",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,content-type,idempotency-key",
            },
        )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"
    allowed_headers = response.headers["access-control-allow-headers"].lower()
    assert "authorization" in allowed_headers
    assert "idempotency-key" in allowed_headers


def test_payment_webhook_openapi_documents_raw_payload_contract() -> None:
    operation = app.openapi()["paths"]["/webhooks/payments"]["post"]
    request_schema = operation["requestBody"]["content"]["application/json"]["schema"]

    assert set(request_schema["required"]) >= {"event_id", "event_type", "order_id"}
    assert request_schema["properties"]["event_id"]["type"] == "string"
    assert request_schema["properties"]["order_id"]["type"] == "string"
    amount_schema = request_schema["properties"]["amount_cents"]
    amount_types = {
        variant.get("type")
        for variant in amount_schema.get("anyOf", [amount_schema])
    }
    assert "integer" in amount_types


@pytest.mark.asyncio
async def test_create_order_returns_integer_ids_and_model_properties() -> None:
    headers = {
        "Authorization": "Bearer "
        + create_access_token(subject=4, role="customer", expires_minutes=60)
    }
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        auth = await client.get("/auth/me", headers=headers)
        order = await client.post(
            "/orders",
            headers=headers,
            json={
                "restaurant_id": 21,
                "items": [
                    {
                        "item_id": "meal-1",
                        "name": "Meal",
                        "quantity": 2,
                        "unit_price_cents": 12500,
                    }
                ],
                "dropoff": {"lat": 12.9716, "lng": 77.5946},
            },
        )

    assert auth.status_code == 200
    assert order.status_code == 201
    assert order.json()["id"] > 0
    assert order.json()["customer_id"] == 4
    assert order.json()["total_cents"] == 25000


@pytest.mark.asyncio
async def test_tracking_snapshot_works_for_authorized_restaurant(
    auth_headers_restaurant: dict[str, str],
    ready_order_id: str,
) -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        unauthenticated = await client.get(
            f"/tracking/orders/{ready_order_id}/snapshot"
        )
        response = await client.get(
            f"/tracking/orders/{ready_order_id}/snapshot",
            headers=auth_headers_restaurant,
        )

    assert unauthenticated.status_code == 401
    assert response.status_code == 200
    assert response.json()["order_id"] == ready_order_id


@pytest.mark.asyncio
async def test_rejecting_offer_marks_it_and_requeues_for_another_rider(
    auth_headers_rider_a: dict[str, str],
    ready_order_id: str,
    test_session_factory,
    fake_redis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with test_session_factory() as db:
        db.add(
            DeliveryOffer(
                order_id=int(ready_order_id),
                rider_id=11,
                status=OfferStatus.PENDING,
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=1),
            )
        )
        await db.commit()

    queued_jobs: list[dict] = []

    async def record_dispatch(payload: dict) -> None:
        queued_jobs.append(payload)

    monkeypatch.setattr("app.routers.offers.enqueue_dispatch_job", record_dispatch)
    fake_redis._store[f"tomato:offer:{ready_order_id}:11"] = "active"

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            f"/riders/offers/{ready_order_id}/reject",
            headers=auth_headers_rider_a,
        )

    assert response.status_code == 200
    assert response.json()["requeued"] is True
    assert len(queued_jobs) == 1
    assert f"tomato:offer:{ready_order_id}:11" not in fake_redis._store
    assert fake_redis._store[f"tomato:offer:rejected:{ready_order_id}:11"] == "1"

    async with test_session_factory() as db:
        offer = (
            await db.execute(
                select(DeliveryOffer).where(
                    DeliveryOffer.order_id == int(ready_order_id),
                    DeliveryOffer.rider_id == 11,
                )
            )
        ).scalar_one()
        assert offer.status == OfferStatus.REJECTED
        assert offer.responded_at is not None


@pytest.mark.asyncio
async def test_invalid_webhook_order_id_does_not_claim_idempotency_key(
    fake_redis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "test-webhook-secret"
    monkeypatch.setattr("app.routers.webhooks._get_webhook_secret", lambda: secret)
    payload = {
        "event_id": "evt_invalid_id",
        "event_type": "payment.succeeded",
        "order_id": "123e4567-e89b-12d3-a456-426614174000",
    }
    raw_body = json.dumps(payload).encode("utf-8")

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/webhooks/payments",
            content=raw_body,
            headers={
                "Content-Type": "application/json",
                "X-Signature-256": _sign_hmac(secret, raw_body),
            },
        )

    assert response.status_code == 422
    assert not any(key.startswith("tomato:webhook:payment:") for key in fake_redis._store)
