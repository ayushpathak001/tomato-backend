from datetime import datetime, timezone
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from redis.exceptions import RedisError
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.redis import enqueue_dispatch_job, get_redis
from app.core.security import require_roles
from app.models.offer import DeliveryOffer, OfferStatus
from app.models.order import Order
from app.models.rider import Rider
from app.models.user import User
from app.schemas.order import OrderResponse, OrderStatus

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/riders/offers", tags=["rider-offers"])

ACTIVE_ORDER_STATUSES = (
    OrderStatus.ASSIGNED.value,
    OrderStatus.PICKED_UP.value,
)
DISPATCHABLE_STATUSES = (
    OrderStatus.READY_FOR_DISPATCH.value,
    OrderStatus.DISPATCHING.value,
)


def _order_status_value(raw_status: object) -> str:
    return str(getattr(raw_status, "value", raw_status))


class OfferDecisionResponse(BaseModel):
    order_id: str
    status: str
    rider_id: str | None = None
    requeued: bool = False


def _parse_id(raw_id: str, label: str) -> int:
    try:
        parsed_id = int(raw_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid {label} ID format",
        ) from exc
    if parsed_id <= 0 or parsed_id > 2_147_483_647:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"{label.capitalize()} ID must be a valid positive integer",
        )
    return parsed_id


async def _get_rider_for_update(db: AsyncSession, user_id: Any) -> Rider:
    stmt = select(Rider).where(Rider.user_id == user_id).with_for_update()
    rider = (await db.execute(stmt)).scalar_one_or_none()
    if rider is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Rider profile not found",
        )
    return rider


@router.post("/{order_id}/accept", response_model=OfferDecisionResponse)
async def accept_offer(
    order_id: str,
    db: AsyncSession = Depends(get_db),
    redis=Depends(get_redis),
    current_user: User = Depends(require_roles("rider")),
) -> OfferDecisionResponse:
    parsed_order_id = _parse_id(order_id, "order")

    try:
        rider = await _get_rider_for_update(db, current_user.id)

        if getattr(rider, "is_online", True) is False:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Rider must be online to accept offers",
            )

        max_active = int(getattr(rider, "max_active_orders", 2) or 2)
        active_count = (
            await db.execute(
                select(func.count(Order.id)).where(
                    Order.rider_id == rider.id,
                    Order.status.in_(ACTIVE_ORDER_STATUSES),
                )
            )
        ).scalar_one()

        if active_count >= max_active:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Rider has reached maximum active order capacity",
            )

        order = (
            await db.execute(select(Order).where(Order.id == parsed_order_id))
        ).scalar_one_or_none()
        if order is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Order not found",
            )

        # Idempotent if this rider already owns the order
        if order.rider_id == rider.id and _order_status_value(order.status) == OrderStatus.ASSIGNED.value:
            return OfferDecisionResponse(
                order_id=str(order.id),
                status=OrderStatus.ASSIGNED.value,
                rider_id=str(rider.id),
            )

        update_stmt = (
            update(Order)
            .where(
                Order.id == parsed_order_id,
                Order.rider_id.is_(None),
                Order.status.in_(DISPATCHABLE_STATUSES),
            )
            .values(
                rider_id=rider.id,
                status=OrderStatus.ASSIGNED.value,
            )
            .returning(Order.id, Order.status, Order.rider_id)
        )
        assigned_row = (await db.execute(update_stmt)).first()
        if assigned_row is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Offer is no longer available",
            )

        await db.commit()
    except HTTPException:
        await db.rollback()
        raise
    except IntegrityError as exc:
        await db.rollback()
        logger.warning("Integrity conflict accepting offer for order=%s: %s", order_id, exc)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Offer is no longer available",
        ) from exc
    except SQLAlchemyError as exc:
        await db.rollback()
        logger.exception("Failed accepting offer for order=%s user=%s", order_id, current_user.id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable while accepting offer",
        ) from exc

    # Best-effort cleanup of Redis lock/offer keys after DB commit
    try:
        await redis.delete(f"tomato:offer:{order_id}:{rider.id}")
    except RedisError as exc:
        logger.warning("Failed cleaning Redis offer key for order=%s: %s", order_id, exc)

    return OfferDecisionResponse(
        order_id=str(assigned_row.id),
        status=_order_status_value(assigned_row.status),
        rider_id=str(assigned_row.rider_id),
    )


@router.post("/{order_id}/reject", response_model=OfferDecisionResponse)
async def reject_offer(
    order_id: str,
    db: AsyncSession = Depends(get_db),
    redis=Depends(get_redis),
    current_user: User = Depends(require_roles("rider")),
) -> OfferDecisionResponse:
    parsed_order_id = _parse_id(order_id, "order")

    try:
        rider = await _get_rider_for_update(db, current_user.id)
        order = (
            await db.execute(
                select(Order).where(Order.id == parsed_order_id).with_for_update()
            )
        ).scalar_one_or_none()
        if order is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
        if (
            order.rider_id is not None
            or _order_status_value(order.status).lower() not in DISPATCHABLE_STATUSES
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Offer is no longer available",
            )

        offer = (
            await db.execute(
                select(DeliveryOffer)
                .where(
                    DeliveryOffer.order_id == order.id,
                    DeliveryOffer.rider_id == rider.id,
                    DeliveryOffer.status == OfferStatus.PENDING.value,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if offer is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Offer is no longer available",
            )
        offer.status = OfferStatus.REJECTED.value
        offer.responded_at = datetime.now(timezone.utc)
        order.status = OrderStatus.READY_FOR_DISPATCH.value
        await db.commit()
    except HTTPException:
        await db.rollback()
        raise
    except SQLAlchemyError as exc:
        await db.rollback()
        logger.exception("Failed rejecting offer for order=%s user=%s", order_id, current_user.id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable while rejecting offer",
        ) from exc

    # Cooldown so dispatch doesn't immediately re-offer this same order to this rider
    try:
        await redis.set(f"tomato:offer:rejected:{order.id}:{rider.id}", "1", ex=120)
        await redis.delete(f"tomato:offer:{order.id}:{rider.id}")
    except RedisError as exc:
        logger.warning("Failed recording offer rejection in Redis for order=%s: %s", order.id, exc)

    requeued = False
    if order.rider_id is None and _order_status_value(order.status).lower() in DISPATCHABLE_STATUSES:
        try:
            await enqueue_dispatch_job(
                {
                    "order_id": str(order.id),
                    "restaurant_id": str(order.restaurant_id),
                    "dropoff_lat": order.dropoff_lat,
                    "dropoff_lng": order.dropoff_lng,
                    "rejected_by": str(rider.id),
                    "enqueued_at": datetime.now(timezone.utc).isoformat(),
                }
            )
            requeued = True
        except (RedisError, RuntimeError, OSError) as exc:
            logger.error("Failed re-enqueueing dispatch after rejection for order=%s: %s", order.id, exc)

    return OfferDecisionResponse(
        order_id=str(order.id),
        status=_order_status_value(order.status),
        rider_id=str(order.rider_id) if order.rider_id is not None else None,
        requeued=requeued,
    )
