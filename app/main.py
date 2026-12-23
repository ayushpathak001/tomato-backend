from fastapi import FastAPI

app = FastAPI(
    title="Tomato Live API",
    description="Real-time Food Delivery Backend",
    version="1.0.0"
)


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


