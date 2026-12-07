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

async def test_p0_1_please_cancel_requires_confirmation(fake_mcp):
    fake_mcp.responses["cancel_appointment"] = json.dumps({
        "message": "Appointment cancelled successfully.",
        "appointment_id": 4,
    })
    fake_mcp.responses["get_appointment"] = json.dumps({
        "booking_reference": "K7MZQ2PX4D",
        "doctor_name": "Dr. Aarav Sharma",
        "hospital": "City Care Hospital",
        "appointment_at": f"{FUTURE_MONDAY}T09:00:00+05:30",
        "status": "booked",
    })

    result = await backend.hospital_agent({
        "normalized_input": "Please cancel booking K7MZQ2PX4D, "
                            "contact 9876543210",
        "thread_id": "thread_p0_1_cancel",
    })

    assert not fake_mcp.called("cancel_appointment")
    assert result.get("workflow_status") == "awaiting_confirmation"


# ---------------------------------------------------------
# P0-2: "Please book" books immediately
# ---------------------------------------------------------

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
            f"{FUTURE_MONDAY} at 09:00. Patient name: Test Patient, contact: 9876543210"
        ),
        "thread_id": "thread_p0_2_book",
    })

    assert not fake_mcp.called("book_appointment")
    assert result.get("workflow_status") == "awaiting_confirmation"


# ---------------------------------------------------------
# P0-3: awaiting_confirmation status overwritten
# ---------------------------------------------------------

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

def test_p0_4_non_drug_word_is_not_a_drug():
    assert backend.extract_medication_pair(
        "taking paracetamol with food"
    ) is None


def test_p0_5_multi_word_drug_name():
    assert backend.extract_medication_pair(
        "interaction between lisinopril and potassium chloride"
    ) == ("lisinopril", "potassium chloride")


# ---------------------------------------------------------
# P0-6: emergency detection false positives / negatives.
# Fixed in P3-1 (shared emergency module); the full table is in
# tests/unit/test_emergency_cases.py.
# ---------------------------------------------------------

@pytest.mark.parametrize("text", [
    "what causes chest pain?",
    "food poisoning symptoms",
    "what is a seizure disorder",
    "how is anaphylaxis treated",
])
def test_p0_6_informational_is_not_emergency(text):
    assert backend.assess_emergency(text).escalate is False


@pytest.mark.parametrize("text", [
    "I think I'm having a heart attack",
    "I can't feel my left arm",
    "my dad is unresponsive",
    "I swallowed a lot of pills",
    "bleeding won't stop",
    "I want to die",
])
def test_p0_6_emergency_is_flagged(text):
    assert backend.assess_emergency(text).escalate is True


# ---------------------------------------------------------
# P0-8: confirmation in a second request on the same thread.
# Phase 0 recorded that nothing was booked; since Phase 1 (P1-1, P1-2,
# P1-4) this is the acceptance test: the booking happens only then.
# ---------------------------------------------------------

async def test_p0_8_confirmation_in_second_request(fake_mcp):
    fake_mcp.responses["find_available_slots"] = slots_response(
        1, FUTURE_MONDAY, ["09:00", "09:30"]
    )
    fake_mcp.responses["book_appointment"] = json.dumps({
        "message": "Appointment booked successfully.",
        "appointment_id": 99,
        "status": "booked",
    })

    thread_id = "p0_8_thread_0001"

    first = await backend.run_clinical_agent(
        user_input=(
            "Book an appointment with doctor ID 1 on "
            f"{FUTURE_MONDAY} at 09:00. Patient name: Test Patient, contact: 9876543210"
        ),
        thread_id=thread_id,
    )

    assert first["workflow_status"] == "awaiting_confirmation"
    assert first["awaiting_confirmation"] is True
    assert not fake_mcp.called("book_appointment")

    second = await backend.run_clinical_agent(
        user_input="I confirm",
        thread_id=thread_id,
    )

    book_calls = [c for c in fake_mcp.calls if c[1] == "book_appointment"]
    assert len(book_calls) == 1
    assert book_calls[0][2]["doctor_id"] == 1
    assert book_calls[0][2]["patient_name"] == "Test Patient"
    assert book_calls[0][2]["appointment_at"] == (
        f"{FUTURE_MONDAY}T09:00:00+05:30"
    )
    assert second["workflow_status"] == "appointment_booking_completed"
    assert "booked successfully" in second["answer"]


# ---------------------------------------------------------
# P0-4 / P0-5 follow-up: more parsing cases and name validation
# ---------------------------------------------------------

@pytest.mark.parametrize("text", [
    "can I take paracetamol with milk?",
    "taking ibuprofen with water",
    "Can I take warfarin with food?",
    "mix aspirin and juice",
])
def test_food_and_drink_are_not_drugs(text):
    assert backend.extract_medication_pair(text) is None


@pytest.mark.parametrize("text, pair", [
    ("Do potassium chloride and lisinopril interact?",
     ("potassium chloride", "lisinopril")),
    ("Can I take ibuprofen and warfarin together?", ("ibuprofen", "warfarin")),
    ("can i take ibuprofen with aspirin daily", ("ibuprofen", "aspirin")),
])
def test_pair_parsing(text, pair):
    assert backend.extract_medication_pair(text) == pair


async def test_known_names_need_no_rxnorm_lookup(fake_mcp):
    fake_mcp.responses["check_drug_interaction"] = json.dumps({
        "interaction_found": False, "source": "Local demonstration dataset",
    })

    result = await backend.drug_safety_agent({
        "normalized_input": "Can I take paracetamol with warfarin?",
    })

    assert not fake_mcp.called("get_rxnorm_drug_details")
    assert fake_mcp.called("check_drug_interaction")
    assert "Not found in the local dataset" in result["drug_safety_result"]


async def test_unknown_name_checked_with_rxnorm(fake_mcp):
    fake_mcp.responses["get_rxnorm_drug_details"] = json.dumps({
        "status": "verified", "ingredients": [{"name": "metoprolol"}],
    })
    fake_mcp.responses["check_drug_interaction"] = json.dumps({
        "interaction_found": False, "source": "Local demonstration dataset",
    })

    await backend.drug_safety_agent({
        "normalized_input": "Can I take metoprolol with warfarin?",
    })

    lookups = [c for c in fake_mcp.calls if c[1] == "get_rxnorm_drug_details"]
    assert lookups == [("rxnorm", "get_rxnorm_drug_details",
                        {"medication_name": "metoprolol"})]
    assert fake_mcp.called("check_drug_interaction")


@pytest.mark.parametrize("rxnorm_reply", [
    json.dumps({"status": "not_found"}),
    json.dumps({"status": "ambiguous", "ingredients": [{}, {}]}),
    json.dumps({"status": "service_error", "error": "timeout"}),
])
async def test_unvalidated_name_asks_to_clarify(fake_mcp, rxnorm_reply):
    fake_mcp.responses["get_rxnorm_drug_details"] = rxnorm_reply

    result = await backend.drug_safety_agent({
        "normalized_input": "Can I take blorbex with warfarin?",
    })

    assert not fake_mcp.called("check_drug_interaction")
    assert "blorbex" in result["drug_safety_result"]
    assert "could not recognise" in result["drug_safety_result"]
