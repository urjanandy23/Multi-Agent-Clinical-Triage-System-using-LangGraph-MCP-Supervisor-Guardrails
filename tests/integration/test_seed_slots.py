"""P0-7: availability seeded twice produces duplicate and break-time slots."""

import json
from datetime import date, datetime, timedelta

import psycopg
import pytest

import hospital_db_mcp

pytestmark = pytest.mark.integration


def next_monday() -> date:
    today = date.today()
    return today + timedelta(days=(0 - today.weekday()) % 7 or 7)


@pytest.mark.xfail(strict=True, reason="P0-7")
def test_p0_7_no_duplicate_or_break_slots(empty_database, monkeypatch,
                                          seed_database):
    seed_database(empty_database)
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
