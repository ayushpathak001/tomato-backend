import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import require_roles
from app.models.order import Order
from app.models.restaurant import Restaurant
from app.models.rider import Rider
from app.models.user import User
from app.schemas.order import OrderStatus
from app.schemas.rider import (
    RiderAvailabilityUpdate,
    RiderLocationPing,
    RiderPingAck,
    RiderResponse,
    RiderStatus,
)
from app.services.geo_eta import (
    estimate_eta_seconds,
    publish_order_tracking_event,
    store_rider_ping,
)

router = APIRouter(prefix="/riders", tags=["riders"])
logger = logging.getLogger(__name__)

ACTIVE_TRACKED_STATUSES = {
    OrderStatus.READY_FOR_DISPATCH.value,
    OrderStatus.DISPATCHING.value,
    OrderStatus.ASSIGNED.value,
    OrderStatus.PICKED_UP.value,
}


async def _get_rider_for_user(db: AsyncSession, user: User) -> Rider:
    rider = (
        await db.execute(select(Rider).where(Rider.user_id == user.id))
    ).scalar_one_or_none()
    if rider is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Rider profile not found for this user",
        )
    return rider


@router.get("/me", response_model=RiderResponse)
async def get_my_rider_profile(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("rider", "admin")),
) -> Rider:
    return await _get_rider_for_user(db, current_user)


@router.patch("/me/availability", response_model=RiderResponse)
async def update_availability(
    payload: RiderAvailabilityUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("rider", "admin")),
) -> Rider:
    rider = await _get_rider_for_user(db, current_user)
    rider.is_online = payload.is_online
    rider.max_active_orders = payload.max_active_orders
    if hasattr(Rider, "status"):
        if not payload.is_online:
            rider.status = RiderStatus.OFFLINE.value
        elif rider.active_orders >= rider.max_active_orders:
            rider.status = RiderStatus.BUSY.value
        else:
            rider.status = RiderStatus.AVAILABLE.value

    await db.commit()
    await db.refresh(rider)
    return rider


@router.post("/me/ping", response_model=RiderPingAck)
async def ingest_location_ping(
    payload: RiderLocationPing,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("rider", "admin")),
) -> RiderPingAck:
    rider = await _get_rider_for_user(db, current_user)
    now = datetime.now(timezone.utc)

    rider.lat = payload.lat
    rider.lng = payload.lng
    if hasattr(Rider, "last_ping_at"):
        rider.last_ping_at = now
    await db.commit()
    await db.refresh(rider)

    try:
        ping_data = await store_rider_ping(
            rider_id=str(rider.id),
            lat=payload.lat,
            lng=payload.lng,
            heading_deg=payload.heading_deg,
            speed_mps=payload.speed_mps,
            recorded_at=payload.recorded_at or now,
        )
    except RedisError as exc:
        logger.exception("Redis error storing rider ping for rider=%s", rider.id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Location service unavailable",
        ) from exc

    # Fan out to any active orders assigned to this rider
    active_orders = list(
        (
            await db.execute(
                select(Order).where(
                    Order.rider_id == rider.id,
                    Order.status.in_(ACTIVE_TRACKED_STATUSES),
                )
            )
        ).scalars().all()
    )

    for order in active_orders:
        if order.status == OrderStatus.PICKED_UP.value:
            target_lat, target_lng = order.dropoff_lat, order.dropoff_lng
        else:
            restaurant = (
                await db.execute(select(Restaurant).where(Restaurant.id == order.restaurant_id))
            ).scalar_one_or_none()
            target_lat = restaurant.lat if restaurant and restaurant.lat is not None else order.dropoff_lat
            target_lng = restaurant.lng if restaurant and restaurant.lng is not None else order.dropoff_lng

        dist_km, eta_seconds = estimate_eta_seconds(
            rider_lat=payload.lat,
            rider_lng=payload.lng,
            target_lat=target_lat,
            target_lng=target_lng,
            order_status=getattr(order.status, "value", str(order.status)),
            speed_mps=payload.speed_mps,
        )

        try:
            await publish_order_tracking_event(
                str(order.id),
                {
                    "order_id": str(order.id),
                    "status": getattr(order.status, "value", str(order.status)),
                    "rider_id": str(rider.id),
                    "rider_location": {
                        "lat": payload.lat,
                        "lng": payload.lng,
                        "heading_deg": payload.heading_deg,
                        "speed_mps": payload.speed_mps,
                    },
                    "distance_km": dist_km,
                    "eta_seconds": eta_seconds,
                    "updated_at": ping_data["recorded_at"],
                },
            )
        except RedisError as exc:
            logger.exception("Redis error publishing tracking for order=%s", order.id)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Tracking service unavailable",
            ) from exc

    return RiderPingAck(
        rider_id=rider.id,
        accepted=True,
        stored_in_redis=True,
        active_orders=rider.active_orders,
        max_active_orders=rider.max_active_orders,
    )
