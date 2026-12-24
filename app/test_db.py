import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import engine


@pytest.mark.asyncio
async def test_connection():
    try:
        async with engine.connect() as connection:
            result = await connection.execute(text("SELECT 1"))
            assert result.scalar() == 1
    except (SQLAlchemyError, OSError) as exc:
        pytest.skip(f"Database unavailable: {exc}")
    finally:
        await engine.dispose()


if __name__ == "__main__":

    import asyncio
    asyncio.run(test_connection())