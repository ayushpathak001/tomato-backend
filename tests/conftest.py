from collections.abc import AsyncIterator
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
import pytest_asyncio
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.database import Base, get_db
from app.core.redis import get_redis
from app.core.security import bearer_scheme, create_access_token, decode_access_token, get_current_user
from app.main import app
from app.models.order import Order, OrderStatus
from app.models.restaurant import Restaurant
from app.models.rider import Rider, RiderStatus
from app.models.user import User, UserRole


class FakeRedis:
    def __init__(self) -> None:
        self._store: dict[str, str] = {}

    async def set(self, key: str, value: str, nx: bool = False, ex: int | None = None) -> bool:
        if nx and key in self._store:
            return False
        self._store[key] = value
        return True

    async def delete(self, *keys: str) -> int:
        deleted = 0
        for key in keys:
            if key in self._store:
                del self._store[key]
                deleted += 1
        return deleted

    async def ping(self) -> bool:
        return True


def _bearer(user_id: Any, role: str) -> dict[str, str]:
    token = create_access_token(subject=user_id, role=role, expires_minutes=60)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def fake_redis() -> FakeRedis:
    return FakeRedis()


@pytest.fixture
def rider_a_user() -> SimpleNamespace:
    return SimpleNamespace(id=1, role="rider", is_active=True, email="rider-a@test.local")


@pytest.fixture
def rider_b_user() -> SimpleNamespace:
    return SimpleNamespace(id=2, role="rider", is_active=True, email="rider-b@test.local")


@pytest.fixture
def restaurant_user() -> SimpleNamespace:
    return SimpleNamespace(id=3, role="restaurant", is_active=True, email="rest@test.local")


@pytest.fixture
def auth_headers_rider_a(rider_a_user: SimpleNamespace) -> dict[str, str]:
    return _bearer(rider_a_user.id, "rider")


@pytest.fixture
def auth_headers_rider_b(rider_b_user: SimpleNamespace) -> dict[str, str]:
    return _bearer(rider_b_user.id, "rider")


@pytest.fixture
def auth_headers_restaurant(restaurant_user: SimpleNamespace) -> dict[str, str]:
    return _bearer(restaurant_user.id, "restaurant")


@pytest.fixture
def ready_order_id() -> str:
    return "101"


@pytest.fixture
def second_ready_order_id() -> str:
    return "102"


@pytest.fixture
def pending_payment_order_id() -> str:
    return "103"


@pytest.fixture
def delivered_order_id() -> str:
    return "104"


@pytest_asyncio.fixture(autouse=True)
async def test_session_factory(
    fake_redis: FakeRedis,
    tmp_path,
    rider_a_user: SimpleNamespace,
    rider_b_user: SimpleNamespace,
    restaurant_user: SimpleNamespace,
    ready_order_id: str,
    second_ready_order_id: str,
    pending_payment_order_id: str,
    delivered_order_id: str,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    test_engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
        connect_args={"timeout": 30},
    )
    async with test_engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(
        test_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    users = [
        User(
            id=user_id,
            name=name,
            email=email,
            hashed_password="not-used-in-api-tests",
            role=role,
        )
        for user_id, name, email, role in (
            (rider_a_user.id, "Rider A", rider_a_user.email, UserRole.RIDER),
            (rider_b_user.id, "Rider B", rider_b_user.email, UserRole.RIDER),
            (restaurant_user.id, "Restaurant", restaurant_user.email, UserRole.RESTAURANT),
            (4, "Customer", "customer@test.local", UserRole.CUSTOMER),
        )
    ]
    riders = [
        Rider(
            id=11,
            user_id=rider_a_user.id,
            is_online=True,
            active_orders=0,
            max_active_orders=2,
            status=RiderStatus.AVAILABLE,
        ),
        Rider(
            id=12,
            user_id=rider_b_user.id,
            is_online=True,
            active_orders=0,
            max_active_orders=2,
            status=RiderStatus.AVAILABLE,
        ),
    ]
    orders = [
        Order(
            id=int(order_id),
            customer_id=4,
            restaurant_id=21,
            status=order_status,
            total=Decimal("250.00"),
            delivery_lat=12.9716,
            delivery_lng=77.5946,
        )
        for order_id, order_status in (
            (ready_order_id, OrderStatus.READY_FOR_DISPATCH),
            (second_ready_order_id, OrderStatus.READY_FOR_DISPATCH),
            (pending_payment_order_id, OrderStatus.PENDING_PAYMENT),
            (delivered_order_id, OrderStatus.DELIVERED),
        )
    ]

    async with session_factory() as session:
        session.add_all(
            [
                *users,
                *riders,
                Restaurant(
                    id=21,
                    user_id=restaurant_user.id,
                    name="Test Restaurant",
                    lat=12.9716,
                    lng=77.5946,
                ),
                *orders,
            ]
        )
        await session.commit()

    async def _get_test_db() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    async def _get_test_user(
        credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    ) -> SimpleNamespace:
        if credentials is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Missing bearer token",
            )
        payload = decode_access_token(credentials.credentials)
        return SimpleNamespace(
            id=int(payload["sub"]),
            role=payload["role"],
            is_active=True,
            email=f"user-{payload['sub']}@example.com",
        )

    original_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = _get_test_db
    app.dependency_overrides[get_current_user] = _get_test_user

    async def _get_fake_redis():
        return fake_redis

    app.dependency_overrides[get_redis] = _get_fake_redis
    yield session_factory
    app.dependency_overrides.clear()
    app.dependency_overrides.update(original_overrides)
    await test_engine.dispose()


@pytest.fixture
def override_db_session():
    """Call this inside a test if you want to swap in a mock/test AsyncSession."""
    def _apply(session: Any) -> None:
        async def _get_test_db():
            yield session

        app.dependency_overrides[get_db] = _get_test_db

    yield _apply
    app.dependency_overrides.pop(get_db, None)
