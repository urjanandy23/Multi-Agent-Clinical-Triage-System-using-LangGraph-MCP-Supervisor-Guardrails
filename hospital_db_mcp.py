
import json
import logging
import os
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import psycopg
from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

from intent import is_booking_reference, new_booking_reference, normalize_contact
from safe_logging import configure_logging

logger = logging.getLogger("hospital_db_mcp")


# =========================================================
# Environment and configuration
# =========================================================

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

DATABASE_URL = os.getenv("DATABASE_URL")
DEFAULT_TIMEZONE = "Asia/Kolkata"

mcp = FastMCP("hospital-db")


def get_connection():
    """Open a connection to the existing hospital database."""

    if not DATABASE_URL:
        raise RuntimeError(
            "DATABASE_URL is missing. Check your project .env file."
        )

    return psycopg.connect(DATABASE_URL, connect_timeout=5)


def to_json(data):
    """Return consistent JSON output from MCP tools."""

    return json.dumps(data, indent=2, default=str)


def get_timezone(timezone_name):
    try:
        return ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError, TypeError) as exc:
        raise ValueError("Unknown timezone.") from exc


# =========================================================
# Tool 1: Search hospitals
# =========================================================

@mcp.tool()
def search_hospitals(
    city: str = "",
    hospital_name: str = "",
) -> str:
    """Search active hospitals by city or hospital name."""

    query = """
        SELECT id, name, address, city, state, phone
        FROM hospitals
        WHERE is_active = TRUE
          AND (%s = '' OR city ILIKE %s)
          AND (%s = '' OR name ILIKE %s)
        ORDER BY name
        LIMIT 50
    """

    city_pattern = f"%{city.strip()}%"
    name_pattern = f"%{hospital_name.strip()}%"

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                query,
                (
                    city.strip(),
                    city_pattern,
                    hospital_name.strip(),
                    name_pattern,
                ),
            )
            rows = cur.fetchall()

    return to_json([
        {
            "hospital_id": row[0],
            "name": row[1],
            "address": row[2],
            "city": row[3],
            "state": row[4],
            "phone": row[5],
        }
        for row in rows
    ])


# =========================================================
# Tool 2: Search doctors
# =========================================================

@mcp.tool()
def search_doctors(
    specialization: str = "",
    hospital_name: str = "",
    doctor_name: str = "",
) -> str:
    """Search active doctors by specialization, hospital or doctor name."""

    query = """
        SELECT
            d.id,
            d.name,
            d.specialization,
            d.consultation_fee,
            dep.name,
            h.name,
            h.city
        FROM doctors d
        JOIN departments dep ON dep.id = d.department_id
        JOIN hospitals h ON h.id = dep.hospital_id
        WHERE d.is_active = TRUE
          AND h.is_active = TRUE
          AND (%s = '' OR d.specialization ILIKE %s)
          AND (%s = '' OR h.name ILIKE %s)
          AND (%s = '' OR d.name ILIKE %s)
        ORDER BY h.name, d.name
        LIMIT 100
    """

    specialization_pattern = f"%{specialization.strip()}%"
    hospital_pattern = f"%{hospital_name.strip()}%"
    doctor_pattern = f"%{doctor_name.strip()}%"

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                query,
                (
                    specialization.strip(),
                    specialization_pattern,
                    hospital_name.strip(),
                    hospital_pattern,
                    doctor_name.strip(),
                    doctor_pattern,
                ),
            )
            rows = cur.fetchall()

    return to_json([
        {
            "doctor_id": row[0],
            "doctor_name": row[1],
            "specialization": row[2],
            "consultation_fee": str(row[3]),
            "department": row[4],
            "hospital": row[5],
            "city": row[6],
        }
        for row in rows
    ])


# =========================================================
# Tool 3: Find available appointment slots
# =========================================================

@mcp.tool()
def find_available_slots(
    doctor_id: int,
    appointment_date: str,
    timezone_name: str = DEFAULT_TIMEZONE,
) -> str:
    """
    Find available slots for a doctor on a date.

    appointment_date must use YYYY-MM-DD.
    """

    try:
        requested_date = date.fromisoformat(appointment_date)
    except (ValueError, TypeError):
        return to_json({"error": "appointment_date must use YYYY-MM-DD."})

    try:
        tz = get_timezone(timezone_name)
    except ValueError:
        return to_json({"error": "Unknown timezone."})

    # PostgreSQL DOW: Sunday=0, Monday=1, ..., Saturday=6.
    postgres_day = (requested_date.weekday() + 1) % 7

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    d.id,
                    d.name,
                    d.specialization,
                    h.name,
                    a.start_time,
                    a.end_time,
                    a.slot_minutes
                FROM doctors d
                JOIN departments dep ON dep.id = d.department_id
                JOIN hospitals h ON h.id = dep.hospital_id
                JOIN doctor_availability a ON a.doctor_id = d.id
                WHERE d.id = %s
                  AND d.is_active = TRUE
                  AND h.is_active = TRUE
                  AND a.day_of_week = %s
                ORDER BY a.start_time
                """,
                (doctor_id, postgres_day),
            )
            windows = cur.fetchall()

            if not windows:
                return to_json({
                    "doctor_id": doctor_id,
                    "date": appointment_date,
                    "available_slots": [],
                    "message": "No availability found for this doctor on this date.",
                })

            local_start = datetime.combine(
                requested_date, time.min, tzinfo=tz
            )
            local_end = datetime.combine(
                requested_date + timedelta(days=1),
                time.min,
                tzinfo=tz,
            )

            cur.execute(
                """
                SELECT appointment_at
                FROM appointments
                WHERE doctor_id = %s
                  AND status = 'booked'
                  AND appointment_at >= %s
                  AND appointment_at < %s
                """,
                (doctor_id, local_start, local_end),
            )
            booked_times = {
                row[0].astimezone(tz)
                for row in cur.fetchall()
            }

    available = []
    doctor_name = windows[0][1]
    specialization = windows[0][2]
    hospital_name = windows[0][3]

    now = datetime.now(tz)

    for window in windows:
        start_time = window[4]
        end_time = window[5]
        slot_minutes = window[6]

        current = datetime.combine(
            requested_date, start_time, tzinfo=tz
        )
        end = datetime.combine(
            requested_date, end_time, tzinfo=tz
        )

        while current + timedelta(minutes=slot_minutes) <= end:
            if current > now and current not in booked_times:
                available.append(current.isoformat())

            current += timedelta(minutes=slot_minutes)

    return to_json({
        "doctor_id": doctor_id,
        "doctor_name": doctor_name,
        "specialization": specialization,
        "hospital": hospital_name,
        "date": appointment_date,
        "timezone": timezone_name,
        "available_slots": available,
        "slot_count": len(available),
    })


# =========================================================
# Tool 4: Book an appointment
# =========================================================

@mcp.tool()
def book_appointment(
    doctor_id: int,
    patient_name: str,
    appointment_at: str,
    patient_contact: str = "",
    reason: str = "",
    timezone_name: str = DEFAULT_TIMEZONE,
) -> str:
    """
    Book a slot that matches the doctor's configured availability.

    appointment_at must be ISO 8601. Include the timezone offset,
    for example: 2026-11-30T09:00:00+05:30.
    """

    patient_name = patient_name.strip()

    if not patient_name or len(patient_name) > 150:
        return to_json({
            "error": "Patient name is required and must be at most 150 characters."
        })

    contact = normalize_contact(patient_contact)

    if contact is None:
        return to_json({
            "error": "A valid patient contact (phone number or email) is required."
        })

    try:
        tz = get_timezone(timezone_name)
    except ValueError:
        return to_json({"error": "Unknown timezone."})

    try:
        requested = datetime.fromisoformat(appointment_at)

        if requested.tzinfo is None:
            return to_json({
                "error": "appointment_at must include a timezone offset, such as +05:30."
            })

        local_slot = requested.astimezone(tz)
    except (ValueError, TypeError):
        return to_json({
            "error": "appointment_at must be an ISO 8601 date-time with a "
                     "timezone offset, such as 2026-11-30T09:00:00+05:30."
        })

    if local_slot <= datetime.now(tz):
        return to_json({"error": "Appointments must be booked in the future."})

    postgres_day = (local_slot.weekday() + 1) % 7
    slot_time = local_slot.time().replace(tzinfo=None)

    with get_connection() as conn:
        with conn.cursor() as cur:
                       # Lock the doctor's row while validating and booking.
            # This prevents concurrent bookings from taking the same slot.
            cur.execute(
                """
                SELECT id
                FROM doctors
                WHERE id = %s
                  AND is_active = TRUE
                FOR UPDATE
                """,
                (doctor_id,),
            )

            if cur.fetchone() is None:
                return to_json({
                    "error": "Doctor not found or inactive."
                })

            cur.execute(
                """
                SELECT a.start_time, a.end_time, a.slot_minutes
                FROM doctor_availability a
                JOIN doctors d ON d.id = a.doctor_id
                JOIN departments dep ON dep.id = d.department_id
                JOIN hospitals h ON h.id = dep.hospital_id
                WHERE a.doctor_id = %s
                  AND a.day_of_week = %s
                  AND d.is_active = TRUE
                  AND h.is_active = TRUE
                """,
                (doctor_id, postgres_day),
            )
            windows = cur.fetchall()

            valid_slot = False

            for start_time, end_time, slot_minutes in windows:
                if start_time <= slot_time < end_time:
                    minutes_from_start = (
                        slot_time.hour * 60 + slot_time.minute
                        - (start_time.hour * 60 + start_time.minute)
                    )

                    if (
                        minutes_from_start >= 0
                        and minutes_from_start % slot_minutes == 0
                        and slot_time.second == 0
                        and slot_time.microsecond == 0
                        and (
                            datetime.combine(date.today(), slot_time)
                            + timedelta(minutes=slot_minutes)
                        ).time() <= end_time
                    ):
                        valid_slot = True
                        break

            if not valid_slot:
                return to_json({
                    "error": "The requested time is not a valid appointment slot for this doctor."
                })

            cur.execute(
                """
                SELECT id
                FROM appointments
                WHERE doctor_id = %s
                  AND appointment_at = %s
                  AND status = 'booked'
                """,
                (doctor_id, requested),
            )

            if cur.fetchone():
                return to_json({
                    "error": "This appointment slot has already been booked."
                })

            # The reference is random; on the (unlikely) clash with an
            # existing one, retry inside a savepoint.
            for _ in range(5):
                try:
                    with conn.transaction():
                        cur.execute(
                            """
                            INSERT INTO appointments (
                                doctor_id,
                                patient_name,
                                patient_contact,
                                booking_reference,
                                appointment_at,
                                reason,
                                status
                            )
                            VALUES (%s, %s, %s, %s, %s, %s, 'booked')
                            RETURNING booking_reference, appointment_at,
                                      status,
                                      (SELECT name FROM doctors WHERE id = %s)
                            """,
                            (
                                doctor_id,
                                patient_name,
                                contact,
                                new_booking_reference(),
                                requested,
                                reason.strip(),
                                doctor_id,
                            ),
                        )
                    break
                except psycopg.errors.UniqueViolation as exc:
                    if exc.diag.constraint_name == (
                        "idx_appointments_one_booking_per_slot"
                    ):
                        return to_json({
                            "error": "This appointment slot has already been booked."
                        })
                    if exc.diag.constraint_name != (
                        "idx_appointments_booking_reference"
                    ):
                        raise
            else:
                return to_json({
                    "error": "The booking could not be saved. Please try again."
                })

            row = cur.fetchone()

    return to_json({
        "message": "Appointment booked successfully.",
        "booking_reference": row[0],
        "doctor_name": row[3],
        "appointment_at": row[1].astimezone(tz).isoformat(),
        "status": row[2],
    })


# =========================================================
# Tool 5: Cancel an appointment
# =========================================================

NO_MATCHING_APPOINTMENT = (
    "No active appointment matches that booking reference and contact."
)


def _reference_and_contact(booking_reference, patient_contact):
    """(reference, contact), or None when either is malformed."""

    reference = str(booking_reference or "").strip().upper()
    contact = normalize_contact(patient_contact)

    if not is_booking_reference(reference) or contact is None:
        return None

    return reference, contact


@mcp.tool()
def cancel_appointment(
    booking_reference: str,
    patient_contact: str,
    timezone_name: str = DEFAULT_TIMEZONE,
) -> str:
    """Cancel a booked appointment.

    Needs the booking reference and the contact given at booking. The
    reply has no patient name or contact.
    """

    try:
        tz = get_timezone(timezone_name)
    except ValueError:
        return to_json({"error": "Unknown timezone."})

    key = _reference_and_contact(booking_reference, patient_contact)

    if key is None:
        return to_json({"error": NO_MATCHING_APPOINTMENT})

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE appointments a
                SET status = 'cancelled'
                FROM doctors d
                WHERE d.id = a.doctor_id
                  AND a.booking_reference = %s
                  AND a.patient_contact = %s
                  AND a.status = 'booked'
                RETURNING a.booking_reference, d.name,
                          a.appointment_at, a.status
                """,
                key,
            )
            row = cur.fetchone()

    if row is None:
        return to_json({"error": NO_MATCHING_APPOINTMENT})

    return to_json({
        "message": "Appointment cancelled successfully.",
        "booking_reference": row[0],
        "doctor_name": row[1],
        "appointment_at": row[2].astimezone(tz).isoformat(),
        "status": row[3],
    })


# =========================================================
# Tool 6: Look up one appointment (read-only, no patient data)
# =========================================================

@mcp.tool()
def get_appointment(
    booking_reference: str,
    patient_contact: str,
    timezone_name: str = DEFAULT_TIMEZONE,
) -> str:
    """Return doctor, hospital, time and status of one booked appointment.

    Needs the booking reference and the contact given at booking. Patient
    name and contact are deliberately not returned.
    """

    try:
        tz = get_timezone(timezone_name)
    except ValueError:
        return to_json({"error": "Unknown timezone."})

    key = _reference_and_contact(booking_reference, patient_contact)

    if key is None:
        return to_json({"error": NO_MATCHING_APPOINTMENT})

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT a.booking_reference, d.name, h.name,
                       a.appointment_at, a.status
                FROM appointments a
                JOIN doctors d ON d.id = a.doctor_id
                JOIN departments dep ON dep.id = d.department_id
                JOIN hospitals h ON h.id = dep.hospital_id
                WHERE a.booking_reference = %s
                  AND a.patient_contact = %s
                  AND a.status = 'booked'
                """,
                key,
            )
            row = cur.fetchone()

    if row is None:
        return to_json({"error": NO_MATCHING_APPOINTMENT})

    return to_json({
        "booking_reference": row[0],
        "doctor_name": row[1],
        "hospital": row[2],
        "appointment_at": row[3].astimezone(tz).isoformat(),
        "status": row[4],
    })


# =========================================================
# Start the MCP server
# =========================================================

if __name__ == "__main__":
    configure_logging()
    mcp.run(transport="stdio")
