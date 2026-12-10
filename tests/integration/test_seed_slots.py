"""Seeding availability twice must not produce duplicate or break-time slots."""

import json
from datetime import date, datetime, timedelta

import psycopg
import pytest

from mcp_servers import hospital_db

pytestmark = pytest.mark.integration


def next_monday() -> date:
    today = date.today()
    return today + timedelta(days=(0 - today.weekday()) % 7 or 7)


def test_p0_7_no_duplicate_or_break_slots(empty_database, monkeypatch,
                                          seed_database):
    seed_database(empty_database)
    monkeypatch.setattr(hospital_db, "DATABASE_URL", empty_database)

    with psycopg.connect(empty_database) as conn:
        doctor_ids = [
            row[0]
            for row in conn.execute("SELECT id FROM doctors ORDER BY id")
        ]

    assert doctor_ids

    monday = next_monday().isoformat()

    for doctor_id in doctor_ids:
        result = json.loads(
            hospital_db.find_available_slots(doctor_id, monday)
        )
        slots = result["available_slots"]

        assert len(slots) == len(set(slots)), (
            f"doctor {doctor_id}: duplicate slots {slots}"
        )

        for slot in slots:
            assert datetime.fromisoformat(slot).hour != 12, (
                f"doctor {doctor_id}: slot in 12:00-12:59 break: {slot}"
            )


PROJECT_ROOT = __import__("pathlib").Path(__file__).resolve().parents[2]


def test_schema_has_no_demo_data():
    schema = (PROJECT_ROOT / "db" / "database_schema.sql").read_text(encoding="utf-8")

    assert "INSERT INTO" not in schema.upper()


def counts(database_url):
    with psycopg.connect(database_url) as conn:
        return {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("hospitals", "departments", "doctors",
                          "doctor_availability")
        }


def test_seeding_twice_is_idempotent_and_removes_stray_windows(
        empty_database, seed_database, monkeypatch):
    seed_database(empty_database)
    first = counts(empty_database)

    # A window left by the old schema's demo data (overlaps 09:00-12:00
    # and covers the 12:00 break).
    with psycopg.connect(empty_database) as conn:
        doctor_id = conn.execute(
            "SELECT id FROM doctors ORDER BY id LIMIT 1"
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO doctor_availability "
            "(doctor_id, day_of_week, start_time, end_time, slot_minutes) "
            "VALUES (%s, 1, '09:00', '13:00', 30)",
            (doctor_id,),
        )

    from db import seed_db
    seed_db.main()

    assert counts(empty_database) == first


class SkipBookedCheckCursor(psycopg.Cursor):
    """Hide existing bookings from book_appointment's own check, so only
    the database index can refuse the second booking."""

    def execute(self, query, *args, **kwargs):
        if str(query).lstrip().startswith("SELECT id") and (
                "FROM appointments" in str(query)):
            return super().execute("SELECT 1 WHERE FALSE")
        return super().execute(query, *args, **kwargs)


def test_partial_unique_index_refuses_double_booking(
        empty_database, seed_database, monkeypatch):
    seed_database(empty_database)
    monkeypatch.setattr(hospital_db, "DATABASE_URL", empty_database)
    monkeypatch.setattr(
        hospital_db, "get_connection",
        lambda: psycopg.connect(empty_database,
                                cursor_factory=SkipBookedCheckCursor),
    )

    with psycopg.connect(empty_database) as conn:
        doctor_id = conn.execute(
            "SELECT id FROM doctors ORDER BY id LIMIT 1"
        ).fetchone()[0]

    slot = f"{next_monday().isoformat()}T10:00:00+05:30"

    first = json.loads(hospital_db.book_appointment(
        doctor_id, "Index Patient", slot, "9876543210"))
    second = json.loads(hospital_db.book_appointment(
        doctor_id, "Index Patient", slot, "9876543211"))

    assert first["status"] == "booked"
    assert second == {"error": "This appointment slot has already been booked."}

    # A cancelled booking frees the slot again (the index is partial).
    with psycopg.connect(empty_database) as conn:
        conn.execute("UPDATE appointments SET status = 'cancelled'")

    third = json.loads(hospital_db.book_appointment(
        doctor_id, "Index Patient", slot, "9876543210"))
    assert third["status"] == "booked"
