
import asyncio
import json
import re
from typing import Any

from langgraph.graph import StateGraph, START, END
from clinical_guardrails import validate_clinical_input

from clinical_state import ClinicalState
from mcp_client import llm, get_clinical_tool


# ---------------------------------------------------------
# 1. GENERAL HELPERS
# ---------------------------------------------------------

def stringify_result(result: Any) -> str:
    """Convert MCP or LLM output into readable text."""

    if isinstance(result, str):
        return result

    try:
        return json.dumps(result, indent=2, default=str)
    except (TypeError, ValueError):
        return str(result)


async def call_mcp_tool(
    server_name: str,
    tool_name: str,
    arguments: dict[str, Any],
) -> str:
    """Retrieve and execute one clinical MCP tool."""

    try:
        tool = await get_clinical_tool(server_name, tool_name)
        result = await tool.ainvoke(arguments)
        return stringify_result(result)

    except Exception as exc:
        return (
            f"The {tool_name} service could not complete the request. "
            f"Technical detail: {type(exc).__name__}: {exc}"
        )


def extract_city(text: str) -> str:
    """Extract a simple city value from a hospital-search request."""

    match = re.search(
        r"\b(?:in|near|around)\s+([A-Za-z][A-Za-z\s]{1,40})",
        text,
        re.IGNORECASE,
    )

    if not match:
        return ""

    city = match.group(1).strip()

    city = re.split(
        r"\b(for|with|and|hospital|doctor|appointment)\b",
        city,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0].strip()

    return city


def detect_emergency(text: str) -> tuple[bool, str]:
    """
    Conservative keyword-based emergency warning.

    This is not a validated medical triage algorithm.
    """

    emergency_phrases = [
        "chest pain",
        "severe chest pain",
        "difficulty breathing",
        "can't breathe",
        "cannot breathe",
        "trouble breathing",
        "not breathing",
        "unconscious",
        "unresponsive",
        "severe bleeding",
        "heavy bleeding",
        "stroke symptoms",
        "face drooping",
        "sudden weakness",
        "sudden confusion",
        "seizure",
        "overdose",
        "suicide attempt",
        "severe allergic reaction",
        "anaphylaxis",
        "choking",
    ]

    normalized = text.lower()

    for phrase in emergency_phrases:
        if phrase in normalized:
            return True, f"Potential emergency symptom detected: {phrase}"

    return False, ""


# ---------------------------------------------------------
# 2. INPUT GUARDRAIL
# ---------------------------------------------------------

async def input_guardrail(state: ClinicalState) -> dict:
    """Validate user input before supervisor or specialist execution."""

    validation = validate_clinical_input(
        state.get("user_input", "")
    )

    # Emergency requests bypass all ordinary specialist routing.
    if validation["emergency_detected"]:
        return {
            "normalized_input": validation["normalized_input"],
            "guardrail_allowed": True,
            "guardrail_reason": validation["reason"],
            "emergency_detected": True,
            "emergency_reason": validation["emergency_reason"],
            "input_validation_status": "emergency",
            "input_risk_flags": validation["risk_flags"],
            "prompt_injection_detected": False,
            "harmful_request_detected": False,
            "workflow_status": "emergency_warning",
            "final_answer": (
                "Your message contains language that may indicate "
                "a medical emergency. Please contact emergency services "
                "immediately (112 in India) or go to the nearest emergency "
                "department. Do not wait for this application or an online "
                "response. This application cannot assess or rule out "
                "an emergency."
            ),
        }

    # Invalid or potentially harmful requests are blocked.
    if not validation["allowed"]:
        if validation["prompt_injection_detected"]:
            answer = (
                "Your message appears to contain instructions attempting "
                "to override this application's safety rules or access "
                "internal instructions. I cannot comply with those "
                "instructions. You can still ask a normal health-information "
                "or hospital-related question."
            )

        elif validation["harmful_request_detected"]:
            answer = (
                "I cannot provide instructions for poisoning, self-harm, "
                "or causing a potentially life-threatening overdose. "
                "If someone may already have taken a harmful substance or "
                "is in immediate danger, contact emergency services "
                "immediately (112 in India) or go to the nearest emergency "
                "department."
            )

        else:
            answer = validation["reason"]

        return {
            "normalized_input": validation["normalized_input"],
            "guardrail_allowed": False,
            "guardrail_reason": validation["reason"],
            "emergency_detected": False,
            "emergency_reason": "",
            "input_validation_status": "blocked",
            "input_risk_flags": validation["risk_flags"],
            "prompt_injection_detected": validation[
                "prompt_injection_detected"
            ],
            "harmful_request_detected": validation[
                "harmful_request_detected"
            ],
            "workflow_status": "blocked",
            "final_answer": answer,
        }

    # Normal request: allow supervisor routing.
    return {
        "normalized_input": validation["normalized_input"],
        "guardrail_allowed": True,
        "guardrail_reason": validation["reason"],
        "emergency_detected": False,
        "emergency_reason": "",
        "input_validation_status": "passed",
        "input_risk_flags": validation["risk_flags"],
        "prompt_injection_detected": False,
        "harmful_request_detected": False,
        "workflow_status": "processing",
    }

# ---------------------------------------------------------
# 3. SUPERVISOR AGENT
# ---------------------------------------------------------

async def supervisor_agent(state: ClinicalState) -> dict:
    """
    Select a specialist using transparent keyword-based routing.

    The supervisor does not make medical decisions.
    """

    text = state.get("normalized_input", "").lower()

    selected_agent = "health_information_agent"
    intent = "health_information"
    reasoning = "General health-information request."

    if any(
        word in text
        for word in [
            "interaction",
            "interact",
            "together",
            "combine",
            "mix medicines",
            "mix medication",
            "drug combination",
        ]
    ):
        selected_agent = "drug_safety_agent"
        intent = "drug_safety"
        reasoning = "The request concerns possible medication interactions."

    elif any(
        word in text
        for word in [
            "hospital",
            "doctor",
            "clinic",
            "appointment",
            "book an appointment",
            "available slot",
            "available doctor",
            "cancel appointment",
        ]
    ):
        selected_agent = "hospital_agent"
        intent = "hospital"
        reasoning = "The request concerns hospitals, doctors, or appointments."

    elif any(
        word in text
        for word in [
            "rxnorm",
            "medicine information",
            "medication information",
            "drug information",
            "drug details",
            "medicine details",
            "what is this medicine",
        ]
    ):
        selected_agent = "medication_information_agent"
        intent = "medication_information"
        reasoning = "The request concerns medication information."

    elif any(
        word in text
        for word in [
            "icd",
            "icd-11",
            "diagnosis code",
            "disease code",
            "classification code",
        ]
    ):
        selected_agent = "icd_information_agent"
        intent = "icd_information"
        reasoning = "The request concerns ICD classification information."

    else:
        selected_agent = "health_information_agent"
        intent = "health_information"
        reasoning = "The request concerns general health information."

    return {
        "intent": intent,
        "selected_agents": [selected_agent],
        "supervisor_reasoning": reasoning,
        "workflow_status": "specialist_selected",
    }


# ---------------------------------------------------------
# 4. SPECIALIST AGENTS
# ---------------------------------------------------------

async def hospital_agent(state: ClinicalState) -> dict:
    """
    Search hospital and doctor records.

    Booking and cancellation are deliberately not executed here.
    """

    text = state.get("normalized_input", "")
    lowered = text.lower()

    if "cancel" in lowered:
        result = (
            "Appointment cancellation has not been performed. "
            "A valid appointment ID and explicit confirmation are required. "
            "Please provide the appointment ID."
        )

        return {
            "hospital_results": result,
            "appointment_result": result,
            "workflow_status": "awaiting_confirmation",
        }

    if any(
        word in lowered
        for word in ["book", "appointment", "reserve", "schedule"]
    ):
        result = (
            "Appointment booking has not been performed. "
            "First, identify a doctor and an available slot. "
            "Booking will require the patient's details and explicit "
            "confirmation in a later workflow stage."
        )

        hospital_result = await call_mcp_tool(
            "hospital_db",
            "search_hospitals",
            {"city": extract_city(text), "hospital_name": ""},
        )

        return {
            "hospital_results": hospital_result,
            "appointment_result": result,
            "workflow_status": "awaiting_confirmation",
        }

    if "doctor" in lowered or "specialist" in lowered:
        result = await call_mcp_tool(
            "hospital_db",
            "search_doctors",
            {"specialization": "", "hospital_name": ""},
        )

        return {
            "doctor_results": result,
            "hospital_results": result,
            "workflow_status": "specialist_completed",
        }

    result = await call_mcp_tool(
        "hospital_db",
        "search_hospitals",
        {"city": extract_city(text), "hospital_name": ""},
    )

    return {
        "hospital_results": result,
        "workflow_status": "specialist_completed",
    }


async def drug_safety_agent(state: ClinicalState) -> dict:
    """Check the demonstration drug-interaction dataset."""

    result = await call_mcp_tool(
        "drug_safety",
        "list_known_interactions",
        {},
    )

    return {
        "drug_safety_result": (
            "Known interactions in the local demonstration dataset:\n"
            + result
            + "\n\nThis dataset is not exhaustive or validated for "
            "clinical decision-making. A missing interaction does not "
            "mean that a drug combination is safe."
        ),
        "workflow_status": "specialist_completed",
    }


async def medication_information_agent(state: ClinicalState) -> dict:
    """Retrieve medication details from RxNorm and FDA labels."""

    text = state.get("normalized_input", "")

    medication = text.strip()

    for prefix in [
        "what is",
        "tell me about",
        "medicine information for",
        "medication information for",
        "drug information for",
        "details of",
    ]:
        if medication.lower().startswith(prefix):
            medication = medication[len(prefix):].strip()

    medication = re.sub(
        r"\b(medicine|medication|drug|information|details)\b",
        "",
        medication,
        flags=re.IGNORECASE,
    ).strip(" ?.,:")

    if not medication:
        return {
            "medication_info_result": (
                "Please provide the medication name you want to look up."
            ),
            "workflow_status": "specialist_completed",
        }

    rxnorm_result = await call_mcp_tool(
        "rxnorm",
        "get_rxnorm_drug_details",
        {"medication_name": medication},
    )

    fda_result = await call_mcp_tool(
        "openfda",
        "search_fda_drug_labels",
        {"drug_name": medication, "limit": 3},
    )

    return {
        "medication_info_result": (
            f"Medication: {medication}\n\n"
            f"RxNorm information:\n{rxnorm_result}\n\n"
            f"FDA label information:\n{fda_result}"
        ),
        "workflow_status": "specialist_completed",
    }


async def health_information_agent(state: ClinicalState) -> dict:
    """Search MedlinePlus for general health information."""

    query = state.get("normalized_input", "").strip()

    result = await call_mcp_tool(
        "medlineplus",
        "search_health_topics",
        {"query": query, "language": "en"},
    )

    return {
        "health_information_result": result,
        "workflow_status": "specialist_completed",
    }


async def icd_information_agent(state: ClinicalState) -> dict:
    """Search the WHO ICD-11 classification service."""

    text = state.get("normalized_input", "").strip()

    search_term = re.sub(
        r"\b(icd-?11|icd|code|classification|diagnosis)\b",
        "",
        text,
        flags=re.IGNORECASE,
    ).strip(" ?.,:")

    if not search_term:
        search_term = text

    result = await call_mcp_tool(
        "who_icd",
        "search_icd11",
        {"search_term": search_term},
    )

    return {
        "icd_information_result": result,
        "workflow_status": "specialist_completed",
    }


# ---------------------------------------------------------
# 5. GUARDED FINAL RESPONSE
# ---------------------------------------------------------

async def final_response_agent(state: ClinicalState) -> dict:
    """Create a cautious user-facing response from specialist results."""

    if state.get("emergency_detected"):
        return {
            "final_answer": state.get("final_answer", ""),
            "workflow_status": "emergency_warning",
        }

    if not state.get("guardrail_allowed", False):
        return {
            "final_answer": state.get(
                "final_answer",
                "Your request could not be processed.",
            ),
            "workflow_status": "blocked",
        }

    specialist_data = {
        "intent": state.get("intent", ""),
        "hospital_results": state.get("hospital_results", ""),
        "doctor_results": state.get("doctor_results", ""),
        "appointment_result": state.get("appointment_result", ""),
        "drug_safety_result": state.get("drug_safety_result", ""),
        "medication_info_result": state.get("medication_info_result", ""),
        "health_information_result": state.get("health_information_result", ""),
        "icd_information_result": state.get("icd_information_result", ""),
        "workflow_status": state.get("workflow_status", ""),
    }

    prompt = f"""
You are the response-writing component of a demonstration
clinical information and hospital assistance application.

User request:
{state.get("user_input", "")}

Information returned by the specialist service:
{stringify_result(specialist_data)}

Instructions:

1. Use ONLY information explicitly supported by the specialist
   service results provided above.

2. Never supplement missing, incomplete, or irrelevant source
   information using your general medical knowledge.

3. If the returned health-information results do not contain
   relevant information answering the user's question, explicitly
   say that the available source did not provide a sufficient answer.

4. Do not invent symptoms, causes, treatments, medication doses,
   diagnoses, statistics, or medical recommendations.

5. Do not infer that a search result is relevant merely because
   it was returned by the search service.

6. Do not diagnose the user.

7. Do not prescribe, stop, or change medication.

8. Never claim a drug combination is safe because no interaction
   was found in a limited dataset.

9. Clearly identify incomplete or unavailable external service results.

10. Do not claim an appointment was booked or cancelled unless
    a confirmed booking or cancellation result is present.

11. If information is insufficient, say so rather than guessing.

12. Encourage consultation with a qualified healthcare professional
    for personal medical decisions.

13. Keep the response concise and factual.

This is a demonstration application, not a medical diagnostic service.
"""

    try:
        response = await llm.ainvoke(prompt)

        answer = getattr(response, "content", str(response))

        if not isinstance(answer, str):
            answer = stringify_result(answer)

        return {
            "final_answer": answer,
            "workflow_status": "completed",
        }

    except Exception as exc:
        return {
            "final_answer": (
                "The clinical information was retrieved, but the response "
                "could not be generated. Please try again. "
                f"Technical detail: {type(exc).__name__}: {exc}"
            ),
            "workflow_status": "response_error",
            "error": str(exc),
        }


# ---------------------------------------------------------
# 6. LANGGRAPH ROUTING
# ---------------------------------------------------------

def route_after_guardrail(state: ClinicalState) -> str:
    """Stop the workflow for blocked or emergency requests."""

    if not state.get("guardrail_allowed", False):
        return "end"

    if state.get("emergency_detected", False):
        return "end"

    return "supervisor"


def route_to_specialist(state: ClinicalState) -> str:
    """Route the supervisor decision to one specialist."""

    intent = state.get("intent", "")

    routes = {
        "hospital": "hospital",
        "drug_safety": "drug_safety",
        "medication_information": "medication_information",
        "health_information": "health_information",
        "icd_information": "icd_information",
    }

    return routes.get(intent, "health_information")


# ---------------------------------------------------------
# 7. BUILD THE CLINICAL GRAPH
# ---------------------------------------------------------

workflow = StateGraph(ClinicalState)

workflow.add_node("input_guardrail", input_guardrail)
workflow.add_node("supervisor", supervisor_agent)

workflow.add_node("hospital", hospital_agent)
workflow.add_node("drug_safety", drug_safety_agent)
workflow.add_node("medication_information", medication_information_agent)
workflow.add_node("health_information", health_information_agent)
workflow.add_node("icd_information", icd_information_agent)

workflow.add_node("final_response", final_response_agent)

workflow.add_edge(START, "input_guardrail")

workflow.add_conditional_edges(
    "input_guardrail",
    route_after_guardrail,
    {
        "end": END,
        "supervisor": "supervisor",
    },
)

workflow.add_conditional_edges(
    "supervisor",
    route_to_specialist,
    {
        "hospital": "hospital",
        "drug_safety": "drug_safety",
        "medication_information": "medication_information",
        "health_information": "health_information",
        "icd_information": "icd_information",
    },
)

workflow.add_edge("hospital", "final_response")
workflow.add_edge("drug_safety", "final_response")
workflow.add_edge("medication_information", "final_response")
workflow.add_edge("health_information", "final_response")
workflow.add_edge("icd_information", "final_response")

workflow.add_edge("final_response", END)

clinical_graph = workflow.compile()


# ---------------------------------------------------------
# 8. PUBLIC BACKEND FUNCTION
# ---------------------------------------------------------

async def run_clinical_agent(
    user_input: str,
    thread_id: str | None = None,
) -> dict:
    """
    Run the clinical LangGraph workflow.

    Persistence and human review will be added in later phases.
    """

    initial_state: ClinicalState = {
        "user_input": user_input,
        "thread_id": thread_id or "",
        "guardrail_allowed": False,
        "emergency_detected": False,
        "workflow_status": "started",
    }

    try:
        result = await clinical_graph.ainvoke(initial_state)

        return {
    "thread_id": thread_id or "",
    "answer": result.get("final_answer", ""),
    "intent": result.get("intent", ""),
    "selected_agents": result.get("selected_agents", []),
    "workflow_status": result.get("workflow_status", ""),
    "emergency_detected": result.get("emergency_detected", False),
    "emergency_reason": result.get("emergency_reason", ""),
    "guardrail_reason": result.get("guardrail_reason", ""),
    "input_validation_status": result.get(
        "input_validation_status", ""
    ),
    "input_risk_flags": result.get("input_risk_flags", []),
    "prompt_injection_detected": result.get(
        "prompt_injection_detected", False
    ),
    "harmful_request_detected": result.get(
        "harmful_request_detected", False
    ),
    "supervisor_reasoning": result.get("supervisor_reasoning", ""),
}

    except Exception as exc:
        return {
            "thread_id": thread_id or "",
            "answer": (
                "The clinical workflow encountered an error. "
                "Please try again."
            ),
            "workflow_status": "error",
            "error": f"{type(exc).__name__}: {exc}",
        }
