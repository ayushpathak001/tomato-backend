from contextlib import asynccontextmanager
import logging

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.redis import close_redis, get_redis
from app.routers import auth, offers, orders, restaurants, riders, support, tracking, webhooks

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    yield
    await close_redis()


app = FastAPI(
    title="Tomato Live API",
    description="Real-time Food Delivery Backend",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://tomato-live-dun.vercel.app",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:4173",
        "http://127.0.0.1:4173"
    ],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "Idempotency-Key",
        "X-Signature-256",
    ],
)


@app.exception_handler(SQLAlchemyError)
async def handle_database_error(_, exc: SQLAlchemyError) -> JSONResponse:
    logger.error(
        "Unhandled database error: %s",
        exc,
        exc_info=(type(exc), exc, exc.__traceback__),
    )
    return JSONResponse(
        status_code=503,
        content={"detail": "Database unavailable"},
    )


@app.exception_handler(IntegrityError)
async def handle_integrity_error(_, exc: IntegrityError) -> JSONResponse:
    logger.warning("Database integrity conflict: %s", exc)
    return JSONResponse(
        status_code=409,
        content={"detail": "Request conflicts with existing data"},
    )


@app.exception_handler(RedisError)
async def handle_redis_error(_, exc: RedisError) -> JSONResponse:
    logger.error(
        "Unhandled Redis error: %s",
        exc,
        exc_info=(type(exc), exc, exc.__traceback__),
    )
    return JSONResponse(
        status_code=503,
        content={"detail": "Redis unavailable"},
    )


app.include_router(auth.router)
app.include_router(orders.router)
app.include_router(restaurants.router)
app.include_router(riders.router)
app.include_router(offers.router)
app.include_router(tracking.router)
app.include_router(webhooks.router)
app.include_router(support.router)


@app.get("/")
async def root():
    return {
        "message": "Welcome to Tomato Live API",
        "status": "running"
    }


@app.get("/health")
async def health(db: AsyncSession = Depends(get_db), redis=Depends(get_redis)):
    try:
        await db.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        logger.error("Health check database query failed: %s", exc)
        raise HTTPException(
            status_code=503,
            detail="Database unavailable",
        ) from exc

    try:
        await redis.ping()
    except RedisError as exc:
        logger.error("Health check Redis ping failed: %s", exc)
        raise HTTPException(
            status_code=503,
            detail="Redis unavailable",
        ) from exc

    return {"status": "healthy", "database": "ok", "redis": "ok"}


