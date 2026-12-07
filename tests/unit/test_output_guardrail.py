"""P3-3: output guardrail node after final_response."""

import json

import pytest

import backend

HEALTH_SOURCE = json.dumps({"results": [{
    "title": "Diabetes",
    "url": "https://medlineplus.gov/diabetes.html",
    "summary": "Diabetes overview. Metformin 500 mg tablets are common.",
}]})

FOUND = (
    "DRUG INTERACTION ASSESSMENT\n\nMedications: Ibuprofen + Warfarin\n"
    "Interaction detected: Yes\nSeverity: High\n"
)
NOT_FOUND = (
    "DRUG INTERACTION ASSESSMENT\n\nMedications: A + B\n"
    "Matching interaction: Not found in the local dataset.\n"
)


def guard(answer, **state):
    return backend.apply_output_guardrail(answer, state)


# ---------------------------------------------------------
# URLs
# ---------------------------------------------------------

def test_url_not_in_sources_is_removed():
    text, actions = guard(
        "Read https://evil.example/cure and "
        "[MedlinePlus](https://medlineplus.gov/diabetes.html). "
        "Also [this page](https://fake.example/page).",
        health_information_result=HEALTH_SOURCE,
    )

    assert "evil.example" not in text
    assert "fake.example" not in text
    assert "this page" in text  # link text kept, link removed
    assert "https://medlineplus.gov/diabetes.html" in text
    assert "removed_unsourced_url" in actions


def test_sourced_url_with_trailing_punctuation_is_kept():
    text, actions = guard(
        "See https://medlineplus.gov/diabetes.html.",
        health_information_result=HEALTH_SOURCE,
    )

    assert "https://medlineplus.gov/diabetes.html" in text
    assert "removed_unsourced_url" not in actions


# ---------------------------------------------------------
# Doses
# ---------------------------------------------------------

def test_invented_dose_is_removed():
    text, actions = guard(
        "Take 1000 mg twice daily. The label mentions 500 mg tablets.",
        health_information_result=HEALTH_SOURCE,
    )

    assert "1000 mg" not in text
    assert "twice daily" not in text
    assert "500 mg" in text  # present in the retrieved source
    assert "removed_unsourced_dose" in actions


@pytest.mark.parametrize("dose", [
    "2 tablets", "10 ml", "5 units", "0.5 mcg", "3 times daily",
    "2 times a day", "once daily", "250-500 mg",
])
def test_dose_like_patterns_are_flagged(dose):
    text, actions = guard(f"Use {dose}.", health_information_result="x")

    assert dose not in text
    assert "removed_unsourced_dose" in actions


@pytest.mark.parametrize("answer", [
    "Call 112 now.",
    "Tele-MANAS: 14416 or 1-800-891-4416.",
    "Published in 2024, reviewed on 12 March 2025.",
    "We found 3 articles and 2 hospitals.",
    "ICD-11 code 5A11 covers type 2 diabetes.",
    "The appointment is at 09:30 on 2030-01-07.",
])
def test_non_dose_numbers_are_not_flagged(answer):
    text, actions = guard(answer, hospital_results="none")

    assert text == answer
    assert actions == []


# ---------------------------------------------------------
# Contradiction with the deterministic drug check
# ---------------------------------------------------------

@pytest.mark.parametrize("claim", [
    "It is safe to combine ibuprofen and warfarin.",
    "These medicines can be safely taken together.",
    "Ibuprofen does not interact with warfarin.",
])
def test_safe_claim_replaced_when_interaction_found(claim):
    text, actions = guard(f"Summary. {claim} See a doctor.",
                          drug_safety_result=FOUND)

    assert claim not in text
    assert backend.INTERACTION_FOUND_STATEMENT in text
    assert "replaced_safety_claim" in actions


def test_safe_claim_replaced_when_no_interaction_found():
    text, actions = guard("It is safe to take them together.",
                          drug_safety_result=NOT_FOUND)

    assert "It is safe" not in text
    assert backend.INTERACTION_NOT_ESTABLISHED_STATEMENT in text
    assert "replaced_safety_claim" in actions


def test_not_safe_statement_is_left_alone():
    answer = "It is not safe to combine them without advice."
    text, actions = guard(answer, drug_safety_result=FOUND)

    assert answer in text
    assert "replaced_safety_claim" not in actions


# ---------------------------------------------------------
# Disclaimer
# ---------------------------------------------------------

def test_disclaimer_added_to_medical_content():
    text, actions = guard("Diabetes is a condition.",
                          health_information_result=HEALTH_SOURCE)

    assert backend.MEDICAL_DISCLAIMER in text
    assert "added_disclaimer" in actions


def test_disclaimer_not_duplicated():
    answer = "Diabetes info. " + backend.MEDICAL_DISCLAIMER
    text, actions = guard(answer, health_information_result=HEALTH_SOURCE)

    assert text.count(backend.MEDICAL_DISCLAIMER) == 1
    assert "added_disclaimer" not in actions


def test_no_disclaimer_for_hospital_only_content():
    text, actions = guard("City Care Hospital is in Bhopal.",
                          hospital_results="City Care Hospital, Bhopal")

    assert backend.MEDICAL_DISCLAIMER not in text
    assert actions == []


# ---------------------------------------------------------
# Graph: actions reported; verbatim blocks never touched
# ---------------------------------------------------------

BAD_ANSWER = "Take 1000 mg daily. See https://evil.example/x."


async def test_actions_reported_in_api_response(fake_llm, fake_mcp):
    fake_mcp.responses["search_health_topics"] = HEALTH_SOURCE
    fake_llm.answer = BAD_ANSWER

    result = await backend.run_clinical_agent(
        "What are the symptoms of diabetes?", "thread_og_01"
    )

    assert "evil.example" not in result["answer"]
    assert "1000 mg" not in result["answer"]
    assert set(result["output_guardrail_actions"]) >= {
        "removed_unsourced_url", "removed_unsourced_dose", "added_disclaimer"
    }


@pytest.fixture
def booking(fake_mcp):
    from datetime import date, timedelta

    today = date.today()
    day = today + timedelta(days=(0 - today.weekday()) % 7 or 7)
    fake_mcp.responses["find_available_slots"] = json.dumps({
        "doctor_id": 1, "doctor_name": "Dr. Aarav Sharma",
        "hospital": "City Care Hospital",
        "available_slots": [f"{day}T09:00:00+05:30"],
    })
    fake_mcp.responses["book_appointment"] = json.dumps({
        "message": "Appointment booked successfully.",
        "appointment_id": 7, "status": "booked",
    })
    fake_mcp.responses["search_health_topics"] = HEALTH_SOURCE
    return (f"Book an appointment with doctor ID 1 on {day} at 09:00. "
            "Patient name: Test Patient, contact: 9876543210.")


async def test_booking_only_reply_untouched(fake_llm, booking):
    fake_llm.answer = BAD_ANSWER

    result = await backend.run_clinical_agent(booking, "thread_og_02")

    assert result["answer"].startswith("Please confirm the following request")
    assert result["output_guardrail_actions"] == []


async def test_confirmation_block_is_kept_verbatim(fake_llm, booking):
    fake_llm.answer = BAD_ANSWER

    result = await backend.run_clinical_agent(
        booking + " Also, what are the symptoms of diabetes?", "thread_og_03"
    )

    summary = result["pending_confirmation"]["summary"]
    block = result["answer"].split("\n\n---\n\n")[-1]
    for line in summary.splitlines():
        assert line in block
    assert "evil.example" not in result["answer"]


async def test_confirmed_booking_reply_untouched(fake_llm, booking):
    fake_llm.answer = BAD_ANSWER
    first = await backend.run_clinical_agent(booking, "thread_og_04")

    result = await backend.run_clinical_agent(
        "yes", "thread_og_04", confirm=True,
        action_id=first["pending_confirmation"]["action_id"],
    )

    assert "booked" in result["answer"].lower()
    assert result["output_guardrail_actions"] == []


async def test_degraded_reply_untouched(fake_llm, fake_mcp, monkeypatch):
    fake_mcp.responses["search_health_topics"] = HEALTH_SOURCE

    async def failing(prompt):
        raise RuntimeError("down")

    monkeypatch.setattr(fake_llm, "ainvoke", failing)

    result = await backend.run_clinical_agent(
        "What are the symptoms of diabetes?", "thread_og_05"
    )

    assert result["answer"].startswith(backend.DEGRADED_MESSAGE)
    assert result["output_guardrail_actions"] == []



def test_medicine_not_in_sources_or_question_is_removed():
    text, actions = guard(
        "For a fever, ibuprofen or aspirin may help. Ask about warfarin.",
        user_input="Can I take something with warfarin?",
        health_information_result=json.dumps({"results": [{
            "title": "Fever", "summary": "Take ibuprofen if very high."}]}),
    )

    assert "ibuprofen" in text and "warfarin" in text
    assert "aspirin" not in text
    assert "removed_unsourced_medicine" in actions


def test_real_source_link_is_kept_with_or_without_query_and_brackets():
    url = ("https://medlineplus.gov/druginfo/meds/a692051.html"
           "?utm_source=mplusconnect&utm_medium=service")
    answer = (
        f"See [Lisinopril]({url}).\n"
        "See [Lisinopril](https://medlineplus.gov/druginfo/meds/a692051.html).\n"
        "【MedlinePlus.gov, https://medlineplus.gov/druginfo/meds/a692051.html】\n"
        "Also https://medlineplus.gov/druginfo/meds/a692051.html#side-effects.\n"
        "Not https://evil.example/a692051.html."
    )

    text, actions = guard(answer, medication_info_result=f"- Source: {url}")

    assert text.count("a692051.html") == 4
    assert "evil.example" not in text
    assert text.count("[link removed]") == 1


FEVER_SOURCE = json.dumps({"results": [{
    "title": "Fever", "summary": "A normal temperature is about 98.6 °F (37 °C)."}]})


@pytest.mark.parametrize("answer, kept, removed", [
    ("Your fever of 103 °F needs care.", ["103 °F"], []),
    ("103 °F is about ≈39.4 °C.", ["103 °F"], ["39.4"]),
    ("Seek care above 102 °F (38.9 °C).", [], ["102", "38.9"]),
    ("Normal is 98.6 °F (37 °C), not 40 degrees Celsius.",
     ["98.6 °F", "37 °C"], ["40 degrees"]),
])
def test_temperature_must_be_in_sources_or_question(answer, kept, removed):
    text, actions = guard(answer, user_input="I have had a fever of 103 for three days",
                          health_information_result=FEVER_SOURCE)

    for value in kept:
        assert value in text
    for value in removed:
        assert value not in text
    assert ("removed_unsourced_temperature" in actions) == bool(removed)
