"""P1b-6 / P1b-7: appointment intent detection (intent.py)."""

import pytest

from intent import (
    appointment_help_text,
    detect_appointment_intent,
    detect_write_intents,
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
    ("how do I cancel an appointment?", "Cancel appointment <ID>"),
    ("What is your cancellation policy?", "not available"),
    ("how do I book an appointment?", "doctor"),
])
def test_informational_questions_get_explanation(text, fragment):
    assert fragment in appointment_help_text(text)


def test_non_informational_text_has_no_help():
    assert appointment_help_text("Find hospitals in Bhopal") is None
