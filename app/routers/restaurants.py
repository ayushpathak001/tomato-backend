import logging

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user, require_roles
from app.models.restaurant import Restaurant
from app.models.user import User
from app.schemas.restaurant import RestaurantCreate, RestaurantResponse, RestaurantUpdate

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/restaurants", tags=["restaurants"])

def _role_name(user: User) -> str:
    raw = getattr(user, "role", "")
    return str(getattr(raw, "value", raw)).strip().lower()


async def _get_restaurant_or_404(db: AsyncSession, restaurant_id: int) -> Restaurant:
    stmt = select(Restaurant).where(Restaurant.id == restaurant_id)
    restaurant = (await db.execute(stmt)).scalar_one_or_none()
    if restaurant is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Restaurant not found")
    return restaurant


def _assert_owner_or_admin(restaurant: Restaurant, user: User) -> None:
    if _role_name(user) == "admin":
        return
    if restaurant.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized for this restaurant")


@router.post("", response_model=RestaurantResponse, status_code=status.HTTP_201_CREATED)
async def create_restaurant(
    payload: RestaurantCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("restaurant", "admin")),
) -> Restaurant:
    existing = (
        await db.execute(select(Restaurant).where(Restaurant.user_id == current_user.id))
    ).scalar_one_or_none()
    if existing is not None and _role_name(current_user) != "admin":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Restaurant profile already exists for this user",
        )

    restaurant = Restaurant(
        user_id=current_user.id,
        name=payload.name.strip(),
        lat=payload.lat,
        lng=payload.lng,
        is_active=payload.is_active,
    )
    db.add(restaurant)
    try:
        await db.commit()
        await db.refresh(restaurant)
    except IntegrityError as exc:
        await db.rollback()
        logger.warning("Restaurant conflict for user=%s: %s", current_user.id, exc)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Could not create restaurant due to a conflict",
        ) from exc
    except SQLAlchemyError as exc:
        await db.rollback()
        logger.exception("Database error creating restaurant for user=%s", current_user.id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable while creating restaurant",
        ) from exc
    return restaurant


@router.get("/me", response_model=RestaurantResponse)
async def get_my_restaurant(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("restaurant", "admin")),
) -> Restaurant:
    restaurant = (
        await db.execute(select(Restaurant).where(Restaurant.user_id == current_user.id))
    ).scalar_one_or_none()
    if restaurant is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Restaurant profile not found")
    return restaurant


@router.get("", response_model=list[RestaurantResponse])
async def list_restaurants(
    active_only: bool = Query(default=True),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    _current_user: User = Depends(get_current_user),
) -> list[Restaurant]:
    stmt = select(Restaurant)
    if active_only:
        stmt = stmt.where(Restaurant.is_active.is_(True))
    stmt = stmt.order_by(Restaurant.id.asc()).limit(limit).offset(offset)
    result = await db.execute(stmt)
    return list(result.scalars().all())


@router.get("/{restaurant_id}", response_model=RestaurantResponse)
async def get_restaurant(
    restaurant_id: int = Path(gt=0, le=2_147_483_647),
    db: AsyncSession = Depends(get_db),
    _current_user: User = Depends(get_current_user),
) -> Restaurant:
    return await _get_restaurant_or_404(db, restaurant_id)


@router.patch("/{restaurant_id}", response_model=RestaurantResponse)
async def update_restaurant(
    payload: RestaurantUpdate,
    restaurant_id: int = Path(gt=0, le=2_147_483_647),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("restaurant", "admin")),
) -> Restaurant:
    restaurant = await _get_restaurant_or_404(db, restaurant_id)
    _assert_owner_or_admin(restaurant, current_user)

    updates = payload.model_dump(exclude_unset=True)
    if "name" in updates and updates["name"] is not None:
        restaurant.name = updates["name"].strip()
    if "lat" in updates and updates["lat"] is not None:
        restaurant.lat = updates["lat"]
    if "lng" in updates and updates["lng"] is not None:
        restaurant.lng = updates["lng"]
    if "is_active" in updates and updates["is_active"] is not None:
        restaurant.is_active = updates["is_active"]

    try:
        await db.commit()
        await db.refresh(restaurant)
    except IntegrityError as exc:
        await db.rollback()
        logger.warning("Integrity conflict updating restaurant=%s: %s", restaurant_id, exc)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Restaurant update conflicts with existing data",
        ) from exc
    except SQLAlchemyError as exc:
        await db.rollback()
        logger.exception("Database error updating restaurant=%s", restaurant_id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable while updating restaurant",
        ) from exc
    return restaurant
