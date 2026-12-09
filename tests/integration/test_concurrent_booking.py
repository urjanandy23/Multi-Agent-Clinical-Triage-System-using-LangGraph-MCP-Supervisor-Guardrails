"""Concurrent booking of one slot (book_appointment's doctor-row lock).

Ten threads, each with its own connection (book_appointment opens one per
call), are released together by a barrier and book the same slot.

Without help the check-then-insert window is too short to hit: a control
run with FOR UPDATE removed still produced one booking. SlowCursor sleeps
before the INSERT to widen that window; with the lock removed this test
then sees 10 bookings, with the lock exactly one.
"""

import json
import threading
import time
from datetime import date, timedelta

import psycopg
import pytest

from mcp_servers import hospital_db

pytestmark = pytest.mark.integration

ATTEMPTS = 10


class SlowCursor(psycopg.Cursor):
    def execute(self, query, *args, **kwargs):
        if "INSERT INTO appointments" in str(query):
            time.sleep(0.3)
        return super().execute(query, *args, **kwargs)


def next_monday() -> date:
    today = date.today()
    return today + timedelta(days=(0 - today.weekday()) % 7 or 7)


def test_ten_concurrent_bookings_one_succeeds(empty_database, seed_database,
                                             monkeypatch):
    seed_database(empty_database)
    monkeypatch.setattr(hospital_db, "DATABASE_URL", empty_database)
    monkeypatch.setattr(
        hospital_db,
        "get_connection",
        lambda: psycopg.connect(empty_database, cursor_factory=SlowCursor),
    )

    with psycopg.connect(empty_database) as conn:
        doctor_id = conn.execute(
            "SELECT id FROM doctors ORDER BY id LIMIT 1"
        ).fetchone()[0]

    slot = f"{next_monday().isoformat()}T09:00:00+05:30"
    barrier = threading.Barrier(ATTEMPTS)
    results = [None] * ATTEMPTS

    def attempt(index):
        barrier.wait()
        results[index] = json.loads(hospital_db.book_appointment(
            doctor_id, f"Concurrent Patient {index}", slot, "9876543210"
        ))

    threads = [
        threading.Thread(target=attempt, args=(i,)) for i in range(ATTEMPTS)
    ]

    for thread in threads:
        thread.start()

    for thread in threads:
        thread.join(timeout=30)

    successes = [r for r in results if r and r.get("status") == "booked"]
    refusals = [
        r for r in results
        if r and r.get("error") == "This appointment slot has already been booked."
    ]

    assert len(successes) == 1, results
    assert len(refusals) == ATTEMPTS - 1, results

    with psycopg.connect(empty_database) as conn:
        booked = conn.execute(
            "SELECT COUNT(*) FROM appointments "
            "WHERE doctor_id = %s AND appointment_at = %s AND status = 'booked'",
            (doctor_id, slot),
        ).fetchone()[0]

    assert booked == 1
