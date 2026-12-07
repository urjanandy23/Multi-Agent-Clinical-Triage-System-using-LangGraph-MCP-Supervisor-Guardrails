
"""
seed_db.py

Safely seed the existing hospital PostgreSQL schema.

Existing tables used:
    hospitals
    departments
    doctors
    doctor_availability
    appointments

This script does NOT create or drop tables.
It is safe to run more than once.
"""

import json
import os
from pathlib import Path
from datetime import time

import psycopg
from dotenv import load_dotenv

from intent import new_booking_reference


# ---------------------------------------------------------
# 1. Project configuration
# ---------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent

load_dotenv(BASE_DIR / ".env", override=True)

DATABASE_URL = os.getenv("DATABASE_URL")

if not DATABASE_URL:
    raise RuntimeError(
        "DATABASE_URL was not found. Check that your project-root .env file "
        "contains DATABASE_URL."
    )

DRUG_INTERACTIONS_FILE = BASE_DIR / "data" / "drug_interactions.json"


# ---------------------------------------------------------
# 2. Demonstration hospital and department data
# ---------------------------------------------------------

HOSPITAL_NAME = "City Care Hospital"
HOSPITAL_ADDRESS = "Main Road"
HOSPITAL_CITY = "Bhopal"
HOSPITAL_STATE = "Madhya Pradesh"
HOSPITAL_PHONE = "0000000000"

DEPARTMENTS = [
    "Cardiology",
    "Dermatology",
    "General Medicine",
]

DOCTORS = [
    {
        "name": "Dr. Meera Patel",
        "specialization": "Cardiologist",
        "department": "Cardiology",
        "consultation_fee": 800.00,
    },
    {
        "name": "Dr. Riya Verma",
        "specialization": "Dermatologist",
        "department": "Dermatology",
        "consultation_fee": 600.00,
    },
    {
        "name": "Dr. Aarav Sharma",
        "specialization": "General Physician",
        "department": "General Medicine",
        "consultation_fee": 500.00,
    },
]

# PostgreSQL EXTRACT(DOW) convention:
# Sunday = 0, Monday = 1, ..., Saturday = 6.
WEEKDAYS = range(1, 6)

# Each entry is a recurring availability window.
AVAILABILITY_WINDOWS = [
    (time(9, 0), time(12, 0)),
    (time(13, 0), time(17, 0)),
]

SLOT_MINUTES = 30


# ---------------------------------------------------------
# 3. Validate the drug interaction JSON file
# ---------------------------------------------------------

def validate_drug_interactions():
    if not DRUG_INTERACTIONS_FILE.is_file():
        raise FileNotFoundError(
            f"Drug interaction file not found: {DRUG_INTERACTIONS_FILE}"
        )

    with DRUG_INTERACTIONS_FILE.open("r", encoding="utf-8") as file:
        data = json.load(file)

    interactions = data.get("interactions")

    if not isinstance(interactions, list):
        raise ValueError(
            "The JSON file must contain an 'interactions' list."
        )

    if not interactions:
     raise ValueError(
        "The drug interaction dataset must contain at least one interaction."
    )

    required_fields = {
        "drug_a",
        "drug_b",
        "severity",
        "description",
        "recommendation",
        "source",
    }

    for index, interaction in enumerate(interactions, start=1):
        if not isinstance(interaction, dict):
            raise ValueError(
                f"Interaction {index} must be a JSON object."
            )

        missing_fields = required_fields - interaction.keys()

        if missing_fields:
            raise ValueError(
                f"Interaction {index} is missing fields: "
                f"{', '.join(sorted(missing_fields))}"
            )

    print(f"Validated {len(interactions)} drug interactions.")

    return len(interactions)


# ---------------------------------------------------------
# 4. Create or retrieve hospital
# ---------------------------------------------------------

def get_or_create_hospital(cursor):
    cursor.execute(
        """
        INSERT INTO hospitals (
            name, address, city, state, phone
        )
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (name) DO UPDATE SET
            address = EXCLUDED.address,
            city = EXCLUDED.city,
            state = EXCLUDED.state,
            phone = EXCLUDED.phone
        RETURNING id
        """,
        (
            HOSPITAL_NAME,
            HOSPITAL_ADDRESS,
            HOSPITAL_CITY,
            HOSPITAL_STATE,
            HOSPITAL_PHONE,
        ),
    )

    row = cursor.fetchone()

    if row is None:
        raise RuntimeError(
            f"Could not find or create hospital: {HOSPITAL_NAME}"
        )

    return row[0]


# ---------------------------------------------------------
# 5. Create or retrieve departments
# ---------------------------------------------------------

def get_or_create_department(cursor, hospital_id, department_name):
    cursor.execute(
        """
        INSERT INTO departments (hospital_id, name)
        VALUES (%s, %s)
        ON CONFLICT (hospital_id, name) DO NOTHING
        """,
        (hospital_id, department_name),
    )

    cursor.execute(
        """
        SELECT id
        FROM departments
        WHERE hospital_id = %s
          AND name = %s
        """,
        (hospital_id, department_name),
    )

    row = cursor.fetchone()

    if row is None:
        raise RuntimeError(
            f"Could not find or create department: {department_name}"
        )

    return row[0]


# ---------------------------------------------------------
# 6. Create or retrieve doctors
# ---------------------------------------------------------

def get_or_create_doctor(cursor, department_id, doctor):
    cursor.execute(
        """
        SELECT id, is_active
        FROM doctors
        WHERE department_id = %s
          AND LOWER(name) = LOWER(%s)
        ORDER BY id
        LIMIT 1
        """,
        (department_id, doctor["name"]),
    )

    row = cursor.fetchone()

    if row is not None:
        return row[0], row[1]

    cursor.execute(
        """
        INSERT INTO doctors (
            department_id,
            name,
            specialization,
            consultation_fee,
            is_active
        )
        VALUES (%s, %s, %s, %s, TRUE)
        RETURNING id, is_active
        """,
        (
            department_id,
            doctor["name"],
            doctor["specialization"],
            doctor["consultation_fee"],
        ),
    )

    row = cursor.fetchone()

    if row is None:
        raise RuntimeError(
            f"Could not create doctor: {doctor['name']}"
        )

    return row[0], row[1]


# ---------------------------------------------------------
# 7. Add recurring doctor availability
# ---------------------------------------------------------

def seed_doctor_availability(cursor, doctor_id):
    """Make the doctor's windows exactly the configured ones.

    Windows left by older seed data (for example the overlapping
    09:00-13:00 window the schema file used to insert) are removed, so
    no slot is listed twice or falls in the lunch break.
    """

    cursor.execute(
        """
        DELETE FROM doctor_availability
        WHERE doctor_id = %s
          AND NOT (
              day_of_week = ANY(%s)
              AND (start_time, end_time) IN (
                  SELECT * FROM UNNEST(%s::time[], %s::time[])
              )
          )
        """,
        (
            doctor_id,
            list(WEEKDAYS),
            [start for start, _ in AVAILABILITY_WINDOWS],
            [end for _, end in AVAILABILITY_WINDOWS],
        ),
    )

    inserted = 0

    for day in WEEKDAYS:
        for start_time, end_time in AVAILABILITY_WINDOWS:
            cursor.execute(
                """
                INSERT INTO doctor_availability (
                    doctor_id,
                    day_of_week,
                    start_time,
                    end_time,
                    slot_minutes
                )
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (
                    doctor_id,
                    day_of_week,
                    start_time,
                    end_time
                ) DO NOTHING
                RETURNING id
                """,
                (
                    doctor_id,
                    day,
                    start_time,
                    end_time,
                    SLOT_MINUTES,
                ),
            )

            if cursor.fetchone() is not None:
                inserted += 1

    return inserted


# ---------------------------------------------------------
# 8. Booking references for appointments made before P4-4
# ---------------------------------------------------------

def backfill_booking_references(cursor):
    cursor.execute(
        "SELECT id FROM appointments WHERE booking_reference IS NULL"
    )
    ids = [row[0] for row in cursor.fetchall()]

    for appointment_id in ids:
        cursor.execute(
            "UPDATE appointments SET booking_reference = %s WHERE id = %s",
            (new_booking_reference(), appointment_id),
        )

    return len(ids)


# ---------------------------------------------------------
# 9. Main database seeding process
# ---------------------------------------------------------

def main():
    interaction_count = validate_drug_interactions()

    print("\nConnecting to PostgreSQL...")

    total_availability_inserted = 0
    doctor_count = 0

    # The connection context commits on success and rolls back
    # if an exception occurs.
    with psycopg.connect(DATABASE_URL) as connection:
        with connection.cursor() as cursor:

            hospital_id = get_or_create_hospital(cursor)

            print(f"Hospital ready: {HOSPITAL_NAME} (ID: {hospital_id})")

            department_ids = {}

            for department_name in DEPARTMENTS:
                department_id = get_or_create_department(
                    cursor,
                    hospital_id,
                    department_name,
                )

                department_ids[department_name] = department_id

                print(
                    f"Department ready: {department_name} "
                    f"(ID: {department_id})"
                )

            for doctor in DOCTORS:
                department_id = department_ids[doctor["department"]]

                doctor_id, is_active = get_or_create_doctor(
                    cursor,
                    department_id,
                    doctor,
                )

                doctor_count += 1

                print(
                    f"Doctor ready: {doctor['name']} "
                    f"(ID: {doctor_id})"
                )

                if is_active:
                    inserted = seed_doctor_availability(
                        cursor,
                        doctor_id,
                    )

                    total_availability_inserted += inserted

                    print(
                        f"  New availability windows inserted: {inserted}"
                    )
                else:
                    print(
                        "  Doctor is inactive; availability was not added."
                    )

            backfilled = backfill_booking_references(cursor)

            if backfilled:
                print(f"Booking references added: {backfilled}")

            # Display final database counts.
            print("\nDatabase totals after seeding:")

            for table_name in (
                "hospitals",
                "departments",
                "doctors",
                "doctor_availability",
                "appointments",
            ):
                cursor.execute(
                    f"SELECT COUNT(*) FROM {table_name}"
                )
                count = cursor.fetchone()[0]
                print(f"  {table_name}: {count}")

    print("\nSeeding completed successfully.")
    print(f"Doctors checked: {doctor_count}")
    print(
        "New availability windows inserted: "
        f"{total_availability_inserted}"
    )
    print(f"Drug interactions validated: {interaction_count}")
    print("Existing database tables were not modified or recreated.")


if __name__ == "__main__":
    main()
