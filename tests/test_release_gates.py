from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import uuid

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.schema import CreateSchema, DropSchema

from backend import migrations, store
from backend.mock_tms import MockTMS


def parallel_upgrade(engine):
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda _: migrations.upgrade(engine), range(3)))
    versions = [version for result in results for version in result]
    assert len(versions) == len(set(versions)) == len(migrations.MIGRATIONS)


def test_concurrent_sqlite_migrations(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'migration.db'}")
    try:
        parallel_upgrade(engine)
    finally:
        engine.dispose()


def test_concurrent_postgres_migrations():
    url = os.environ.get("TEST_POSTGRES_URL")
    if not url:
        pytest.skip("Set TEST_POSTGRES_URL to an isolated PostgreSQL test database")
    schema = "test_release_" + uuid.uuid4().hex
    admin = create_engine(store.database_url(url))
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    engine = create_engine(store.database_url(url), connect_args={"options": f"-csearch_path={schema}"})
    try:
        parallel_upgrade(engine)
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


@pytest.mark.asyncio
async def test_heldout_serviceability_scenario():
    scenarios = json.loads((Path(__file__).parents[1] / "evals" / "tms_serviceability_scenarios.json").read_text())
    mock = MockTMS()
    mock.unserviceable_pincodes = set(scenarios["heldout-unserviceable"])
    rejected = await mock.handle(httpx.Request("GET", "https://mock.test/v1/pincodes/123456"))
    accepted = await mock.handle(httpx.Request("GET", "https://mock.test/v1/pincodes/654321"))
    assert rejected.json()["valid"] and not rejected.json()["serviceable"]
    assert accepted.json()["serviceable"]
