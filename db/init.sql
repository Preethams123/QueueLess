-- QueueLess PostgreSQL schema and seed data

CREATE TABLE IF NOT EXISTS services (
    id SERIAL PRIMARY KEY,
    code VARCHAR(10) NOT NULL UNIQUE,
    name VARCHAR(100) NOT NULL,
    prefix VARCHAR(4) NOT NULL,
    avg_service_minutes INTEGER NOT NULL DEFAULT 5,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS tickets (
    id SERIAL PRIMARY KEY,
    service_id INTEGER NOT NULL REFERENCES services(id) ON DELETE CASCADE,
    token_number VARCHAR(20) NOT NULL,
    customer_name VARCHAR(120) NOT NULL,
    contact VARCHAR(60) DEFAULT '',
    notes VARCHAR(255) DEFAULT '',
    status VARCHAR(20) NOT NULL DEFAULT 'waiting'
        CHECK (status IN ('waiting', 'serving', 'completed', 'cancelled')),
    priority VARCHAR(20) NOT NULL DEFAULT 'routine'
        CHECK (priority IN ('routine', 'priority', 'urgent')),
    patient_age VARCHAR(20) DEFAULT '',
    counter_label VARCHAR(40) DEFAULT '',
    handled_by VARCHAR(80) DEFAULT '',
    handled_role VARCHAR(20) DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    called_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_tickets_status_created
    ON tickets (status, created_at);

CREATE INDEX IF NOT EXISTS idx_tickets_service_status
    ON tickets (service_id, status);

CREATE INDEX IF NOT EXISTS idx_tickets_completed_at
    ON tickets (completed_at)
    WHERE completed_at IS NOT NULL;

CREATE TABLE IF NOT EXISTS staff_users (
    id SERIAL PRIMARY KEY,
    username VARCHAR(40) NOT NULL UNIQUE,
    full_name VARCHAR(80) NOT NULL,
    email VARCHAR(120) DEFAULT '',
    department VARCHAR(60) DEFAULT '',
    role VARCHAR(20) NOT NULL
        CHECK (role IN ('doctor', 'nurse', 'reception')),
    default_counter VARCHAR(40) NOT NULL DEFAULT 'Counter 1',
    password_hash TEXT NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

INSERT INTO services (code, name, prefix, avg_service_minutes) VALUES
    ('GEN', 'General Medicine (OPD)', 'A', 5),
    ('BIL', 'Billing & Insurance', 'B', 7),
    ('SUP', 'Nursing Triage & Lab', 'T', 10)
ON CONFLICT (code) DO NOTHING;
