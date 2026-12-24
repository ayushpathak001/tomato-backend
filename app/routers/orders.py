from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.redis import enqueue_dispatch_job
from app.core.security import get_current_user, require_roles
from app.models.order import Order
from app.models.restaurant import Restaurant
from app.models.rider import Rider
from app.models.user import User
from app.schemas.order import OrderCreate, OrderResponse, OrderStatus, OrderStatusUpdate

router = APIRouter(prefix="/orders", tags=["orders"])

ALLOWED_TRANSITIONS: dict[OrderStatus, set[OrderStatus]] = {
    OrderStatus.PENDING_PAYMENT: {OrderStatus.CREATED, OrderStatus.CANCELLED},
    OrderStatus.CREATED: {OrderStatus.PREPARING, OrderStatus.READY_FOR_DISPATCH, OrderStatus.CANCELLED},
    OrderStatus.PREPARING: {OrderStatus.READY_FOR_DISPATCH, OrderStatus.CANCELLED},
    OrderStatus.READY_FOR_DISPATCH: {OrderStatus.DISPATCHING, OrderStatus.ASSIGNED, OrderStatus.CANCELLED},
    OrderStatus.DISPATCHING: {OrderStatus.ASSIGNED, OrderStatus.READY_FOR_DISPATCH, OrderStatus.CANCELLED},
    OrderStatus.ASSIGNED: {OrderStatus.PICKED_UP, OrderStatus.CANCELLED},
    OrderStatus.PICKED_UP: {OrderStatus.DELIVERED},
    OrderStatus.DELIVERED: set(),
    OrderStatus.CANCELLED: set(),
}


def _parse_order_status(raw: str) -> OrderStatus:
    value = getattr(raw, "value", raw)
    value = str(value).strip().lower()
    if "." in value:
        value = value.rsplit(".", 1)[-1]
    try:
        return OrderStatus(value)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unknown order status: {raw}",
        ) from exc


async def _get_order_or_404(db: AsyncSession, order_id: UUID | int) -> Order:
    stmt = select(Order).where(Order.id == order_id)
    order = (await db.execute(stmt)).scalar_one_or_none()
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
    return order


async def _assert_order_access(db: AsyncSession, order: Order, user: User) -> None:
    role_value = getattr(user, "role", "")
    role = str(getattr(role_value, "value", role_value)).strip().lower()
    if role == "admin":
        return
    if order.customer_id == user.id:
        return
    if role == "rider":
        rider = (await db.execute(select(Rider).where(Rider.user_id == user.id))).scalar_one_or_none()
        if rider is not None and order.rider_id == rider.id:
            return
    if role == "restaurant":
        restaurant = (
            await db.execute(select(Restaurant).where(Restaurant.owner_id == user.id))
        ).scalar_one_or_none()
        if restaurant is not None and order.restaurant_id == restaurant.id:
            return
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized for this order")


@router.post("", response_model=OrderResponse, status_code=status.HTTP_201_CREATED)
async def create_order(
    payload: OrderCreate,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("customer", "admin")),
) -> Order:
    key = idempotency_key or payload.idempotency_key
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

    order_kwargs = {
        "customer_id": current_user.id,
        "restaurant_id": payload.restaurant_id,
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
    await db.commit()
    await db.refresh(order)
    return order


@router.get("/{order_id}", response_model=OrderResponse)
async def get_order(
    order_id: UUID | int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Order:
    order = await _get_order_or_404(db, order_id)
    await _assert_order_access(db, order, current_user)
    return order


@router.post("/{order_id}/ready", response_model=OrderResponse)
async def mark_order_ready_for_dispatch(
    order_id: UUID | int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("restaurant", "admin")),
) -> Order:
    order = await _get_order_or_404(db, order_id)
    await _assert_order_access(db, order, current_user)

    current_status = _parse_order_status(order.status)
    if current_status in {OrderStatus.READY_FOR_DISPATCH, OrderStatus.DISPATCHING, OrderStatus.ASSIGNED}:
        # Idempotent re-enqueue if still waiting without a rider
        if order.rider_id is None:
            await enqueue_dispatch_job(
                {
                    "order_id": str(order.id),
                    "restaurant_id": str(order.restaurant_id),
                    "dropoff_lat": order.dropoff_lat,
                    "dropoff_lng": order.dropoff_lng,
                    "enqueued_at": datetime.now(timezone.utc).isoformat(),
                }
            )
        return order

    if OrderStatus.READY_FOR_DISPATCH not in ALLOWED_TRANSITIONS[current_status]:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot mark order ready from status '{current_status.value}'",
        )

    order.status = OrderStatus.READY_FOR_DISPATCH.value
    await db.commit()
    await db.refresh(order)

    await enqueue_dispatch_job(
        {
            "order_id": str(order.id),
            "restaurant_id": str(order.restaurant_id),
            "dropoff_lat": order.dropoff_lat,
            "dropoff_lng": order.dropoff_lng,
            "enqueued_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    return order


@router.patch("/{order_id}/status", response_model=OrderResponse)
async def update_order_status(
    order_id: UUID | int,
    payload: OrderStatusUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Order:
    order = await _get_order_or_404(db, order_id)
    await _assert_order_access(db, order, current_user)

    current_status = _parse_order_status(order.status)
    target_status = payload.status

    if target_status != current_status and target_status not in ALLOWED_TRANSITIONS[current_status]:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Invalid transition: {current_status.value} -> {target_status.value}",
        )

    order.status = target_status.value
    await db.commit()
    await db.refresh(order)

    if target_status == OrderStatus.READY_FOR_DISPATCH and order.rider_id is None:
        await enqueue_dispatch_job(
            {
                "order_id": str(order.id),
                "restaurant_id": str(order.restaurant_id),
                "dropoff_lat": order.dropoff_lat,
                "dropoff_lng": order.dropoff_lng,
                "enqueued_at": datetime.now(timezone.utc).isoformat(),
            }
        )

    return order
