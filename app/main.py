from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.core.redis import close_redis
from app.routers import auth, offers, orders, restaurants, riders, tracking, webhooks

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


@app.get("/")
async def root():
    return {
        "message": "Welcome to Tomato Live API",
        "status": "running"
    }


@app.get("/health")
async def health():
    return {
        "status": "healthy"
    }


