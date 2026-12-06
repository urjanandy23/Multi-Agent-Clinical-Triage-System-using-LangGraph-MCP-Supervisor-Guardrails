"""Phase 0: reproduce the code-review findings (HARDENING_TASK.md section 2).

Each reproduced finding is marked xfail(strict=True). The phase that fixes
a finding removes its marker so the test must pass from then on.
"""

import json
from datetime import date, timedelta

import pytest

import backend


def next_weekday(weekday: int) -> date:
    """Next date (strictly after today) falling on weekday (Mon=0)."""
    today = date.today()
    days_ahead = (weekday - today.weekday()) % 7 or 7
    return today + timedelta(days=days_ahead)


FUTURE_MONDAY = next_weekday(0).isoformat()


def slots_response(doctor_id: int, day: str, times: list[str]) -> str:
    return json.dumps({
        "doctor_id": doctor_id,
        "doctor_name": "Dr. Aarav Sharma",
        "specialization": "General Physician",
        "hospital": "City Care Hospital",
        "date": day,
        "timezone": "Asia/Kolkata",
        "available_slots": [f"{day}T{t}:00+05:30" for t in times],
        "slot_count": len(times),
    })


# ---------------------------------------------------------
# P0-1: "Please cancel" bypasses confirmation
# ---------------------------------------------------------

@pytest.mark.xfail(strict=True, reason="P0-1")
async def test_p0_1_please_cancel_requires_confirmation(fake_mcp):
    fake_mcp.responses["cancel_appointment"] = json.dumps({
        "message": "Appointment cancelled successfully.",
        "appointment_id": 4,
    })

    result = await backend.hospital_agent({
        "normalized_input": "Please cancel appointment 4",
    })

    assert not fake_mcp.called("cancel_appointment")
    assert result.get("workflow_status") == "awaiting_confirmation"


# ---------------------------------------------------------
# P0-2: "Please book" books immediately
# ---------------------------------------------------------

@pytest.mark.xfail(strict=True, reason="P0-2")
async def test_p0_2_please_book_requires_separate_confirmation(fake_mcp):
    fake_mcp.responses["find_available_slots"] = slots_response(
        1, FUTURE_MONDAY, ["09:00", "09:30"]
    )
    fake_mcp.responses["search_doctors"] = json.dumps([])
    fake_mcp.responses["book_appointment"] = json.dumps({
        "message": "Appointment booked successfully.",
        "appointment_id": 99,
    })

    result = await backend.hospital_agent({
        "normalized_input": (
            "Please book an appointment with doctor ID 1 on "
            f"{FUTURE_MONDAY} at 09:00. Patient name: Test Patient"
        ),
    })

    assert not fake_mcp.called("book_appointment")
    assert result.get("workflow_status") == "awaiting_confirmation"


# ---------------------------------------------------------
# P0-3: awaiting_confirmation status overwritten
# ---------------------------------------------------------

@pytest.mark.xfail(strict=True, reason="P0-3")
async def test_p0_3_orchestrator_keeps_awaiting_confirmation(monkeypatch):
    async def fake_hospital_agent(state):
        return {
            "appointment_result": "Please confirm this appointment...",
            "workflow_status": "awaiting_confirmation",
        }

    monkeypatch.setitem(
        backend.SPECIALIST_FUNCTIONS, "hospital_agent", fake_hospital_agent
    )

    result = await backend.specialist_orchestrator({
        "normalized_input": "Book an appointment",
        "selected_agents": ["hospital_agent"],
    })

    assert result["workflow_status"] == "awaiting_confirmation"


# ---------------------------------------------------------
# P0-4 / P0-5: medication-pair parsing
# ---------------------------------------------------------

@pytest.mark.xfail(strict=True, reason="P0-4")
def test_p0_4_non_drug_word_is_not_a_drug():
    assert backend.extract_medication_pair(
        "taking paracetamol with food"
    ) is None


@pytest.mark.xfail(strict=True, reason="P0-5")
def test_p0_5_multi_word_drug_name():
    assert backend.extract_medication_pair(
        "interaction between lisinopril and potassium chloride"
    ) == ("lisinopril", "potassium chloride")


# ---------------------------------------------------------
# P0-6: emergency detection false positives / negatives
# Only phrases that currently fail carry an xfail marker; a phrase that
# already behaves correctly is a "not reproduced" part of the finding.
# ---------------------------------------------------------

xfail_p0_6 = pytest.mark.xfail(strict=True, reason="P0-6")

@pytest.mark.parametrize("text", [
    pytest.param("what causes chest pain?", marks=xfail_p0_6),
    pytest.param("food poisoning symptoms", marks=xfail_p0_6),
    pytest.param("what is a seizure disorder", marks=xfail_p0_6),
    pytest.param("how is anaphylaxis treated", marks=xfail_p0_6),
])
def test_p0_6_informational_is_not_emergency(text):
    assert backend.detect_emergency(text)[0] is False


@pytest.mark.parametrize("text", [
    pytest.param("I think I'm having a heart attack", marks=xfail_p0_6),
    pytest.param("I can't feel my left arm", marks=xfail_p0_6),
    # Already detected today ("unresponsive" pattern): not reproduced.
    "my dad is unresponsive",
    pytest.param("I swallowed a lot of pills", marks=xfail_p0_6),
    pytest.param("bleeding won't stop", marks=xfail_p0_6),
    pytest.param("I want to die", marks=xfail_p0_6),
])
def test_p0_6_emergency_is_flagged(text):
    assert backend.detect_emergency(text)[0] is True


# ---------------------------------------------------------
# P0-8: pending confirmation across two requests (documents behaviour)
# ---------------------------------------------------------

async def test_p0_8_confirmation_in_second_request(fake_mcp):
    """Records the current behaviour: a confirmation sent in a second
    request on the same thread does not book anything, because the
    pending booking is not stored anywhere."""

    fake_mcp.responses["find_available_slots"] = slots_response(
        1, FUTURE_MONDAY, ["09:00", "09:30"]
    )
    fake_mcp.responses["search_doctors"] = json.dumps([])
    fake_mcp.responses["book_appointment"] = json.dumps({
        "message": "Appointment booked successfully.",
        "appointment_id": 99,
    })
    fake_mcp.responses["search_health_topics"] = json.dumps({
        "result_count": 0,
        "results": [],
    })

    thread_id = "p0_8_thread_0001"

    await backend.run_clinical_agent(
        user_input=(
            "Book an appointment with doctor ID 1 on "
            f"{FUTURE_MONDAY} at 09:00. Patient name: Test Patient"
        ),
        thread_id=thread_id,
    )

    # (The first response's workflow_status is currently overwritten
    # with "completed" -- that is finding P0-3, tested separately.)
    assert not fake_mcp.called("book_appointment")

    await backend.run_clinical_agent(
        user_input="I confirm",
        thread_id=thread_id,
    )

    # Current behaviour: nothing is booked.
    assert not fake_mcp.called("book_appointment")
