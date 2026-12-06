"""P1-1: graph state persisted in PostgreSQL across requests.

Request 1 and request 2 use two separately built graphs (and two
connection pools) on the same database, as after an application restart.
"""

import json
import uuid
from contextlib import asynccontextmanager
from datetime import date, timedelta

import psycopg
import pytest
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

import backend

pytestmark = pytest.mark.integration

CHECKPOINT_TABLES = [
    "checkpoint_writes",
    "checkpoint_blobs",
    "checkpoints",
    "checkpoint_migrations",
]


@pytest.fixture
def clean_checkpoints(test_database_url):
    with psycopg.connect(test_database_url, autocommit=True) as conn:
        for table in CHECKPOINT_TABLES:
            conn.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
    return test_database_url


@asynccontextmanager
async def postgres_graph(database_url):
    pool = AsyncConnectionPool(
        conninfo=database_url,
        open=False,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    )
    await pool.open(wait=True, timeout=10)

    try:
        saver = AsyncPostgresSaver(pool)
        await saver.setup()
        yield backend.build_graph(saver)
    finally:
        await pool.close()


async def test_state_survives_between_requests(clean_checkpoints, fake_mcp):
    day = date.today() + timedelta(days=(0 - date.today().weekday()) % 7 or 7)
    fake_mcp.responses["find_available_slots"] = json.dumps({
        "doctor_id": 1,
        "doctor_name": "Dr. Aarav Sharma",
        "available_slots": [f"{day}T09:00:00+05:30"],
    })
    fake_mcp.responses["book_appointment"] = json.dumps({
        "message": "Appointment booked successfully.",
        "appointment_id": 1,
    })

    thread_id = f"it_{uuid.uuid4().hex[:12]}"
    config = {"configurable": {"thread_id": thread_id}}

    async with postgres_graph(clean_checkpoints) as graph:
        backend.set_clinical_graph(graph)
        first = await backend.run_clinical_agent(
            f"Book an appointment with doctor ID 1 on {day} at 09:00. "
            "Patient name: Test Patient",
            thread_id,
        )

    assert first["awaiting_confirmation"] is True

    async with postgres_graph(clean_checkpoints) as graph:
        backend.set_clinical_graph(graph)

        restored = await graph.aget_state(config)
        assert restored.values["user_input"].startswith("Book an appointment")
        assert restored.interrupts, "pending confirmation was not persisted"

        other = await graph.aget_state(
            {"configurable": {"thread_id": thread_id + "_other"}}
        )
        assert other.values == {}

        second = await backend.run_clinical_agent("I confirm", thread_id)

    assert second["workflow_status"] == "appointment_booking_completed"
    assert fake_mcp.called("book_appointment")
