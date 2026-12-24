import asyncio
import json
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import AsyncSessionLocal, get_db
from app.core.redis import get_redis
from app.core.security import decode_access_token, get_current_user
from app.models.order import Order
from app.models.restaurant import Restaurant
from app.models.rider import Rider
from app.models.user import User
from app.schemas.order import OrderStatus
from app.services.geo_eta import (
    TRACKING_CHANNEL_PREFIX,
    estimate_eta_seconds,
    get_latest_rider_ping,
)

router = APIRouter(prefix="/tracking", tags=["tracking"])


async def _authorize_order_view(db: AsyncSession, order: Order, user: User) -> None:
    role_value = getattr(user, "role", "")
    role = str(getattr(role_value, "value", role_value)).strip().lower()
    if role == "admin" or order.customer_id == user.id:
        return
    if role == "rider":
        rider = (await db.execute(select(Rider).where(Rider.user_id == user.id))).scalar_one_or_none()
        if rider and order.rider_id == rider.id:
            return
    if role == "restaurant":
        restaurant = (
            await db.execute(select(Restaurant).where(Restaurant.user_id == user.id))
        ).scalar_one_or_none()
        if restaurant and order.restaurant_id == restaurant.id:
            return
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized")


async def _build_snapshot(db: AsyncSession, order: Order) -> dict:
    rider_ping = None
    dist_km = None
    eta_seconds = None

    if order.rider_id is not None:
        rider_ping = await get_latest_rider_ping(str(order.rider_id))
        if rider_ping is None:
            rider = (await db.execute(select(Rider).where(Rider.id == order.rider_id))).scalar_one_or_none()
            if rider and rider.lat is not None and rider.lng is not None:
                rider_ping = {"lat": rider.lat, "lng": rider.lng, "speed_mps": None}

        if rider_ping:
            if getattr(order.status, "value", order.status) == OrderStatus.PICKED_UP.value:
                target_lat, target_lng = order.dropoff_lat, order.dropoff_lng
            else:
                restaurant = (
                    await db.execute(select(Restaurant).where(Restaurant.id == order.restaurant_id))
                ).scalar_one_or_none()
                target_lat = restaurant.lat if restaurant and restaurant.lat is not None else order.dropoff_lat
                target_lng = restaurant.lng if restaurant and restaurant.lng is not None else order.dropoff_lng

            dist_km, eta_seconds = estimate_eta_seconds(
                rider_lat=rider_ping["lat"],
                rider_lng=rider_ping["lng"],
                target_lat=target_lat,
                target_lng=target_lng,
                order_status=getattr(order.status, "value", str(order.status)),
                speed_mps=rider_ping.get("speed_mps"),
            )

    return {
        "order_id": str(order.id),
        "status": getattr(order.status, "value", str(order.status)),
        "rider_id": str(order.rider_id) if order.rider_id else None,
        "rider_location": (
            {"lat": rider_ping["lat"], "lng": rider_ping["lng"]} if rider_ping else None
        ),
        "distance_km": dist_km,
        "eta_seconds": eta_seconds,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


@router.get("/orders/{order_id}/snapshot")
async def get_tracking_snapshot(
    order_id: UUID | int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    order = (await db.execute(select(Order).where(Order.id == order_id))).scalar_one_or_none()
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
    await _authorize_order_view(db, order, current_user)
    return await _build_snapshot(db, order)


@router.get("/orders/{order_id}/stream")
async def stream_order_sse(
    order_id: UUID | int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> StreamingResponse:
    order = (await db.execute(select(Order).where(Order.id == order_id))).scalar_one_or_none()
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
    await _authorize_order_view(db, order, current_user)

    initial_snapshot = await _build_snapshot(db, order)
    channel = f"{TRACKING_CHANNEL_PREFIX}{order_id}"

    async def event_generator():
        redis_client = await get_redis()
        pubsub = redis_client.pubsub()
        await pubsub.subscribe(channel)
        try:
            yield f"event: snapshot\ndata: {json.dumps(initial_snapshot)}\n\n"
            while True:
                msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=15.0)
                if msg and msg.get("type") == "message":
                    yield f"event: location\ndata: {msg['data']}\n\n"
                else:
                    yield ": keepalive\n\n"
                await asyncio.sleep(0.05)
        finally:
            await pubsub.unsubscribe(channel)
            await pubsub.aclose()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


@router.websocket("/ws/orders/{order_id}")
async def websocket_order_tracking(
    websocket: WebSocket,
    order_id: UUID | int,
    token: str = Query(...),
) -> None:
    try:
        payload = decode_access_token(token)
    except HTTPException:
        await websocket.close(code=4001)
        return
    sub = payload.get("sub")
    if not sub:
        await websocket.close(code=4001)
        return

    async with AsyncSessionLocal() as db:
        try:
            user_id: UUID | int = int(sub)
        except (TypeError, ValueError):
            try:
                user_id = UUID(sub)
            except (TypeError, ValueError):
                user_id = sub
        user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
        order = (await db.execute(select(Order).where(Order.id == order_id))).scalar_one_or_none()
        if user is None or order is None:
            await websocket.close(code=4004)
            return
        if getattr(user, "is_active", True) is False:
            await websocket.close(code=4003)
            return
        try:
            await _authorize_order_view(db, order, user)
        except HTTPException:
            await websocket.close(code=4003)
            return

        snapshot = await _build_snapshot(db, order)

    await websocket.accept()
    await websocket.send_json({"type": "snapshot", "data": snapshot})

    channel = f"{TRACKING_CHANNEL_PREFIX}{order_id}"
    redis_client = await get_redis()
    pubsub = redis_client.pubsub()
    await pubsub.subscribe(channel)

    try:
        while True:
            msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=15.0)
            if msg and msg.get("type") == "message":
                await websocket.send_text(msg["data"])
            else:
                await websocket.send_json({"type": "ping"})
            await asyncio.sleep(0.05)
    except WebSocketDisconnect:
        pass
    finally:
        await pubsub.unsubscribe(channel)
        await pubsub.aclose()
