"""P1b-6 / P1b-7: appointment intent detection (intent.py)."""

import pytest

from intent import (
    BOOKING_REFERENCE_ALPHABET,
    appointment_help_text,
    detect_appointment_intent,
    detect_write_intents,
    is_booking_reference,
    new_booking_reference,
    normalize_contact,
)

CASES = [
    # cancel
    ("Cancel appointment 4", "cancel"),
    ("Please cancel appointment 4", "cancel"),
    ("please cancel my appointment", "cancel"),
    ("cancel my booking 12", "cancel"),
    ("cancel 4", "cancel"),
    ("Cancel apointment 4", "cancel"),
    ("cancel appointmnt 7", "cancel"),
    ("I want to cancel appoinment 3", "cancel"),
    ("appointment cancel karna hai appointment 4", "cancel"),
    ("What is your cancellation policy?", "none"),
    ("I don't want to cancel my appointment", "none"),
    ("do not cancel appointment 4", "none"),
    ("no need to cancel the appointment", "none"),
    ("how do I cancel an appointment?", "none"),
    ("cancel mat karo appointment 4", "none"),
    ("cancel", "none"),
    # book
    ("Book an appointment with doctor ID 1 on 2026-12-14 at 09:00", "book"),
    ("Book Dr. Meera Patel on 2026-12-14 at 10:00 for Test Patient", "book"),
    ("Please book an appointment for me", "book"),
    ("reserve a slot with a cardiologist", "book"),
    ("schedule an appointment with Dr. Rao", "book"),
    ("Book apointment with doctor 2", "book"),
    ("appointment book karna hai Dr. Meera ke saath", "book"),
    ("I saw the hospital on facebook", "none"),
    ("Give me the booklet about diabetes", "none"),
    ("I am reading a book about the heart", "none"),
    ("how do I book an appointment?", "none"),
    # slots
    ("what is Dr. Rao's schedule?", "slots"),
    ("available slots for doctor ID 1 on 2026-12-14", "slots"),
    ("check slots for Dr. Meera", "slots"),
    ("any free slots tomorrow?", "slots"),
    ("What is the availability of Dr. Meera Patel?", "slots"),
    # none
    ("Find hospitals in Bhopal", "none"),
    ("Find a cardiologist", "none"),
]


@pytest.mark.parametrize("text, expected", CASES)
def test_detect_appointment_intent(text, expected):
    assert detect_appointment_intent(text) == expected


def test_mixed_write_intents_are_both_detected():
    assert detect_write_intents(
        "Book Dr. Rao tomorrow and cancel appointment 4"
    ) == ["book", "cancel"]


@pytest.mark.parametrize("text, fragment", [
    ("how do I cancel an appointment?", "Cancel booking <booking reference>"),
    ("What is your cancellation policy?", "not available"),
    ("how do I book an appointment?", "doctor"),
])
def test_informational_questions_get_explanation(text, fragment):
    assert fragment in appointment_help_text(text)


def test_non_informational_text_has_no_help():
    assert appointment_help_text("Find hospitals in Bhopal") is None


# ---------------------------------------------------------
# P4-4: contact normalisation and booking references
# ---------------------------------------------------------

@pytest.mark.parametrize("value, expected", [
    ("9876543210", "9876543210"),
    ("+91 98765-43210", "+919876543210"),
    ("(022) 2345 6789", "02223456789"),
    (" Test.User@Example.TEST ", "test.user@example.test"),
    ("12345", None),
    ("not-an-email", None),
    ("a@b", None),
    ("", None),
    ("9" * 16, None),
])
def test_normalize_contact(value, expected):
    assert normalize_contact(value) == expected


def test_booking_reference_is_random_and_safe():
    refs = {new_booking_reference() for _ in range(200)}

    assert len(refs) == 200
    for ref in refs:
        assert len(ref) == 10
        assert set(ref) <= set(BOOKING_REFERENCE_ALPHABET)
        assert is_booking_reference(ref)

    for ambiguous in "01OIL":
        assert ambiguous not in BOOKING_REFERENCE_ALPHABET


@pytest.mark.parametrize("value", ["4", "0000000004", "K7MZQ2PX4", "ABCDEFGHJK",
                                   "2345678923", "K7MZQ2PX4O"])
def test_integer_or_malformed_reference_rejected(value):
    assert is_booking_reference(value) is False
