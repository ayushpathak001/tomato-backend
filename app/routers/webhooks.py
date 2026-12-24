from datetime import datetime, timezone
import hashlib
import hmac
import json
import logging
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, Field
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.redis import enqueue_dispatch_job, get_redis
from app.models.order import Order
from app.schemas.order import OrderStatus

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/webhooks", tags=["webhooks"])

IDEMPOTENCY_TTL_SECONDS = 60 * 60 * 24  # 24 hours


class PaymentWebhookPayload(BaseModel):
    event_id: str = Field(..., min_length=3)
    event_type: str = Field(..., min_length=3)
    order_id: str
    amount_cents: int | None = None
    currency: str = "INR"
    provider_payment_id: str | None = None


def _get_webhook_secret() -> str | None:
    for attr in ("PAYMENT_WEBHOOK_SECRET", "payment_webhook_secret", "WEBHOOK_SECRET"):
        val = getattr(settings, attr, None)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _verify_hmac_signature(raw_body: bytes, signature_header: str | None, secret: str) -> bool:
    if not signature_header:
        return False
    provided = signature_header.strip()
    if provided.startswith("sha256="):
        provided = provided.split("=", 1)[1].strip()
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(provided.lower(), expected.lower())


def _parse_order_id(raw_id: str) -> UUID | int:
    try:
        return UUID(raw_id)
    except ValueError:
        pass
    try:
        return int(raw_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid order_id in webhook payload",
        ) from exc


def _normalize_status(raw: object) -> OrderStatus:
    value = str(getattr(raw, "value", raw)).strip().lower()
    if "." in value:
        value = value.rsplit(".", 1)[-1]
    return OrderStatus(value)


@router.post("/payments", status_code=status.HTTP_200_OK)
async def payment_webhook(
    request: Request,
    x_signature_256: str | None = Header(default=None, alias="X-Signature-256"),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: AsyncSession = Depends(get_db),
    redis=Depends(get_redis),
) -> dict[str, Any]:
    raw_body = await request.body()

    secret = _get_webhook_secret()
    if not secret:
        logger.error("PAYMENT_WEBHOOK_SECRET is not configured")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Webhook signature verification is not configured",
        )

    if not _verify_hmac_signature(raw_body, x_signature_256, secret):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid webhook signature",
        )

    try:
        body_json = json.loads(raw_body.decode("utf-8"))
        payload = PaymentWebhookPayload.model_validate(body_json)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid payment webhook payload",
        ) from exc

    dedup_key = f"tomato:webhook:payment:{idempotency_key or payload.event_id}"

    # Atomic idempotency claim so concurrent retries don't double-process
    try:
        claimed = await redis.set(dedup_key, "processing", nx=True, ex=IDEMPOTENCY_TTL_SECONDS)
    except RedisError as exc:
        logger.error("Redis idempotency check failed for event=%s: %s", payload.event_id, exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Idempotency store unavailable",
        ) from exc

    if not claimed:
        return {"status": "duplicate_ignored", "event_id": payload.event_id}

    parsed_order_id = _parse_order_id(payload.order_id)
    event_type = payload.event_type.strip().lower()
    enqueued_dispatch = False

    try:
        order = (
            await db.execute(
                select(Order).where(Order.id == parsed_order_id).with_for_update()
            )
        ).scalar_one_or_none()

        if order is None:
            await db.rollback()
            try:
                await redis.delete(dedup_key)
            except RedisError:
                pass
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Order not found for payment event",
            )

        current_status = _normalize_status(order.status)

        if event_type in {"payment.succeeded", "payment.captured", "captured"}:
            if hasattr(Order, "payment_status"):
                order.payment_status = "paid"
            if hasattr(Order, "provider_payment_id") and payload.provider_payment_id:
                order.provider_payment_id = payload.provider_payment_id

            if current_status == OrderStatus.PENDING_PAYMENT:
                order.status = OrderStatus.CREATED.value

            await db.commit()
            await db.refresh(order)

            # Enqueue only if already in a dispatchable state with no rider assigned
            updated_status = _normalize_status(order.status)
            if updated_status == OrderStatus.READY_FOR_DISPATCH and order.rider_id is None:
                try:
                    await enqueue_dispatch_job(
                        {
                            "order_id": str(order.id),
                            "restaurant_id": str(order.restaurant_id),
                            "dropoff_lat": order.dropoff_lat,
                            "dropoff_lng": order.dropoff_lng,
                            "enqueued_at": datetime.now(timezone.utc).isoformat(),
                        }
                    )
                    enqueued_dispatch = True
                except (RedisError, RuntimeError, OSError) as exc:
                    logger.error("Failed dispatch enqueue from webhook order=%s: %s", order.id, exc)

        elif event_type in {"payment.failed", "failed"}:
            if hasattr(Order, "payment_status"):
                order.payment_status = "failed"
            if current_status == OrderStatus.PENDING_PAYMENT:
                order.status = OrderStatus.CANCELLED.value
            await db.commit()

        elif event_type in {"refund.processed", "refund.succeeded"}:
            if hasattr(Order, "payment_status"):
                order.payment_status = "refunded"
            await db.commit()

        else:
            await db.rollback()

        try:
            await redis.set(dedup_key, "processed", ex=IDEMPOTENCY_TTL_SECONDS)
        except RedisError as exc:
            logger.warning("Failed marking webhook key processed event=%s: %s", payload.event_id, exc)

    except HTTPException:
        raise
    except SQLAlchemyError as exc:
        await db.rollback()
        try:
            await redis.delete(dedup_key)
        except RedisError:
            pass
        logger.exception("DB error processing payment webhook event=%s", payload.event_id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable while processing payment webhook",
        ) from exc

    return {
        "status": "processed",
        "event_id": payload.event_id,
        "order_id": str(parsed_order_id),
        "dispatch_enqueued": enqueued_dispatch,
    }
