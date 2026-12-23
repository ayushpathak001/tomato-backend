import asyncio

from sqlalchemy import text, inspect
from app.core.database import engine


async def check_database():

    async with engine.connect() as conn:

        result = await conn.execute(
            text("""
                SELECT
                    current_database(),
                    current_user,
                    current_schema(),
                    inet_server_addr(),
                    inet_server_port()
            """)
        )

        print("\nDATABASE DETAILS:")
        print(result.fetchone())

        inspector = await conn.run_sync(
            lambda sync_conn: inspect(sync_conn).get_table_names()
        )

        print("\nTABLES FOUND:")
        print(inspector)

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(check_database())