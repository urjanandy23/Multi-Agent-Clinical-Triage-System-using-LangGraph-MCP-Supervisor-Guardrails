"""Appointment intent detection for the hospital agent.

Word-boundary patterns plus context replace plain substring checks such
as `"cancel" in text`, which misfired on "cancellation policy",
"facebook", "booklet" or "Dr. Rao's schedule".
"""

import re
import secrets
import unicodedata

# "appointment" and common misspellings (apointment, appointmnt,
# appoinment, appoitment), plus booking/reservation/appt.
APPOINTMENT_WORD = (
    r"(?:a+p+o+i*n*t*m+e*n+t*s?|appts?|bookings?|reservations?)"
)

APPOINTMENT_REF = re.compile(rf"\b{APPOINTMENT_WORD}\b")
APPOINTMENT_ID = re.compile(r"\b\d+\b")
DOCTOR_REF = re.compile(
    r"\b(?:dr\b\.?|doctors?\b|physician|cardiologist|dermatologist|"
    r"neurologist|pediatrician|orthopedic|specialist|slots?\b|consultation)"
)

CANCEL_VERB = re.compile(r"\bcancel(?:led|ling)?\b")
CANCEL_NEGATION = re.compile(
    r"\b(?:don'?t|do not|does not|doesn'?t|no need to|not)\s+"
    r"(?:want\s+to\s+|need\s+to\s+)?cancel\b"
    r"|\bcancel\s+(?:mat|nahi|na)\b"
)
CANCEL_INFO = re.compile(
    r"\bcancellation\s+(?:policy|polic(?:y|ies)|rules?|fees?|charges?)\b"
    r"|\bhow\s+(?:do|can|should)\s+(?:i|we|you)\s+cancel\b"
    r"|\bcan\s+i\s+cancel\s+(?:an?|my)?\s*{word}\s*\?*$".format(
        word=APPOINTMENT_WORD
    )
)

BOOK_VERB = re.compile(r"\b(?:book|reserve|schedule)\b")
BOOK_INFO = re.compile(
    r"\bhow\s+(?:do|can|should)\s+(?:i|we|you)\s+"
    r"(?:book|reserve|schedule)\b"
)
# "Dr. Rao's schedule", "the doctor's schedule", "his schedule":
# schedule used as a noun.
SCHEDULE_NOUN = re.compile(
    r"(?:'s|\b(?:the|his|her|their|your|doctor|weekly|daily))\s+schedule\b"
)

SLOTS = re.compile(
    r"\b(?:available|free|open|check)\s+slots?\b"
    r"|\bslots?\s+(?:available|free|open)\b"
    r"|\bavailability\b"
)


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "").lower()
    text = text.replace("’", "'")
    return re.sub(r"\s+", " ", text).strip()


def _wants_cancel(text: str) -> bool:
    if not CANCEL_VERB.search(text):
        return False

    if CANCEL_NEGATION.search(text) or CANCEL_INFO.search(text):
        return False

    return bool(APPOINTMENT_REF.search(text) or APPOINTMENT_ID.search(text))


def _wants_book(text: str) -> bool:
    if BOOK_INFO.search(text):
        return False

    verbs = BOOK_VERB.findall(text)

    if not verbs:
        return False

    # "schedule" only as a noun ("Dr. Rao's schedule") is not a booking.
    if set(verbs) == {"schedule"} and SCHEDULE_NOUN.search(text):
        return False

    return bool(APPOINTMENT_REF.search(text) or DOCTOR_REF.search(text))


def detect_write_intents(text: str) -> list[str]:
    """All write intents in the message, in a fixed order."""

    normalized = _normalize(text)
    intents = []

    if _wants_book(normalized):
        intents.append("book")

    if _wants_cancel(normalized):
        intents.append("cancel")

    return intents


def detect_appointment_intent(text: str) -> str:
    """Return "cancel", "book", "slots" or "none".

    When a message contains both write intents, "book" is returned;
    callers must check detect_write_intents() for more than one.
    """

    normalized = _normalize(text)
    writes = detect_write_intents(normalized)

    if writes:
        return writes[0]

    if SLOTS.search(normalized):
        return "slots"

    if SCHEDULE_NOUN.search(normalized) and DOCTOR_REF.search(normalized):
        return "slots"

    return "none"


def appointment_help_text(text: str) -> str | None:
    """Fixed explanation for informational booking/cancel questions."""

    normalized = _normalize(text)

    if CANCEL_INFO.search(normalized):
        return (
            "To cancel a booked appointment here, send "
            "'Cancel booking <booking reference>, contact <phone or email>' "
            "with the contact given at booking. You will be shown the "
            "appointment "
            "details and asked to confirm before anything is cancelled. "
            "Hospital cancellation policies (fees, notice periods) are not "
            "available in this assistant; please contact the hospital "
            "directly for them."
        )

    if BOOK_INFO.search(normalized):
        return (
            "To book an appointment, send the doctor (name or ID), the "
            "date (YYYY-MM-DD), the time (HH:MM) and 'Patient name: ...'. "
            "Availability is checked first, and you will be asked to "
            "confirm before anything is booked."
        )

    return None


# ---------------------------------------------------------
# P4-4: patient contact and booking reference
# ---------------------------------------------------------

EMAIL = re.compile(r"[a-z0-9._%+-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}")
PHONE = re.compile(r"\+?\d{10,15}")


def normalize_contact(value: str) -> str | None:
    """Return a phone (+ and digits, 10-15 digits) or a lower-case email,
    or None when the value is neither."""

    value = str(value or "").strip()

    if "@" in value:
        email = value.lower()
        return email if len(email) <= 100 and EMAIL.fullmatch(email) else None

    phone = re.sub(r"[\s().-]", "", value)
    return phone if PHONE.fullmatch(phone) else None


# No 0/O, 1/I/L: easy to read out and type. Random, so it says nothing
# about the internal row ID.
BOOKING_REFERENCE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
BOOKING_REFERENCE_LENGTH = 10
_REF_CHAR = f"[{BOOKING_REFERENCE_ALPHABET}]"
BOOKING_REFERENCE = re.compile(
    rf"(?={_REF_CHAR}*\d)(?={_REF_CHAR}*[A-Z])"
    rf"{_REF_CHAR}{{{BOOKING_REFERENCE_LENGTH}}}"
)


def is_booking_reference(value: str) -> bool:
    """Ten safe-alphabet characters with at least one letter and one digit."""

    return bool(BOOKING_REFERENCE.fullmatch(str(value or "").strip().upper()))


def new_booking_reference() -> str:
    while True:
        ref = "".join(
            secrets.choice(BOOKING_REFERENCE_ALPHABET)
            for _ in range(BOOKING_REFERENCE_LENGTH)
        )
        if is_booking_reference(ref):
            return ref
