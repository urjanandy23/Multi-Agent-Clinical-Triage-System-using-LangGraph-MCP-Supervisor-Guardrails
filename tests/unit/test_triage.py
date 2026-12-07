"""P2-1: triage classifier (rules + LLM), P2-2 API field."""

import json

import pytest

import backend

ROUTINE = {
    "urgency": "routine",
    "red_flags": [],
    "rationale": "Mild symptoms without warning signs.",
    "confidence": "medium",
}


def triage_calls(fake_llm):
    return [p for name, p in fake_llm.structured_prompts
            if name == "TriageAssessment"]


# ---------------------------------------------------------
# Gate: skip the LLM only for clearly non-symptom requests
# ---------------------------------------------------------

@pytest.mark.parametrize("text", [
    "Find hospitals in Bhopal",
    "Find a cardiologist",
    "Book an appointment with doctor ID 1 on 2030-01-07 at 09:00",
    "Cancel appointment 4",
    "Available slots for Dr. Meera Patel",
    "Can I take ibuprofen and warfarin together?",
    "What are the side effects of metformin?",
    "ICD-11 code for asthma",
    "What are the symptoms of diabetes?",
    "Tell me about hypertension",
    "What causes asthma?",
])
def test_gate_skips_clear_non_symptom_requests(text):
    assert backend.triage_gate(text) == "skip"


@pytest.mark.parametrize("text", [
    "I have had a headache for three days",
    "My son has a fever and a rash",
    "I feel dizzy when I stand up",
    "hello",
    "stomach hurts after eating",
    # A symptom report wins over a request category.
    "I have a fever, find a hospital in Bhopal",
    "I've had a cough for 2 weeks, what are the symptoms of TB?",
])
def test_gate_classifies_everything_else(text):
    assert backend.triage_gate(text) == "classify"


# ---------------------------------------------------------
# Emergency rules run on every message
# ---------------------------------------------------------

async def test_emergency_rule_without_llm(fake_llm):
    fake_llm.structured["TriageAssessment"] = ROUTINE

    result = await backend.run_clinical_agent(
        "I have severe chest pain", "thread_triage_emerg"
    )

    triage = result["triage"]
    assert triage["urgency"] == "emergency"
    assert "severe chest pain" in triage["red_flags"]
    assert triage_calls(fake_llm) == []
    assert result["emergency_detected"] is True


async def test_emergency_rule_applies_even_when_gate_skips(fake_llm):
    result = await backend.run_clinical_agent(
        "Find a hospital, my father is unconscious", "thread_triage_emerg2"
    )

    assert result["triage"]["urgency"] == "emergency"


def test_rule_override_beats_llm():
    rule = backend.rule_based_triage("I have chest pain")
    llm = backend.TriageAssessment.model_validate(ROUTINE)

    merged = backend.merge_triage(rule, llm)

    assert merged["urgency"] == "emergency"
    assert "chest pain" in merged["red_flags"]
    assert merged["confidence"] == "low"  # the LLM was not confident in this


def test_llm_may_raise_urgency():
    rule = backend.rule_based_triage("I have had a headache")  # no rule
    llm = backend.TriageAssessment.model_validate(
        dict(ROUTINE, urgency="urgent", confidence="high")
    )

    merged = backend.merge_triage(rule, llm)

    assert merged["urgency"] == "urgent"
    assert merged["confidence"] == "high"


# ---------------------------------------------------------
# LLM path
# ---------------------------------------------------------

async def test_symptom_report_uses_llm(fake_llm, fake_mcp):
    fake_mcp.responses["search_health_topics"] = json.dumps({"results": []})
    fake_llm.structured["TriageAssessment"] = ROUTINE

    result = await backend.run_clinical_agent(
        "I have had a mild headache for two days", "thread_triage_llm1"
    )

    assert len(triage_calls(fake_llm)) == 1
    assert result["triage"]["urgency"] == "routine"
    assert result["triage"]["confidence"] == "medium"
    assert result["triage"]["rationale"].endswith(backend.TRIAGE_DISCLAIMER)


async def test_not_applicable_skips_llm(fake_llm, fake_mcp):
    fake_mcp.responses["search_hospitals"] = json.dumps([])
    fake_llm.structured["TriageAssessment"] = ROUTINE

    result = await backend.run_clinical_agent(
        "Find hospitals in Bhopal", "thread_triage_na01"
    )

    assert triage_calls(fake_llm) == []
    assert result["triage"]["urgency"] == "not_applicable"


@pytest.mark.parametrize("failure", [
    RuntimeError("SECRET provider text"),
    {"urgency": "very bad", "red_flags": [], "rationale": "x",
     "confidence": "high"},
    {"urgency": "routine"},  # missing fields
])
async def test_llm_failure_falls_back_to_rules(fake_llm, fake_mcp, failure):
    fake_mcp.responses["search_health_topics"] = json.dumps({"results": []})
    fake_llm.structured["TriageAssessment"] = failure

    result = await backend.run_clinical_agent(
        "I have had a mild headache for two days", "thread_triage_fail"
    )

    triage = result["triage"]
    # D: an explicit "unassessed" state, never a "routine" level.
    assert triage["assessed"] is False
    assert triage["urgency"] == "not_applicable"
    assert triage["urgency"] in backend.URGENCY_RANK  # still a valid level
    assert triage["confidence"] == "low"
    assert "automatic assessment was not available" in triage["rationale"]
    assert "SECRET" not in json.dumps(result)


async def test_llm_failure_keeps_rule_emergency():
    rule = backend.rule_based_triage("he is having a seizure")
    merged = backend.merge_triage(rule, None)

    assert merged["urgency"] == "emergency"
    assert merged["confidence"] == "low"
    assert merged["assessed"] is True


def test_unassessed_only_without_llm_and_rule():
    unassessed = backend.merge_triage(None, None)
    assert unassessed["assessed"] is False
    assert unassessed["urgency"] != "routine"

    llm = backend.TriageAssessment.model_validate(ROUTINE)
    assert backend.merge_triage(None, llm)["assessed"] is True
    assert backend.NOT_APPLICABLE_TRIAGE["assessed"] is True


def test_oversized_red_flags_are_truncated_not_rejected():
    parsed = backend.TriageAssessment.model_validate({
        "urgency": "urgent",
        "red_flags": [f"flag {i} " + "x" * 500 for i in range(40)],
        "rationale": "r" * 5000,
        "confidence": "medium",
    })

    assert len(parsed.red_flags) == backend.TRIAGE_MAX_RED_FLAGS
    assert all(len(f) <= backend.TRIAGE_MAX_FLAG_CHARS for f in parsed.red_flags)
    assert len(parsed.rationale) <= backend.TRIAGE_MAX_RATIONALE_CHARS


def test_llm_output_object_or_dict(fake_llm):
    model = backend.TriageAssessment.model_validate(ROUTINE)
    assert backend.parse_triage_output(model) == model
    assert backend.parse_triage_output(ROUTINE) == model


async def test_triage_prompt_treats_message_as_data(fake_llm, fake_mcp):
    fake_mcp.responses["search_health_topics"] = json.dumps({"results": []})
    fake_llm.structured["TriageAssessment"] = ROUTINE

    await backend.run_clinical_agent(
        "I have had a mild headache for two days", "thread_triage_prompt"
    )

    prompt = str(triage_calls(fake_llm)[0])
    assert "not a diagnosis" in prompt.lower()
    assert "I have had a mild headache for two days" in prompt


# ---------------------------------------------------------
# State and API shape
# ---------------------------------------------------------

async def test_triage_is_reset_each_turn(fake_llm, fake_mcp):
    fake_mcp.responses["search_hospitals"] = json.dumps([])

    first = await backend.run_clinical_agent(
        "I have severe chest pain", "thread_triage_reset"
    )
    second = await backend.run_clinical_agent(
        "Find hospitals in Bhopal", "thread_triage_reset"
    )

    assert first["triage"]["urgency"] == "emergency"
    assert second["triage"]["urgency"] == "not_applicable"


async def test_api_triage_shape(fake_llm, fake_mcp):
    fake_mcp.responses["search_hospitals"] = json.dumps([])

    result = await backend.run_clinical_agent(
        "Find hospitals in Bhopal", "thread_triage_shape"
    )

    assert set(result["triage"]) == {
        "urgency", "red_flags", "rationale", "confidence", "assessed"
    }


async def test_emergency_reply_while_pending_has_triage(fake_mcp):
    from datetime import date, timedelta

    today = date.today()
    day = today + timedelta(days=(0 - today.weekday()) % 7 or 7)
    fake_mcp.responses["find_available_slots"] = json.dumps({
        "doctor_id": 1, "doctor_name": "Dr. Aarav Sharma",
        "available_slots": [f"{day}T09:00:00+05:30"],
    })
    await backend.run_clinical_agent(
        f"Book an appointment with doctor ID 1 on {day} at 09:00. "
        "Patient name: Test Patient, contact: 9876543210", "thread_triage_pend",
    )

    result = await backend.run_clinical_agent(
        "I can't breathe", "thread_triage_pend"
    )

    assert result["triage"]["urgency"] == "emergency"


def test_rationale_restates_only_the_reported_symptoms():
    description = backend.TriageAssessment.model_fields["rationale"].description

    assert "only the symptoms and duration the person reported" in description
    assert "safe" in description and "home" in description
