import asyncio

from sqlalchemy import inspect
from app.core.database import engine, Base
from app.db_migrations import (
    normalize_enum_types,
    normalize_enum_columns,
    upgrade_existing_schema,
    validate_postgresql_id_types,
    validate_postgresql_schema,
)

import app.models


async def init_db():
    try:
        print("Registered tables:")
        print(list(Base.metadata.tables.keys()))

        if engine.dialect.name == "postgresql":
            async with engine.begin() as connection:
                await normalize_enum_types(connection)
                await validate_postgresql_id_types(connection)

        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        if engine.dialect.name == "postgresql":
            async with engine.begin() as connection:
                await upgrade_existing_schema(connection)
                await normalize_enum_columns(connection)
                await validate_postgresql_schema(connection, Base.metadata)

        async with engine.connect() as connection:
            tables = await connection.run_sync(
                lambda conn: inspect(conn).get_table_names()
            )

            print("Tables actually created:", tables)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(init_db())