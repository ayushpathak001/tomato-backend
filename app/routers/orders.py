from datetime import datetime, timezone
import logging
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, status
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.redis import enqueue_dispatch_job
from app.core.security import get_current_user, require_roles
from app.models.order import Order
from app.models.restaurant import Restaurant
from app.models.rider import Rider
from app.models.user import User
from app.schemas.order import OrderCreate, OrderResponse, OrderStatus, OrderStatusUpdate

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/orders", tags=["orders"])

ALLOWED_TRANSITIONS: dict[OrderStatus, set[OrderStatus]] = {
    OrderStatus.PENDING_PAYMENT: {OrderStatus.CREATED, OrderStatus.CANCELLED},
    OrderStatus.CREATED: {
        OrderStatus.PLACED,
        OrderStatus.PREPARING,
        OrderStatus.READY_FOR_DISPATCH,
        OrderStatus.CANCELLED,
    },
    OrderStatus.PLACED: {OrderStatus.ACCEPTED, OrderStatus.CANCELLED},
    OrderStatus.ACCEPTED: {OrderStatus.PREPARING, OrderStatus.CANCELLED},
    OrderStatus.PREPARING: {OrderStatus.READY_FOR_DISPATCH, OrderStatus.CANCELLED},
    OrderStatus.READY: {OrderStatus.READY_FOR_DISPATCH, OrderStatus.CANCELLED},
    OrderStatus.READY_FOR_DISPATCH: {
        OrderStatus.DISPATCHING,
        OrderStatus.ASSIGNED,
        OrderStatus.CANCELLED,
    },
    OrderStatus.DISPATCHING: {
        OrderStatus.ASSIGNED,
        OrderStatus.READY_FOR_DISPATCH,
        OrderStatus.CANCELLED,
    },
    OrderStatus.ASSIGNED: {OrderStatus.PICKED_UP, OrderStatus.CANCELLED},
    OrderStatus.PICKED_UP: {OrderStatus.DELIVERED},
    OrderStatus.DELIVERED: set(),
    OrderStatus.CANCELLED: set(),
}

ROLE_ALLOWED_TARGETS: dict[str, set[OrderStatus]] = {
    "admin": set(OrderStatus),
    "restaurant": {
        OrderStatus.ACCEPTED,
        OrderStatus.PREPARING,
        OrderStatus.READY,
        OrderStatus.READY_FOR_DISPATCH,
        OrderStatus.CANCELLED,
    },
    "rider": {OrderStatus.PICKED_UP, OrderStatus.DELIVERED},
    "customer": {OrderStatus.CANCELLED},
}


def _role_name(user: User) -> str:
    raw = getattr(user, "role", "")
    return str(getattr(raw, "value", raw)).strip().lower()


def _parse_order_status(raw: object) -> OrderStatus:
    if isinstance(raw, OrderStatus):
        return raw
    value = str(getattr(raw, "value", raw)).strip().lower()
    if "." in value:
        value = value.rsplit(".", 1)[-1]
    try:
        return OrderStatus(value)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unknown order status: {raw}",
        ) from exc


def _parse_order_id(order_id: str) -> int:
    try:
        parsed_id = int(order_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid order ID format",
        ) from exc
    if parsed_id <= 0 or parsed_id > 2_147_483_647:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Order ID must be a valid positive integer",
        )
    return parsed_id


async def _get_order_or_404(
    db: AsyncSession,
    order_id: int,
    *,
    for_update: bool = False,
) -> Order:
    stmt = select(Order).where(Order.id == order_id)
    if for_update:
        stmt = stmt.with_for_update()
    order = (await db.execute(stmt)).scalar_one_or_none()
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
    return order


async def _assert_order_access(db: AsyncSession, order: Order, user: User) -> None:
    role = _role_name(user)
    if role == "admin":
        return
    if order.customer_id == user.id:
        return
    if role == "rider":
        rider = (
            await db.execute(select(Rider).where(Rider.user_id == user.id))
        ).scalar_one_or_none()
        if rider is not None and order.rider_id == rider.id:
            return
    if role == "restaurant" and hasattr(Restaurant, "user_id"):
        restaurant = (
            await db.execute(select(Restaurant).where(Restaurant.user_id == user.id))
        ).scalar_one_or_none()
        if restaurant is not None and order.restaurant_id == restaurant.id:
            return
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized for this order")


async def _safe_enqueue_dispatch(order: Order) -> None:
    payload: dict[str, Any] = {
        "order_id": str(order.id),
        "restaurant_id": str(order.restaurant_id),
        "dropoff_lat": order.dropoff_lat,
        "dropoff_lng": order.dropoff_lng,
        "enqueued_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        await enqueue_dispatch_job(payload)
    except (RedisError, RuntimeError, OSError) as exc:
        logger.error("Failed to enqueue dispatch job for order=%s: %s", order.id, exc)


@router.post("", response_model=OrderResponse, status_code=status.HTTP_201_CREATED)
async def create_order(
    payload: OrderCreate,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("customer", "admin")),
) -> Order:
    key = idempotency_key or getattr(payload, "idempotency_key", None)
    if key and hasattr(Order, "idempotency_key"):
        existing = (
            await db.execute(select(Order).where(Order.idempotency_key == key))
        ).scalar_one_or_none()
        if existing is not None:
            return existing

    restaurant = (
        await db.execute(select(Restaurant).where(Restaurant.id == payload.restaurant_id))
    ).scalar_one_or_none()
    if restaurant is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Restaurant not found")

    total_cents = sum(item.quantity * item.unit_price_cents for item in payload.items)

    order_kwargs: dict[str, Any] = {
        "customer_id": current_user.id,
        "restaurant_id": restaurant.id,
        "status": OrderStatus.CREATED.value,
        "total_cents": total_cents,
        "dropoff_lat": payload.dropoff.lat,
        "dropoff_lng": payload.dropoff.lng,
    }
    if key and hasattr(Order, "idempotency_key"):
        order_kwargs["idempotency_key"] = key
    if hasattr(Order, "items_json"):
        order_kwargs["items_json"] = [item.model_dump() for item in payload.items]

    order = Order(**order_kwargs)
    db.add(order)

    try:
        await db.commit()
        await db.refresh(order)
    except IntegrityError as exc:
        await db.rollback()
        if key and hasattr(Order, "idempotency_key"):
            existing = (
                await db.execute(select(Order).where(Order.idempotency_key == key))
            ).scalar_one_or_none()
            if existing is not None:
                return existing
        logger.warning("Order integrity error for user=%s: %s", current_user.id, exc)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Order could not be created due to a conflict",
        ) from exc
    except SQLAlchemyError as exc:
        await db.rollback()
        logger.exception("Database error creating order for user=%s", current_user.id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable while creating order",
        ) from exc

    return order


@router.get("/{order_id}", response_model=OrderResponse)
async def get_order(
    order_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Order:
    parsed_id = _parse_order_id(order_id)
    order = await _get_order_or_404(db, parsed_id)
    await _assert_order_access(db, order, current_user)
    return order


@router.post("/{order_id}/ready", response_model=OrderResponse)
async def mark_order_ready_for_dispatch(
    order_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("restaurant", "admin")),
) -> Order:
    parsed_id = _parse_order_id(order_id)
    order = await _get_order_or_404(db, parsed_id, for_update=True)
    await _assert_order_access(db, order, current_user)

    current_status = _parse_order_status(order.status)
    if current_status == OrderStatus.READY_FOR_DISPATCH and order.rider_id is None:
        await _safe_enqueue_dispatch(order)
        return order

    if current_status in {OrderStatus.DISPATCHING, OrderStatus.ASSIGNED}:
        return order

    allowed = ALLOWED_TRANSITIONS.get(current_status, set())
    if OrderStatus.READY_FOR_DISPATCH not in allowed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot mark order ready from status '{current_status.value}'",
        )

    order.status = OrderStatus.READY_FOR_DISPATCH.value
    try:
        await db.commit()
        await db.refresh(order)
    except IntegrityError as exc:
        await db.rollback()
        logger.warning("Integrity conflict marking order=%s ready: %s", order.id, exc)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Order update conflicts with the current state",
        ) from exc
    except SQLAlchemyError as exc:
        await db.rollback()
        logger.exception("Failed marking order=%s ready", order.id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable while updating order",
        ) from exc

    await _safe_enqueue_dispatch(order)
    return order


@router.patch("/{order_id}/status", response_model=OrderResponse)
async def update_order_status(
    order_id: str,
    payload: OrderStatusUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Order:
    parsed_id = _parse_order_id(order_id)
    order = await _get_order_or_404(db, parsed_id, for_update=True)
    await _assert_order_access(db, order, current_user)

    current_status = _parse_order_status(order.status)
    target_status = _parse_order_status(payload.status)

    role = _role_name(current_user)
    if target_status != current_status and target_status not in ROLE_ALLOWED_TARGETS.get(role, set()):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Role '{role}' cannot transition order to '{target_status.value}'",
        )

    allowed = ALLOWED_TRANSITIONS.get(current_status, set())
    if target_status != current_status and target_status not in allowed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Invalid transition: {current_status.value} -> {target_status.value}",
        )

    order.status = target_status.value
    try:
        await db.commit()
        await db.refresh(order)
    except IntegrityError as exc:
        await db.rollback()
        logger.warning("Integrity conflict updating order=%s: %s", order.id, exc)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Order update conflicts with the current state",
        ) from exc
    except SQLAlchemyError as exc:
        await db.rollback()
        logger.exception("Failed updating status for order=%s", order.id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable while updating order",
        ) from exc

    if target_status == OrderStatus.READY_FOR_DISPATCH and order.rider_id is None:
        await _safe_enqueue_dispatch(order)

    return order
