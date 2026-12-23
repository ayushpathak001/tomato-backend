from sqlalchemy import text
from app.core.database import engine


async def test_connection():

    async with engine.connect() as connection:

        result = await connection.execute(
            text("SELECT 1")
        )

        print("Database Connected:", result.scalar())

    await engine.dispose()


if __name__ == "__main__":

    import asyncio
    asyncio.run(test_connection())