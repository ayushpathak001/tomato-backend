import json
from datetime import datetime, timezone
from math import asin, cos, radians, sin, sqrt
from typing import Any

from app.core.redis import get_redis

RIDER_GEO_KEY = "tomato:geo:riders"
RIDER_META_PREFIX = "tomato:rider:meta:"
TRACKING_CHANNEL_PREFIX = "tomato:tracking:order:"
RIDER_META_TTL_SECONDS = 120


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    dlat = radians(lat2 - lat1)
    dlng = radians(lng2 - lng1)
    a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlng / 2) ** 2
    return 2 * r * asin(sqrt(a))


def estimate_eta_seconds(
    rider_lat: float | None,
    rider_lng: float | None,
    target_lat: float,
    target_lng: float,
    order_status: str,
    speed_mps: float | None = None,
) -> tuple[float | None, int | None]:
    if rider_lat is None or rider_lng is None:
        return None, None

    dist_km = haversine_km(rider_lat, rider_lng, target_lat, target_lng)
    # Urban road-factor multiplier (~1.35x straight-line) and conservative city speed
    road_km = dist_km * 1.35
    effective_mps = speed_mps if (speed_mps and speed_mps >= 2.0) else 6.1  # ~22 km/h
    travel_seconds = int((road_km * 1000.0) / effective_mps)

    pickup_buffer = 180 if order_status in {"assigned", "dispatching", "ready_for_dispatch"} else 0
    return round(dist_km, 3), max(15, travel_seconds + pickup_buffer)


async def store_rider_ping(
    rider_id: str,
    lat: float,
    lng: float,
    heading_deg: float | None = None,
    speed_mps: float | None = None,
    recorded_at: datetime | None = None,
) -> dict[str, Any]:
    redis_client = await get_redis()
    ts = (recorded_at or datetime.now(timezone.utc)).astimezone(timezone.utc)

    await redis_client.geoadd(RIDER_GEO_KEY, (lng, lat, rider_id))

    meta = {
        "lat": str(lat),
        "lng": str(lng),
        "heading_deg": "" if heading_deg is None else str(heading_deg),
        "speed_mps": "" if speed_mps is None else str(speed_mps),
        "recorded_at": ts.isoformat(),
    }
    meta_key = f"{RIDER_META_PREFIX}{rider_id}"
    await redis_client.hset(meta_key, mapping=meta)
    await redis_client.expire(meta_key, RIDER_META_TTL_SECONDS)

    return {
        "rider_id": rider_id,
        "lat": lat,
        "lng": lng,
        "heading_deg": heading_deg,
        "speed_mps": speed_mps,
        "recorded_at": ts.isoformat(),
    }


async def get_latest_rider_ping(rider_id: str) -> dict[str, Any] | None:
    redis_client = await get_redis()
    data = await redis_client.hgetall(f"{RIDER_META_PREFIX}{rider_id}")
    if not data or "lat" not in data or "lng" not in data:
        return None
    return {
        "lat": float(data["lat"]),
        "lng": float(data["lng"]),
        "heading_deg": float(data["heading_deg"]) if data.get("heading_deg") else None,
        "speed_mps": float(data["speed_mps"]) if data.get("speed_mps") else None,
        "recorded_at": data.get("recorded_at"),
    }


async def publish_order_tracking_event(order_id: str, event: dict[str, Any]) -> None:
    redis_client = await get_redis()
    await redis_client.publish(
        f"{TRACKING_CHANNEL_PREFIX}{order_id}",
        json.dumps(event, default=str),
    )
