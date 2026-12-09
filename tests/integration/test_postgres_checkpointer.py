"""Graph state persisted in PostgreSQL across requests.

Request 1 and request 2 use two separately built graphs (and two
connection pools) on the same database, as after an application restart.
"""

import json
import uuid
from datetime import date, timedelta

import pytest

from clinical import graph as graph_module

pytestmark = pytest.mark.integration


async def test_state_survives_between_requests(clean_checkpoints, fake_mcp,
                                               postgres_graph):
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
        graph_module.set_clinical_graph(graph)
        first = await graph_module.run_clinical_agent(
            f"Book an appointment with doctor ID 1 on {day} at 09:00. "
            "Patient name: Test Patient, contact: 9876543210",
            thread_id,
        )

    assert first["awaiting_confirmation"] is True

    async with postgres_graph(clean_checkpoints) as graph:
        graph_module.set_clinical_graph(graph)

        restored = await graph.aget_state(config)
        assert restored.values["user_input"].startswith("Book an appointment")
        assert restored.interrupts, "pending confirmation was not persisted"

        other = await graph.aget_state(
            {"configurable": {"thread_id": thread_id + "_other"}}
        )
        assert other.values == {}

        second = await graph_module.run_clinical_agent("I confirm", thread_id)

    assert second["workflow_status"] == "appointment_booking_completed"
    assert fake_mcp.called("book_appointment")
