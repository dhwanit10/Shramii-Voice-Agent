-- PostgreSQL schema. Safe to run again: nothing is dropped or overwritten.
-- Needs PostgreSQL 14 or newer.

CREATE SCHEMA IF NOT EXISTS shramii;
SET search_path TO shramii;

CREATE TABLE IF NOT EXISTS customers (
    customer_id        text PRIMARY KEY,
    full_name          text NOT NULL,
    phone              text NOT NULL UNIQUE,
    address            text NOT NULL,
    preferred_language text NOT NULL DEFAULT 'English',
    do_not_call        boolean NOT NULL DEFAULT false,
    created_at         timestamptz NOT NULL DEFAULT now(),
    updated_at         timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS technicians (
    technician_id text PRIMARY KEY,
    full_name     text NOT NULL,
    phone         text NOT NULL UNIQUE,
    is_active     boolean NOT NULL DEFAULT true,
    created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS visits (
    visit_id          integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    customer_id       text NOT NULL REFERENCES customers,
    service_date      date NOT NULL,
    appliance         text NOT NULL,
    problem           text,
    landmark          text,
    preferred_slot    text,
    status            text NOT NULL DEFAULT 'pending_confirmation' CHECK (status IN (
        'pending_confirmation', 'confirmed', 'reschedule_requested', 'rescheduled',
        'cancelled', 'waiting_list', 'under_review')),
    needs_human       boolean NOT NULL DEFAULT false,
    last_call_outcome text CHECK (last_call_outcome IN (
        'scheduled', 'cancelled', 'reschedule_requested', 'waiting_list',
        'human_handoff', 'no_answer', 'invalid_input', 'opted_out')),
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now()
);

-- A customer can have one active visit per day. Cancelled visits stay as history.
CREATE UNIQUE INDEX IF NOT EXISTS one_active_visit_per_customer_per_day
    ON visits (customer_id, service_date) WHERE status <> 'cancelled';
CREATE INDEX IF NOT EXISTS visits_by_date_and_status ON visits (service_date, status);

CREATE TABLE IF NOT EXISTS waiting_list (
    waiting_id     integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    customer_id    text NOT NULL REFERENCES customers,
    -- Set when the customer already has a visit, so it is reused instead of creating another.
    visit_id       integer REFERENCES visits,
    service_date   date NOT NULL,
    appliance      text NOT NULL,
    preferred_slot text NOT NULL CHECK (preferred_slot IN (
        '09:00-11:00', '11:00-13:00', '14:00-16:00', '16:00-18:00',
        'morning', 'afternoon', 'evening', 'any')),
    status         text NOT NULL DEFAULT 'waiting' CHECK (status IN ('waiting', 'filled', 'closed')),
    waiting_since  timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS one_active_waiting_entry_per_customer
    ON waiting_list (customer_id) WHERE status = 'waiting';
CREATE INDEX IF NOT EXISTS waiting_list_longest_first
    ON waiting_list (service_date, waiting_since) WHERE status = 'waiting';

CREATE TABLE IF NOT EXISTS technician_schedule (
    schedule_id   integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    technician_id text NOT NULL REFERENCES technicians,
    visit_id      integer NOT NULL REFERENCES visits,
    service_date  date NOT NULL,
    slot          text NOT NULL CHECK (slot IN (
        '09:00-11:00', '11:00-13:00', '14:00-16:00', '16:00-18:00')),
    status        text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'released')),
    created_at    timestamptz NOT NULL DEFAULT now(),
    released_at   timestamptz,
    CHECK ((status = 'released') = (released_at IS NOT NULL))
);

-- These two indexes prevent double booking. Released rows are ignored and stay as history.
CREATE UNIQUE INDEX IF NOT EXISTS one_active_visit_per_technician_slot
    ON technician_schedule (technician_id, service_date, slot) WHERE status = 'active';
CREATE UNIQUE INDEX IF NOT EXISTS one_active_place_per_visit
    ON technician_schedule (visit_id) WHERE status = 'active';

CREATE TABLE IF NOT EXISTS call_responses (
    response_id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    call_id     text NOT NULL,
    turn        integer NOT NULL CHECK (turn >= 0),
    customer_id text NOT NULL REFERENCES customers,
    visit_id    integer REFERENCES visits,
    input_type  text NOT NULL CHECK (input_type IN ('dtmf', 'speech', 'no_answer', 'hangup')),
    input_value text,
    is_valid    boolean NOT NULL DEFAULT true,  -- false for a wrong key such as 7
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (call_id, turn)  -- a retry cannot save the same reply twice
);

CREATE INDEX IF NOT EXISTS call_responses_by_customer ON call_responses (customer_id, created_at);

-- Documents are saved here first and then sent to MongoDB, so none are lost if MongoDB is down.
-- There is one row per MongoDB document. A later change updates the row and sends it again.
CREATE TABLE IF NOT EXISTS mongo_outbox (
    outbox_id    integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    collection   text NOT NULL CHECK (collection IN (
        'call_transcripts', 'extracted_details', 'agent_decision_logs', 'human_handoff_cases')),
    call_id      text NOT NULL,
    document     jsonb NOT NULL,
    attempts     integer NOT NULL DEFAULT 0,
    last_error   text,
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now(),
    delivered_at timestamptz,
    UNIQUE (collection, call_id)
);

CREATE INDEX IF NOT EXISTS mongo_outbox_undelivered
    ON mongo_outbox (outbox_id) WHERE delivered_at IS NULL;

CREATE OR REPLACE FUNCTION set_updated_at() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$;

CREATE OR REPLACE TRIGGER customers_updated BEFORE UPDATE ON customers
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE OR REPLACE TRIGGER visits_updated BEFORE UPDATE ON visits
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE OR REPLACE TRIGGER waiting_list_updated BEFORE UPDATE ON waiting_list
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
