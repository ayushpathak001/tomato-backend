from fastapi import FastAPI
from app.routers import auth, orders

from app.routers import auth, orders, riders, tracking


app = FastAPI(
    title="Tomato Live API",
    description="Real-time Food Delivery Backend",
    version="1.0.0"
)


app.include_router(auth.router)
app.include_router(orders.router)
app.include_router(riders.router)
app.include_router(auth.router)
app.include_router(orders.router)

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


