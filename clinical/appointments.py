"""Booking and cancel staging, slots, hospital_agent, confirmation replies and appointment_action."""

import os
import re
import time
import uuid
from datetime import datetime, timezone

from langchain_core.runnables import RunnableConfig
from langgraph.types import interrupt

from clinical.intent import (
    EMAIL,
    appointment_help_text,
    detect_appointment_intent,
    detect_write_intents,
    is_booking_reference,
    normalize_contact,
)
from clinical import core
from clinical.core import (
    ClinicalState,
    audit,
    is_service_error,
    parse_tool_json,
)
from clinical.guardrails import normalize_input
from clinical.router import extract_city


APPOINTMENT_TIMEZONE_OFFSET = "+05:30"

KNOWN_SPECIALIZATIONS = [
    "cardiologist",
    "dermatologist",
    "general physician",
    "neurologist",
    "pediatrician",
    "orthopedic",
]


def current_time() -> float:
    """Wall-clock seconds; a separate function so tests can control it."""
    return time.time()


def pending_action_ttl_seconds() -> int:
    return int(os.getenv("PENDING_ACTION_TTL_SECONDS", "600"))


def extract_patient_name(text: str) -> str:
    """Read 'Patient name: X' or a trailing 'for <Capitalised Name>'."""

    match = re.search(
        r"\bpatient\s*name\s*[:=]\s*([^,;.]+)",
        text,
        re.IGNORECASE,
    )

    if match:
        return match.group(1).strip()

    match = re.search(
        r"\bfor\s+(?:patient\s+)?"
        r"([A-Z][A-Za-z'-]*(?:\s+[A-Z][A-Za-z'-]*){0,4})\s*[.!]?\s*$",
        text,
    )

    return match.group(1).strip() if match else ""


def extract_doctor_name(text: str) -> str:
    """Read a doctor's name written as 'Dr. Meera Patel' or 'Doctor Meera'."""

    match = re.search(
        r"\b(?i:dr\.?|doctor)\s+([A-Z][A-Za-z'-]+(?:\s+[A-Z][A-Za-z'-]+){0,2})",
        text,
    )

    # "Dr. Meera Patel's slots": the possessive is not part of the name.
    return re.sub(r"'s$", "", match.group(1).strip()) if match else ""


CONTACT_VALUE = re.compile(
    r"\b(?:contact|phone|mobile|email|e-mail)"
    r"(?:\s*(?:number|no\.?|id))?\s*[:=]?\s*"
    r"(\S+@\S+|\(?\+?\d[\d\s().-]*\d|\S+)",
    re.IGNORECASE,
)


def extract_contact(text: str) -> str | None:
    """Normalised phone or email from 'contact: ...', 'phone ...',
    'email ...' or a bare email address; None when absent or invalid."""

    match = CONTACT_VALUE.search(text)

    if match:
        return normalize_contact(match.group(1).rstrip(".,;"))

    email = EMAIL.search(text.lower())
    return normalize_contact(email.group(0)) if email else None


def mask_contact(contact: str) -> str:
    if "@" in contact:
        name, domain = contact.split("@", 1)
        return f"{name[:1]}***@{domain}"
    return "*" * (len(contact) - 4) + contact[-4:]


def awaiting_confirmation_result(
    state: ClinicalState,
    action: str,
    params: dict,
    summary: str,
) -> dict:
    """Store a validated write action in state; nothing is executed yet.

    The action is bound to this conversation (thread_id) and gets its own
    random action_id, so a confirmation can only ever approve the exact
    action the user was shown.
    """

    thread_id = state.get("thread_id")

    if not thread_id:
        return awaiting_details_result(
            "This request could not be started because the conversation "
            "could not be identified. Please try again.",
            ["hospital_agent: no thread_id; write action not staged"],
        )

    created_at = current_time()

    pending = {
        "action": action,
        "params": params,
        "summary": summary,
        "thread_id": thread_id,
        "action_id": uuid.uuid4().hex,
        "created_at": created_at,
        "expires_at": datetime.fromtimestamp(
            created_at + pending_action_ttl_seconds(), tz=timezone.utc
        ).isoformat(),
    }

    return {
        "appointment_result": (
            "Please confirm the following request:\n\n"
            + "\n".join(f"- {line}" for line in summary.splitlines())
            + "\n\n"
            "Reply 'yes' or 'I confirm' (or use the Confirm button) to "
            "proceed. Any other reply cancels this request."
        ),
        "pending_action": pending,
        "workflow_status": "awaiting_confirmation",
        "specialist_errors": [],
    }


def awaiting_details_result(message: str, errors: list | None = None) -> dict:
    return {
        "appointment_result": message,
        "workflow_status": "awaiting_details",
        "specialist_errors": errors or [],
    }


async def resolve_doctor(text: str) -> tuple[dict | None, str]:
    """Find exactly one doctor from an ID, a name or a specialization.

    Returns (doctor, message). doctor is None when the message explains
    why no single doctor could be chosen.
    """

    id_match = re.search(
        r"\bdoctor\s*(?:id)?\s*[:#]?\s*(\d+)\b",
        text,
        re.IGNORECASE,
    )

    if id_match:
        return {"doctor_id": int(id_match.group(1))}, ""

    doctor_name = extract_doctor_name(text)
    lowered = text.lower()
    specialization = next(
        (item for item in KNOWN_SPECIALIZATIONS if item in lowered),
        "",
    )

    if not doctor_name and not specialization:
        return None, ""

    result = await core.call_mcp_tool(
        "hospital_db",
        "search_doctors",
        {
            "specialization": "" if doctor_name else specialization,
            "hospital_name": "",
            "doctor_name": doctor_name,
        },
    )

    doctors = parse_tool_json(result)

    if is_service_error(result) or not isinstance(doctors, list):
        return None, (
            "The doctor directory could not be searched right now. "
            "Please try again later."
        )

    requested = f"Dr. {doctor_name}" if doctor_name else specialization

    if not doctors:
        return None, f"No doctor matching '{requested}' was found."

    if len(doctors) > 1:
        options = "\n".join(
            f"- {item.get('doctor_name')} ({item.get('department')}, "
            f"{item.get('hospital')})"
            for item in doctors
        )
        return None, (
            f"More than one doctor matches '{requested}'. "
            f"Please say which one you mean:\n{options}"
        )

    return doctors[0], ""


async def prepare_booking(state: ClinicalState, text: str) -> dict:
    """Validate a booking request and stage it for confirmation."""

    date_match = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", text)
    time_match = re.search(r"\b(\d{1,2}):(\d{2})\b", text)
    patient_name = extract_patient_name(text)
    contact = extract_contact(text)

    doctor, doctor_message = await resolve_doctor(text)

    if doctor_message:
        return awaiting_details_result(doctor_message)

    if not all([doctor, date_match, time_match, patient_name, contact]):
        return awaiting_details_result(
            "To book an appointment, provide the doctor (name or ID), "
            "date (YYYY-MM-DD), time (HH:MM), patient name "
            "using 'Patient name: ...', and a contact phone number or "
            "email using 'Contact: ...' (needed later to cancel). "
            "The booking will require your explicit confirmation."
        )

    appointment_date = date_match.group(1)
    appointment_at = (
        f"{appointment_date}T"
        f"{int(time_match.group(1)):02d}:"
        f"{time_match.group(2)}:00{APPOINTMENT_TIMEZONE_OFFSET}"
    )

    try:
        requested_slot = datetime.fromisoformat(appointment_at)
    except ValueError:
        return awaiting_details_result(
            "The date or time is not valid. Use YYYY-MM-DD and HH:MM."
        )

    # Check availability before asking for confirmation.
    slots_result = await core.call_mcp_tool(
        "hospital_db",
        "find_available_slots",
        {
            "doctor_id": doctor["doctor_id"],
            "appointment_date": appointment_date,
        },
    )

    slots_data = parse_tool_json(slots_result)

    if (
        is_service_error(slots_result)
        or not isinstance(slots_data, dict)
    ):
        return awaiting_details_result(
            "Appointment availability could not be checked right now, "
            "so the booking was not started. Please try again later.",
            ["hospital_agent: availability check failed"],
        )

    available = slots_data.get("available_slots") or []

    available_times = []

    for slot in available:
        try:
            available_times.append(datetime.fromisoformat(slot))
        except (TypeError, ValueError):
            continue

    doctor_label = (
        slots_data.get("doctor_name")
        or doctor.get("doctor_name")
        or f"doctor ID {doctor['doctor_id']}"
    )

    if requested_slot not in available_times:
        if available_times:
            listed = ", ".join(
                slot.strftime("%H:%M") for slot in available_times
            )
            message = (
                f"{requested_slot.strftime('%H:%M')} on {appointment_date} "
                f"is not available for {doctor_label}. "
                f"Available times on that date: {listed}."
            )
        else:
            message = (
                f"{doctor_label} has no available slots on "
                f"{appointment_date}."
            )

        return awaiting_details_result(message)

    hospital = slots_data.get("hospital") or doctor.get("hospital") or ""

    summary = (
        f"Book an appointment with {doctor_label}"
        + (f" ({hospital})" if hospital else "")
        + f"\nDate: {appointment_date}"
        + f"\nTime: {requested_slot.strftime('%H:%M')}"
        + f"\nPatient: {patient_name}"
        + f"\nContact: {mask_contact(contact)}"
    )

    return awaiting_confirmation_result(
        state,
        "book",
        {
            "doctor_id": doctor["doctor_id"],
            "patient_name": patient_name,
            "patient_contact": contact,
            "appointment_at": appointment_at,
            "reason": "Appointment booked through Clinical Triage Agent",
        },
        summary,
    )


ONE_WRITE_ACTION_MESSAGE = (
    "I can handle one booking or cancellation at a time. "
    "Which one would you like to do first?"
)


CANCEL_DETAILS_MESSAGE = (
    "To cancel, send the booking reference you were given when booking "
    "and the contact used for the booking, for example: "
    "'Cancel booking <booking reference>, contact <phone or email>'. "
    "Appointment numbers are not accepted."
)


def extract_booking_reference(text: str) -> str | None:
    for token in re.findall(r"\b[A-Za-z0-9]{10}\b", text):
        if is_booking_reference(token):
            return token.upper()
    return None


async def prepare_cancellation(state: ClinicalState, text: str) -> dict:
    """Look the appointment up (read-only) and stage its cancellation.

    Needs the booking reference plus the contact given at booking; a
    guessed integer ID is never looked up.
    """

    reference = extract_booking_reference(text)
    contact = extract_contact(text)

    if reference is None or contact is None:
        audit("cancel", "missing_details", reference)
        return awaiting_details_result(CANCEL_DETAILS_MESSAGE)

    result = await core.call_mcp_tool(
        "hospital_db",
        "get_appointment",
        {"booking_reference": reference, "patient_contact": contact},
    )
    record = parse_tool_json(result)

    if not isinstance(record, dict) or record.get("error") is True:
        return awaiting_details_result(
            "The appointment could not be looked up right now, so nothing "
            "was cancelled. Please try again later.",
            ["hospital_agent: get_appointment failed"],
        )

    if record.get("error"):
        audit("cancel", "no_match", reference)
        return awaiting_details_result(
            "No active appointment matches that booking reference and "
            "contact. Please check both."
        )

    status = record.get("status")

    if status != "booked":
        return awaiting_details_result(
            f"Booking {reference} is not active (status: {status}), "
            "so it cannot be cancelled."
        )

    try:
        when = datetime.fromisoformat(record["appointment_at"])
    except (KeyError, TypeError, ValueError):
        return awaiting_details_result(
            "The appointment details could not be read, so nothing was "
            "cancelled. Please try again later.",
            ["hospital_agent: get_appointment returned an invalid time"],
        )

    if when <= datetime.now(timezone.utc):
        return awaiting_details_result(
            f"Booking {reference} is already in the past, so it "
            "cannot be cancelled here."
        )

    summary = (
        f"Cancel booking {reference} with {record.get('doctor_name')} "
        f"at {record.get('hospital')} on {when.strftime('%Y-%m-%d %H:%M')}?"
    )

    return awaiting_confirmation_result(
        state,
        "cancel",
        {"booking_reference": reference, "patient_contact": contact},
        summary,
    )


SLOT_DATE_MESSAGE = "Which date would you like? Please give it as YYYY-MM-DD."


async def find_slots(text: str) -> dict:
    """Read-only slot search; the doctor may be named or given by ID."""

    date_match = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", text)
    doctor, doctor_message = await resolve_doctor(text)

    if doctor_message:
        return awaiting_details_result(doctor_message)

    # Fixed question, so the model never offers an example date.
    if doctor and not date_match:
        return awaiting_details_result(SLOT_DATE_MESSAGE)

    if not doctor or not date_match:
        return {
            "available_slots": (
                "To check available slots, provide the doctor (name or ID) "
                "and the date in YYYY-MM-DD format."
            ),
            "specialist_errors": [],
        }

    result = await core.call_mcp_tool(
        "hospital_db",
        "find_available_slots",
        {
            "doctor_id": doctor["doctor_id"],
            "appointment_date": date_match.group(1),
        },
    )

    errors = []

    if is_service_error(result):
        errors.append("hospital_agent: " + result)

    # Fixed text from the tool's own fields; shown without the model.
    data = parse_tool_json(result)

    if isinstance(data, dict) and isinstance(data.get("available_slots"), list):
        who = data.get("doctor_name") or "this doctor"

        if data.get("hospital"):
            who += f" ({data['hospital']})"

        times = [slot[11:16] for slot in data["available_slots"]]
        result = (
            f"Available slots for {who} on {data['date']}:\n"
            + "\n".join(f"- {t}" for t in times)
            if times else f"No available slots for {who} on {data['date']}."
        )

    return {
        "available_slots": result,
        "specialist_errors": errors,
    }


async def hospital_agent(state: ClinicalState) -> dict:
    """Search hospital and doctor records."""

    text = state.get("normalized_input", "")
    lowered = text.lower()
    errors = []

    # Write requests (cancel/book) are only validated and staged here.
    # They run in appointment_action after an explicit confirmation.
    if len(detect_write_intents(text)) > 1:
        return awaiting_details_result(ONE_WRITE_ACTION_MESSAGE)

    intent = detect_appointment_intent(text)

    if intent == "cancel":
        return await prepare_cancellation(state, text)

    if intent == "book":
        return await prepare_booking(state, text)

    if intent == "slots":
        return await find_slots(text)

    help_text = appointment_help_text(text)

    if help_text:
        return awaiting_details_result(help_text)

    doctor_name = extract_doctor_name(text)

    if (
    doctor_name
    or "doctor" in lowered
    or "specialist" in lowered
    or any(
        item in lowered
        for item in [
            "cardiologist",
            "dermatologist",
            "neurologist",
            "pediatrician",
            "general physician",
            "orthopedic",
        ]
    )
):
        specialization = ""

        for item in [
            "cardiologist",
            "dermatologist",
            "general physician",
            "general medicine",
            "neurologist",
            "pediatrician",
            "orthopedic",
        ]:
            if item in lowered:
                specialization = item
                break

        hospital_match = re.search(
            r"\b(?:at|in)\s+(.+?)(?:\s+in\s+[A-Za-z][A-Za-z\s]*)?$",
            text,
            re.IGNORECASE,
        )

        hospital_name = ""
        if hospital_match:
            possible_name = hospital_match.group(1).strip().rstrip(".,!?")
            if "hospital" in possible_name.lower():
                hospital_name = possible_name

        result = await core.call_mcp_tool(
            "hospital_db",
            "search_doctors",
            {
                "specialization": specialization,
                "hospital_name": hospital_name,
                "doctor_name": doctor_name,
            },
        )

        if is_service_error(result):
            errors.append("hospital_agent: " + result)

        return {
            "doctor_results": result,
            "hospital_results": result,
            "specialist_errors": errors,
        }


    result = await core.call_mcp_tool(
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


# The whole reply must be one of these: an unconditional yes.
AFFIRMATIVE_REPLY_PATTERN = re.compile(
    r"(?:y|yes|yes please|yes,? i confirm|i confirm|confirm|confirmed|"
    r"yes,? (?:book|cancel)(?: it)?|confirm (?:booking|cancellation|it)|"
    r"go ahead|proceed)"
)

# Replies that start like an answer to the question but are not an
# unconditional yes: declines, hesitations and conditional yeses.
DECLINE_REPLY_PATTERN = re.compile(
    r"(?:no|nope|nah|don'?t|do not|wait|hold on|"
    r"not sure|not now|maybe|later|stop|"
    r"y|yes|yeah|yep|yup|ok|okay|sure|hmm+)\b"
)


def classify_confirmation_reply(text: str) -> str:
    """Classify a reply to a pending confirmation.

    "confirm": an unconditional yes; only this can approve the action.
    "decline": no, hesitation, conditional yes, or empty.
    "other":   a new, unrelated message (including a new write request).
    """

    cleaned = normalize_input(text or "").lower().strip(" .!")

    if not cleaned:
        return "decline"

    if AFFIRMATIVE_REPLY_PATTERN.fullmatch(cleaned):
        return "confirm"

    if detect_write_intents(cleaned):
        return "other"

    if DECLINE_REPLY_PATTERN.match(cleaned):
        return "decline"

    return "other"


def is_affirmative_reply(text: str) -> bool:
    """True only for a short, explicit yes/confirm reply."""

    return classify_confirmation_reply(text) == "confirm"


def format_action_result(action: str, result: str) -> tuple[str, str]:
    """Turn a write-tool result into (answer, workflow_status)."""

    noun = "booking" if action == "book" else "cancellation"
    data = parse_tool_json(result)

    if not isinstance(data, dict) or is_service_error(result):
        reason = (
            data.get("error")
            if isinstance(data, dict) and isinstance(data.get("error"), str)
            else "the hospital service could not complete the request"
        )
        return (
            f"The {noun} was not completed: {reason}",
            "appointment_action_failed",
        )

    lines = [data.get("message", f"The {noun} was completed.")]

    # Only these fields are shown; never patient name, contact or the
    # internal appointment ID, even if a tool returned them.
    for label, key in [
        ("Booking reference", "booking_reference"),
        ("Doctor", "doctor_name"),
        ("Date and time", "appointment_at"),
        ("Status", "status"),
    ]:
        if data.get(key) not in (None, ""):
            lines.append(f"- {label}: {data[key]}")

    status = (
        "appointment_booking_completed"
        if action == "book"
        else "appointment_cancellation_completed"
    )

    return "\n".join(lines), status


async def appointment_action(
    state: ClinicalState,
    config: RunnableConfig,
) -> dict:
    """Pause for confirmation, then run the staged write action.

    LangGraph re-runs this node from the top when it resumes, so all
    extraction and validation happens earlier (hospital_agent) and the
    staged action is read from checkpointed state.
    """

    pending = state.get("pending_action")

    if not pending:
        return {}

    # Only what the user needs to decide is surfaced; params (patient
    # name etc.) stay in checkpointed server state.
    decision = interrupt({
        "action": pending["action"],
        "summary": pending["summary"],
        "action_id": pending.get("action_id"),
        "expires_at": pending.get("expires_at"),
    })

    action = pending["action"]
    noun = "booking" if action == "book" else "cancellation"
    thread_id = (config.get("configurable") or {}).get("thread_id")

    # Every condition must hold; anything missing fails closed.
    confirmed = (
        isinstance(decision, dict)
        and decision.get("confirmed") is True
        and thread_id is not None
        and pending.get("thread_id") == thread_id
        and pending.get("action_id") is not None
        and decision.get("action_id") == pending.get("action_id")
    )

    if not confirmed:
        return {
            "pending_action": None,
            # This answer replaces the earlier turn's: not LLM prose.
            "output_guardrail_actions": [],
            "final_answer": (
                f"The {noun} request was not confirmed, so nothing was "
                "changed. Send a new request if you still want to "
                "proceed."
            ),
            "workflow_status": "appointment_action_cancelled",
        }

    if current_time() - pending["created_at"] > pending_action_ttl_seconds():
        return {
            "pending_action": None,
            # This answer replaces the earlier turn's: not LLM prose.
            "output_guardrail_actions": [],
            "final_answer": (
                "That request expired, please start again. "
                "Nothing was changed."
            ),
            "workflow_status": "appointment_action_expired",
        }

    tool_name = (
        "book_appointment" if action == "book" else "cancel_appointment"
    )

    result = await core.call_mcp_tool("hospital_db", tool_name, pending["params"])
    answer, status = format_action_result(action, result)

    data = parse_tool_json(result)
    audit(
        "booking" if action == "book" else "cancel",
        "failed" if status == "appointment_action_failed" else "success",
        (data.get("booking_reference") if isinstance(data, dict) else None)
        or pending["params"].get("booking_reference"),
    )

    update = {
        "pending_action": None,
        "output_guardrail_actions": [],
        "appointment_result": answer,
        "final_answer": answer,
        "workflow_status": status,
    }

    # specialist_errors has no append reducer: returning a list replaces
    # the stored one, so only write it when there is an error to add.
    if status == "appointment_action_failed":
        update["specialist_errors"] = list(
            state.get("specialist_errors") or []
        ) + [f"hospital_agent: {tool_name} failed"]

    return update
