from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.security import (
    create_access_token,
    get_current_user,
    hash_password,
    verify_password,
)
from app.models.user import User
from app.models.rider import Rider, RiderStatus
from app.schemas.auth import (
    LoginRequest,
    RegisterRequest,
    TokenResponse,
    UserResponse,
    UserRole,
)

router = APIRouter(prefix="/auth", tags=["auth"])


def _get_stored_password_hash(user: User) -> str | None:
    return getattr(user, "hashed_password", None) or getattr(user, "password_hash", None)


def _normalize_user_role(raw_role: object) -> UserRole:
    if isinstance(raw_role, UserRole):
        return raw_role

    value = getattr(raw_role, "value", raw_role)
    normalized = str(value).strip().lower()
    if "." in normalized:
        normalized = normalized.rsplit(".", 1)[-1]

    try:
        return UserRole(normalized)
    except ValueError:
        return UserRole.CUSTOMER


def _get_expire_minutes() -> int:
    for attr in ("ACCESS_TOKEN_EXPIRE_MINUTES", "access_token_expire_minutes"):
        val = getattr(settings, attr, None)
        if val is not None:
            return int(val)
    return 60 * 24


@router.post("/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def register(
    payload: RegisterRequest,
    db: AsyncSession = Depends(get_db),
) -> User:
    if payload.role == UserRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator accounts must be provisioned by an existing administrator",
        )

    email = payload.email.lower().strip()
    stmt = select(User).where(User.email == email)
    existing = (await db.execute(stmt)).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email is already registered",
        )

    password_hash = hash_password(payload.password)
    user_kwargs: dict[str, object] = {
        "email": email,
        "role": payload.role.value,
    }
    if hasattr(User, "is_active"):
        user_kwargs["is_active"] = True
    if hasattr(User, "name"):
        user_kwargs["name"] = payload.full_name
    elif hasattr(User, "full_name"):
        user_kwargs["full_name"] = payload.full_name
    if hasattr(User, "hashed_password"):
        user_kwargs["hashed_password"] = password_hash
    else:
        user_kwargs["password_hash"] = password_hash

    user = User(**user_kwargs)
    db.add(user)
    await db.flush()

    if payload.role == UserRole.RIDER:
        db.add(Rider(
            user_id=user.id,
            active_orders=0,
            is_online=False,
            max_active_orders=2,
            status=RiderStatus.OFFLINE.value,
        ))

    await db.commit()
    await db.refresh(user)
    return user


@router.post("/login", response_model=TokenResponse)
async def login(
    payload: LoginRequest,
    db: AsyncSession = Depends(get_db),
) -> TokenResponse:
    email = payload.email.lower().strip()
    stmt = select(User).where(User.email == email)
    user = (await db.execute(stmt)).scalar_one_or_none()

    stored_hash = _get_stored_password_hash(user) if user else None
    if user is None or not stored_hash or not verify_password(payload.password, stored_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if getattr(user, "is_active", True) is False:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is inactive",
        )

    expire_minutes = _get_expire_minutes()
    user_role = _normalize_user_role(getattr(user, "role", UserRole.CUSTOMER))
    token = create_access_token(
        subject=user.id,
        role=user_role.value,
        expires_minutes=expire_minutes,
    )

    return TokenResponse(
        access_token=token,
        token_type="bearer",
        expires_in_seconds=expire_minutes * 60,
        role=user_role,
    )


@router.get("/me", response_model=UserResponse)
async def me(current_user: User = Depends(get_current_user)) -> User:
    return current_user
