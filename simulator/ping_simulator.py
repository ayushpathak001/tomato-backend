import argparse
import asyncio
import json
import math
import random
import sys
from dataclasses import dataclass
from typing import Any

import httpx


@dataclass
class RiderSession:
    index: int
    email: str
    password: str
    token: str
    lat: float
    lng: float
    target_lat: float
    target_lng: float
    speed_mps: float


def _lerp_step(
    lat: float,
    lng: float,
    target_lat: float,
    target_lng: float,
    step_meters: float,
    center_lat: float,
    center_lng: float,
    radius_deg: float,
) -> tuple[float, float, float, float, float, float]:
    dlat = target_lat - lat
    dlng = target_lng - lng
    dist_deg = math.hypot(dlat, dlng)

    # Pick a new random waypoint within radius when close
    if dist_deg < 0.0008:
        angle = random.uniform(0, 2 * math.pi)
        r = random.uniform(0.2, 1.0) * radius_deg
        target_lat = center_lat + r * math.sin(angle)
        target_lng = center_lng + r * math.cos(angle)
        dlat = target_lat - lat
        dlng = target_lng - lng
        dist_deg = max(math.hypot(dlat, dlng), 1e-6)

    step_deg = step_meters / 111_000.0
    ratio = min(1.0, step_deg / dist_deg)
    new_lat = lat + dlat * ratio
    new_lng = lng + dlng * ratio

    heading_deg = (math.degrees(math.atan2(dlng, dlat)) + 360.0) % 360.0
    speed_mps = step_meters / 5.0
    return new_lat, new_lng, target_lat, target_lng, heading_deg, speed_mps  # type: ignore[return-value]


async def _register_or_login(
    client: httpx.AsyncClient,
    email: str,
    password: str,
    full_name: str,
    role: str,
) -> str:
    reg_payload = {
        "email": email,
        "password": password,
        "full_name": full_name,
        "role": role,
    }
    res = await client.post("/auth/register", json=reg_payload)
    if res.status_code not in (200, 201, 409):
        raise RuntimeError(f"Register failed for {email}: {res.status_code} {res.text}")

    login_res = await client.post("/auth/login", json={"email": email, "password": password})
    login_res.raise_for_status()
    return login_res.json()["access_token"]


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _rider_ping_loop(
    client: httpx.AsyncClient,
    rider: RiderSession,
    interval_seconds: float,
    center_lat: float,
    center_lng: float,
    radius_deg: float,
    stop_event: asyncio.Event,
) -> None:
    tick = 0
    while not stop_event.is_set():
        tick += 1
        step_meters = random.uniform(22.0, 42.0)  # ~16-30 km/h
        (
            rider.lat,
            rider.lng,
            rider.target_lat,
            rider.target_lng,
            heading_deg,
            speed_mps,
        ) = _lerp_step(
            rider.lat,
            rider.lng,
            rider.target_lat,
            rider.target_lng,
            step_meters,
            center_lat,
            center_lng,
            radius_deg,
        )

        payload = {
            "lat": round(rider.lat, 6),
            "lng": round(rider.lng, 6),
            "heading_deg": round(heading_deg, 1),
            "speed_mps": round(speed_mps, 2),
        }
        try:
            res = await client.post(
                "/riders/me/ping",
                json=payload,
                headers=_auth_headers(rider.token),
            )
            if res.status_code == 200:
                data = res.json()
                if tick % 3 == 1:
                    print(
                        f"[ping #{tick}] rider={rider.index} "
                        f"({payload['lat']}, {payload['lng']}) "
                        f"active={data.get('active_orders')}/{data.get('max_active_orders')}"
                    )
            else:
                print(
                    f"[ping-err] rider={rider.index} status={res.status_code} {res.text[:160]}",
                    file=sys.stderr,
                )
        except httpx.HTTPError as exc:
            print(f"[ping-net-err] rider={rider.index} {exc}", file=sys.stderr)

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
        except asyncio.TimeoutError:
            continue


async def _order_generator_loop(
    client: httpx.AsyncClient,
    customer_token: str,
    restaurant_token: str,
    restaurant_id: Any,
    order_count: int,
    order_interval_seconds: float,
    center_lat: float,
    center_lng: float,
    radius_deg: float,
    mark_ready: bool,
    stop_event: asyncio.Event,
) -> None:
    created_ids: list[str] = []
    for i in range(order_count):
        if stop_event.is_set():
            break

        angle = random.uniform(0, 2 * math.pi)
        r = random.uniform(0.25, 1.0) * radius_deg
        dropoff_lat = round(center_lat + r * math.sin(angle), 6)
        dropoff_lng = round(center_lng + r * math.cos(angle), 6)

        order_payload = {
            "restaurant_id": restaurant_id,
            "items": [
                {
                    "item_id": "biryani-01",
                    "name": "Hyderabadi Biryani",
                    "quantity": random.randint(1, 2),
                    "unit_price_cents": 29900,
                }
            ],
            "dropoff": {"lat": dropoff_lat, "lng": dropoff_lng},
            "idempotency_key": f"sim-order-{i}-{random.randint(1000, 9999)}",
        }

        try:
            res = await client.post(
                "/orders",
                json=order_payload,
                headers=_auth_headers(customer_token),
            )
            if res.status_code in (200, 201):
                order = res.json()
                order_id = str(order["id"])
                created_ids.append(order_id)
                print(f"[order] created id={order_id} status={order.get('status')}")

                if mark_ready:
                    ready_res = await client.post(
                        f"/orders/{order_id}/ready",
                        headers=_auth_headers(restaurant_token),
                    )
                    print(
                        f"[ready] order={order_id} "
                        f"status={ready_res.status_code} "
                        f"body={ready_res.text[:140]}"
                    )
            else:
                print(f"[order-err] status={res.status_code} {res.text[:180]}", file=sys.stderr)
        except httpx.HTTPError as exc:
            print(f"[order-net-err] {exc}", file=sys.stderr)

        if i < order_count - 1:
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=order_interval_seconds)
            except asyncio.TimeoutError:
                continue

    if created_ids:
        print(f"[summary] created {len(created_ids)} orders: {json.dumps(created_ids)}")


async def run_sim(args: argparse.Namespace) -> None:
    stop_event = asyncio.Event()
    timeout = httpx.Timeout(15.0, connect=10.0)

    async with httpx.AsyncClient(base_url=args.base_url, timeout=timeout) as client:
        # 1. Bootstrap riders
        riders: list[RiderSession] = []
        for idx in range(args.riders):
            email = f"sim.rider{idx}@tomato.local"
            password = args.password
            token = await _register_or_login(
                client, email, password, f"Sim Rider {idx}", "rider"
            )
            angle = random.uniform(0, 2 * math.pi)
            r = random.uniform(0.1, 1.0) * args.radius_deg
            lat = args.center_lat + r * math.sin(angle)
            lng = args.center_lng + r * math.cos(angle)

            # Set online & capacity
            avail_res = await client.patch(
                "/riders/me/availability",
                json={"is_online": True, "max_active_orders": args.max_active_orders},
                headers=_auth_headers(token),
            )
            if avail_res.status_code not in (200, 404):
                print(
                    f"[warn] rider {idx} availability {avail_res.status_code}: {avail_res.text[:120]}"
                )

            riders.append(
                RiderSession(
                    index=idx,
                    email=email,
                    password=password,
                    token=token,
                    lat=lat,
                    lng=lng,
                    target_lat=args.center_lat,
                    target_lng=args.center_lng,
                    speed_mps=6.5,
                )
            )

        print(f"[init] {len(riders)} riders ready at ({args.center_lat}, {args.center_lng})")

        # 2. Optional order creation loop
        tasks: list[asyncio.Task[Any]] = [
            asyncio.create_task(
                _rider_ping_loop(
                    client=client,
                    rider=r,
                    interval_seconds=args.ping_interval,
                    center_lat=args.center_lat,
                    center_lng=args.center_lng,
                    radius_deg=args.radius_deg,
                    stop_event=stop_event,
                )
            )
            for r in riders
        ]

        if args.orders > 0:
            customer_token = await _register_or_login(
                client,
                "sim.customer@tomato.local",
                args.password,
                "Sim Customer",
                "customer",
            )
            restaurant_token = await _register_or_login(
                client,
                "sim.restaurant@tomato.local",
                args.password,
                "Sim Restaurant",
                "restaurant",
            )
            restaurant_payload = {
                "name": "Sim Restaurant",
                "lat": args.center_lat,
                "lng": args.center_lng,
            }
            restaurant_res = await client.post(
                "/restaurants",
                json=restaurant_payload,
                headers=_auth_headers(restaurant_token),
            )
            if restaurant_res.status_code == 201:
                restaurant_id = str(restaurant_res.json()["id"])
            elif restaurant_res.status_code == 409:
                restaurant_me = await client.get(
                    "/restaurants/me",
                    headers=_auth_headers(restaurant_token),
                )
                restaurant_me.raise_for_status()
                restaurant_id = str(restaurant_me.json()["id"])
            else:
                raise RuntimeError(
                    f"Restaurant bootstrap failed: {restaurant_res.status_code} {restaurant_res.text}"
                )
            tasks.append(
                asyncio.create_task(
                    _order_generator_loop(
                        client=client,
                        customer_token=customer_token,
                        restaurant_token=restaurant_token,
                        restaurant_id=restaurant_id,
                        order_count=args.orders,
                        order_interval_seconds=args.order_interval,
                        center_lat=args.center_lat,
                        center_lng=args.center_lng,
                        radius_deg=args.radius_deg,
                        mark_ready=args.mark_ready,
                        stop_event=stop_event,
                    )
                )
            )

        if args.duration > 0:
            await asyncio.sleep(args.duration)
            stop_event.set()
        else:
            try:
                await asyncio.gather(*tasks)
            except asyncio.CancelledError:
                stop_event.set()

        await asyncio.gather(*tasks, return_exceptions=True)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Tomato Live 5s rider ping & order simulator")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--password", default="TestPass123!")
    parser.add_argument("--riders", type=int, default=5)
    parser.add_argument("--max-active-orders", type=int, default=2)
    parser.add_argument("--ping-interval", type=float, default=5.0)
    parser.add_argument("--orders", type=int, default=3)
    parser.add_argument("--order-interval", type=float, default=4.0)
    parser.add_argument("--restaurant-id", default="1")
    parser.add_argument("--mark-ready", action="store_true", default=True)
    parser.add_argument("--no-mark-ready", dest="mark_ready", action="store_false")
    parser.add_argument("--center-lat", type=float, default=12.9716)
    parser.add_argument("--center-lng", type=float, default=77.5946)
    parser.add_argument("--radius-deg", type=float, default=0.035)
    parser.add_argument("--duration", type=float, default=30.0, help="0 = run until Ctrl+C")
    return parser.parse_args()


if __name__ == "__main__":
    try:
        asyncio.run(run_sim(parse_args()))
    except KeyboardInterrupt:
        print("\n[stopped] simulator exited cleanly")
