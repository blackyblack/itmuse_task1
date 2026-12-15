CREATE TABLE IF NOT EXISTS users (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    inn text NOT NULL UNIQUE,
    full_name text NOT NULL,
    phone text NOT NULL,
    requested_permissions text[] NOT NULL,
    permissions text[] NOT NULL DEFAULT '{}',
    status text NOT NULL DEFAULT 'PENDING'
        CHECK (status IN ('PENDING', 'IN_PROGRESS', 'COMPLETED', 'FAILED')),
    error text
);

-- Phone numbers must be unique among active users.
CREATE UNIQUE INDEX IF NOT EXISTS active_phone ON users (phone)
    WHERE status IN ('PENDING', 'IN_PROGRESS');

-- One queued step per active binding. A successful step replaces itself.
CREATE TABLE IF NOT EXISTS soap_queue (
    user_id bigint PRIMARY KEY REFERENCES users (id),
    step text NOT NULL DEFAULT 'BIND'
        CHECK (step IN ('BIND', 'BIND_MESSAGE', 'STATUS', 'STATUS_MESSAGE')),
    message_id text,
    application_id text,
    failures integer NOT NULL DEFAULT 0,
    available_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE INDEX IF NOT EXISTS queue_order ON soap_queue (available_at, user_id);

CREATE TABLE IF NOT EXISTS soap_audit (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    direction text NOT NULL CHECK (direction IN ('OUTGOING', 'INCOMING')),
    method_name text NOT NULL,
    payload bytea,
    related_user_id bigint NOT NULL REFERENCES users (id),
    related_message_id text,
    http_status integer,
    soap_status text,
    error_text text
);

CREATE INDEX IF NOT EXISTS user_history ON soap_audit (related_user_id, id);
