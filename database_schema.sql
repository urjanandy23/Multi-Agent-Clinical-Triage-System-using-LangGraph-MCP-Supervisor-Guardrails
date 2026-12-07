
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

-- Sample hospital
INSERT INTO hospitals (name, address, city, state, phone)
VALUES (
    'City Care Hospital',
    'Main Road',
    'Bhopal',
    'Madhya Pradesh',
    '0000000000'
)
ON CONFLICT (name) DO NOTHING;

-- Sample departments
INSERT INTO departments (hospital_id, name)
SELECT id, 'General Medicine'
FROM hospitals
WHERE name = 'City Care Hospital'
ON CONFLICT (hospital_id, name) DO NOTHING;

INSERT INTO departments (hospital_id, name)
SELECT id, 'Cardiology'
FROM hospitals
WHERE name = 'City Care Hospital'
ON CONFLICT (hospital_id, name) DO NOTHING;

INSERT INTO departments (hospital_id, name)
SELECT id, 'Dermatology'
FROM hospitals
WHERE name = 'City Care Hospital'
ON CONFLICT (hospital_id, name) DO NOTHING;

-- Sample doctors
INSERT INTO doctors (
    department_id, name, specialization, email, consultation_fee
)
SELECT id, 'Dr. Aarav Sharma', 'General Physician',
       'aarav.sharma@example.test', 500
FROM departments
WHERE name = 'General Medicine'
ON CONFLICT (email) DO NOTHING;

INSERT INTO doctors (
    department_id, name, specialization, email, consultation_fee
)
SELECT id, 'Dr. Meera Patel', 'Cardiologist',
       'meera.patel@example.test', 800
FROM departments
WHERE name = 'Cardiology'
ON CONFLICT (email) DO NOTHING;

INSERT INTO doctors (
    department_id, name, specialization, email, consultation_fee
)
SELECT id, 'Dr. Riya Verma', 'Dermatologist',
       'riya.verma@example.test', 600
FROM departments
WHERE name = 'Dermatology'
ON CONFLICT (email) DO NOTHING;

-- Sample weekly availability
INSERT INTO doctor_availability (
    doctor_id, day_of_week, start_time, end_time, slot_minutes
)
SELECT id, 1, '09:00', '13:00', 30
FROM doctors
WHERE email = 'aarav.sharma@example.test'
ON CONFLICT DO NOTHING;

INSERT INTO doctor_availability (
    doctor_id, day_of_week, start_time, end_time, slot_minutes
)
SELECT id, 2, '10:00', '14:00', 30
FROM doctors
WHERE email = 'meera.patel@example.test'
ON CONFLICT DO NOTHING;

INSERT INTO doctor_availability (
    doctor_id, day_of_week, start_time, end_time, slot_minutes
)
SELECT id, 3, '09:00', '12:00', 30
FROM doctors
WHERE email = 'riya.verma@example.test'
ON CONFLICT DO NOTHING;
