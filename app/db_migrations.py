from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.models.offer import OfferStatus
from app.models.order import OrderStatus
from app.models.payment import PaymentStatus
from app.models.rider import RiderStatus
from app.models.user import UserRole


ENUM_VALUES = {
    "userrole": {role.value for role in UserRole},
    "orderstatus": {status.value for status in OrderStatus},
    "offerstatus": {status.value for status in OfferStatus},
    "paymentstatus": {status.value for status in PaymentStatus},
    "riderstatus": {status.value for status in RiderStatus},
}

INTEGER_ID_COLUMNS = {
    ("users", "id"),
    ("restaurants", "id"),
    ("restaurants", "user_id"),
    ("riders", "id"),
    ("riders", "user_id"),
    ("orders", "id"),
    ("orders", "customer_id"),
    ("orders", "restaurant_id"),
    ("orders", "rider_id"),
    ("delivery_offers", "id"),
    ("delivery_offers", "order_id"),
    ("delivery_offers", "rider_id"),
    ("payments", "id"),
    ("payments", "order_id"),
}

ENUM_COLUMNS = {
    ("users", "role"): "userrole",
    ("riders", "status"): "riderstatus",
    ("orders", "status"): "orderstatus",
    ("delivery_offers", "status"): "offerstatus",
    ("payments", "status"): "paymentstatus",
}

ENUM_DEFAULTS = {
    ("riders", "status"): "offline",
    ("orders", "status"): "created",
    ("delivery_offers", "status"): "pending",
    ("payments", "status"): "PENDING",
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
            enum_values = ", ".join(
                "'" + value.replace("'", "''") + "'"
                for value in sorted(expected_values)
            )
            await connection.execute(
                text(f'CREATE TYPE "{enum_name}" AS ENUM ({enum_values})')
            )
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
            new_value = next(
                (
                    expected
                    for expected in expected_values
                    if expected.lower() == old_value.lower()
                ),
                old_value,
            )
            if old_value != new_value and new_value not in values:
                old_sql = old_value.replace("'", "''")
                new_sql = new_value.replace("'", "''")
                await connection.execute(
                    text(
                        f'ALTER TYPE "{enum_name}" RENAME VALUE '
                        f"'{old_sql}' TO '{new_sql}'"
                    )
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
        for table in ("users", "restaurants", "riders", "orders", "delivery_offers", "payments")
    }

    statements = (
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT now()",
        "DO $$ BEGIN CREATE TYPE riderstatus AS ENUM ('offline', 'available', 'busy'); "
        "EXCEPTION WHEN duplicate_object THEN NULL; END $$",
        "ALTER TABLE restaurants ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE",
        "ALTER TABLE restaurants ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT now()",
        "ALTER TABLE restaurants ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now()",
        "ALTER TABLE riders ADD COLUMN IF NOT EXISTS is_online BOOLEAN NOT NULL DEFAULT TRUE",
        "ALTER TABLE riders ADD COLUMN IF NOT EXISTS active_orders INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE riders ADD COLUMN IF NOT EXISTS max_active_orders INTEGER NOT NULL DEFAULT 2",
        "ALTER TABLE riders ADD COLUMN IF NOT EXISTS lat DOUBLE PRECISION",
        "ALTER TABLE riders ADD COLUMN IF NOT EXISTS lng DOUBLE PRECISION",
        "ALTER TABLE riders ADD COLUMN IF NOT EXISTS last_ping_at TIMESTAMPTZ",
        "ALTER TABLE riders ADD COLUMN IF NOT EXISTS last_seen TIMESTAMPTZ NOT NULL DEFAULT now()",
        "ALTER TABLE riders ADD COLUMN IF NOT EXISTS status riderstatus NOT NULL DEFAULT 'offline'",
        "ALTER TABLE orders ADD COLUMN IF NOT EXISTS idempotency_key VARCHAR(128)",
        "ALTER TABLE orders ADD COLUMN IF NOT EXISTS items_json JSON",
        "ALTER TABLE orders ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT now()",
        "ALTER TABLE orders ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now()",
        "ALTER TABLE delivery_offers ADD COLUMN IF NOT EXISTS distance_km DOUBLE PRECISION",
        "ALTER TABLE delivery_offers ADD COLUMN IF NOT EXISTS responded_at TIMESTAMPTZ",
        "ALTER TABLE delivery_offers ADD COLUMN IF NOT EXISTS status offerstatus NOT NULL DEFAULT 'pending'",
        "ALTER TABLE delivery_offers ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT now()",
        "ALTER TABLE delivery_offers ADD COLUMN IF NOT EXISTS expires_at TIMESTAMPTZ NOT NULL DEFAULT (now() + interval '20 seconds')",
        "ALTER TABLE payments ADD COLUMN IF NOT EXISTS status paymentstatus NOT NULL DEFAULT 'PENDING'",
        "ALTER TABLE payments ADD COLUMN IF NOT EXISTS provider_event_id VARCHAR(255)",
        "ALTER TABLE payments ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT now()",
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


async def normalize_enum_columns(connection: AsyncConnection) -> None:
    result = await connection.execute(
        text(
            "SELECT table_name, column_name, data_type, udt_name "
            "FROM information_schema.columns "
            "WHERE table_schema = current_schema()"
        )
    )
    columns = {
        (table, column): (data_type, udt_name)
        for table, column, data_type, udt_name in result
    }

    for (table, column), enum_name in ENUM_COLUMNS.items():
        column_type = columns.get((table, column))
        if column_type is None or column_type[1] == enum_name:
            continue
        if column_type[0] not in {"character varying", "text", "character", "USER-DEFINED"}:
            raise RuntimeError(
                f"Cannot safely convert {table}.{column} from {column_type[0]} to {enum_name}"
            )

        value_result = await connection.execute(
            text(f'SELECT DISTINCT "{column}"::text FROM "{table}" WHERE "{column}" IS NOT NULL')
        )
        unexpected_values = {
            value
            for (value,) in value_result
            if value not in ENUM_VALUES[enum_name]
        }
        if unexpected_values:
            raise RuntimeError(
                f"Cannot safely convert {table}.{column}; unexpected enum values: "
                + ", ".join(sorted(unexpected_values))
            )

        await connection.execute(
            text(f'ALTER TABLE "{table}" ALTER COLUMN "{column}" DROP DEFAULT')
        )
        await connection.execute(
            text(
                f'ALTER TABLE "{table}" ALTER COLUMN "{column}" TYPE "{enum_name}" '
                f'USING "{column}"::text::"{enum_name}"'
            )
        )
        default_value = ENUM_DEFAULTS.get((table, column))
        if default_value is not None:
            escaped_default = default_value.replace("'", "''")
            await connection.execute(
                text(
                    f'ALTER TABLE "{table}" ALTER COLUMN "{column}" '
                    f"SET DEFAULT '{escaped_default}'::\"{enum_name}\""
                )
            )


async def validate_postgresql_id_types(connection: AsyncConnection) -> None:
    result = await connection.execute(
        text(
            "SELECT table_name, column_name, data_type "
            "FROM information_schema.columns "
            "WHERE table_schema = current_schema()"
        )
    )
    column_types = {
        (table, column): data_type
        for table, column, data_type in result
    }
    mismatched_id_types = {
        f"{table}.{column}={column_types[(table, column)]}"
        for table, column in INTEGER_ID_COLUMNS
        if (table, column) in column_types
        and column_types[(table, column)] not in {"smallint", "integer", "bigint"}
    }
    if mismatched_id_types:
        raise RuntimeError(
            "Database ID columns must be integer types to match ORM models; "
            "repair the existing data/schema before starting the service: "
            + ", ".join(sorted(mismatched_id_types))
        )


async def validate_postgresql_schema(connection: AsyncConnection, metadata) -> None:
    def inspect_schema(sync_connection):
        inspector = inspect(sync_connection)
        tables = set(inspector.get_table_names())
        actual_columns = {
            table: {column["name"] for column in inspector.get_columns(table)}
            for table in tables
        }
        column_types = {
            (table, column): (data_type, udt_name)
            for table, column, data_type, udt_name in sync_connection.execute(
                text(
                    "SELECT table_name, column_name, data_type, udt_name "
                    "FROM information_schema.columns "
                    "WHERE table_schema = current_schema()"
                )
            )
        }
        return tables, actual_columns, column_types

    tables, actual_columns, column_types = await connection.run_sync(inspect_schema)
    missing_columns = [
        f"{table}.{column.name}"
        for table in metadata.sorted_tables
        for column in table.columns
        if table.name not in tables or column.name not in actual_columns[table.name]
    ]
    if missing_columns:
        raise RuntimeError(
            "Database schema is missing ORM columns; run `python -m app.init_db`: "
            + ", ".join(missing_columns)
        )

    mismatched_id_types = {
        f"{table}.{column}={column_types.get((table, column), ('missing', 'missing'))[0]}"
        for table, column in INTEGER_ID_COLUMNS
        if column_types.get((table, column), ("missing", "missing"))[0]
        not in {"smallint", "integer", "bigint"}
    }
    if mismatched_id_types:
        raise RuntimeError(
            "Database ID columns must be integer types to match ORM models; "
            "repair the existing data/schema before starting the API: "
            + ", ".join(sorted(mismatched_id_types))
        )

    mismatched_enum_types = {
        f"{table}.{column}={column_types.get((table, column), ('missing', 'missing'))[1]}"
        for (table, column), expected_type in ENUM_COLUMNS.items()
        if column_types.get((table, column), ("missing", "missing"))[1] != expected_type
    }
    if mismatched_enum_types:
        raise RuntimeError(
            "Database enum columns do not match ORM models; repair the schema before "
            "starting the service: "
            + ", ".join(sorted(mismatched_enum_types))
        )
