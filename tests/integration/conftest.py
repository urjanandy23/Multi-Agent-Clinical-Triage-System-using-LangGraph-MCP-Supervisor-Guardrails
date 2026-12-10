"""Integration-test fixtures (PostgreSQL).

Integration tests run only against a dedicated, disposable database named
in TEST_DATABASE_URL. The database name must end in "_test" so a
development or production database is never modified by accident.
Tests are skipped when TEST_DATABASE_URL is not set.
"""

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path

import psycopg
import pytest
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from clinical import graph

PROJECT_ROOT = Path(__file__).resolve().parents[2]

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL", "").strip()

TABLES = [
    "appointments",
    "doctor_availability",
    "doctors",
    "departments",
    "hospitals",
]

CHECKPOINT_TABLES = [
    "checkpoint_writes",
    "checkpoint_blobs",
    "checkpoints",
    "checkpoint_migrations",
]


@pytest.fixture(scope="session")
def test_database_url():
    if not TEST_DATABASE_URL:
        pytest.skip("TEST_DATABASE_URL is not set")

    with psycopg.connect(TEST_DATABASE_URL, connect_timeout=5) as conn:
        dbname = conn.info.dbname

    if not dbname.endswith("_test"):
        pytest.fail(
            f"Refusing to run integration tests against '{dbname}': "
            "the database name must end with '_test'."
        )

    return TEST_DATABASE_URL


@pytest.fixture
def empty_database(test_database_url):
    """Drop the application tables so each test starts clean."""

    with psycopg.connect(test_database_url, autocommit=True) as conn:
        for table in TABLES:
            conn.execute(f"DROP TABLE IF EXISTS {table} CASCADE")

    return test_database_url


def apply_schema_and_seed(database_url, monkeypatch):
    schema = (PROJECT_ROOT / "db" / "database_schema.sql").read_text(encoding="utf-8")

    with psycopg.connect(database_url, autocommit=True) as conn:
        conn.execute(schema)

    monkeypatch.setenv("DATABASE_URL", database_url)
    from db import seed_db

    # seed_db loads .env with override=True at import; point it at the
    # disposable test database explicitly.
    monkeypatch.setattr(seed_db, "DATABASE_URL", database_url)
    seed_db.main()


@pytest.fixture
def seed_database(monkeypatch):
    return lambda database_url: apply_schema_and_seed(database_url, monkeypatch)


@pytest.fixture
def clean_checkpoints(test_database_url):
    with psycopg.connect(test_database_url, autocommit=True) as conn:
        for table in CHECKPOINT_TABLES:
            conn.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
    return test_database_url


@asynccontextmanager
async def _postgres_graph(database_url):
    pool = AsyncConnectionPool(
        conninfo=database_url,
        open=False,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    )
    await pool.open(wait=True, timeout=10)

    try:
        saver = AsyncPostgresSaver(pool)
        await saver.setup()
        yield graph.build_graph(saver)
    finally:
        await pool.close()


@pytest.fixture
def postgres_graph():
    """Async context manager: a graph on a fresh pool + Postgres saver."""
    return _postgres_graph


def pytest_asyncio_loop_factories(config, item):
    # psycopg's async mode cannot run on Windows' default Proactor loop,
    # so integration tests always use a selector event loop.
    return {"selector": asyncio.SelectorEventLoop}
