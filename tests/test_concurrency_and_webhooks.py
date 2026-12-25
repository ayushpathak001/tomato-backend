import asyncio
import hashlib
import hmac
import json
import pytest
from httpx import ASGITransport, AsyncClient

from app.core.security import create_access_token
from app.main import app
from app.models.order import Order, OrderStatus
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
            headers={"Content-Type": "application/json", "X-Signature-256": sig},
        )
        assert ok_resp.status_code == 200
        assert ok_resp.json()["status"] == "processed"

        # 3. Duplicate retry is ignored idempotently
        dup_resp = await client.post(
            "/webhooks/payments",
            content=raw_body,
            headers={"Content-Type": "application/json", "X-Signature-256": sig},
        )
        assert dup_resp.status_code == 200
        assert dup_resp.json()["status"] == "duplicate_ignored"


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
    assert rider.status_code == 200
    assert restaurant.status_code == 200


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
        response = await client.get(
            f"/tracking/orders/{ready_order_id}/snapshot",
            headers=auth_headers_restaurant,
        )

    assert response.status_code == 200
    assert response.json()["order_id"] == ready_order_id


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
