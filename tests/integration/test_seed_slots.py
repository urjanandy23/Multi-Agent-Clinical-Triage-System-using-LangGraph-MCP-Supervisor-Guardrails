"""P0-7: availability seeded twice produces duplicate and break-time slots."""

import json
from datetime import date, datetime, timedelta
from pathlib import Path

import psycopg
import pytest

import hospital_db_mcp

PROJECT_ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.integration


def next_monday() -> date:
    today = date.today()
    return today + timedelta(days=(0 - today.weekday()) % 7 or 7)


def apply_schema_and_seed(database_url, monkeypatch):
    schema = (PROJECT_ROOT / "database_schema.sql").read_text(encoding="utf-8")

    with psycopg.connect(database_url, autocommit=True) as conn:
        conn.execute(schema)

    monkeypatch.setenv("DATABASE_URL", database_url)
    import seed_db

    # seed_db loads .env with override=True at import; point it at the
    # disposable test database explicitly.
    monkeypatch.setattr(seed_db, "DATABASE_URL", database_url)
    seed_db.main()


@pytest.mark.xfail(strict=True, reason="P0-7")
def test_p0_7_no_duplicate_or_break_slots(empty_database, monkeypatch):
    apply_schema_and_seed(empty_database, monkeypatch)
    monkeypatch.setattr(hospital_db_mcp, "DATABASE_URL", empty_database)

    with psycopg.connect(empty_database) as conn:
        doctor_ids = [
            row[0]
            for row in conn.execute("SELECT id FROM doctors ORDER BY id")
        ]

    assert doctor_ids

    monday = next_monday().isoformat()

    for doctor_id in doctor_ids:
        result = json.loads(
            hospital_db_mcp.find_available_slots(doctor_id, monday)
        )
        slots = result["available_slots"]

        assert len(slots) == len(set(slots)), (
            f"doctor {doctor_id}: duplicate slots {slots}"
        )

        for slot in slots:
            assert datetime.fromisoformat(slot).hour != 12, (
                f"doctor {doctor_id}: slot in 12:00-12:59 break: {slot}"
            )
