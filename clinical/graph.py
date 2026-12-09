"""Graph routing, build_graph, the graph holder and run_clinical_agent turn handling."""

import asyncio
import time
import uuid
from contextlib import asynccontextmanager

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import StateGraph, START, END
from langgraph.types import Command

from clinical.core import (
    ClinicalState,
    _deadline_var,
    _request_id_var,
    logger,
    request_deadline_seconds,
)
from clinical.guardrails import input_guardrail
from clinical.router import supervisor_agent
from clinical.triage import (
    route_after_triage,
    rule_based_triage,
    triage_classifier,
)
from clinical.appointments import (
    appointment_action,
    classify_confirmation_reply,
    is_affirmative_reply,
)
from clinical.answer import final_response_agent, output_guardrail
from clinical.specialists import specialist_orchestrator


def route_after_guardrail(state: ClinicalState) -> str:
    """Stop blocked or emergency requests before specialist execution."""

    if not state.get("guardrail_allowed", False):
        return "end"

    # Emergencies continue to triage_classifier (rules only), then end.
    return "triage"


def route_after_final_response(state: ClinicalState) -> str:
    """Send staged write actions to the confirmation node."""

    if state.get("pending_action"):
        return "appointment_action"

    return "end"


def build_graph(checkpointer=None):
    """Compile the clinical workflow with the given checkpointer."""

    workflow = StateGraph(ClinicalState)

    workflow.add_node("input_guardrail", input_guardrail)
    workflow.add_node("triage_classifier", triage_classifier)
    workflow.add_node("supervisor", supervisor_agent)
    workflow.add_node("specialist_orchestrator", specialist_orchestrator)
    workflow.add_node("final_response", final_response_agent)
    workflow.add_node("output_guardrail", output_guardrail)
    workflow.add_node("appointment_action", appointment_action)

    workflow.add_edge(START, "input_guardrail")

    workflow.add_conditional_edges(
        "input_guardrail",
        route_after_guardrail,
        {
            "end": END,
            "triage": "triage_classifier",
        },
    )

    workflow.add_conditional_edges(
        "triage_classifier",
        route_after_triage,
        {
            "end": END,
            "supervisor": "supervisor",
        },
    )

    workflow.add_edge("supervisor", "specialist_orchestrator")
    workflow.add_edge("specialist_orchestrator", "final_response")
    workflow.add_edge("final_response", "output_guardrail")

    workflow.add_conditional_edges(
        "output_guardrail",
        route_after_final_response,
        {
            "end": END,
            "appointment_action": "appointment_action",
        },
    )

    workflow.add_edge("appointment_action", END)

    return workflow.compile(checkpointer=checkpointer)


# Default graph: in-memory checkpoints. app.py replaces it at startup
# with the configured checkpointer (see CHECKPOINTER in .env.example).
clinical_graph = build_graph(InMemorySaver())
_active_graph = clinical_graph


def set_clinical_graph(graph) -> None:
    global _active_graph
    _active_graph = graph


def get_clinical_graph():
    return _active_graph


# Fields produced during one turn. They are reset at the start of every
# new request so results from an earlier turn on the same thread
# (restored by the checkpointer) never leak into a new answer.
PER_TURN_DEFAULTS: dict = {
    "request_id": "",
    "normalized_input": "",
    "guardrail_allowed": False,
    "guardrail_reason": "",
    "emergency_detected": False,
    "emergency_reason": "",
    "input_validation_status": "",
    "input_risk_flags": [],
    "prompt_injection_detected": False,
    "harmful_request_detected": False,
    "self_harm_detected": False,
    "emergency_info_topics": [],
    "intent": "",
    "selected_agents": [],
    "supervisor_reasoning": "",
    "specialist_errors": [],
    "triage_result": None,
    "drug_safety_result": "",
    "medication_info_result": "",
    "health_information_result": "",
    "icd_information_result": "",
    "hospital_results": "",
    "doctor_results": "",
    "available_slots": "",
    "appointment_result": "",
    "pending_action": None,
    "final_answer": "",
    "answer_source": "",
    "draft_answer": "",
    "protected_suffix": "",
    "output_guardrail_actions": [],
    "workflow_status": "started",
    "error": "",
}


def _format_clinical_result(
    result: dict,
    thread_id: str,
    pending_interrupt: dict | None = None,
    request_id: str = "",
) -> dict:
    """Format the result returned by the clinical workflow."""

    return {
        "thread_id": thread_id,
        "request_id": request_id,
        "answer": result.get("final_answer", ""),
        "intent": result.get("intent", ""),
        "selected_agents": result.get("selected_agents", []),
        "specialist_errors": result.get("specialist_errors", []),
        "workflow_status": (
            "awaiting_confirmation"
            if pending_interrupt
            else result.get("workflow_status", "")
        ),
        "awaiting_confirmation": bool(pending_interrupt),
        # Only what the user needs to decide: never params or patient data.
        "pending_confirmation": (
            {
                "action": pending_interrupt.get("action"),
                "summary": pending_interrupt.get("summary"),
                "action_id": pending_interrupt.get("action_id"),
                "expires_at": pending_interrupt.get("expires_at"),
            }
            if pending_interrupt
            else None
        ),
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
        "self_harm_detected": result.get("self_harm_detected", False),
        "supervisor_reasoning": result.get("supervisor_reasoning", ""),
        "triage": _public_triage(result.get("triage_result")),
        "output_guardrail_actions": result.get(
            "output_guardrail_actions", []
        ),
    }


def _public_triage(triage) -> dict | None:
    """API view of triage_result: the documented fields only."""

    if not isinstance(triage, dict):
        return None

    return {
        **{
            key: triage.get(key)
            for key in ("urgency", "red_flags", "rationale", "confidence")
        },
        "assessed": triage.get("assessed", True),
    }


async def _pending_interrupt(graph, config: dict) -> dict | None:
    """Return the payload of this thread's pending confirmation, if any."""

    snapshot = await graph.aget_state(config)

    for item in snapshot.interrupts or ():
        if isinstance(item.value, dict) and item.value.get("action"):
            return item.value

    return None


# Requests on the same thread run one at a time, so two concurrent
# confirmations cannot both resume the same interrupt. This protects a
# single process only; with several workers the DB-level double-booking
# guard is the backstop.
_thread_locks: dict[str, asyncio.Lock] = {}
_thread_lock_users: dict[str, int] = {}


@asynccontextmanager
async def thread_lock(thread_id: str):
    lock = _thread_locks.setdefault(thread_id, asyncio.Lock())
    _thread_lock_users[thread_id] = _thread_lock_users.get(thread_id, 0) + 1

    try:
        async with lock:
            yield
    finally:
        _thread_lock_users[thread_id] -= 1

        if _thread_lock_users[thread_id] == 0:
            del _thread_lock_users[thread_id]
            del _thread_locks[thread_id]


async def _start_turn(graph, config, user_input, thread_id, request_id):
    initial_state: ClinicalState = {
        **PER_TURN_DEFAULTS,
        "user_input": user_input,
        "thread_id": thread_id,
        "request_id": request_id,
    }

    # A new turn never writes (writes happen only on a confirmed resume,
    # which is not bounded here), so cancelling it at the deadline is safe.
    deadline = _deadline_var.get()
    remaining = (
        max(deadline - time.monotonic(), 0.01)
        if deadline is not None
        else None
    )

    try:
        result = await asyncio.wait_for(
            graph.ainvoke(initial_state, config), remaining
        )
    except TimeoutError:
        logger.warning("request deadline exceeded (request_id=%s)",
                       request_id)
        return {
            **_format_clinical_result({}, thread_id, None, request_id),
            "answer": (
                "This request took too long to complete. Please try again. "
                f"(Request ID: {request_id})"
            ),
            "workflow_status": "timeout",
        }

    return _format_clinical_result(
        result,
        thread_id,
        await _pending_interrupt(graph, config),
        request_id,
    )


async def _resume(graph, config, confirmed: bool, action_id):
    return await graph.ainvoke(
        Command(resume={"confirmed": confirmed, "action_id": action_id}),
        config,
    )


async def _answer_pending_action(
    graph,
    config: dict,
    pending: dict,
    user_input: str,
    confirm: bool | None,
    action_id: str | None,
    thread_id: str,
    request_id: str,
) -> dict:
    """Handle a message on a thread that has a pending confirmation."""

    noun = "booking" if pending.get("action") == "book" else "cancellation"

    # The reply still passes the input guardrail: an emergency or a
    # blocked message cancels the pending action and is answered as usual.
    guard = await input_guardrail({"user_input": user_input})

    if guard["workflow_status"] in (
        "emergency_warning", "self_harm_support", "blocked"
    ):
        await _resume(graph, config, False, None)
        response = _format_clinical_result(
            {**guard, "triage_result": rule_based_triage(user_input)},
            thread_id, None, request_id,
        )
        response["answer"] = (
            f"{guard['final_answer']}\n\n"
            "Your pending appointment request was not confirmed and has "
            "been cancelled."
        )
        return response

    if confirm is not None:
        # Button: valid only together with the action_id it was shown for.
        result = await _resume(graph, config, confirm is True, action_id)
        return _format_clinical_result(
            result, thread_id, await _pending_interrupt(graph, config),
            request_id,
        )

    kind = classify_confirmation_reply(user_input)

    if kind == "confirm":
        # A typed yes confirms only the action pending right now.
        result = await _resume(graph, config, True, pending.get("action_id"))
    elif kind == "decline":
        result = await _resume(graph, config, False, None)
    else:
        # A new message: cancel the pending action, then answer the new
        # message normally (a new write request is staged in its place).
        await _resume(graph, config, False, None)
        response = await _start_turn(
            graph, config, user_input, thread_id, request_id
        )
        response["answer"] = (
            f"I cancelled your pending {noun}.\n\n{response['answer']}"
        )
        return response

    return _format_clinical_result(
        result, thread_id, await _pending_interrupt(graph, config), request_id
    )


async def run_clinical_agent(
    user_input: str,
    thread_id: str | None = None,
    confirm: bool | None = None,
    action_id: str | None = None,
) -> dict:
    """Run the clinical workflow and return the final response.

    confirm/action_id are the UI's explicit answer to a pending
    confirmation (True = confirm, False = cancel). With confirm=None the
    typed reply is classified instead.
    """

    thread_id = thread_id or uuid.uuid4().hex
    request_id = uuid.uuid4().hex[:12]
    _request_id_var.set(request_id)
    graph = get_clinical_graph()
    config = {"configurable": {"thread_id": thread_id}}

    async with thread_lock(thread_id):
        _deadline_var.set(time.monotonic() + request_deadline_seconds())

        try:
            pending = await _pending_interrupt(graph, config)

            if pending:
                return await _answer_pending_action(
                    graph, config, pending, user_input, confirm, action_id,
                    thread_id, request_id,
                )

            if confirm is not None or is_affirmative_reply(user_input):
                return {
                    **_format_clinical_result({}, thread_id, None, request_id),
                    "answer": (
                        "There is no pending appointment request to confirm "
                        "in this conversation."
                    ),
                    "workflow_status": "no_pending_action",
                }

            return await _start_turn(
                graph, config, user_input, thread_id, request_id
            )

        except Exception:
            logger.exception(
                "clinical workflow failed (request_id=%s)", request_id
            )
            message = (
                "The clinical workflow encountered an error. "
                f"Please try again. (Request ID: {request_id})"
            )
            return {
                "thread_id": thread_id,
                "request_id": request_id,
                "answer": message,
                "specialist_errors": [],
                "workflow_status": "error",
                "error": message,
            }
