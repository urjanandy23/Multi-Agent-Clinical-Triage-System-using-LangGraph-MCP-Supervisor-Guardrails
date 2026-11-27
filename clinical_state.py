
from typing import TypedDict


class ClinicalState(TypedDict, total=False):
    """Shared state for the clinical LangGraph workflow."""

    # Patient request
    user_input: str
    normalized_input: str
    thread_id: str

    # Safety checks
    guardrail_allowed: bool
    guardrail_reason: str
    emergency_detected: bool
    emergency_reason: str

    # Input validation and risk assessment
    input_validation_status: str
    input_risk_flags: list[str]
    prompt_injection_detected: bool
    harmful_request_detected: bool

    # Supervisor
    intent: str
    selected_agents: list[str]
    supervisor_reasoning: str
    specialist_errors: list[str]

    # Clinical results
    triage_result: str
    drug_safety_result: str
    medication_info_result: str
    health_information_result: str
    icd_information_result: str

    # Hospital and appointments
    hospital_results: str
    doctor_results: str
    available_slots: str
    appointment_result: str

    # Clinician review
    clinician_review_required: bool
    clinician_review_status: str
    clinician_feedback: str

    # Final response
    final_answer: str

    # Workflow metadata
    workflow_status: str
    error: str
