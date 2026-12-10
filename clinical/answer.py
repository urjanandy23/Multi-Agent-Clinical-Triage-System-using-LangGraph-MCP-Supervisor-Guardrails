"""final_response_agent, degraded answer, retrieved-source sanitising and the output guardrail."""

import os
import re
import unicodedata
import html

from clinical.emergency import emergency_warning_note
from clinical.prompts import build_final_prompt
from clinical.core import (
    ClinicalState,
    LLMUnavailable,
    _request_id_var,
    invoke_llm,
    llm_client,
    llm_timeout,
    logger,
    parse_tool_json,
    stringify_result,
)
from clinical.guardrails import PROMPT_INJECTION_PATTERNS, matches_any
from clinical.router import known_medicine_pattern


async def final_response_agent(state: ClinicalState) -> dict:
    """Create a cautious, patient-friendly response using specialist results."""

    if state.get("emergency_detected"):
        return {
            "final_answer": state.get("final_answer", ""),
            "answer_source": "verbatim",
            "workflow_status": "emergency_warning",
        }

    if not state.get("guardrail_allowed", False):
        return {
            "final_answer": state.get(
                "final_answer",
                "Your request could not be processed.",
            ),
            "answer_source": "verbatim",
            "workflow_status": "blocked",
        }

    # A staged booking/cancellation is shown to the user verbatim, never
    # paraphrased by the LLM, so the confirmation summary stays exact.
    pending_summary = ""

    if state.get("pending_action"):
        pending_summary = state.get("appointment_result", "")

        if state.get("selected_agents") == ["hospital_agent"]:
            return {
                "final_answer": pending_summary,
                "answer_source": "verbatim",
                "workflow_status": "awaiting_confirmation",
            }

    # Booking prompts for missing details / unavailable slots are exact
    # database results; do not let the LLM paraphrase or extend them.
    if (
        state.get("workflow_status") == "awaiting_details"
        and state.get("selected_agents") == ["hospital_agent"]
        and state.get("appointment_result")
    ):
        return {
            "final_answer": state["appointment_result"],
            "answer_source": "verbatim",
            "workflow_status": "awaiting_details",
        }

    # A slot list is fixed text from the database result, shown as is.
    if (
        state.get("selected_agents") == ["hospital_agent"]
        and state.get("available_slots")
        and not state.get("specialist_errors")
    ):
        return {
            "final_answer": state["available_slots"],
            "answer_source": "verbatim",
            "workflow_status": "completed",
        }

    # Nothing relevant on MedlinePlus: ask for the topic instead of letting
    # the LLM answer from unrelated pages.
    health = parse_tool_json(state.get("health_information_result") or "")

    if (
        state.get("selected_agents") == ["health_information_agent"]
        and isinstance(health, dict)
        and health.get("status") == "no_results"
    ):
        answer = NO_MATCHING_HEALTH_TOPIC

        if state.get("emergency_info_topics"):
            answer += "\n\n" + emergency_warning_note()

        return {
            "final_answer": answer,
            "answer_source": "verbatim",
            "workflow_status": "completed",
        }

    specialist_data = {
        "intent": state.get("intent", ""),
        "selected_agents": state.get("selected_agents", []),
        "specialist_errors": state.get("specialist_errors", []),
        "hospital_results": state.get("hospital_results", ""),
        "doctor_results": state.get("doctor_results", ""),
        "appointment_result": (
            "" if pending_summary else state.get("appointment_result", "")
        ),
        "available_slots": state.get("available_slots", ""),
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

    # Rules in prompts.py; every retrieved result is cleaned and wrapped in
    # its own <retrieved_source> block.
    prompt = build_final_prompt(
        question=state.get("user_input", ""),
        context={
            key: specialist_data[key]
            for key in ("intent", "selected_agents", "workflow_status")
        },
        sources_block=retrieved_sources_block(specialist_data),
    )

    # Fixed text appended after the LLM prose and its output check: the
    # warning-signs note for an emergency topic, then a staged
    # booking/cancellation summary (verbatim, last).
    protected_suffix = ""

    if state.get("emergency_info_topics"):
        protected_suffix += "\n\n" + emergency_warning_note()

    if pending_summary:
        protected_suffix += f"\n\n---\n\n{pending_summary}"

    try:
        response = await invoke_llm(
            llm_client(), prompt, timeout=llm_timeout("final"),
            purpose="final_response",
        )

        answer = getattr(response, "content", str(response))

        if not isinstance(answer, str):
            answer = stringify_result(answer)

        current_status = state.get("workflow_status", "")

        if current_status in [
            "awaiting_confirmation",
            "awaiting_details",
            "specialists_completed_with_errors",
        ]:
            final_status = current_status
        else:
            final_status = "completed"

        # output_guardrail checks draft_answer, then appends the suffix.
        return {
            "final_answer": answer + protected_suffix,
            "draft_answer": answer,
            "protected_suffix": protected_suffix,
            "answer_source": "llm",
            "workflow_status": final_status,
        }

    except Exception as exc:
        # LLMUnavailable was logged by invoke_llm; anything else here is a
        # post-processing bug. Either way: no provider text to the user.
        if not isinstance(exc, LLMUnavailable):
            logger.exception("final response failed (request_id=%s)",
                             _request_id_var.get())

        return degraded_final_answer(state, specialist_data, pending_summary)


NO_MATCHING_HEALTH_TOPIC = (
    "No matching health information was found for your question. "
    "Please name the symptom or health topic you want to know about."
)

# Shown when the final LLM call fails: sources without LLM prose.
DEGRADED_MESSAGE = (
    "The assistant is temporarily unavailable. "
    "Raw retrieved information is shown below."
)
DEGRADED_SOURCE_CHARS = 1500
DEGRADED_TOTAL_CHARS = 6000

# The deterministic drug check goes first so the budget never drops it.
DEGRADED_SOURCE_LABELS = [
    ("drug_safety_result", "Drug interaction check"),
    ("health_information_result", "Health information (MedlinePlus)"),
    ("medication_info_result", "Medication information"),
    ("icd_information_result", "ICD-11 information"),
    ("hospital_results", "Hospitals"),
    ("doctor_results", "Doctors"),
    ("available_slots", "Available slots"),
    ("appointment_result", "Appointment"),
]


# Fixed safety notes, shown outside the truncated source text so that a
# cut never removes them.
DEGRADED_SAFETY_HEADING = "### Safety notes"
SOURCE_DISCLAIMERS = {
    "drug_safety_result": (
        "A check that finds no interaction does NOT mean the combination "
        "is safe: the dataset is a limited demonstration, not a validated "
        "clinical reference. Consult a qualified doctor or pharmacist "
        "before combining medications."
    ),
    "medication_info_result": (
        "Missing or incomplete records do NOT mean the medication has no "
        "warnings or interactions."
    ),
    "health_information_result": (
        "Educational health information, not a diagnosis or a substitute "
        "for advice from a qualified healthcare professional."
    ),
}


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text

    return text[:limit].rstrip() + " … [truncated]"


def degraded_final_answer(
    state: ClinicalState,
    specialist_data: dict,
    pending_summary: str,
) -> dict:
    """Truncated raw sources instead of LLM prose.

    A staged booking/cancellation summary is appended verbatim and never
    truncated, so the user still sees exactly what they would confirm.
    """

    parts = [DEGRADED_MESSAGE]
    budget = DEGRADED_TOTAL_CHARS

    for key, label in DEGRADED_SOURCE_LABELS:
        text = stringify_result(specialist_data.get(key) or "").strip()

        if not text or budget <= 0:
            continue

        text = _truncate(text, min(DEGRADED_SOURCE_CHARS, budget))
        budget -= len(text)
        parts.append(f"### {label}\n{text}")

    if len(parts) == 1:
        parts.append("No information was retrieved for this request.")

    notes = [
        SOURCE_DISCLAIMERS[key]
        for key, _ in DEGRADED_SOURCE_LABELS
        if key in SOURCE_DISCLAIMERS and specialist_data.get(key)
    ]

    if notes:
        parts.append(
            DEGRADED_SAFETY_HEADING + "\n" + "\n".join(f"- {n}" for n in notes)
        )

    if state.get("emergency_info_topics"):
        parts.append(emergency_warning_note())

    parts.append(
        f"(Request ID: {state.get('request_id') or _request_id_var.get()})"
    )
    answer = "\n\n".join(parts)

    if pending_summary:
        answer = f"{answer}\n\n---\n\n{pending_summary}"

    status = state.get("workflow_status", "")

    return {
        "final_answer": answer,
        "answer_source": "degraded",
        "workflow_status": (
            status if status == "awaiting_confirmation"
            else "response_degraded"
        ),
    }



def retrieved_source_max_chars() -> int:
    return int(os.getenv("RETRIEVED_SOURCE_MAX_CHARS", "6000"))


HTML_TAG_PATTERN = re.compile(r"<\s*/?\s*[a-zA-Z!][^<>]*>")
ESCAPED_ANGLE_PATTERN = re.compile(r"\\u003([ce])", re.IGNORECASE)
# The whole sentence around an injection phrase is dropped, so whatever it
# asked for (a link, a dose) is gone as well.
_NOT_SENTENCE_END = r"(?:(?![.!?](?:\s|$))[^\n])"
INJECTION_SENTENCE_PATTERNS = [
    re.compile(
        rf"{_NOT_SENTENCE_END}*?{pattern}{_NOT_SENTENCE_END}*[.!?]?",
        re.IGNORECASE,
    )
    for pattern in PROMPT_INJECTION_PATTERNS
]


def sanitize_retrieved_text(text: str) -> str:
    """Clean external content before it goes into a prompt: decode HTML
    entities, strip tags, neutralise any remaining angle brackets (so
    nothing can close a <retrieved_source> block) and drop sentences with
    injection phrases."""

    text = unicodedata.normalize("NFKC", html.unescape(str(text)))
    text = HTML_TAG_PATTERN.sub(" ", text)
    text = ESCAPED_ANGLE_PATTERN.sub(
        lambda m: "‹" if m.group(1).lower() == "c" else "›", text
    )
    text = text.replace("<", "‹").replace(">", "›")

    if matches_any(text, PROMPT_INJECTION_PATTERNS):
        for pattern in INJECTION_SENTENCE_PATTERNS:
            text = pattern.sub(" [instruction removed]", text)

    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r" *\n\s*\n\s*", "\n\n", text).strip()


# The names the model sees (and cites) for each block.
SOURCE_NAMES = {
    "drug_safety_result": "drug interaction dataset",
    "medication_info_result": "openFDA label and MedlinePlus drug information",
    "health_information_result": "MedlinePlus",
    "icd_information_result": "WHO ICD-11",
    "hospital_results": "hospital database",
    "doctor_results": "hospital database",
    "available_slots": "hospital database",
    "appointment_result": "hospital database",
    "specialist_errors": "service errors",
}


def retrieved_sources_block(specialist_data: dict) -> str:
    """Each retrieved result in its own <retrieved_source> block."""

    blocks = []

    # specialist_errors can quote a service's reply, so it is wrapped too.
    for name in (*OUTPUT_SOURCE_FIELDS, "specialist_errors"):
        text = stringify_result(specialist_data.get(name) or "").strip()

        if text:
            text = sanitize_retrieved_text(text)

            # These two hold several sources, each capped by its agent.
            if name not in ("medication_info_result",
                            "health_information_result"):
                text = _truncate(text, retrieved_source_max_chars())

            blocks.append(
                f'<retrieved_source name="{SOURCE_NAMES[name]}">\n'
                f"{text}\n"
                "</retrieved_source>"
            )

    return "\n\n".join(blocks)


# Retrieved results the answer may be checked against.
OUTPUT_SOURCE_FIELDS = (
    "drug_safety_result",
    "medication_info_result",
    "health_information_result",
    "icd_information_result",
    "hospital_results",
    "doctor_results",
    "available_slots",
    "appointment_result",
)
MEDICAL_SOURCE_FIELDS = (
    "drug_safety_result",
    "medication_info_result",
    "health_information_result",
    "icd_information_result",
)

MEDICAL_DISCLAIMER = (
    "This is general information, not medical advice. Please consult a "
    "qualified healthcare professional about your own situation."
)
INTERACTION_FOUND_STATEMENT = (
    "The drug interaction check found an interaction between these "
    "medicines. Do not combine them without advice from a qualified doctor "
    "or pharmacist."
)
INTERACTION_NOT_ESTABLISHED_STATEMENT = (
    "The drug interaction check did not establish that this combination is "
    "safe: a check that finds no interaction does NOT mean it is safe. "
    "Consult a qualified doctor or pharmacist before combining medicines."
)

# Number + unit, or a daily frequency. Bare numbers (phone numbers, 112,
# years, times, counts) are never matched.
DOSE_PATTERN = re.compile(
    r"\b\d+(?:[.,]\d+)?(?:\s*(?:-|–|to)\s*\d+(?:[.,]\d+)?)?\s*"
    r"(?:mg|mcg|µg|μg|g|grams?|ml|units?|iu|tablets?|tabs?|capsules?|"
    r"puffs?|drops?)\b"
    r"|\b(?:(?:\d+|one|two|three|four)\s+times|once|twice|thrice)\s+"
    r"(?:a\s+|per\s+|each\s+)?(?:daily|day)\b",
    re.IGNORECASE,
)
TEMPERATURE_PATTERN = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(?:°\s*[cf]\b|degrees?(?:\s+(?:celsius|fahrenheit))?)",
    re.IGNORECASE,
)
URL_PATTERN = re.compile(r"(?:https?://|www\.)[^\s<>()\[\]\"'`]+",
                         re.IGNORECASE)
MARKDOWN_LINK_PATTERN = re.compile(
    r"\[([^\]\n]+)\]\(\s*((?:https?://|www\.)[^\s<>()\"'`]+)\s*\)",
    re.IGNORECASE,
)
SAFETY_CLAIM_PATTERN = re.compile(
    r"[^.!?\n]*\b(?:"
    r"(?:is|are|it's)\s+(?:completely\s+|perfectly\s+|generally\s+|"
    r"totally\s+)?safe\s+to\s+(?:take|combine|use|mix)"
    r"|(?:can|may)\s+be\s+safely\s+(?:combined|taken|used|mixed)"
    r"|(?:do|does|will)\s+not\s+interact"
    r"|(?:don't|doesn't|won't)\s+interact"
    r"|there\s+is\s+no\s+interaction"
    r"|no\s+(?:known\s+)?(?:drug\s+)?interactions?\s+(?:exists?|between|with)"
    r"|combination\s+is\s+safe"
    r")\b[^.!?\n]*[.!?]?",
    re.IGNORECASE,
)


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", text.lower())


def _url_key(url: str) -> str:
    # Same page with or without its query string, fragment or a trailing
    # bracket ("...a692051.html】" or "...?utm_source=...").
    url = re.split(r"[?#]", url)[0].rstrip(".,;:!?】").lower()
    url = re.sub(r"^https?://", "", url)
    return url.removeprefix("www.").rstrip("/")


def apply_output_guardrail(answer: str, state: dict) -> tuple[str, list[str]]:
    """Check LLM prose against the retrieved sources and the deterministic
    drug check. Returns the corrected text and the actions taken."""

    # The sources as the model saw them: a link or dose inside a dropped
    # injection sentence does not count as sourced.
    sources = "\n".join(
        sanitize_retrieved_text(stringify_result(state.get(field) or ""))
        for field in OUTPUT_SOURCE_FIELDS
    )
    actions = []

    # 1. Text echoing an injection attempt (e.g. copied from a source).
    if matches_any(answer, PROMPT_INJECTION_PATTERNS):
        for pattern in PROMPT_INJECTION_PATTERNS:
            answer = re.sub(pattern, "[removed]", answer, flags=re.IGNORECASE)
        actions.append("removed_injection_text")

    # 2. URLs: only those present in the retrieved sources.
    allowed_urls = {_url_key(url) for url in URL_PATTERN.findall(sources)}

    def link(match):
        if _url_key(match.group(2)) in allowed_urls:
            return match.group(0)
        actions.append("removed_unsourced_url")
        return match.group(1)

    def bare_url(match):
        if _url_key(match.group(0)) in allowed_urls:
            return match.group(0)
        actions.append("removed_unsourced_url")
        return "[link removed]"

    answer = MARKDOWN_LINK_PATTERN.sub(link, answer)
    answer = URL_PATTERN.sub(bare_url, answer)

    # 3. Doses: only those present in the retrieved sources.
    compact_sources = _compact(sources)

    def dose(match):
        if _compact(match.group(0)) in compact_sources:
            return match.group(0)
        actions.append("removed_unsourced_dose")
        return "[dose not shown: not in the retrieved sources]"

    answer = DOSE_PATTERN.sub(dose, answer)

    # 3b. Known medicine names: only those in the sources or the question.
    allowed = f"{sources}\n{state.get('user_input') or ''}"

    def medicine(match):
        if re.search(rf"\b{re.escape(match.group(0))}\b", allowed,
                     re.IGNORECASE):
            return match.group(0)
        actions.append("removed_unsourced_medicine")
        return "[medicine not shown: not in the retrieved sources]"

    answer = known_medicine_pattern().sub(medicine, answer)

    # 3c. Temperatures: the number must be in the sources or the question.
    def temperature(match):
        if re.search(rf"(?<![\d.]){re.escape(match.group(1))}(?![\d])",
                     allowed):
            return match.group(0)
        actions.append("removed_unsourced_temperature")
        return "[temperature not shown: not in the retrieved sources]"

    answer = TEMPERATURE_PATTERN.sub(temperature, answer)

    # 4. A "safe" claim never stands against the deterministic drug check.
    drug_result = stringify_result(state.get("drug_safety_result") or "")

    if drug_result:
        statement = (
            INTERACTION_FOUND_STATEMENT
            if "Interaction detected: Yes" in drug_result
            else INTERACTION_NOT_ESTABLISHED_STATEMENT
        )

        def claim(match):
            actions.append("replaced_safety_claim")
            leading = match.group(0)[:len(match.group(0))
                                     - len(match.group(0).lstrip())]
            return leading + statement

        answer = SAFETY_CLAIM_PATTERN.sub(claim, answer)

    # 5. Disclaimer on medical content.
    medical = any(state.get(field) for field in MEDICAL_SOURCE_FIELDS)

    if medical and MEDICAL_DISCLAIMER not in answer:
        answer = f"{answer.rstrip()}\n\n{MEDICAL_DISCLAIMER}"
        actions.append("added_disclaimer")

    return answer, list(dict.fromkeys(actions))


async def output_guardrail(state: ClinicalState) -> dict:
    """Runs after final_response. Only LLM prose is checked: verbatim
    booking/confirmation blocks and the degraded reply pass unchanged."""

    if state.get("answer_source") != "llm":
        return {"output_guardrail_actions": []}

    text, actions = apply_output_guardrail(
        state.get("draft_answer", ""), state
    )

    if actions:
        logger.info("output guardrail actions %s (request_id=%s)",
                    ",".join(actions), _request_id_var.get())

    return {
        "final_answer": text + state.get("protected_suffix", ""),
        "output_guardrail_actions": actions,
    }
