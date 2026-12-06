"""Integration-test fixtures (PostgreSQL).

Integration tests run only against a dedicated, disposable database named
in TEST_DATABASE_URL. The database name must end in "_test" so a
development or production database is never modified by accident.
Tests are skipped when TEST_DATABASE_URL is not set.
"""

import asyncio
import os
import sys

import psycopg
import pytest

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL", "").strip()

TABLES = [
    "appointments",
    "doctor_availability",
    "doctors",
    "departments",
    "hospitals",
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


@pytest.fixture
def event_loop_policy():
    # psycopg's async mode cannot run on Windows' default Proactor loop.
    if sys.platform == "win32":
        return asyncio.WindowsSelectorEventLoopPolicy()
    return asyncio.DefaultEventLoopPolicy()
