import asyncio
import json
import logging
import signal

from app.core.database import AsyncSessionLocal
from app.core.redis import DISPATCH_QUEUE_KEY, close_redis, get_redis
from app.services.dispatch import (
    acquire_order_dispatch_lock,
    create_next_delivery_offer,
    expire_stale_offers_and_requeue,
    release_order_dispatch_lock,
)

STOP_EVENT = asyncio.Event()
logger = logging.getLogger(__name__)


def _handle_stop(*_: object) -> None:
    STOP_EVENT.set()


async def process_dispatch_job(raw_job: str) -> None:
    try:
        payload = json.loads(raw_job)
    except json.JSONDecodeError:
        return

    order_id = payload.get("order_id")
    if not order_id:
        return

    lock_token = await acquire_order_dispatch_lock(str(order_id))
    if lock_token is None:
        return

    try:
        async with AsyncSessionLocal() as db:
            offer = await create_next_delivery_offer(db, order_id)
            if offer is None:
                # No rider free right now; brief backoff before re-queueing
                await asyncio.sleep(2)
                redis_client = await get_redis()
                await redis_client.lpush(DISPATCH_QUEUE_KEY, json.dumps({"order_id": str(order_id)}))
    finally:
        await release_order_dispatch_lock(str(order_id), lock_token)


async def ttl_sweeper_loop(interval_seconds: float = 3.0) -> None:
    while not STOP_EVENT.is_set():
        try:
            async with AsyncSessionLocal() as db:
                await expire_stale_offers_and_requeue(db)
        except Exception as exc:
            logger.exception("Dispatch offer sweep failed: %s", exc)
        await asyncio.sleep(interval_seconds)


async def consumer_loop() -> None:
    redis_client = await get_redis()
    while not STOP_EVENT.is_set():
        item = await redis_client.brpop(DISPATCH_QUEUE_KEY, timeout=2)
        if not item:
            continue
        _, raw_job = item
        await process_dispatch_job(raw_job)


async def main() -> None:
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _handle_stop)
        except NotImplementedError:
            pass

    try:
        await asyncio.gather(consumer_loop(), ttl_sweeper_loop())
    finally:
        await close_redis()


if __name__ == "__main__":
    asyncio.run(main())
