"""Phase 1: conversation state and interrupt-based confirmation.

Covers P1-2 (thread_id in graph config), P1-4 (interrupt confirmation),
P1-5 (availability before confirmation), P1-6 (doctor by name) and
P1-7 (structured status).
"""

import json
from datetime import date, timedelta

import pytest

import backend


def next_weekday(weekday: int) -> date:
    today = date.today()
    return today + timedelta(days=(weekday - today.weekday()) % 7 or 7)


DAY = next_weekday(0).isoformat()

BOOK_REQUEST = (
    f"Book an appointment with doctor ID 1 on {DAY} at 09:00. "
    "Patient name: Test Patient, contact: 9876543210"
)


def slots(doctor_id=1, times=("09:00", "09:30"), name="Dr. Aarav Sharma"):
    return json.dumps({
        "doctor_id": doctor_id,
        "doctor_name": name,
        "hospital": "City Care Hospital",
        "date": DAY,
        "available_slots": [f"{DAY}T{t}:00+05:30" for t in times],
    })


BOOKED = json.dumps({
    "message": "Appointment booked successfully.",
    "appointment_id": 7,
    "status": "booked",
})

CANCELLED = json.dumps({
    "message": "Appointment cancelled successfully.",
    "appointment_id": 4,
    "status": "cancelled",
})


APPOINTMENT_4 = json.dumps({
    "appointment_id": 4,
    "doctor_name": "Dr. Aarav Sharma",
    "hospital": "City Care Hospital",
    "appointment_at": f"{DAY}T09:00:00+05:30",
    "status": "booked",
})


@pytest.fixture
def booking_services(fake_mcp):
    fake_mcp.responses["find_available_slots"] = slots()
    fake_mcp.responses["get_appointment"] = APPOINTMENT_4
    fake_mcp.responses["book_appointment"] = BOOKED
    fake_mcp.responses["cancel_appointment"] = CANCELLED
    return fake_mcp


async def ask(text, thread_id, confirm=None, action_id=None):
    return await backend.run_clinical_agent(
        user_input=text, thread_id=thread_id, confirm=confirm,
        action_id=action_id,
    )


# ---------------------------------------------------------
# P1-4: confirmation flow
# ---------------------------------------------------------

async def test_original_request_never_counts_as_confirmation(booking_services):
    result = await ask("Please book " + BOOK_REQUEST[5:], "thread_please_1")

    assert result["awaiting_confirmation"] is True
    assert not booking_services.called("book_appointment")


async def test_cancel_confirmed_in_separate_request(booking_services):
    first = await ask(
        "Please cancel booking K7MZQ2PX4D, contact 9876543210",
        "thread_cancel_1",
    )

    assert first["awaiting_confirmation"] is True
    assert first["pending_confirmation"]["action"] == "cancel"
    assert not booking_services.called("cancel_appointment")

    second = await ask("yes", "thread_cancel_1")

    assert booking_services.calls[-1] == (
        "hospital_db", "cancel_appointment",
        {"booking_reference": "K7MZQ2PX4D", "patient_contact": "9876543210"},
    )
    assert second["workflow_status"] == "appointment_cancellation_completed"


async def test_confirmation_on_other_thread_does_nothing(booking_services):
    await ask(BOOK_REQUEST, "thread_owner_01")

    other = await ask("I confirm", "thread_other_01")

    assert other["workflow_status"] == "no_pending_action"
    assert not booking_services.called("book_appointment")

    # The original thread is still waiting and can still confirm.
    owner = await ask("I confirm", "thread_owner_01")

    assert owner["workflow_status"] == "appointment_booking_completed"
    assert booking_services.called("book_appointment")


@pytest.mark.parametrize("reply", [
    "no",
    "wait",
    "yes but change the time to 10:00",
])
async def test_non_affirmative_reply_cancels(booking_services, reply):
    await ask(BOOK_REQUEST, "thread_reply_01")

    result = await ask(reply, "thread_reply_01")

    assert result["workflow_status"] == "appointment_action_cancelled"
    assert "not confirmed" in result["answer"]
    assert result["awaiting_confirmation"] is False
    assert not booking_services.called("book_appointment")

    # The pending action is gone: a later "yes" confirms nothing.
    later = await ask("yes", "thread_reply_01")

    assert later["workflow_status"] == "no_pending_action"
    assert not booking_services.called("book_appointment")


async def test_ui_buttons_confirm_and_cancel(booking_services):
    staged = await ask(BOOK_REQUEST, "thread_button_1")
    cancelled = await ask(
        "Cancel", "thread_button_1", confirm=False,
        action_id=staged["pending_confirmation"]["action_id"],
    )

    assert cancelled["workflow_status"] == "appointment_action_cancelled"
    assert not booking_services.called("book_appointment")

    staged = await ask(BOOK_REQUEST, "thread_button_2")
    confirmed = await ask(
        "I confirm", "thread_button_2", confirm=True,
        action_id=staged["pending_confirmation"]["action_id"],
    )

    assert confirmed["workflow_status"] == "appointment_booking_completed"
    assert booking_services.called("book_appointment")


async def test_confirmation_after_ttl_fails_safely(booking_services, monkeypatch):
    clock = {"now": 1_000_000.0}
    monkeypatch.setattr(backend, "current_time", lambda: clock["now"])
    monkeypatch.setenv("PENDING_ACTION_TTL_SECONDS", "600")

    await ask(BOOK_REQUEST, "thread_ttl_0001")

    clock["now"] += 601
    result = await ask("I confirm", "thread_ttl_0001")

    assert result["workflow_status"] == "appointment_action_expired"
    assert "expired, please start again" in result["answer"]
    assert not booking_services.called("book_appointment")


async def test_confirmation_within_ttl_succeeds(booking_services, monkeypatch):
    clock = {"now": 1_000_000.0}
    monkeypatch.setattr(backend, "current_time", lambda: clock["now"])

    await ask(BOOK_REQUEST, "thread_ttl_0002")
    clock["now"] += 599

    result = await ask("I confirm", "thread_ttl_0002")

    assert result["workflow_status"] == "appointment_booking_completed"


async def test_emergency_reply_cancels_pending_action(booking_services):
    await ask(BOOK_REQUEST, "thread_emerg_01")

    result = await ask("I cannot breathe", "thread_emerg_01")

    assert result["emergency_detected"] is True
    assert "112" in result["answer"]
    assert "cancelled" in result["answer"]
    assert not booking_services.called("book_appointment")


async def test_booking_tool_error_is_reported(booking_services):
    booking_services.responses["book_appointment"] = json.dumps({
        "error": "This appointment slot has already been booked."
    })

    await ask(BOOK_REQUEST, "thread_error_01")
    result = await ask("yes", "thread_error_01")

    assert result["workflow_status"] == "appointment_action_failed"
    assert "already been booked" in result["answer"]


async def test_read_only_requests_need_no_confirmation(fake_mcp):
    fake_mcp.responses["search_hospitals"] = json.dumps([
        {"hospital_id": 1, "name": "City Care Hospital", "city": "Bhopal"}
    ])

    result = await ask("Find hospitals in Bhopal", "thread_read_0001")

    assert result["awaiting_confirmation"] is False
    assert result["workflow_status"] == "completed"


@pytest.mark.parametrize("reply, expected", [
    ("yes", True),
    ("Yes.", True),
    ("I confirm", True),
    ("yes, book it", True),
    ("confirm", True),
    ("no", False),
    ("wait", False),
    ("please book", False),
    ("yes but later", False),
    ("", False),
])
def test_affirmative_classifier(reply, expected):
    assert backend.is_affirmative_reply(reply) is expected


# ---------------------------------------------------------
# P1-5: availability is checked before confirmation
# ---------------------------------------------------------

async def test_unavailable_slot_never_reaches_confirmation(booking_services):
    booking_services.responses["find_available_slots"] = slots(
        times=("10:00", "10:30")
    )

    result = await ask(BOOK_REQUEST, "thread_slot_001")

    assert result["awaiting_confirmation"] is False
    assert result["pending_confirmation"] is None
    assert not booking_services.called("book_appointment")

    assert result["workflow_status"] == "awaiting_details"
    assert "not available" in result["answer"]
    assert "10:00, 10:30" in result["answer"]


async def test_unavailable_slot_answer_is_not_paraphrased(
    booking_services, fake_llm
):
    booking_services.responses["find_available_slots"] = slots(times=())

    result = await ask(BOOK_REQUEST, "thread_slot_002")

    assert "has no available slots" in result["answer"]
    assert fake_llm.prompts == []


# ---------------------------------------------------------
# P1-6: doctor named instead of a numeric ID
# ---------------------------------------------------------

MEERA = {
    "doctor_id": 2,
    "doctor_name": "Dr. Meera Patel",
    "specialization": "Cardiologist",
    "department": "Cardiology",
    "hospital": "City Care Hospital",
}


async def test_book_doctor_by_name(booking_services):
    booking_services.responses["search_doctors"] = json.dumps([MEERA])
    booking_services.responses["find_available_slots"] = slots(
        doctor_id=2, times=("10:00",), name="Dr. Meera Patel"
    )

    result = await ask(
        f"Book Dr. Meera Patel on {DAY} at 10:00, contact 9876543210, "
        "for Test Patient",
        "thread_name_001",
    )

    search = [c for c in booking_services.calls if c[1] == "search_doctors"]
    assert search[0][2]["doctor_name"] == "Meera Patel"

    assert result["awaiting_confirmation"] is True
    assert "Dr. Meera Patel" in result["pending_confirmation"]["summary"]
    assert "Test Patient" in result["pending_confirmation"]["summary"]

    await ask("yes", "thread_name_001")

    book = [c for c in booking_services.calls if c[1] == "book_appointment"]
    assert book[0][2]["doctor_id"] == 2
    assert book[0][2]["patient_name"] == "Test Patient"


async def test_several_matching_doctors_asks_which(booking_services):
    other = dict(MEERA, doctor_id=5, doctor_name="Dr. Meera Shah",
                 department="Dermatology")
    booking_services.responses["search_doctors"] = json.dumps([MEERA, other])

    result = await backend.hospital_agent({
        "normalized_input": f"Book Dr. Meera on {DAY} at 10:00 for Test Patient",
    })

    assert result["workflow_status"] == "awaiting_details"
    assert "Dr. Meera Patel (Cardiology" in result["appointment_result"]
    assert "Dr. Meera Shah (Dermatology" in result["appointment_result"]
    assert "pending_action" not in result


async def test_unknown_doctor_name(booking_services):
    booking_services.responses["search_doctors"] = json.dumps([])

    result = await backend.hospital_agent({
        "normalized_input": f"Book Dr. Nobody on {DAY} at 10:00 for Test Patient",
    })

    assert result["workflow_status"] == "awaiting_details"
    assert "No doctor matching" in result["appointment_result"]
    assert not booking_services.called("find_available_slots")


# ---------------------------------------------------------
# P1-2: thread_id is passed through the graph config
# ---------------------------------------------------------

async def test_threads_have_separate_state(fake_mcp):
    fake_mcp.responses["search_hospitals"] = json.dumps([])
    graph = backend.get_clinical_graph()

    await ask("Find hospitals in Bhopal", "thread_state_A1")

    state_a = await graph.aget_state(
        {"configurable": {"thread_id": "thread_state_A1"}}
    )
    state_b = await graph.aget_state(
        {"configurable": {"thread_id": "thread_state_B1"}}
    )

    assert state_a.values["user_input"] == "Find hospitals in Bhopal"
    assert state_b.values == {}


async def test_new_turn_does_not_reuse_previous_results(fake_mcp):
    fake_mcp.responses["search_hospitals"] = json.dumps([
        {"hospital_id": 1, "name": "City Care Hospital"}
    ])
    fake_mcp.responses["search_health_topics"] = json.dumps({"results": []})

    await ask("Find hospitals in Bhopal", "thread_reset_01")
    await ask("What are the symptoms of diabetes?", "thread_reset_01")

    state = await backend.get_clinical_graph().aget_state(
        {"configurable": {"thread_id": "thread_reset_01"}}
    )

    assert state.values["user_input"] == "What are the symptoms of diabetes?"
    assert state.values["hospital_results"] == ""


# ---------------------------------------------------------
# P1-7: orchestrator reads structured status, not prose
# ---------------------------------------------------------

async def test_status_not_derived_from_text(monkeypatch):
    async def hospital(state):
        # Prose mentions confirmation, but no structured status is set.
        return {"appointment_result": "awaiting_confirmation is mentioned"}

    monkeypatch.setitem(backend.SPECIALIST_FUNCTIONS, "hospital_agent", hospital)

    result = await backend.specialist_orchestrator({
        "selected_agents": ["hospital_agent"],
    })

    assert result["workflow_status"] == "specialists_completed"


# ---------------------------------------------------------
# P4-4: booking reference and contact-checked cancellation
# ---------------------------------------------------------

REF = "K7MZQ2PX4D"
CONTACT = "9876543210"
CANCEL_REQUEST = f"Cancel booking {REF}, contact {CONTACT}"

APPOINTMENT_REF = json.dumps({
    "booking_reference": REF,
    "doctor_name": "Dr. Aarav Sharma",
    "hospital": "City Care Hospital",
    "appointment_at": f"{DAY}T09:00:00+05:30",
    "status": "booked",
})


@pytest.fixture
def ref_services(booking_services):
    booking_services.responses["get_appointment"] = APPOINTMENT_REF
    booking_services.responses["book_appointment"] = json.dumps({
        "message": "Appointment booked successfully.",
        "booking_reference": REF,
        "doctor_name": "Dr. Aarav Sharma",
        "appointment_at": f"{DAY}T09:00:00+05:30",
        "status": "booked",
    })
    booking_services.responses["cancel_appointment"] = json.dumps({
        "message": "Appointment cancelled successfully.",
        "booking_reference": REF,
        "doctor_name": "Dr. Aarav Sharma",
        "appointment_at": f"{DAY}T09:00:00+05:30",
        "status": "cancelled",
        # Must never be shown even if a tool returned them.
        "patient_name": "Test Patient",
        "patient_contact": CONTACT,
        "appointment_id": 4,
    })
    return booking_services


@pytest.mark.parametrize("text", [
    f"Book an appointment with doctor ID 1 on {DAY} at 09:00. "
    "Patient name: Test Patient",
    f"Book an appointment with doctor ID 1 on {DAY} at 09:00. "
    "Patient name: Test Patient, contact: 12345",
    f"Book an appointment with doctor ID 1 on {DAY} at 09:00. "
    "Patient name: Test Patient, email: not-an-email",
])
async def test_booking_requires_valid_contact(ref_services, text):
    result = await ask(text, "thread_p44_book1")

    assert result["awaiting_confirmation"] is False
    assert result["workflow_status"] == "awaiting_details"
    assert "contact" in result["answer"].lower()
    assert not ref_services.called("find_available_slots")


async def test_booking_sends_normalised_contact_and_masks_it(ref_services):
    staged = await ask(
        f"Book an appointment with doctor ID 1 on {DAY} at 09:00. "
        "Patient name: Test Patient, phone: +91 98765-43210",
        "thread_p44_book2",
    )

    summary = staged["pending_confirmation"]["summary"]
    assert "+919876543210" not in summary
    assert "3210" in summary

    done = await ask("yes", "thread_p44_book2")

    book = [c for c in ref_services.calls if c[1] == "book_appointment"]
    assert book[0][2]["patient_contact"] == "+919876543210"
    assert f"Booking reference: {REF}" in done["answer"]
    assert "Test Patient" not in done["answer"]


@pytest.mark.parametrize("text", [
    "Cancel appointment 4",
    "Please cancel appointment 4",
    f"Cancel appointment 4, contact {CONTACT}",
    f"Cancel booking {REF}",
])
async def test_cancel_needs_reference_and_contact(ref_services, text):
    result = await ask(text, "thread_p44_cancel1")

    assert result["awaiting_confirmation"] is False
    assert "booking reference" in result["answer"].lower()
    assert not ref_services.called("get_appointment")
    assert not ref_services.called("cancel_appointment")


async def test_cancel_with_reference_and_contact(ref_services):
    staged = await ask(CANCEL_REQUEST, "thread_p44_cancel2")

    assert staged["awaiting_confirmation"] is True
    assert ref_services.calls[-1] == (
        "hospital_db", "get_appointment",
        {"booking_reference": REF, "patient_contact": CONTACT},
    )
    assert REF in staged["pending_confirmation"]["summary"]

    done = await ask("yes", "thread_p44_cancel2")

    assert ref_services.calls[-1] == (
        "hospital_db", "cancel_appointment",
        {"booking_reference": REF, "patient_contact": CONTACT},
    )
    assert done["workflow_status"] == "appointment_cancellation_completed"

    answer = done["answer"]
    assert f"Booking reference: {REF}" in answer
    assert "Dr. Aarav Sharma" in answer
    assert "Status: cancelled" in answer
    for pii in ("Test Patient", CONTACT, "Appointment ID"):
        assert pii not in answer


async def test_cancel_with_wrong_contact_is_not_staged(ref_services):
    ref_services.responses["get_appointment"] = json.dumps({
        "error": "No active appointment matches that booking reference "
                 "and contact."
    })

    result = await ask(CANCEL_REQUEST, "thread_p44_cancel3")

    assert result["awaiting_confirmation"] is False
    assert "No active appointment matches" in result["answer"]
    assert not ref_services.called("cancel_appointment")


# ---------------------------------------------------------
# Item 5: one audit line per booking / cancel / failed cancel,
# with the booking reference and outcome only
# ---------------------------------------------------------

def audit_lines(caplog):
    return [r.getMessage() for r in caplog.records
            if r.name == "clinical.audit"]


def assert_no_pii(caplog):
    for pii in ("Test Patient", CONTACT, "+919876543210", "3210"):
        assert pii not in caplog.text, pii


async def test_audit_booking(ref_services, caplog):
    caplog.set_level("INFO")
    await ask(BOOK_REQUEST, "thread_audit_01")
    await ask("yes", "thread_audit_01")

    assert audit_lines(caplog) == [
        f"event=booking outcome=success ref={REF}"
    ]
    assert_no_pii(caplog)


async def test_audit_cancel(ref_services, caplog):
    caplog.set_level("INFO")
    await ask(CANCEL_REQUEST, "thread_audit_02")
    await ask("yes", "thread_audit_02")

    assert audit_lines(caplog) == [f"event=cancel outcome=success ref={REF}"]
    assert_no_pii(caplog)


async def test_audit_failed_cancel(ref_services, caplog):
    caplog.set_level("INFO")
    ref_services.responses["get_appointment"] = json.dumps({
        "error": "No active appointment matches that booking reference "
                 "and contact."
    })

    await ask(CANCEL_REQUEST, "thread_audit_03")
    await ask("Cancel appointment 4", "thread_audit_04")

    assert audit_lines(caplog) == [
        f"event=cancel outcome=no_match ref={REF}",
        "event=cancel outcome=missing_details ref=none",
    ]
    assert_no_pii(caplog)
