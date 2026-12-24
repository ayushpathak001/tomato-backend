from datetime import datetime, timedelta, timezone
from math import asin, cos, radians, sin, sqrt
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import and_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis import DISPATCH_QUEUE_KEY, enqueue_dispatch_job, get_redis
from app.models.offer import DeliveryOffer
from app.models.order import Order
from app.models.rider import Rider
from app.models.restaurant import Restaurant
from app.schemas.offer import OfferStatus
from app.schemas.order import OrderStatus

DISPATCH_LOCK_TTL_SECONDS = 30
DEFAULT_OFFER_TTL_SECONDS = 20
RIDER_GEO_KEY = "tomato:geo:riders"


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    dlat = radians(lat2 - lat1)
    dlng = radians(lng2 - lng1)
    a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlng / 2) ** 2
    return 2 * r * asin(sqrt(a))


async def acquire_order_dispatch_lock(order_id: str, ttl: int = DISPATCH_LOCK_TTL_SECONDS) -> str | None:
    redis_client = await get_redis()
    lock_key = f"tomato:lock:order:{order_id}"
    token = str(uuid4())
    acquired = await redis_client.set(lock_key, token, nx=True, ex=ttl)
    return token if acquired else None


async def release_order_dispatch_lock(order_id: str, token: str) -> None:
    redis_client = await get_redis()
    lock_key = f"tomato:lock:order:{order_id}"
    await redis_client.eval(
        "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end",
        1,
        lock_key,
        token,
    )


async def find_candidate_riders(
    db: AsyncSession,
    pickup_lat: float,
    pickup_lng: float,
    limit: int = 5,
) -> list[tuple[Rider, float]]:
    redis_client = await get_redis()
    candidate_ids: list[str] = []

    try:
        nearby = await redis_client.geosearch(
            RIDER_GEO_KEY,
            longitude=pickup_lng,
            latitude=pickup_lat,
            radius=8.0,
            unit="km",
            count=limit * 3,
            sort="ASC",
        )
        candidate_ids = [str(item) for item in nearby]
    except Exception:
        candidate_ids = []

    stmt = select(Rider).    where(
        and_(
            Rider.is_online.is_(True),
            Rider.active_orders < Rider.max_active_orders,
        )
    )
    riders = list((await db.execute(stmt)).scalars().all())
    if not riders:
        return []

    rank_map = {rider_id: idx for idx, rider_id in enumerate(candidate_ids)}
    scored: list[tuple[Rider, float, int]] = []
    for rider in riders:
        if rider.lat is None or rider.lng is None:
            continue
        dist = haversine_km(pickup_lat, pickup_lng, rider.lat, rider.lng)
        geo_rank = rank_map.get(str(rider.id), 10_000)
        scored.append((rider, dist, geo_rank))

    scored.sort(key=lambda item: (item[2], item[1]))
    return [(r, d) for r, d, _ in scored[:limit]]


async def create_next_delivery_offer(
    db: AsyncSession,
    order_id: UUID | str,
    ttl_seconds: int = DEFAULT_OFFER_TTL_SECONDS,
) -> DeliveryOffer | None:
    async with db.begin():
        order = (
            await db.execute(
                select(Order).where(Order.id == order_id).with_for_update()
            )
        ).scalar_one_or_none()
        if order is None or order.rider_id is not None:
            return None
        status_value = getattr(order.status, "value", order.status)
        if str(status_value).lower() in {OrderStatus.DELIVERED.value, OrderStatus.CANCELLED.value}:
            return None

        restaurant = (
            await db.execute(select(Restaurant).where(Restaurant.id == order.restaurant_id))
        ).scalar_one_or_none()
        if restaurant is None or restaurant.lat is None or restaurant.lng is None:
            return None

        existing_offers = list(
            (
                await db.execute(
                    select(DeliveryOffer).where(DeliveryOffer.order_id == order.id)
                )
            ).scalars().all()
        )
        excluded_rider_ids = {
            str(o.rider_id)
            for o in existing_offers
            if getattr(o.status, "value", o.status) in {OfferStatus.PENDING.value, OfferStatus.REJECTED.value}
        }

        candidates = await find_candidate_riders(db, restaurant.lat, restaurant.lng, limit=8)
        chosen = next(
            ((r, d) for r, d in candidates if str(r.id) not in excluded_rider_ids),
            None,
        )
        if chosen is None:
            return None

        rider, distance_km = chosen
        now = datetime.now(timezone.utc)
        expires_at = now + timedelta(seconds=ttl_seconds)

        offer = DeliveryOffer(
            order_id=order.id,
            rider_id=rider.id,
            status=OfferStatus.PENDING.value,
            distance_km=round(distance_km, 3),
            expires_at=expires_at,
        )
        db.add(offer)

        order.status = OrderStatus.DISPATCHING.value
        await db.flush()
        await db.refresh(offer)

    redis_client = await get_redis()
    await redis_client.set(f"tomato:offer:ttl:{offer.id}", "1", ex=ttl_seconds)
    return offer


async def accept_delivery_offer(
    db: AsyncSession,
    offer_id: UUID | str,
    rider_id: UUID | str,
) -> dict[str, Any]:
    """Atomic assignment: prevents double assignment & enforces rider capacity."""
    now = datetime.now(timezone.utc)

    async with db.begin():
        offer = (
            await db.execute(
                select(DeliveryOffer)
                .where(DeliveryOffer.id == offer_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if offer is None:
            return {"ok": False, "reason": "offer_not_found"}
        if str(offer.rider_id) != str(rider_id):
            return {"ok": False, "reason": "wrong_rider"}
        offer_status = getattr(offer.status, "value", offer.status)
        if str(offer_status).lower() != OfferStatus.PENDING.value:
            return {"ok": False, "reason": "offer_not_pending"}
        if _as_utc(offer.expires_at) <= now:
            offer.status = OfferStatus.EXPIRED.value
            offer.responded_at = now
            return {"ok": False, "reason": "offer_expired"}

        # 1. Atomically claim unassigned order
        order_stmt = (
            update(Order)
            .where(
                and_(
                    Order.id == offer.order_id,
                    Order.rider_id.is_(None),
                    Order.status.in_(
                        [OrderStatus.READY_FOR_DISPATCH.value, OrderStatus.DISPATCHING.value]
                    ),
                )
            )
            .values(rider_id=offer.rider_id, status=OrderStatus.ASSIGNED.value)
            .returning(Order.id)
        )
        claimed_order_id = (await db.execute(order_stmt)).scalar_one_or_none()
        if claimed_order_id is None:
            offer.status = OfferStatus.CANCELLED.value
            offer.responded_at = now
            return {"ok": False, "reason": "order_already_assigned"}

        # 2. Atomically increment rider active load only if under capacity
        rider_stmt = (
            update(Rider)
            .where(
                and_(
                    Rider.id == offer.rider_id,
                    Rider.is_online.is_(True),
                    Rider.active_orders < Rider.max_active_orders,
                )
            )
            .values(active_orders=Rider.active_orders + 1)
            .returning(Rider.id)
        )
        claimed_rider_id = (await db.execute(rider_stmt)).scalar_one_or_none()
        if claimed_rider_id is None:
            # Roll back assignment via exception so order stays unassigned
            raise RuntimeError("rider_capacity_exceeded")

        # 3. Mark winning offer accepted & cancel sibling pending offers
        offer.status = OfferStatus.ACCEPTED.value
        offer.responded_at = now

        sibling_stmt = (
            update(DeliveryOffer)
            .where(
                and_(
                    DeliveryOffer.order_id == offer.order_id,
                    DeliveryOffer.id != offer.id,
                    DeliveryOffer.status == OfferStatus.PENDING.value,
                )
            )
            .values(status=OfferStatus.CANCELLED.value, responded_at=now)
        )
        await db.execute(sibling_stmt)

    return {"ok": True, "order_id": str(offer.order_id), "rider_id": str(offer.rider_id)}


async def reject_delivery_offer(
    db: AsyncSession,
    offer_id: UUID | str,
    rider_id: UUID | str,
    reason: str | None = None,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)

    async with db.begin():
        offer = (
            await db.execute(
                select(DeliveryOffer)
                .where(DeliveryOffer.id == offer_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if offer is None:
            return {"ok": False, "reason": "offer_not_found"}
        if str(offer.rider_id) != str(rider_id):
            return {"ok": False, "reason": "wrong_rider"}

        offer_status = getattr(offer.status, "value", offer.status)
        if str(offer_status).lower() != OfferStatus.PENDING.value:
            return {"ok": False, "reason": "offer_not_pending"}

        offer.status = OfferStatus.REJECTED.value
        offer.responded_at = now

    return {"ok": True, "order_id": str(offer.order_id), "rider_id": str(offer.rider_id)}


async def expire_stale_offers_and_requeue(db: AsyncSession, batch_size: int = 50) -> int:
    now = datetime.now(timezone.utc)
    stmt = (
        select(DeliveryOffer)
        .where(
            DeliveryOffer.status == OfferStatus.PENDING.value
        )
        .limit(batch_size)
    )
    pending_offers = list((await db.execute(stmt)).scalars().all())
    expired_offers = [
        offer for offer in pending_offers
        if _as_utc(offer.expires_at) <= now
    ]
    if not expired_offers:
        return 0

    requeued_orders: set[str] = set()
    for offer in expired_offers:
        offer.status = OfferStatus.EXPIRED.value
        offer.responded_at = now
        requeued_orders.add(str(offer.order_id))

    await db.commit()

    for order_id in requeued_orders:
        order = (await db.execute(select(Order).where(Order.id == order_id))).scalar_one_or_none()
        if order is not None and order.rider_id is None:
            order.status = OrderStatus.READY_FOR_DISPATCH.value
            await db.commit()
            await enqueue_dispatch_job({"order_id": order_id})

    return len(expired_offers)
