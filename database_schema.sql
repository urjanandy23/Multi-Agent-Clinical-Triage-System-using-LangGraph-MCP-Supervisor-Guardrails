
-- Clinical Triage Agent: Hospital Database Schema

CREATE TABLE IF NOT EXISTS hospitals (
    id SERIAL PRIMARY KEY,
    name VARCHAR(150) NOT NULL UNIQUE,
    address TEXT,
    city VARCHAR(100),
    state VARCHAR(100),
    phone VARCHAR(30),
    is_active BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE IF NOT EXISTS departments (
    id SERIAL PRIMARY KEY,
    hospital_id INTEGER NOT NULL REFERENCES hospitals(id),
    name VARCHAR(120) NOT NULL,
    UNIQUE (hospital_id, name)
);

CREATE TABLE IF NOT EXISTS doctors (
    id SERIAL PRIMARY KEY,
    department_id INTEGER NOT NULL REFERENCES departments(id),
    name VARCHAR(150) NOT NULL,
    specialization VARCHAR(150),
    email VARCHAR(255) UNIQUE,
    consultation_fee NUMERIC(10, 2) NOT NULL DEFAULT 0,
    is_active BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE IF NOT EXISTS doctor_availability (
    id SERIAL PRIMARY KEY,
    doctor_id INTEGER NOT NULL REFERENCES doctors(id),
    day_of_week SMALLINT NOT NULL CHECK (day_of_week BETWEEN 0 AND 6),
    start_time TIME NOT NULL,
    end_time TIME NOT NULL,
    slot_minutes INTEGER NOT NULL DEFAULT 30 CHECK (slot_minutes > 0),
    CHECK (end_time > start_time),
    UNIQUE (doctor_id, day_of_week, start_time, end_time)
);

CREATE TABLE IF NOT EXISTS appointments (
    id SERIAL PRIMARY KEY,
    doctor_id INTEGER NOT NULL REFERENCES doctors(id),
    patient_name VARCHAR(150) NOT NULL,
    patient_contact VARCHAR(100),
    booking_reference VARCHAR(12),
    appointment_at TIMESTAMPTZ NOT NULL,
    reason TEXT,
    status VARCHAR(30) NOT NULL DEFAULT 'booked'
        CHECK (status IN ('booked', 'cancelled', 'completed')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_doctors_department
    ON doctors(department_id);

CREATE INDEX IF NOT EXISTS idx_availability_doctor_day
    ON doctor_availability(doctor_id, day_of_week);

CREATE INDEX IF NOT EXISTS idx_appointments_doctor_time
    ON appointments(doctor_id, appointment_at);

CREATE INDEX IF NOT EXISTS idx_appointments_status
    ON appointments(status);

-- P4-4: random booking reference given to the patient; the integer id
-- stays internal. ALTER covers databases created before the column.
ALTER TABLE appointments
    ADD COLUMN IF NOT EXISTS booking_reference VARCHAR(12);

CREATE UNIQUE INDEX IF NOT EXISTS idx_appointments_booking_reference
    ON appointments(booking_reference);

-- P5-2: at most one booked appointment per doctor and time. Cancelled
-- rows do not count, so a cancelled slot can be booked again.
CREATE UNIQUE INDEX IF NOT EXISTS idx_appointments_one_booking_per_slot
    ON appointments(doctor_id, appointment_at)
    WHERE status = 'booked';

-- Demo data is not kept here: run seed_db.py after this file.
