from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.core.redis import close_redis
from app.routers import auth, offers, orders, restaurants, riders, tracking, webhooks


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


app.include_router(auth.router)
app.include_router(orders.router)
app.include_router(riders.router)
app.include_router(tracking.router)
app.include_router(restaurants.router)
app.include_router(offers.router)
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


