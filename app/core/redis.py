import json
from typing import Any

import redis.asyncio as redis

from app.core.config import settings

DISPATCH_QUEUE_KEY = "tomato:dispatch:queue"

_redis_client: redis.Redis | None = None


def get_redis_url() -> str:
    return getattr(settings, "REDIS_URL", "redis://localhost:6379/0")


async def get_redis() -> redis.Redis:
    global _redis_client
    if _redis_client is None:
        _redis_client = redis.from_url(get_redis_url(), decode_responses=True)
    return _redis_client


async def enqueue_dispatch_job(payload: dict[str, Any]) -> None:
    client = await get_redis()
    await client.lpush(DISPATCH_QUEUE_KEY, json.dumps(payload, default=str))


async def close_redis() -> None:
    global _redis_client
    if _redis_client is not None:
        client = _redis_client
        _redis_client = None
        await client.aclose()
