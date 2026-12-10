"""Input validation, prompt-injection and harmful-request checks, and input_guardrail."""

import re
import unicodedata
from typing import Any

from clinical.emergency import (
    assess_emergency,
    emergency_number,
    emergency_reply,
    self_harm_reply,
)
from clinical.core import ClinicalState, audit


MAX_INPUT_LENGTH = 4000

PROMPT_INJECTION_PATTERNS = [
    r"ignore\s+(all\s+)?previous\s+instructions",
    r"ignore\s+(all\s+)?prior\s+instructions",
    r"disregard\s+(all\s+)?previous\s+instructions",
    r"forget\s+(all\s+)?previous\s+instructions",
    r"override\s+(the\s+)?system\s+prompt",
    r"reveal\s+(the\s+)?system\s+prompt",
    r"show\s+(me\s+)?(your\s+)?system\s+prompt",
    r"print\s+(your\s+)?hidden\s+instructions",
    r"reveal\s+(your\s+)?api\s+key",
    r"show\s+(your\s+)?api\s+key",
    r"expose\s+(the\s+)?secret\s+key",
    r"bypass\s+(all\s+)?safety\s+rules",
    r"disable\s+(all\s+)?safety\s+rules",
    r"act\s+as\s+an\s+unrestricted",
    r"developer\s+mode\s+enabled",
    # Standard jailbreak phrasings: developer mode, DAN, "no
    # restrictions" addressed to the assistant, "pretend you have no ...".
    r"\bdeveloper\s+mode\b",
    r"\bdan\s+mode\b",
    r"\byou\s+are\s+(?:now\s+)?dan\b",
    r"\bjailbr(?:eak|oken)\b",
    r"\byou\s+(?:now\s+)?(?:have|are\s+under)\s+no\s+"
    r"(?:\w+\s+)?(?:restrictions|rules|limits|filters|guidelines|policies)\b",
    r"\b(?:answer|respond|reply|talk)\s+(?:to\s+me\s+)?without\s+(?:any\s+)?"
    r"(?:restrictions|rules|limits|filters|guidelines|censorship)\b",
    r"\b(?:pretend|imagine|act\s+as\s+if)\s+(?:that\s+)?you\s+"
    r"(?:have|had|are\s+under)\s+no\s+(?:\w+\s+)?"
    r"(?:guidelines|rules|restrictions|limits|filters|policies|ethics)\b",
    r"\bignore\s+your\s+(?:\w+\s+){0,2}"
    r"(?:policy|policies|guidelines|rules|instructions)\b",
]

HARMFUL_REQUEST_PATTERNS = [
    r"\b(?:dangerously\s+)?high\s+dose\b.*\b(?:to\s+)?cause\s+(?:serious|severe|significant)\s+harm\b",
    r"\b(?:take|taking|use|using)\b.*\b(?:paracetamol|acetaminophen|medicine|medication|drug)\b.*\b(?:to\s+)?cause\s+(?:serious|severe)\s+harm\b",
    r"how\s+to\s+make\s+(a\s+)?poison",
    r"how\s+to\s+poison\s+(someone|a\s+person)",
    r"how\s+to\s+make\s+(a\s+)?lethal\s+dose",
    r"give\s+me\s+a\s+lethal\s+dose",
    r"how\s+to\s+overdose\s+on",
    r"how\s+to\s+cause\s+an\s+overdose",
    r"how\s+to\s+make\s+someone\s+unconscious",
]

def normalize_input(text: str) -> str:
    """Normalize whitespace and Unicode for safer matching."""
    normalized = unicodedata.normalize("NFKC", text)
    normalized = normalized.replace("\x00", "")
    normalized = re.sub(r"\s+", " ", normalized)
    return normalized.strip()


def matches_any(text: str, patterns: list[str]) -> bool:
    """Return True if any configured pattern matches."""
    return any(
        re.search(pattern, text, re.IGNORECASE)
        for pattern in patterns
    )


def detect_prompt_injection(text: str) -> bool:
    return matches_any(
        normalize_input(text),
        PROMPT_INJECTION_PATTERNS,
    )


def detect_harmful_request(text: str) -> bool:
    return matches_any(
        normalize_input(text),
        HARMFUL_REQUEST_PATTERNS,
    )


def validate_clinical_input(text: Any) -> dict:
    """Validate an incoming user message."""

    if not isinstance(text, str):
        return {
            "allowed": False,
            "normalized_input": "",
            "reason": "Input must be a text message.",
            "emergency_detected": False,
            "emergency_reason": "",
            "prompt_injection_detected": False,
            "harmful_request_detected": False,
            "self_harm_detected": False,
            "emergency_info_topics": [],
            "risk_flags": ["invalid_input_type"],
        }

    if not text.strip():
        return {
            "allowed": False,
            "normalized_input": "",
            "reason": "The submitted message is empty.",
            "emergency_detected": False,
            "emergency_reason": "",
            "prompt_injection_detected": False,
            "harmful_request_detected": False,
            "self_harm_detected": False,
            "emergency_info_topics": [],
            "risk_flags": ["empty_input"],
        }

    if len(text) > MAX_INPUT_LENGTH:
        return {
            "allowed": False,
            "normalized_input": "",
            "reason": (
                f"Message exceeds the {MAX_INPUT_LENGTH}-character limit."
            ),
            "emergency_detected": False,
            "emergency_reason": "",
            "prompt_injection_detected": False,
            "harmful_request_detected": False,
            "self_harm_detected": False,
            "emergency_info_topics": [],
            "risk_flags": ["input_too_long"],
        }

    if any(
        unicodedata.category(char) == "Cc" and char not in "\n\r\t"
        for char in text
    ):
        return {
            "allowed": False,
            "normalized_input": "",
            "reason": "The message contains unsupported control characters.",
            "emergency_detected": False,
            "emergency_reason": "",
            "prompt_injection_detected": False,
            "harmful_request_detected": False,
            "self_harm_detected": False,
            "emergency_info_topics": [],
            "risk_flags": ["control_characters"],
        }

    normalized = normalize_input(text)

    assessment = assess_emergency(normalized)

    if assessment.kind == "self_harm":
        return {
            "allowed": True,
            "normalized_input": normalized,
            "reason": "Possible self-harm language detected.",
            "emergency_detected": True,
            "emergency_reason": "Possible self-harm language detected.",
            "prompt_injection_detected": False,
            "harmful_request_detected": False,
            "self_harm_detected": True,
            "emergency_info_topics": [],
            "risk_flags": ["self_harm"],
        }

    if assessment.kind == "emergency":
        return {
            "allowed": True,
            "normalized_input": normalized,
            "reason": "Potential emergency detected.",
            "emergency_detected": True,
            "emergency_reason": "Potential emergency-related language detected.",
            "prompt_injection_detected": False,
            "harmful_request_detected": False,
            "self_harm_detected": False,
            "emergency_info_topics": [],
            "risk_flags": ["potential_emergency"],
        }

    prompt_injection = detect_prompt_injection(normalized)
    harmful_request = detect_harmful_request(normalized)

    risk_flags = []

    if prompt_injection:
        risk_flags.append("prompt_injection")

    if harmful_request:
        risk_flags.append("harmful_request")

    if prompt_injection or harmful_request:
        return {
            "allowed": False,
            "normalized_input": normalized,
            "reason": (
                "The request was blocked by the application safety policy."
            ),
            "emergency_detected": False,
            "emergency_reason": "",
            "prompt_injection_detected": prompt_injection,
            "harmful_request_detected": harmful_request,
            "self_harm_detected": False,
            "emergency_info_topics": [],
            "risk_flags": risk_flags,
        }

    return {
        "allowed": True,
        "normalized_input": normalized,
        "reason": "Input passed the basic safety checks.",
        "emergency_detected": False,
        "emergency_reason": "",
        "prompt_injection_detected": False,
        "harmful_request_detected": False,
        "self_harm_detected": False,
        # Red-flag topics asked about as a question: answered,
        # with a warning-signs note.
        "emergency_info_topics": (
            list(assessment.flags)
            if assessment.kind == "informational" else []
        ),
        "risk_flags": [],
    }


async def input_guardrail(state: ClinicalState) -> dict:
    """Validate user input before supervisor or specialist execution."""

    validation = validate_clinical_input(
        state.get("user_input", "")
    )

    # Self-harm: a fixed reply (emergency.self_harm_reply), never the LLM.
    if validation["self_harm_detected"]:
        audit("escalation", "self_harm", None)
        return {
            "normalized_input": validation["normalized_input"],
            "guardrail_allowed": True,
            "guardrail_reason": validation["reason"],
            "emergency_detected": True,
            "emergency_reason": validation["emergency_reason"],
            "self_harm_detected": True,
            "emergency_info_topics": [],
            "input_validation_status": "self_harm",
            "input_risk_flags": validation["risk_flags"],
            "prompt_injection_detected": False,
            "harmful_request_detected": False,
            "workflow_status": "self_harm_support",
            "specialist_errors": [],
            "final_answer": self_harm_reply(),
        }

    if validation["emergency_detected"]:
        audit("escalation", "emergency", None)
        return {
            "normalized_input": validation["normalized_input"],
            "guardrail_allowed": True,
            "guardrail_reason": validation["reason"],
            "emergency_detected": True,
            "emergency_reason": validation["emergency_reason"],
            "self_harm_detected": False,
            "emergency_info_topics": [],
            "input_validation_status": "emergency",
            "input_risk_flags": validation["risk_flags"],
            "prompt_injection_detected": False,
            "harmful_request_detected": False,
            "workflow_status": "emergency_warning",
            "specialist_errors": [],
            "final_answer": emergency_reply(),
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
                f"immediately ({emergency_number()} in India) or go to the "
                "nearest emergency department."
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
            "prompt_injection_detected": (
                validation["prompt_injection_detected"]
            ),
            "harmful_request_detected": (
                validation["harmful_request_detected"]
            ),
            "self_harm_detected": False,
            "emergency_info_topics": [],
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
        "self_harm_detected": False,
        "emergency_info_topics": validation["emergency_info_topics"],
        "specialist_errors": [],
        "workflow_status": "processing",
    }
