"""P1b: end-to-end booking/cancellation flow.

Real pieces: the disposable PostgreSQL test database (schema + seed), the
PostgreSQL checkpointer, and the hospital_db MCP server started over stdio
with DATABASE_URL pointing at the test database. Only the LLM is fake
(tests/conftest.py); the write path needs no LLM.

The steps run in order in one test because each depends on the database
state the previous one left behind.
"""

import asyncio
import json
import os
import sys
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

import psycopg
import pytest
from langchain_mcp_adapters.client import MultiServerMCPClient

from clinical import core, appointments, graph as graph_module
from mcp_servers import hospital_db

PROJECT_ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.integration


def next_monday() -> date:
    today = date.today()
    return today + timedelta(days=(0 - today.weekday()) % 7 or 7)


@pytest.fixture
async def real_hospital_db(empty_database, seed_database, clean_checkpoints,
                           monkeypatch):
    """Seeded test DB + core.call_mcp_tool routed to the real server."""

    seed_database(empty_database)

    env = {**os.environ, "DATABASE_URL": empty_database}
    client = MultiServerMCPClient({
        "hospital_db": {
            "transport": "stdio",
            "command": sys.executable,
            "args": ["-m", "mcp_servers.hospital_db"],
            "cwd": str(PROJECT_ROOT),
            "env": env,
        },
    })
    tools = {
        tool.name: tool
        for tool in await client.get_tools(server_name="hospital_db")
    }
    calls = []

    async def call_mcp_tool(server_name, tool_name, arguments):
        assert server_name == "hospital_db", server_name
        calls.append(tool_name)
        return core.stringify_result(await tools[tool_name].ainvoke(arguments))

    monkeypatch.setattr(core, "call_mcp_tool", call_mcp_tool)
    return empty_database, calls


def rows(database_url, sql, params=()):
    with psycopg.connect(database_url) as conn:
        return conn.execute(sql, params).fetchall()


def appointment_count(database_url):
    return rows(database_url, "SELECT COUNT(*) FROM appointments")[0][0]


def pick_doctor(database_url):
    """A doctor whose name (without "Dr.") matches exactly one doctor."""

    doctors = rows(database_url, "SELECT id, name FROM doctors ORDER BY id")

    for doctor_id, name in doctors:
        bare = name.removeprefix("Dr. ").strip()
        matches = [n for _, n in doctors if bare.lower() in n.lower()]

        if len(matches) == 1:
            return doctor_id, bare

    pytest.fail("seed data has no doctor with a unique name")


async def test_booking_flow_end_to_end(real_hospital_db, postgres_graph,
                                       monkeypatch):
    database_url, calls = real_hospital_db
    doctor_id, doctor_name = pick_doctor(database_url)
    day = next_monday().isoformat()

    monkeypatch.setattr(hospital_db, "DATABASE_URL", database_url)
    free = json.loads(hospital_db.find_available_slots(doctor_id, day))
    times = sorted({
        datetime.fromisoformat(s).strftime("%H:%M")
        for s in free["available_slots"]
    })
    assert len(times) >= 4, free

    def book_request(time):
        return (
            f"Book Dr. {doctor_name} on {day} at {time}. "
            "Patient name: E2E Patient, contact: 9876543210"
        )

    async with postgres_graph(database_url) as graph:
        graph_module.set_clinical_graph(graph)

        async def ask(text, thread_id, confirm=None, action_id=None):
            return await graph_module.run_clinical_agent(
                text, thread_id, confirm=confirm, action_id=action_id
            )

        thread_a = uuid.uuid4().hex
        thread_b = uuid.uuid4().hex

        # 1. Book by name: staged, no DB row.
        staged = await ask(book_request(times[0]), thread_a)
        assert staged["awaiting_confirmation"] is True, staged["answer"]
        assert staged["pending_confirmation"]["action"] == "book"
        assert "book_appointment" not in calls
        assert appointment_count(database_url) == 0

        # 2. Confirm in a separate request: booking exists.
        done = await ask("I confirm", thread_a)
        assert done["workflow_status"] == "appointment_booking_completed", (
            done["answer"]
        )
        booked = rows(
            database_url,
            "SELECT id, doctor_id, status, booking_reference, "
            "patient_contact FROM appointments",
        )
        assert len(booked) == 1
        appointment_id, booked_doctor, status, reference, contact = booked[0]
        assert (booked_doctor, status) == (doctor_id, "booked")
        assert contact == "9876543210"
        assert f"Booking reference: {reference}" in done["answer"]
        assert "E2E Patient" not in done["answer"]
        cancel_request = f"Cancel booking {reference}, contact 9876543210"

        # 3. Same slot again: refused before confirmation, free slots shown.
        again = await ask(book_request(times[0]), thread_a)
        assert again["awaiting_confirmation"] is False
        assert "not available" in again["answer"]
        assert times[1] in again["answer"]
        assert appointment_count(database_url) == 1

        # 4. "I confirm" on a different thread: nothing changes.
        staged = await ask(book_request(times[1]), thread_a)
        assert staged["awaiting_confirmation"] is True
        other = await ask("I confirm", thread_b)
        assert other["workflow_status"] == "no_pending_action"
        assert appointment_count(database_url) == 1

        # 5. Wrong action_id: nothing changes.
        wrong = await ask(
            "I confirm", thread_a, confirm=True, action_id=uuid.uuid4().hex
        )
        assert wrong["workflow_status"] == "appointment_action_cancelled"
        assert appointment_count(database_url) == 1

        # 6. Stage a cancel, reply "no": still booked. A guessed integer
        #    ID is not accepted.
        guessed = await ask(f"Cancel appointment {appointment_id}", thread_a)
        assert guessed["awaiting_confirmation"] is False
        staged = await ask(cancel_request, thread_a)
        assert staged["awaiting_confirmation"] is True, staged["answer"]
        assert staged["pending_confirmation"]["summary"].startswith(
            f"Cancel booking {reference} with Dr. {doctor_name}"
        )
        declined = await ask("no", thread_a)
        assert declined["workflow_status"] == "appointment_action_cancelled"
        assert rows(
            database_url,
            "SELECT status FROM appointments WHERE id = %s",
            (appointment_id,),
        )[0][0] == "booked"

        # 7. Stage a cancel, confirm: status cancelled.
        staged = await ask(cancel_request, thread_a)
        done = await ask(
            "I confirm", thread_a, confirm=True,
            action_id=staged["pending_confirmation"]["action_id"],
        )
        assert done["workflow_status"] == (
            "appointment_cancellation_completed"
        ), done["answer"]
        assert "E2E Patient" not in done["answer"]
        assert "9876543210" not in done["answer"]
        assert rows(
            database_url,
            "SELECT status FROM appointments WHERE id = %s",
            (appointment_id,),
        )[0][0] == "cancelled"

        # 8. Two concurrent confirms: exactly one write.
        staged = await ask(book_request(times[2]), thread_a)
        action_id = staged["pending_confirmation"]["action_id"]
        before = calls.count("book_appointment")
        results = await asyncio.gather(
            ask("I confirm", thread_a, confirm=True, action_id=action_id),
            ask("I confirm", thread_a, confirm=True, action_id=action_id),
        )
        statuses = sorted(r["workflow_status"] for r in results)
        assert statuses == ["appointment_booking_completed",
                            "no_pending_action"]
        assert calls.count("book_appointment") == before + 1
        assert appointment_count(database_url) == 2

        # 9. Expired: expired message, nothing changed.
        clock = {"now": appointments.current_time()}
        monkeypatch.setattr(appointments, "current_time", lambda: clock["now"])
        staged = await ask(book_request(times[3]), thread_a)
        clock["now"] += appointments.pending_action_ttl_seconds() + 1
        expired = await ask(
            "I confirm", thread_a, confirm=True,
            action_id=staged["pending_confirmation"]["action_id"],
        )
        assert expired["workflow_status"] == "appointment_action_expired"
        assert "expired" in expired["answer"]
        assert appointment_count(database_url) == 2


def test_cancel_tool_checks_reference_and_contact(empty_database,
                                                  seed_database, monkeypatch):
    """At the MCP tool: reference plus matching contact, no PII out."""

    seed_database(empty_database)
    monkeypatch.setattr(hospital_db, "DATABASE_URL", empty_database)
    doctor_id = rows(empty_database,
                     "SELECT id FROM doctors ORDER BY id LIMIT 1")[0][0]
    slot = f"{next_monday().isoformat()}T09:30:00+05:30"

    refused = json.loads(hospital_db.book_appointment(
        doctor_id, "Tool Patient", slot, ""
    ))
    assert "contact" in refused["error"].lower()

    booked = json.loads(hospital_db.book_appointment(
        doctor_id, "Tool Patient", slot, "Tool.Patient@Example.TEST"
    ))
    reference = booked["booking_reference"]
    assert set(booked) == {"message", "booking_reference", "doctor_name",
                           "appointment_at", "status"}

    appointment_id, stored_ref, stored_contact = rows(
        empty_database,
        "SELECT id, booking_reference, patient_contact FROM appointments",
    )[0]
    assert stored_ref == reference
    assert stored_contact == "tool.patient@example.test"

    def cancel(ref, contact):
        return json.loads(hospital_db.cancel_appointment(ref, contact))

    no_match = {"error": "No active appointment matches that booking "
                         "reference and contact."}

    # Wrong contact, guessed integer ID, empty reference: all refused alike.
    assert cancel(reference, "someone.else@example.test") == no_match
    assert cancel(str(appointment_id), "tool.patient@example.test") == no_match
    assert cancel("", "tool.patient@example.test") == no_match
    assert json.loads(hospital_db.get_appointment(
        str(appointment_id), "tool.patient@example.test"
    )) == no_match
    assert rows(empty_database, "SELECT status FROM appointments")[0][0] == (
        "booked"
    )

    # Correct reference (any case) and contact (any formatting): cancelled.
    done = cancel(reference.lower(), " TOOL.PATIENT@example.test ")
    assert done["status"] == "cancelled"
    assert set(done) == {"message", "booking_reference", "doctor_name",
                         "appointment_at", "status"}
    assert "Tool Patient" not in json.dumps(done)
    assert "example.test" not in json.dumps(done)

    # Already cancelled: a second cancel is refused.
    assert cancel(reference, "tool.patient@example.test") == no_match
