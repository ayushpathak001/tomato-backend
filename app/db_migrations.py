from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.models.offer import OfferStatus
from app.models.order import OrderStatus
from app.models.user import UserRole


ENUM_VALUES = {
    "userrole": {role.value for role in UserRole},
    "orderstatus": {status.value for status in OrderStatus},
    "offerstatus": {status.value for status in OfferStatus},
}


async def _existing_enums(connection: AsyncConnection) -> set[str]:
    result = await connection.execute(
        text("SELECT typname FROM pg_type WHERE typtype = 'e'")
    )
    return {row[0] for row in result}


async def normalize_enum_types(connection: AsyncConnection) -> None:
    existing_enums = await _existing_enums(connection)

    for enum_name, expected_values in ENUM_VALUES.items():
        if enum_name not in existing_enums:
            continue

        result = await connection.execute(
            text(
                "SELECT e.enumlabel FROM pg_type t "
                "JOIN pg_enum e ON t.oid = e.enumtypid "
                "WHERE t.typname = :enum_name"
            ),
            {"enum_name": enum_name},
        )
        values = {row[0] for row in result}

        for old_value in sorted(values):
            new_value = old_value.lower()
            if old_value != new_value and new_value in expected_values and new_value not in values:
                await connection.execute(
                    text(f'ALTER TYPE "{enum_name}" RENAME VALUE \'{old_value}\' TO \'{new_value}\'')
                )
                values.remove(old_value)
                values.add(new_value)

        for missing_value in sorted(expected_values - values):
            await connection.execute(
                text(f'ALTER TYPE "{enum_name}" ADD VALUE \'{missing_value}\'')
            )


async def upgrade_existing_schema(connection: AsyncConnection) -> None:
    def get_column_names(sync_connection, table_name: str) -> set[str]:
        inspector = inspect(sync_connection)
        if not inspector.has_table(table_name):
            return set()
        return {column["name"] for column in inspector.get_columns(table_name)}

    columns = {
        table: await connection.run_sync(
            lambda sync_connection, name=table: get_column_names(sync_connection, name)
        )
        for table in ("users", "riders", "orders", "delivery_offers")
    }

    statements = (
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT now()",
        "DO $$ BEGIN CREATE TYPE riderstatus AS ENUM ('offline', 'available', 'busy'); "
        "EXCEPTION WHEN duplicate_object THEN NULL; END $$",
        "ALTER TABLE riders ADD COLUMN IF NOT EXISTS is_online BOOLEAN NOT NULL DEFAULT TRUE",
        "ALTER TABLE riders ADD COLUMN IF NOT EXISTS max_active_orders INTEGER NOT NULL DEFAULT 2",
        "ALTER TABLE riders ADD COLUMN IF NOT EXISTS lat DOUBLE PRECISION",
        "ALTER TABLE riders ADD COLUMN IF NOT EXISTS lng DOUBLE PRECISION",
        "ALTER TABLE riders ADD COLUMN IF NOT EXISTS last_ping_at TIMESTAMPTZ",
        "ALTER TABLE riders ADD COLUMN IF NOT EXISTS status riderstatus NOT NULL DEFAULT 'offline'",
        "ALTER TABLE orders ADD COLUMN IF NOT EXISTS idempotency_key VARCHAR(128)",
        "ALTER TABLE orders ADD COLUMN IF NOT EXISTS items_json JSON",
        "ALTER TABLE orders ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT now()",
        "ALTER TABLE orders ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now()",
        "ALTER TABLE delivery_offers ADD COLUMN IF NOT EXISTS distance_km DOUBLE PRECISION",
        "ALTER TABLE delivery_offers ADD COLUMN IF NOT EXISTS responded_at TIMESTAMPTZ",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_orders_idempotency_key ON orders (idempotency_key)",
    )
    for statement in statements:
        await connection.execute(text(statement))

    for legacy_column in ("capacity", "is_available"):
        if legacy_column in columns["riders"]:
            await connection.execute(
                text(f'ALTER TABLE riders ALTER COLUMN "{legacy_column}" DROP NOT NULL')
            )

    if "is_online" not in columns["riders"] and "is_available" in columns["riders"]:
        await connection.execute(text("UPDATE riders SET is_online = is_available"))
    if "max_active_orders" not in columns["riders"] and "capacity" in columns["riders"]:
        await connection.execute(
            text("UPDATE riders SET max_active_orders = GREATEST(capacity, 1)")
        )
    if "status" not in columns["riders"]:
        await connection.execute(
            text(
                "UPDATE riders SET status = CASE "
                "WHEN NOT is_online THEN 'offline'::riderstatus "
                "WHEN active_orders >= max_active_orders THEN 'busy'::riderstatus "
                "ELSE 'available'::riderstatus END"
            )
        )
