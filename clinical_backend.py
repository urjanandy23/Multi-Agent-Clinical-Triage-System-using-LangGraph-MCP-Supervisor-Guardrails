


import asyncio
import json
import re
from typing import Any

from langgraph.graph import StateGraph, START, END

from clinical_guardrails import validate_clinical_input
from clinical_state import ClinicalState
from mcp_client import llm, get_clinical_tool


# =========================================================
# 1. GENERAL HELPERS
# =========================================================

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
        error_message = (
            f"The {tool_name} service could not complete the request. "
            f"Technical detail: {type(exc).__name__}: {exc}"
        )

        # Record MCP failures for the final response and public result.
        # This list is updated by specialist agents running concurrently.
        # Each specialist returns its own errors in its state update.
        return error_message


def is_service_error(result: str) -> bool:
    """Identify an error returned by call_mcp_tool."""

    return (
        "service could not complete the request" in result.lower()
        or "technical detail:" in result.lower()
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
    Compatibility helper for existing tests.

    The main workflow uses clinical_guardrails.py.
    This helper is not a validated medical triage algorithm.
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
            return True, (
                f"Potential emergency symptom detected: {phrase}"
            )

    return False, ""


# =========================================================
# 2. INPUT GUARDRAIL
# =========================================================

async def input_guardrail(state: ClinicalState) -> dict:
    """Validate user input before supervisor or specialist execution."""

    validation = validate_clinical_input(
        state.get("user_input", "")
    )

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
            "specialist_errors": [],
            "final_answer": (
                "Your message contains language that may indicate "
                "a medical emergency. Please contact emergency services "
                "immediately (112 in India) or go to the nearest emergency "
                "department. Do not wait for this application or an online "
                "response. This application cannot assess or rule out "
                "an emergency."
            ),
        }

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
            "specialist_errors": [],
            "final_answer": answer,
        }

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
        "specialist_errors": [],
        "workflow_status": "processing",
    }


# =========================================================
# 3. MULTI-AGENT SUPERVISOR
# =========================================================

AGENT_KEYWORDS = {
    "hospital_agent": [
        "hospital",
        "doctor",
        "physician",
        "cardiologist",
        "dermatologist",
        "clinic",
        "appointment",
        "available slot",
        "available doctor",
        "book an appointment",
        "cancel appointment",
        "medical center",
    ],

    "drug_safety_agent": [
        "interaction",
        "interactions",
        "interact",
        "drug combination",
        "medicine combination",
        "mix medicines",
        "mix medication",
        "take together",
        "taken together",
        "combine medicines",
        "combine medication",
        "drug safety",
    ],

    "medication_information_agent": [
        "medicine information",
        "medication information",
        "drug information",
        "medicine details",
        "medication details",
        "drug details",
        "side effects",
        "drug label",
        "medicine uses",
        "medication uses",
        "what is this medicine",
        "what is this medication",
        "tell me about the medicine",
        "tell me about the medication",
        "rxnorm",
    ],

    "icd_information_agent": [
        "icd",
        "icd-11",
        "icd11",
        "diagnosis code",
        "disease code",
        "classification code",
        "icd classification",
    ],

    "health_information_agent": [
        "health information",
        "symptom",
        "symptoms",
        "warning signs",
        "causes",
        "disease",
        "condition",
        "diabetes",
        "hypertension",
        "blood pressure",
        "heart disease",
        "asthma",
        "infection",
        "prevention",
        "health topic",
        "medical condition",
        "health condition",
    ],
}


def detect_requested_agents(text: str) -> list[str]:
    """
    Detect all specialist categories relevant to a request.

    This is transparent keyword-based routing, not medical reasoning.
    """

    normalized = text.lower()
    selected = []

    for agent_name, keywords in AGENT_KEYWORDS.items():
        if any(keyword in normalized for keyword in keywords):
            selected.append(agent_name)

    if not selected:
        selected.append("health_information_agent")

    return selected


async def supervisor_agent(state: ClinicalState) -> dict:
    """Select one or more specialists for the user's request."""

    text = state.get("normalized_input", "").strip()
    selected_agents = detect_requested_agents(text)

    if len(selected_agents) == 1:
        intent = selected_agents[0].replace("_agent", "")
        reasoning = (
            f"Selected {selected_agents[0]} "
            "based on the request keywords."
        )
    else:
        intent = "multi_intent"
        reasoning = (
            "The request contains multiple clinical or hospital-related "
            "topics. Selected specialists: "
            + ", ".join(selected_agents)
        )

    return {
        "intent": intent,
        "selected_agents": selected_agents,
        "supervisor_reasoning": reasoning,
        "workflow_status": "specialists_selected",
    }


# =========================================================
# 4. SPECIALIST AGENTS
# =========================================================

async def hospital_agent(state: ClinicalState) -> dict:
    """Search hospital and doctor records."""

    text = state.get("normalized_input", "")
    lowered = text.lower()
    errors = []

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
            "specialist_errors": errors,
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
            {
                "city": extract_city(text),
                "hospital_name": "",
            },
        )

        if is_service_error(hospital_result):
            errors.append(
                "hospital_agent: " + hospital_result
            )

        return {
            "hospital_results": hospital_result,
            "appointment_result": result,
            "workflow_status": "awaiting_confirmation",
            "specialist_errors": errors,
        }

    if "doctor" in lowered or "specialist" in lowered:
        result = await call_mcp_tool(
            "hospital_db",
            "search_doctors",
            {
                "specialization": "",
                "hospital_name": "",
            },
        )

        if is_service_error(result):
            errors.append("hospital_agent: " + result)

        return {
            "doctor_results": result,
            "hospital_results": result,
            "specialist_errors": errors,
        }

    result = await call_mcp_tool(
        "hospital_db",
        "search_hospitals",
        {
            "city": extract_city(text),
            "hospital_name": "",
        },
    )

    if is_service_error(result):
        errors.append("hospital_agent: " + result)

    return {
        "hospital_results": result,
        "specialist_errors": errors,
    }


async def drug_safety_agent(state: ClinicalState) -> dict:
    """Check the local demonstration drug-interaction dataset."""

    result = await call_mcp_tool(
        "drug_safety",
        "list_known_interactions",
        {},
    )

    errors = []

    if is_service_error(result):
        errors.append("drug_safety_agent: " + result)

    return {
        "drug_safety_result": (
            "Known interactions in the local demonstration dataset:\n"
            + result
            + "\n\nThis dataset is not exhaustive or validated for "
            "clinical decision-making. A missing interaction does not "
            "mean that a drug combination is safe."
        ),
        "specialist_errors": errors,
    }


async def medication_information_agent(
    state: ClinicalState,
) -> dict:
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
            "specialist_errors": [],
        }

    rxnorm_result = await call_mcp_tool(
        "rxnorm",
        "get_rxnorm_drug_details",
        {
            "medication_name": medication,
        },
    )

    fda_result = await call_mcp_tool(
        "openfda",
        "search_fda_drug_labels",
        {
            "drug_name": medication,
            "limit": 3,
        },
    )

    errors = []

    if is_service_error(rxnorm_result):
        errors.append("RxNorm service: " + rxnorm_result)

    if is_service_error(fda_result):
        errors.append("FDA label service: " + fda_result)

    return {
        "medication_info_result": (
            f"Medication: {medication}\n\n"
            f"RxNorm information:\n{rxnorm_result}\n\n"
            f"FDA label information:\n{fda_result}"
        ),
        "specialist_errors": errors,
    }


async def health_information_agent(state: ClinicalState) -> dict:
    """Search MedlinePlus for general health information."""

    query = state.get("normalized_input", "").strip()

    result = await call_mcp_tool(
        "medlineplus",
        "search_health_topics",
        {
            "query": query,
            "language": "en",
        },
    )

    errors = []

    if is_service_error(result):
        errors.append("MedlinePlus service: " + result)

    return {
        "health_information_result": result,
        "specialist_errors": errors,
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
        {
            "search_term": search_term,
        },
    )

    errors = []

    if is_service_error(result):
        errors.append("WHO ICD-11 service: " + result)

    return {
        "icd_information_result": result,
        "specialist_errors": errors,
    }


# =========================================================
# 5. PARALLEL SPECIALIST ORCHESTRATION
# =========================================================

SPECIALIST_FUNCTIONS = {
    "hospital_agent": hospital_agent,
    "drug_safety_agent": drug_safety_agent,
    "medication_information_agent": medication_information_agent,
    "health_information_agent": health_information_agent,
    "icd_information_agent": icd_information_agent,
}


async def specialist_orchestrator(state: ClinicalState) -> dict:
    """
    Execute selected specialist agents concurrently.

    Each specialist returns its own result and errors.
    Failures in one specialist do not prevent other specialists
    from completing.
    """

    selected_agents = state.get("selected_agents", [])

    if not selected_agents:
        selected_agents = ["health_information_agent"]

    async def run_one_specialist(agent_name: str):
        agent_function = SPECIALIST_FUNCTIONS.get(agent_name)

        if agent_function is None:
            return (
                agent_name,
                {},
                [f"Unknown specialist: {agent_name}"],
            )

        try:
            result = await agent_function(state)

            errors = result.pop("specialist_errors", [])

            return agent_name, result, errors

        except Exception as exc:
            return (
                agent_name,
                {},
                [
                    f"{agent_name} failed: "
                    f"{type(exc).__name__}: {exc}"
                ],
            )

    results = await asyncio.gather(
        *[
            run_one_specialist(agent_name)
            for agent_name in selected_agents
        ]
    )

    combined_updates = {}
    specialist_errors = []

    for agent_name, result, errors in results:
        combined_updates.update(result)
        specialist_errors.extend(errors)

    combined_updates["specialist_errors"] = specialist_errors

    # Hospital agent alone may set this status.
    # Preserve appointment confirmation requirements.
    if state.get("workflow_status") == "awaiting_confirmation":
        combined_updates["workflow_status"] = "awaiting_confirmation"

    elif any(
        "awaiting_confirmation" in str(value).lower()
        for key, value in combined_updates.items()
        if key == "appointment_result"
    ):
        combined_updates["workflow_status"] = "awaiting_confirmation"

    elif specialist_errors:
        combined_updates["workflow_status"] = (
            "specialists_completed_with_errors"
        )

    else:
        combined_updates["workflow_status"] = "specialists_completed"

    return combined_updates


# =========================================================
# 6. GUARDED FINAL RESPONSE
# =========================================================

async def final_response_agent(state: ClinicalState) -> dict:
    """Create a cautious response using specialist service results."""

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
        "selected_agents": state.get("selected_agents", []),
        "specialist_errors": state.get("specialist_errors", []),
        "hospital_results": state.get("hospital_results", ""),
        "doctor_results": state.get("doctor_results", ""),
        "appointment_result": state.get("appointment_result", ""),
        "drug_safety_result": state.get("drug_safety_result", ""),
        "medication_info_result": state.get(
            "medication_info_result", ""
        ),
        "health_information_result": state.get(
            "health_information_result", ""
        ),
        "icd_information_result": state.get(
            "icd_information_result", ""
        ),
        "workflow_status": state.get("workflow_status", ""),
    }

    prompt = f"""
You are the response-writing component of a demonstration
clinical information and hospital assistance application.

User request:
{state.get("user_input", "")}

Information returned by the specialist services:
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

14. Multiple specialists may contribute information to one response.
    Keep their findings clearly distinguished when necessary.

15. If one specialist fails, do not pretend its task was completed.

16. Do not fill gaps in one specialist's results using another
    specialist's unrelated results.

17. If specialist_errors contains an error, clearly disclose
    the relevant service limitation.

This is a demonstration application, not a medical diagnostic service.
Source accuracy takes priority over producing a complete answer.
"""

    try:
        response = await llm.ainvoke(prompt)

        answer = getattr(response, "content", str(response))

        if not isinstance(answer, str):
            answer = stringify_result(answer)

        current_status = state.get("workflow_status", "")

        if current_status in [
            "awaiting_confirmation",
            "specialists_completed_with_errors",
        ]:
            final_status = current_status
        else:
            final_status = "completed"

        return {
            "final_answer": answer,
            "workflow_status": final_status,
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


# =========================================================
# 7. LANGGRAPH ROUTING
# =========================================================

def route_to_specialist(state: ClinicalState) -> str:
    """
    Backward-compatible routing helper for existing tests.

    Returns the first selected specialist.
    The actual workflow uses specialist_orchestrator
    to execute all selected specialists.
    """

    selected_agents = state.get("selected_agents", [])

    if not selected_agents:
        return "health_information_agent"

    return selected_agents[0]

def route_after_guardrail(state: ClinicalState) -> str:
    """Stop blocked or emergency requests before specialist execution."""

    if not state.get("guardrail_allowed", False):
        return "end"

    if state.get("emergency_detected", False):
        return "end"

    return "supervisor"


# =========================================================
# 8. BUILD THE CLINICAL GRAPH
# =========================================================

workflow = StateGraph(ClinicalState)

workflow.add_node("input_guardrail", input_guardrail)
workflow.add_node("supervisor", supervisor_agent)

workflow.add_node(
    "specialist_orchestrator",
    specialist_orchestrator,
)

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

workflow.add_edge(
    "supervisor",
    "specialist_orchestrator",
)

workflow.add_edge(
    "specialist_orchestrator",
    "final_response",
)

workflow.add_edge("final_response", END)

clinical_graph = workflow.compile()


# =========================================================
# 9. PUBLIC BACKEND FUNCTION
# =========================================================

async def run_clinical_agent(
    user_input: str,
    thread_id: str | None = None,
) -> dict:
    """
    Run the multi-agent clinical LangGraph workflow.

    Persistence and clinician review will be added in later phases.
    """

    initial_state: ClinicalState = {
        "user_input": user_input,
        "thread_id": thread_id or "",
        "guardrail_allowed": False,
        "emergency_detected": False,
        "workflow_status": "started",
        "specialist_errors": [],
    }

    try:
        result = await clinical_graph.ainvoke(initial_state)

        return {
            "thread_id": thread_id or "",
            "answer": result.get("final_answer", ""),
            "intent": result.get("intent", ""),
            "selected_agents": result.get("selected_agents", []),
            "specialist_errors": result.get(
                "specialist_errors", []
            ),
            "workflow_status": result.get("workflow_status", ""),
            "emergency_detected": result.get(
                "emergency_detected", False
            ),
            "emergency_reason": result.get("emergency_reason", ""),
            "guardrail_reason": result.get("guardrail_reason", ""),
            "input_validation_status": result.get(
                "input_validation_status", ""
            ),
            "input_risk_flags": result.get(
                "input_risk_flags", []
            ),
            "prompt_injection_detected": result.get(
                "prompt_injection_detected", False
            ),
            "harmful_request_detected": result.get(
                "harmful_request_detected", False
            ),
            "supervisor_reasoning": result.get(
                "supervisor_reasoning", ""
            ),
        }

    except Exception as exc:
        return {
            "thread_id": thread_id or "",
            "answer": (
                "The clinical workflow encountered an error. "
                "Please try again."
            ),
            "specialist_errors": [],
            "workflow_status": "error",
            "error": f"{type(exc).__name__}: {exc}",
        }
