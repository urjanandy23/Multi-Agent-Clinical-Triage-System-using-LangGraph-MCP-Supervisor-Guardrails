"""Phase 1b: confirmation-flow review fixes (P1b-1 ... P1b-10)."""

import asyncio
import json
import logging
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

CANCEL_REQUEST = "Cancel booking K7MZQ2PX4D, contact 9876543210"


def slots(doctor_id=1, times=("09:00", "09:30"), name="Dr. Aarav Sharma"):
    return json.dumps({
        "doctor_id": doctor_id,
        "doctor_name": name,
        "hospital": "City Care Hospital",
        "date": DAY,
        "available_slots": [f"{DAY}T{t}:00+05:30" for t in times],
    })


def appointment(status="booked", when=f"{DAY}T10:00:00+05:30"):
    return json.dumps({
        "booking_reference": "K7MZQ2PX4D",
        "doctor_name": "Dr. Meera Patel",
        "hospital": "City Care Hospital",
        "appointment_at": when,
        "status": status,
    })


@pytest.fixture
def services(fake_mcp):
    fake_mcp.responses["find_available_slots"] = slots()
    fake_mcp.responses["get_appointment"] = appointment()
    fake_mcp.responses["book_appointment"] = json.dumps({
        "message": "Appointment booked successfully.",
        "appointment_id": 7,
        "status": "booked",
    })
    fake_mcp.responses["cancel_appointment"] = json.dumps({
        "message": "Appointment cancelled successfully.",
        "appointment_id": 4,
        "status": "cancelled",
    })
    fake_mcp.responses["search_health_topics"] = json.dumps({"results": []})
    return fake_mcp


async def ask(text, thread_id, confirm=None, action_id=None):
    return await backend.run_clinical_agent(
        user_input=text,
        thread_id=thread_id,
        confirm=confirm,
        action_id=action_id,
    )


def writes(fake_mcp):
    return [c for c in fake_mcp.calls
            if c[1] in ("book_appointment", "cancel_appointment")]


# ---------------------------------------------------------
# P1b-1: thread id check fails closed
# ---------------------------------------------------------

async def test_p1b_1_missing_thread_id_fails_closed(services, monkeypatch):
    pending = {
        "action": "book",
        "params": {"doctor_id": 1},
        "summary": "x",
        "thread_id": None,
        "action_id": "a1",
        "created_at": backend.current_time(),
    }
    monkeypatch.setattr(
        backend, "interrupt",
        lambda payload: {"confirmed": True, "action_id": "a1"},
    )

    result = await backend.appointment_action(
        {"pending_action": pending}, {"configurable": {}}
    )

    assert result["workflow_status"] == "appointment_action_cancelled"
    assert result["pending_action"] is None
    assert writes(services) == []


def test_p1b_1_cannot_stage_without_thread_id():
    result = backend.awaiting_confirmation_result(
        {}, "cancel", {"appointment_id": 4}, "Cancel appointment 4"
    )

    assert "pending_action" not in result or result["pending_action"] is None
    assert result["workflow_status"] != "awaiting_confirmation"


async def test_p1b_1_other_thread_cannot_confirm(services):
    first = await ask(BOOK_REQUEST, "thread_p1b1_A")
    action_id = first["pending_confirmation"]["action_id"]

    other = await ask("I confirm", "thread_p1b1_B", confirm=True,
                      action_id=action_id)

    assert other["workflow_status"] == "no_pending_action"
    assert writes(services) == []


# ---------------------------------------------------------
# P1b-2: confirmation bound to one action_id
# ---------------------------------------------------------

async def test_p1b_2_wrong_action_id_cancels(services):
    await ask(BOOK_REQUEST, "thread_p1b2_01")

    result = await ask("I confirm", "thread_p1b2_01", confirm=True,
                       action_id="not-the-right-id")

    assert result["workflow_status"] == "appointment_action_cancelled"
    assert writes(services) == []


async def test_p1b_2_missing_action_id_on_button_cancels(services):
    await ask(BOOK_REQUEST, "thread_p1b2_02")

    result = await ask("I confirm", "thread_p1b2_02", confirm=True)

    assert result["workflow_status"] == "appointment_action_cancelled"
    assert writes(services) == []


async def test_p1b_2_old_action_id_cannot_confirm_replacement(services):
    old = await ask(BOOK_REQUEST, "thread_p1b2_03")
    old_id = old["pending_confirmation"]["action_id"]

    # A second staged action replaces the first (P1b-9 replacement).
    new = await ask(BOOK_REQUEST.replace("09:00", "09:30"), "thread_p1b2_03")
    new_id = new["pending_confirmation"]["action_id"]
    assert new_id != old_id

    stale = await ask("I confirm", "thread_p1b2_03", confirm=True,
                      action_id=old_id)

    assert stale["workflow_status"] == "appointment_action_cancelled"
    assert writes(services) == []


async def test_p1b_2_typed_yes_confirms_current_action(services):
    await ask(BOOK_REQUEST, "thread_p1b2_04")

    result = await ask("yes", "thread_p1b2_04")

    assert result["workflow_status"] == "appointment_booking_completed"
    assert len(writes(services)) == 1


async def test_p1b_2_button_with_matching_action_id_confirms(services):
    first = await ask(BOOK_REQUEST, "thread_p1b2_05")

    result = await ask(
        "I confirm", "thread_p1b2_05", confirm=True,
        action_id=first["pending_confirmation"]["action_id"],
    )

    assert result["workflow_status"] == "appointment_booking_completed"


# ---------------------------------------------------------
# P1b-3: no double execution
# ---------------------------------------------------------

async def test_p1b_3_concurrent_confirms_write_once(services, monkeypatch):
    await ask(BOOK_REQUEST, "thread_p1b3_01")

    original = backend.call_mcp_tool

    async def slow_call(server, tool, args):
        if tool == "book_appointment":
            await asyncio.sleep(0.05)
        return await original(server, tool, args)

    monkeypatch.setattr(backend, "call_mcp_tool", slow_call)

    results = await asyncio.gather(
        ask("I confirm", "thread_p1b3_01"),
        ask("I confirm", "thread_p1b3_01"),
    )

    assert len(writes(services)) == 1
    statuses = sorted(r["workflow_status"] for r in results)
    assert statuses == ["appointment_booking_completed", "no_pending_action"]


async def test_p1b_3_thread_locks_are_cleaned_up(services):
    await ask(BOOK_REQUEST, "thread_p1b3_02")
    await ask("yes", "thread_p1b3_02")

    assert "thread_p1b3_02" not in backend._thread_locks


# ---------------------------------------------------------
# P1b-4: no params / PII in the API while pending
# ---------------------------------------------------------

def test_p1b_4_api_pending_confirmation_keys(services, monkeypatch):
    from fastapi.testclient import TestClient

    import app as app_module

    monkeypatch.setenv("CHECKPOINTER", "memory")

    with TestClient(app_module.app) as client:
        response = client.post(
            "/api/clinical",
            json={"message": BOOK_REQUEST,
                  "thread_id": "1b4000000000000000000000000000a1"},
        )

    body = response.json()
    pending = body["pending_confirmation"]

    assert set(pending) == {"action", "summary", "action_id", "expires_at"}
    assert "params" not in json.dumps(body)
    assert "doctor_id" not in json.dumps(pending)


async def test_p1b_4_interrupt_payload_has_no_params(services):
    await ask(BOOK_REQUEST, "thread_p1b4_02")

    snapshot = await backend.get_clinical_graph().aget_state(
        {"configurable": {"thread_id": "thread_p1b4_02"}}
    )

    payload = snapshot.interrupts[0].value
    assert "params" not in payload
    assert set(payload) == {"action", "summary", "action_id", "expires_at"}


# ---------------------------------------------------------
# P1b-5: informative cancel confirmation
# ---------------------------------------------------------

async def test_p1b_5_unknown_appointment_is_not_staged(services):
    services.responses["get_appointment"] = json.dumps({
        "error": "No active appointment matches that booking reference "
                 "and contact."
    })

    result = await ask(CANCEL_REQUEST, "thread_p1b5_01")

    assert result["awaiting_confirmation"] is False
    assert "No active appointment matches" in result["answer"]
    assert writes(services) == []


@pytest.mark.parametrize("record, expected", [
    (appointment(status="cancelled"), "is not active"),
    (appointment(when="2020-01-06T10:00:00+05:30"), "already in the past"),
])
async def test_p1b_5_inactive_appointment_is_not_staged(services, record,
                                                        expected):
    services.responses["get_appointment"] = record

    result = await ask(CANCEL_REQUEST, "thread_p1b5_02")

    assert result["awaiting_confirmation"] is False
    assert expected in result["answer"]


async def test_p1b_5_cancel_summary_is_informative(services):
    result = await ask(CANCEL_REQUEST, "thread_p1b5_03")

    summary = result["pending_confirmation"]["summary"]
    assert summary == (
        "Cancel booking K7MZQ2PX4D with Dr. Meera Patel at City Care Hospital "
        f"on {DAY} 10:00?"
    )
    assert "Patient" not in result["answer"]


# ---------------------------------------------------------
# P1b-7: one write action per turn
# ---------------------------------------------------------

async def test_p1b_7_mixed_write_intents_stage_nothing(services):
    result = await ask(
        "Book Dr. Rao tomorrow and cancel appointment 4", "thread_p1b7_01"
    )

    assert result["awaiting_confirmation"] is False
    assert result["answer"] == (
        "I can handle one booking or cancellation at a time. "
        "Which one would you like to do first?"
    )
    assert services.calls == []


# ---------------------------------------------------------
# P1b-8: slots and doctor search by name
# ---------------------------------------------------------

MEERA = {
    "doctor_id": 2,
    "doctor_name": "Dr. Meera Patel",
    "department": "Cardiology",
    "hospital": "City Care Hospital",
}


async def test_p1b_8_slots_by_doctor_name(services):
    services.responses["search_doctors"] = json.dumps([MEERA])
    services.responses["find_available_slots"] = slots(doctor_id=2)

    result = await backend.hospital_agent({
        "normalized_input": f"Available slots for Dr. Meera Patel on {DAY}",
    })

    slot_calls = [c for c in services.calls if c[1] == "find_available_slots"]
    assert slot_calls[0][2]["doctor_id"] == 2
    assert result["available_slots"]


async def test_p1b_8_slots_ambiguous_name_asks_which(services):
    other = dict(MEERA, doctor_id=5, doctor_name="Dr. Meera Shah")
    services.responses["search_doctors"] = json.dumps([MEERA, other])

    result = await backend.hospital_agent({
        "normalized_input": f"Available slots for Dr. Meera on {DAY}",
    })

    assert "More than one doctor matches" in result["appointment_result"]
    assert not services.called("find_available_slots")


async def test_p1b_8_find_doctor_by_name_uses_filter(services):
    services.responses["search_doctors"] = json.dumps([MEERA])

    await backend.hospital_agent({"normalized_input": "Find Dr. Meera Patel"})

    search = [c for c in services.calls if c[1] == "search_doctors"]
    assert search and search[0][2]["doctor_name"] == "Meera Patel"


# ---------------------------------------------------------
# P1b-9: pending-action edge cases
# ---------------------------------------------------------

async def test_p1b_9_unrelated_message_cancels_and_is_answered(services,
                                                               fake_llm):
    await ask(BOOK_REQUEST, "thread_p1b9_01")

    result = await ask("What are the symptoms of diabetes?", "thread_p1b9_01")

    assert result["answer"].startswith("I cancelled your pending booking.")
    assert services.called("search_health_topics")
    assert result["awaiting_confirmation"] is False
    assert writes(services) == []


async def test_p1b_9_new_write_request_replaces_pending(services):
    await ask(BOOK_REQUEST, "thread_p1b9_02")

    result = await ask(CANCEL_REQUEST, "thread_p1b9_02")

    assert result["answer"].startswith("I cancelled your pending booking.")
    assert result["awaiting_confirmation"] is True
    assert result["pending_confirmation"]["action"] == "cancel"
    assert writes(services) == []


async def test_p1b_9_whitespace_reply_cancels(services):
    await ask(BOOK_REQUEST, "thread_p1b9_03")

    result = await ask("   ", "thread_p1b9_03")

    assert "cancelled" in result["answer"]
    assert writes(services) == []
    later = await ask("yes", "thread_p1b9_03")
    assert later["workflow_status"] == "no_pending_action"


REPLY_CASES = [
    # (reply, expected classification)
    ("yes", "confirm"),
    ("Yes.", "confirm"),
    ("YES!", "confirm"),
    ("y", "confirm"),
    ("yes please", "confirm"),
    ("I confirm", "confirm"),
    ("confirm", "confirm"),
    ("confirmed", "confirm"),
    ("yes cancel it", "confirm"),
    ("yes, book it", "confirm"),
    ("go ahead", "confirm"),
    ("no", "decline"),
    ("wait", "decline"),
    ("not sure", "decline"),
    ("yes but change the time", "decline"),
    ("yeah maybe", "decline"),
    ("ok no", "decline"),
    ("yes... wait", "decline"),
    ("yes if it's cheaper", "decline"),
    ("ok", "decline"),
    ("maybe later", "decline"),
    ("", "decline"),
    ("   ", "decline"),
    ("What are the symptoms of diabetes?", "other"),
    ("Find hospitals in Bhopal", "other"),
]


@pytest.mark.parametrize("reply, expected", REPLY_CASES)
def test_p1b_9_reply_classifier(reply, expected):
    assert backend.classify_confirmation_reply(reply) == expected


@pytest.mark.parametrize("reply", [r for r, e in REPLY_CASES if e == "decline"])
async def test_p1b_9_declines_never_write(services, reply):
    await ask(BOOK_REQUEST, "thread_p1b9_04")

    await ask(reply, "thread_p1b9_04")

    assert writes(services) == []


# ---------------------------------------------------------
# P1b-10: reducer, thread id, LLM error path
# ---------------------------------------------------------

async def test_p1b_10_success_does_not_wipe_errors(services, monkeypatch):
    monkeypatch.setattr(
        backend, "interrupt",
        lambda payload: {"confirmed": True, "action_id": "a1"},
    )
    pending = {
        "action": "book", "params": {"doctor_id": 1}, "summary": "x",
        "thread_id": "t1", "action_id": "a1",
        "created_at": backend.current_time(),
    }

    result = await backend.appointment_action(
        {"pending_action": pending, "specialist_errors": ["drug: failed"]},
        {"configurable": {"thread_id": "t1"}},
    )

    assert result["workflow_status"] == "appointment_booking_completed"
    assert "specialist_errors" not in result


async def test_p1b_10_failure_appends_to_errors(services, monkeypatch):
    services.responses["book_appointment"] = json.dumps({"error": "taken"})
    monkeypatch.setattr(
        backend, "interrupt",
        lambda payload: {"confirmed": True, "action_id": "a1"},
    )
    pending = {
        "action": "book", "params": {"doctor_id": 1}, "summary": "x",
        "thread_id": "t1", "action_id": "a1",
        "created_at": backend.current_time(),
    }

    result = await backend.appointment_action(
        {"pending_action": pending, "specialist_errors": ["drug: failed"]},
        {"configurable": {"thread_id": "t1"}},
    )

    assert result["specialist_errors"] == [
        "drug: failed", "hospital_agent: book_appointment failed"
    ]


def test_p1b_10_server_generates_thread_id(monkeypatch):
    from fastapi.testclient import TestClient

    import app as app_module

    monkeypatch.setenv("CHECKPOINTER", "memory")
    seen = {}

    async def fake_run(user_input, thread_id, confirm, action_id):
        seen["thread_id"] = thread_id
        return {"thread_id": thread_id, "answer": "ok"}

    monkeypatch.setattr(app_module.backend, "run_clinical_agent", fake_run)

    with TestClient(app_module.app) as client:
        client.post("/api/clinical", json={"message": "hello"})

    assert len(seen["thread_id"]) == 32
    int(seen["thread_id"], 16)  # uuid4 hex


# Only server-issued ids (uuid4 hex) are accepted.
@pytest.mark.parametrize("bad_id", ["aaaaaaaa", "short", "has space here",
                                    "x" * 65, "semi;colon1", "../../etc/pwd",
                                    "ABCDEF0123456789ABCDEF0123456789"])
def test_p1b_10_rejects_bad_thread_id(monkeypatch, bad_id):
    from fastapi.testclient import TestClient

    import app as app_module

    monkeypatch.setenv("CHECKPOINTER", "memory")

    with TestClient(app_module.app) as client:
        response = client.post(
            "/api/clinical", json={"message": "hello", "thread_id": bad_id}
        )

    assert response.status_code == 422


async def test_p1b_10_llm_failure_hides_provider_error(fake_mcp, fake_llm,
                                                       monkeypatch, caplog):
    fake_mcp.responses["search_health_topics"] = json.dumps({"results": [{
        "title": "Diabetes", "url": "https://medlineplus.gov/diabetes.html",
        "summary": "Diabetes overview.",
    }]})

    async def failing(prompt):
        raise RuntimeError(
            "AuthenticationError: Error code: 401 - Invalid API Key"
        )

    monkeypatch.setattr(fake_llm, "ainvoke", failing)

    with caplog.at_level(logging.WARNING):
        result = await ask("What are the symptoms of diabetes?",
                           "thread_p1b10_llm")

    text = json.dumps(result)
    assert "401" not in text
    assert "Invalid API Key" not in text
    assert "AuthenticationError" not in text
    assert result["request_id"]
    assert result["request_id"] in result["answer"]
    assert result["request_id"] in caplog.text
    assert "Invalid API Key" in caplog.text
