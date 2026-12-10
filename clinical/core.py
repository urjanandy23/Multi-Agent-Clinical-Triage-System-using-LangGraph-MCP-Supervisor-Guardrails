"""Logging and audit, request context, LLM runtime, shared state and MCP call helpers."""

import asyncio
import contextvars
import json
import logging
import os
import random
import time
from typing import Any, TypedDict

import groq

from clinical.mcp_client import get_clinical_tool, get_llm


logger = logging.getLogger("clinical.backend")
# One line per booking / cancellation outcome, refused (429) request and
# emergency / self-harm escalation: event, outcome and booking reference
# only, never message text, a patient name or a contact.
audit_logger = logging.getLogger("clinical.audit")


def audit(event: str, outcome: str, reference: str | None) -> None:
    audit_logger.info("event=%s outcome=%s ref=%s",
                      event, outcome, reference or "none")

# Request id of the request being processed, for log lines written deep
# inside tools and specialists (asyncio tasks inherit it).
_request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar(
    "request_id", default="-"
)


# (env var, default seconds). Triage and router have deterministic
# fallbacks, so they get a short budget; the final answer gets more.
LLM_TIMEOUTS = {
    "triage": ("TRIAGE_LLM_TIMEOUT_SECONDS", 8.0),
    "router": ("ROUTER_LLM_TIMEOUT_SECONDS", 8.0),
    "final": ("LLM_TIMEOUT_SECONDS", 20.0),
}
LLM_MAX_RETRIES = 2
LLM_BACKOFF_BASE_SECONDS = 0.5

# Monotonic time by which the current request must be finished.
_deadline_var: contextvars.ContextVar[float | None] = contextvars.ContextVar(
    "request_deadline", default=None
)

# Indirection so tests can observe backoff without sleeping.
_backoff_sleep = asyncio.sleep


def _env_seconds(name: str, default: float) -> float:
    try:
        value = float(os.getenv(name, "").strip() or default)
    except ValueError:
        return default

    return value if value > 0 else default


def llm_timeout(purpose: str) -> float:
    return _env_seconds(*LLM_TIMEOUTS[purpose])


def request_deadline_seconds() -> float:
    return _env_seconds("REQUEST_DEADLINE_SECONDS", 45.0)


class LLMUnavailable(Exception):
    """Final LLM failure. kind: timeout | deadline | error (no provider text)."""

    def __init__(self, kind: str):
        super().__init__(kind)
        self.kind = kind


def is_transient_llm_error(exc: Exception) -> bool:
    """Timeouts, connection errors, 429 and 5xx. Never 400/401/403."""

    if isinstance(exc, (
        TimeoutError,
        groq.APIConnectionError,  # includes APITimeoutError
        groq.RateLimitError,
        groq.InternalServerError,
    )):
        return True

    status = getattr(exc, "status_code", None)
    return isinstance(status, int) and status >= 500


def llm_client():
    """get_llm(), with a missing key treated like an unavailable LLM, so
    requests fall back (keyword routing, degraded answer) instead of
    failing."""

    try:
        return get_llm()
    except EnvironmentError as exc:
        logger.warning("LLM not configured: GROQ_API_KEY is missing "
                       "(request_id=%s)", _request_id_var.get())
        raise LLMUnavailable("not_configured") from exc


async def invoke_llm(runnable, prompt, *, timeout: float, purpose: str):
    """ainvoke with a timeout, jittered retries and the request deadline."""

    request_id = _request_id_var.get()

    for attempt in range(LLM_MAX_RETRIES + 1):
        budget = timeout
        deadline = _deadline_var.get()

        if deadline is not None:
            remaining = deadline - time.monotonic()

            if remaining <= 0:
                logger.warning("LLM %s skipped: request deadline reached "
                               "(request_id=%s)", purpose, request_id)
                raise LLMUnavailable("deadline")

            budget = min(timeout, remaining)

        try:
            return await asyncio.wait_for(runnable.ainvoke(prompt), budget)

        except Exception as exc:
            kind = "timeout" if isinstance(exc, TimeoutError) else "error"
            final = (
                not is_transient_llm_error(exc) or attempt == LLM_MAX_RETRIES
            )
            logger.warning(
                "LLM %s attempt %d failed: %s (request_id=%s)",
                purpose, attempt + 1, type(exc).__name__, request_id,
                exc_info=final,
            )

            if final:
                raise LLMUnavailable(kind) from exc

            # Full jitter: uniform in [0, base * 2^attempt].
            delay = random.uniform(0, LLM_BACKOFF_BASE_SECONDS * 2 ** attempt)

            if deadline is not None and time.monotonic() + delay >= deadline:
                raise LLMUnavailable("deadline") from exc

            await _backoff_sleep(delay)

    raise LLMUnavailable("error")  # not reached


class ClinicalState(TypedDict, total=False):
    """Shared state for the clinical LangGraph workflow."""

    user_input: str
    normalized_input: str
    thread_id: str
    request_id: str

    guardrail_allowed: bool
    guardrail_reason: str
    emergency_detected: bool
    emergency_reason: str

    input_validation_status: str
    input_risk_flags: list[str]
    prompt_injection_detected: bool
    harmful_request_detected: bool
    self_harm_detected: bool
    # Red-flag topics asked about as questions: answered normally,
    # with emergency_warning_note() appended outside the LLM text.
    emergency_info_topics: list[str]

    intent: str
    selected_agents: list[str]
    supervisor_reasoning: str
    specialist_errors: list[str]

    triage_result: dict | None  # TriageResult
    drug_safety_result: str
    medication_info_result: str
    health_information_result: str
    icd_information_result: str

    hospital_results: str
    doctor_results: str
    available_slots: str
    appointment_result: str

    # A booking or cancellation waiting for the user's confirmation on
    # this thread. Set by hospital_agent, consumed by appointment_action.
    pending_action: dict | None

    final_answer: str

    # Set by final_response for output_guardrail: "llm" prose is
    # checked; "verbatim" and "degraded" answers pass unchanged.
    answer_source: str
    draft_answer: str
    # Appended after the check, never modified: the warning-signs note and
    # a staged booking/cancellation summary.
    protected_suffix: str
    output_guardrail_actions: list[str]

    workflow_status: str
    error: str


def stringify_result(result: Any) -> str:
    """Convert MCP or LLM output into readable text."""

    if isinstance(result, str):
        return result

    if isinstance(result, list):
        output = []

        for item in result:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                text_content = item["text"]

                try:
                    parsed = json.loads(text_content)
                    output.append(
                        json.dumps(parsed, indent=2, ensure_ascii=False)
                    )
                except (TypeError, ValueError):
                    output.append(text_content)

            else:
                output.append(str(item))

        return "\n\n".join(output)

    try:
        return json.dumps(
            result,
            indent=2,
            ensure_ascii=False,
            default=str,
        )
    except (TypeError, ValueError):
        return str(result)


def service_error(service: str, kind: str) -> str:
    """Structured tool-call failure. Never carries exception text."""

    return json.dumps({"error": True, "service": service, "kind": kind})


def is_service_error(result: str) -> bool:
    """True for a structured call_mcp_tool failure or an API error object."""

    try:
        parsed = json.loads(result)

        if isinstance(parsed, dict) and parsed.get("error"):
            return True

    except (TypeError, ValueError):
        pass

    return False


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
        # Details stay in the server log; callers get a structured error.
        logger.exception(
            "MCP tool %s.%s failed (request_id=%s)",
            server_name, tool_name, _request_id_var.get(),
        )
        kind = (
            "timeout"
            if isinstance(exc, (TimeoutError, asyncio.TimeoutError))
            else "unavailable"
        )
        return service_error(server_name, kind)


def parse_tool_json(result: str) -> Any:
    """Parse a JSON tool result; return None if it is not JSON."""
    try:
        return json.loads(result)
    except (TypeError, ValueError):
        return None
