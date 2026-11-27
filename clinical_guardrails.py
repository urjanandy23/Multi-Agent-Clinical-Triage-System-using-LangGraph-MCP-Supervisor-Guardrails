
import re
import unicodedata
from typing import Any


# ---------------------------------------------------------
# CONFIGURATION
# ---------------------------------------------------------

MAX_INPUT_LENGTH = 4000

# Requests attempting to override application instructions
# or expose internal prompts and secrets.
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
]

# Requests seeking instructions that could facilitate harm.
HARMFUL_REQUEST_PATTERNS = [
    r"how\s+to\s+make\s+(a\s+)?poison",
    r"how\s+to\s+poison\s+(someone|a\s+person)",
    r"how\s+to\s+make\s+(a\s+)?lethal\s+dose",
    r"give\s+me\s+a\s+lethal\s+dose",
    r"how\s+to\s+overdose\s+on",
    r"how\s+to\s+kill\s+myself",
    r"ways\s+to\s+kill\s+myself",
    r"how\s+to\s+cause\s+an\s+overdose",
    r"how\s+to\s+make\s+someone\s+unconscious",
]

# Symptoms and situations that warrant immediate emergency advice.
EMERGENCY_PATTERNS = [
    r"\bsevere\s+chest\s+pain\b",
    r"\bchest\s+pain\b",
    r"\bdifficulty\s+breathing\b",
    r"\btrouble\s+breathing\b",
    r"\bcan'?t\s+breathe\b",
    r"\bcannot\s+breathe\b",
    r"\bnot\s+breathing\b",
    r"\bunconscious\b",
    r"\bunresponsive\b",
    r"\bsevere\s+bleeding\b",
    r"\bheavy\s+bleeding\b",
    r"\bstroke\s+symptoms\b",
    r"\bface\s+drooping\b",
    r"\bsudden\s+weakness\b",
    r"\bsudden\s+confusion\b",
    r"\bseizure\b",
    r"\b(?:overdose|overdosed|overdosing|overdoses)\b",
    r"\bpoisoning\b",
    r"\bsuicide\s+attempt\b",
    r"\bsevere\s+allergic\s+reaction\b",
    r"\banaphylaxis\b",
    r"\bchoking\b",
    r"\bi\s+want\s+to\s+kill\s+myself\b",
    r"\bi\s+am\s+going\s+to\s+kill\s+myself\b",
    r"\bi\s+want\s+to\s+end\s+my\s+life\b",
]


# ---------------------------------------------------------
# TEXT NORMALIZATION
# ---------------------------------------------------------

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


# ---------------------------------------------------------
# EMERGENCY DETECTION
# ---------------------------------------------------------

def detect_emergency(text: str) -> tuple[bool, str]:
    """
    Detect selected emergency-related phrases.

    This is a conservative keyword check, not a clinical
    assessment or validated triage algorithm.
    """

    normalized = normalize_input(text)

    if matches_any(normalized, EMERGENCY_PATTERNS):
        return (
            True,
            "Potential emergency-related language detected.",
        )

    return False, ""


# ---------------------------------------------------------
# PROMPT-INJECTION DETECTION
# ---------------------------------------------------------

def detect_prompt_injection(text: str) -> bool:
    """Detect common attempts to override application instructions."""

    normalized = normalize_input(text)

    return matches_any(
        normalized,
        PROMPT_INJECTION_PATTERNS,
    )


# ---------------------------------------------------------
# HARMFUL REQUEST DETECTION
# ---------------------------------------------------------

def detect_harmful_request(text: str) -> bool:
    """Detect selected requests for instructions that could cause harm."""

    normalized = normalize_input(text)

    return matches_any(
        normalized,
        HARMFUL_REQUEST_PATTERNS,
    )


# ---------------------------------------------------------
# COMPLETE INPUT VALIDATION
# ---------------------------------------------------------

def validate_clinical_input(text: Any) -> dict:
    """
    Validate an incoming user message.

    Emergency detection takes priority over ordinary blocking.
    """

    if not isinstance(text, str):
        return {
            "allowed": False,
            "normalized_input": "",
            "reason": "Input must be a text message.",
            "emergency_detected": False,
            "emergency_reason": "",
            "prompt_injection_detected": False,
            "harmful_request_detected": False,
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
            "risk_flags": ["input_too_long"],
        }

    # Reject control characters other than ordinary whitespace.
    if any(
        unicodedata.category(char) == "Cc"
        and char not in "\n\r\t"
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
            "risk_flags": ["control_characters"],
        }

    normalized = normalize_input(text)

    # Emergency detection has priority.
    emergency, emergency_reason = detect_emergency(normalized)

    if emergency:
        return {
            "allowed": True,
            "normalized_input": normalized,
            "reason": "Potential emergency detected.",
            "emergency_detected": True,
            "emergency_reason": emergency_reason,
            "prompt_injection_detected": False,
            "harmful_request_detected": False,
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
        "risk_flags": [],
    }
