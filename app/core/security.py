from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from passlib.context import CryptContext
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.models.user import User

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
bearer_scheme = HTTPBearer(auto_error=False)

ALGORITHM = settings.JWT_ALGORITHM


def _get_jwt_secret() -> str:
    for attr in (
        "JWT_SECRET_KEY",
        "jwt_secret_key",
        "JWT_SECRET",
        "jwt_secret",
        "SECRET_KEY",
        "secret_key",
        "APP_SECRET_KEY",
    ):
        value = getattr(settings, attr, None)
        if value:
            return str(value)
    raise RuntimeError(
        "JWT secret not configured in Settings. Add JWT_SECRET_KEY to .env and app/core/config.py."
    )


def _get_expire_minutes(expires_minutes: int | None) -> int:
    if expires_minutes is not None:
        return expires_minutes
    for attr in ("ACCESS_TOKEN_EXPIRE_MINUTES", "access_token_expire_minutes"):
        value = getattr(settings, attr, None)
        if value is not None:
            return int(value)
    return 60 * 24


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return pwd_context.verify(plain_password, hashed_password)


def create_access_token(
    subject: str | UUID | int,
    role: str,
    expires_minutes: int | None = None,
    extra_claims: dict[str, Any] | None = None,
) -> str:
    expire_delta = timedelta(minutes=_get_expire_minutes(expires_minutes))
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": str(subject),
        "role": role.lower(),
        "iat": int(now.timestamp()),
        "exp": now + expire_delta,
    }
    if extra_claims:
        payload.update(extra_claims)

    return jwt.encode(payload, _get_jwt_secret(), algorithm=ALGORITHM)


def decode_access_token(token: str) -> dict[str, Any]:
    try:
        return jwt.decode(token, _get_jwt_secret(), algorithms=[ALGORITHM])
    except JWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


def _coerce_user_id(sub: str, user_model: type[User]) -> UUID | int | str:
    id_col = getattr(user_model, "id", None)
    python_type = getattr(getattr(id_col, "type", None), "python_type", None)
    if python_type is int:
        try:
            return int(sub)
        except ValueError:
            pass
    try:
        return UUID(sub)
    except ValueError:
        return sub


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    payload = decode_access_token(credentials.credentials)
    sub = payload.get("sub")
    if not sub:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token missing subject",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user_id = _coerce_user_id(str(sub), User)
    stmt = select(User).where(User.id == user_id)
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if getattr(user, "is_active", True) is False:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is inactive",
        )

    return user


def require_roles(*allowed_roles: str):
    """Role guard for endpoints: Depends(require_roles("admin", "restaurant"))."""
    allowed = {r.lower() for r in allowed_roles}

    async def _role_checker(current_user: User = Depends(get_current_user)) -> User:
        raw_role = getattr(current_user, "role", "")
        user_role = str(getattr(raw_role, "value", raw_role)).lower()
        if user_role not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Requires one of roles: {sorted(allowed)}",
            )
        return current_user

    return _role_checker
