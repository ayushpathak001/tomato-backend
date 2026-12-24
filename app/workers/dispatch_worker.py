import asyncio
from datetime import datetime, timedelta, timezone
import logging
from typing import Any

from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import AsyncSessionLocal  # adjust to your async session factory name
from app.core.redis import enqueue_dispatch_job, get_redis
from app.models.order import Order
from app.schemas.order import OrderStatus

logger = logging.getLogger(__name__)

SWEEP_INTERVAL_SECONDS = 30
SWEEP_GRACE_SECONDS = 15
SWEEP_BATCH_LIMIT = 50
SWEEP_LOCK_TTL_SECONDS = 60


async def sweep_stuck_dispatch_orders(
    *,
    grace_seconds: int = SWEEP_GRACE_SECONDS,
    batch_limit: int = SWEEP_BATCH_LIMIT,
    lock_ttl_seconds: int = SWEEP_LOCK_TTL_SECONDS,
) -> int:
    """Re-enqueue orders sitting in ready_for_dispatch without a rider."""
    requeued = 0
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=grace_seconds)

    try:
        async with AsyncSessionLocal() as db:
            stmt = select(Order).where(
                Order.status == OrderStatus.READY_FOR_DISPATCH.value,
                Order.rider_id.is_(None),
            )
            if hasattr(Order, "updated_at"):
                stmt = stmt.where(Order.updated_at <= cutoff)
            stmt = stmt.limit(batch_limit)

            orders = (await db.execute(stmt)).scalars().all()
    except SQLAlchemyError as exc:
        logger.error("Dispatch sweep DB query failed: %s", exc)
        return 0

    if not orders:
        return 0

    try:
        redis = await get_redis()
    except (RedisError, RuntimeError, OSError) as exc:
        logger.error("Dispatch sweep could not acquire Redis client: %s", exc)
        return 0

    for order in orders:
        lock_key = f"tomato:dispatch:sweep:{order.id}"
        try:
            claimed = await redis.set(lock_key, "1", nx=True, ex=lock_ttl_seconds)
        except RedisError as exc:
            logger.warning("Dispatch sweep lock failed for order=%s: %s", order.id, exc)
            continue

        if not claimed:
            continue

        payload: dict[str, Any] = {
            "order_id": str(order.id),
            "restaurant_id": str(order.restaurant_id),
            "dropoff_lat": order.dropoff_lat,
            "dropoff_lng": order.dropoff_lng,
            "source": "retry_sweep",
            "enqueued_at": datetime.now(timezone.utc).isoformat(),
        }

        try:
            await enqueue_dispatch_job(payload)
            requeued += 1
        except (RedisError, RuntimeError, OSError) as exc:
            logger.error("Dispatch sweep re-enqueue failed for order=%s: %s", order.id, exc)
            try:
                await redis.delete(lock_key)
            except RedisError:
                pass

    if requeued:
        logger.info("Dispatch retry sweep re-enqueued %d stuck orders", requeued)
    return requeued


async def run_dispatch_sweep_loop(
    stop_event: asyncio.Event,
    interval_seconds: int = SWEEP_INTERVAL_SECONDS,
) -> None:
    """Background loop for dispatch_worker.py with graceful shutdown."""
    while not stop_event.is_set():
        await sweep_stuck_dispatch_orders()
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
        except TimeoutError:
            continue
