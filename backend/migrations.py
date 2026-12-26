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


def _migration_002_coordination(connection: Connection) -> None:
    from backend.store import Base

    Base.metadata.create_all(bind=connection)
    for table, column, definition in (
        ("tms_outbox", "lease_owner", "VARCHAR NULL"),
        ("tms_outbox", "lease_expires_at", "TIMESTAMP WITH TIME ZONE NULL"),
        ("tms_outbox", "fencing_token", "INTEGER NOT NULL DEFAULT 0"),
        ("tms_outbox", "last_error_class", "VARCHAR NULL"),
        ("sync_checkpoints", "lease_owner", "VARCHAR NULL"),
        ("sync_checkpoints", "lease_expires_at", "TIMESTAMP WITH TIME ZONE NULL"),
        ("sync_checkpoints", "fencing_token", "INTEGER NOT NULL DEFAULT 0"),
    ):
        _ensure_column(connection, table, column, definition)
    connection.execute(
        text("CREATE INDEX IF NOT EXISTS ix_tms_rate_events_fp_ts ON tms_rate_events (key_fingerprint, created_at)")
    )


def _migration_003_messaging(connection: Connection) -> None:
    from backend.store import Base

    Base.metadata.create_all(bind=connection)


def _migration_004_retention_and_holds(connection: Connection) -> None:
    from backend.store import Base

    Base.metadata.create_all(bind=connection)


def _migration_005_runtime_integration(connection: Connection) -> None:
    from backend.store import Base

    Base.metadata.create_all(bind=connection)
    for table, column, definition in (
        ("tms_outbox", "pre_timeline_count", "INTEGER NULL"),
        ("inbound_events", "payload", "JSON NULL"),
        ("inbound_events", "error_class", "VARCHAR NULL"),
        ("inbound_events", "processed_at", "TIMESTAMP WITH TIME ZONE NULL"),
    ):
        _ensure_column(connection, table, column, definition)
    connection.execute(
        text("CREATE INDEX IF NOT EXISTS ix_inbound_events_status ON inbound_events (status)")
    )


def _migration_006_inbound_leases(connection: Connection) -> None:
    for column, definition in (
        ("lease_owner", "VARCHAR NULL"),
        ("lease_expires_at", "TIMESTAMP WITH TIME ZONE NULL"),
        ("fencing_token", "INTEGER NOT NULL DEFAULT 0"),
    ):
        _ensure_column(connection, "inbound_events", column, definition)


def _migration_007_inbound_receipts(connection: Connection) -> None:
    from backend.store import Base

    Base.metadata.create_all(bind=connection)


def _migration_008_recipient_suppression(connection: Connection) -> None:
    from backend.store import RecipientSuppression

    RecipientSuppression.__table__.create(bind=connection, checkfirst=True)


def _migration_009_shipment_channels(connection: Connection) -> None:
    from backend.store import ShipmentChannelAssociation

    ShipmentChannelAssociation.__table__.create(bind=connection, checkfirst=True)
    connection.execute(text("""
        INSERT INTO shipment_channel_associations
            (conversation_id, channel, external_id, sender_id, tenant_id, enabled)
        SELECT conversation_id, channel, external_id, sender_id, tenant_id, enabled
        FROM channel_bindings b
        WHERE NOT EXISTS (
            SELECT 1 FROM shipment_channel_associations a
            WHERE a.conversation_id = b.conversation_id AND a.channel = b.channel
              AND a.external_id = b.external_id AND a.sender_id = b.sender_id
        )
    """))


def _migration_010_pilot_cohorts(connection: Connection) -> None:
    from backend.store import PilotCohortShipment

    PilotCohortShipment.__table__.create(bind=connection, checkfirst=True)


def _migration_011_normalize_suppressions(connection: Connection) -> None:
    from backend.messaging import recipient_phone
    from backend.store import RecipientSuppression

    table = RecipientSuppression.__table__
    rows = connection.execute(table.select()).mappings().all()
    existing = {(row["tenant_id"], row["channel"], row["sender_id"]) for row in rows}
    for row in rows:
        phone = recipient_phone(row["sender_id"])
        key = (row["tenant_id"], "phone", phone)
        if phone and key not in existing:
            connection.execute(table.insert().values(tenant_id=key[0], channel=key[1], sender_id=key[2]))
            existing.add(key)


def _migration_012_provider_latency(connection: Connection) -> None:
    _ensure_column(connection, "outbound_messages", "provider_latency_ms", "INTEGER NULL")


MIGRATIONS: list[Migration] = [
    Migration(
        version="001_baseline_schema",
        description="Create baseline tables and additive demo column upgrades",
        apply=_migration_001_baseline,
    ),
    Migration(
        version="002_distributed_coordination",
        description="Add outbox/checkpoint leases, fencing tokens, shared TMS rate events, and worker heartbeats",
        apply=_migration_002_coordination,
    ),
    Migration(
        version="003_messaging",
        description="Add channel identity mapping, inbound webhook dedup, and outbound message queue",
        apply=_migration_003_messaging,
    ),
    Migration(
        version="004_retention_and_holds",
        description="Add legal holds, retention checkpoints, and deletion request audit ledger",
        apply=_migration_004_retention_and_holds,
    ),
    Migration(
        version="005_runtime_integration",
        description="Add pre_timeline_count, encrypted inbound payload/processing state, channel bindings, and tenant TMS credentials",
        apply=_migration_005_runtime_integration,
    ),
    Migration(
        version="006_inbound_leases",
        description="Add lease_owner, lease_expires_at, and fencing_token to inbound_events",
        apply=_migration_006_inbound_leases,
    ),
    Migration(
        version="007_inbound_receipts",
        description="Add inbound_receipts table for atomic exactly-once inbound event processing",
        apply=_migration_007_inbound_receipts,
    ),
    Migration(
        version="008_recipient_suppression",
        description="Persist tenant and channel recipient opt-outs",
        apply=_migration_008_recipient_suppression,
    ),
    Migration(
        version="009_shipment_channels",
        description="Associate one channel recipient with multiple shipments",
        apply=_migration_009_shipment_channels,
    ),
    Migration(
        version="010_pilot_cohorts",
        description="Store tenant COD cohort outcomes and attributable channel costs",
        apply=_migration_010_pilot_cohorts,
    ),
    Migration(
        version="011_normalize_suppressions",
        description="Backfill normalized Indian phone suppression keys",
        apply=_migration_011_normalize_suppressions,
    ),
    Migration(
        version="012_provider_latency",
        description="Record provider request duration without storing provider payloads",
        apply=_migration_012_provider_latency,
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
    """Serialize startup migrations and apply them in version order."""
    newly_applied: list[str] = []
    with engine.begin() as connection:
        if connection.dialect.name == "postgresql":
            connection.execute(text("SELECT pg_advisory_xact_lock(734812609124)"))
        elif connection.dialect.name == "sqlite":
            connection.exec_driver_sql("BEGIN IMMEDIATE")
        _ensure_tracking_table(connection)
        done = {row[0] for row in connection.execute(text("SELECT version FROM schema_migrations"))}
        for migration in MIGRATIONS:
            if migration.version not in done:
                migration.apply(connection)
                connection.execute(text(
                    "INSERT INTO schema_migrations (version, description, applied_at) VALUES (:v, :d, :at)"
                ), {"v": migration.version, "d": migration.description, "at": datetime.now(timezone.utc)})
                newly_applied.append(migration.version)
            if target_version and migration.version == target_version:
                break
    return newly_applied
