from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import require_roles
from app.models.restaurant import Restaurant
from app.models.user import User
from app.schemas.restaurant import RestaurantCreate, RestaurantResponse

router = APIRouter(prefix="/restaurants", tags=["restaurants"])


@router.post("", response_model=RestaurantResponse, status_code=status.HTTP_201_CREATED)
async def create_my_restaurant(
    payload: RestaurantCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("restaurant", "admin")),
) -> Restaurant:
    existing = (
        await db.execute(select(Restaurant).where(Restaurant.user_id == current_user.id))
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Restaurant profile already exists")

    restaurant = Restaurant(
        user_id=current_user.id,
        name=payload.name,
        lat=payload.lat,
        lng=payload.lng,
        is_active=True,
    )
    db.add(restaurant)
    await db.commit()
    await db.refresh(restaurant)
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
