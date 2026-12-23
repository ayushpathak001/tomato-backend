import asyncio

from sqlalchemy import inspect
from app.core.database import engine, Base

import app.models


async def init_db():

    print("Registered tables:")
    print(list(Base.metadata.tables.keys()))

    async with engine.begin() as connection:

        await connection.run_sync(
            Base.metadata.create_all
        )

        tables = await connection.run_sync(
            lambda conn: inspect(conn).get_table_names()
        )

        print("Tables actually created:", tables)

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(init_db())