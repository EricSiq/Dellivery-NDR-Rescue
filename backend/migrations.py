"""Lightweight, transaction-safe, forward-only versioned schema migrations."""
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

from sqlalchemy import Connection, inspect, text


@dataclass(frozen=True)
class Migration:
    version: str
    description: str
    apply: Callable[[Connection], None]


def _ensure_column(connection: Connection, table: str, column: str, definition: str) -> None:
    inspector = inspect(connection)
    if not inspector.has_table(table):
        return
    if column not in {entry["name"] for entry in inspector.get_columns(table)}:
        connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {definition}"))


def _migration_001_baseline(connection: Connection) -> None:
    from backend.store import Base

    Base.metadata.create_all(bind=connection)
    # Preserve additive upgrade path for early demo databases created before versioned migrations.
    for table, column, definition in (
        ("conversations", "tenant_id", "VARCHAR NOT NULL DEFAULT ''"),
        ("conversations", "ndr_at", "TIMESTAMP WITH TIME ZONE NULL"),
        ("tms_outbox", "attempts", "INTEGER NOT NULL DEFAULT 0"),
        ("tms_outbox", "next_attempt_at", "TIMESTAMP WITH TIME ZONE NULL"),
        ("brand_configs", "allowed_languages", "JSON NOT NULL DEFAULT '[\"en\",\"hinglish\",\"hi\",\"ta\"]'"),
    ):
        _ensure_column(connection, table, column, definition)
    connection.execute(
        text("CREATE INDEX IF NOT EXISTS ix_conversations_tenant_id ON conversations (tenant_id)")
    )


MIGRATIONS: list[Migration] = [
    Migration(
        version="001_baseline_schema",
        description="Create baseline tables and additive demo column upgrades",
        apply=_migration_001_baseline,
    ),
]


def _ensure_tracking_table(connection: Connection) -> None:
    connection.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version VARCHAR(128) PRIMARY KEY,
                description VARCHAR(512) NOT NULL,
                applied_at TIMESTAMP WITH TIME ZONE NOT NULL
            )
            """
        )
    )


def applied_versions(engine) -> list[str]:
    with engine.connect() as connection:
        if not inspect(connection).has_table("schema_migrations"):
            return []
        rows = connection.execute(text("SELECT version FROM schema_migrations ORDER BY version"))
        return [row[0] for row in rows]


def upgrade(engine, target_version: str | None = None) -> list[str]:
    """Apply pending migrations in version order, each inside its own transaction."""
    with engine.begin() as connection:
        _ensure_tracking_table(connection)
        done = {row[0] for row in connection.execute(text("SELECT version FROM schema_migrations"))}
    newly_applied: list[str] = []
    for migration in MIGRATIONS:
        if migration.version in done:
            if target_version and migration.version == target_version:
                break
            continue
        with engine.begin() as connection:
            # Re-check under transaction for concurrent startup safety.
            exists = connection.execute(
                text("SELECT 1 FROM schema_migrations WHERE version = :v"),
                {"v": migration.version},
            ).first()
            if exists:
                continue
            migration.apply(connection)
            connection.execute(
                text(
                    "INSERT INTO schema_migrations (version, description, applied_at) "
                    "VALUES (:v, :d, :at)"
                ),
                {
                    "v": migration.version,
                    "d": migration.description,
                    "at": datetime.now(timezone.utc),
                },
            )
            newly_applied.append(migration.version)
        if target_version and migration.version == target_version:
            break
    return newly_applied
