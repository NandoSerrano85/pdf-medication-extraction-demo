#!/usr/bin/env bash
# Runs once, when the data folder is first created.
#
# Two roles:
#   medextract_owner  owns the tables. It can only sign in from inside the
#                     container.
#   medextract_app    what the app signs in as. It can add and read log
#                     entries and keep review state, and nothing else.
set -euo pipefail

app_password="$(tr -d '\n' < /run/db/app-password)"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v app_password="$app_password" <<'SQL'
CREATE ROLE medextract_app LOGIN PASSWORD :'app_password'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION CONNECTION LIMIT 40;

REVOKE ALL ON DATABASE medextract FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT CONNECT ON DATABASE medextract TO medextract_app;
GRANT USAGE ON SCHEMA public TO medextract_app;

-- Every payload column holds AES-256-GCM ciphertext made by the app. The
-- database never sees a medication, a name or a note in the clear, and
-- case_ref is a keyed hash of the case id, not the id.

-- The working copy of a case under review, and where the case was routed.
CREATE TABLE review_state (
    case_ref    bytea       NOT NULL,
    kind        text        NOT NULL CHECK (kind IN ('review', 'route')),
    payload     bytea       NOT NULL,
    updated_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (case_ref, kind)
);

-- The edit log and the view log. Rows are only ever added. Each row carries
-- a keyed hash of the row before it, so a removed or altered row is found.
CREATE TABLE event_log (
    id        bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    stream    text        NOT NULL CHECK (stream IN ('audit', 'access')),
    ts        timestamptz NOT NULL DEFAULT now(),
    case_ref  bytea,
    payload   bytea       NOT NULL,
    prev_mac  bytea       NOT NULL,
    mac       bytea       NOT NULL
);
CREATE INDEX event_log_stream_id ON event_log (stream, id DESC);
CREATE INDEX event_log_case ON event_log (stream, case_ref, id DESC);

CREATE FUNCTION event_log_is_append_only() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'event_log is append-only' USING ERRCODE = 'insufficient_privilege';
END;
$$;
CREATE TRIGGER event_log_no_change
    BEFORE UPDATE OR DELETE ON event_log
    FOR EACH ROW EXECUTE FUNCTION event_log_is_append_only();
CREATE TRIGGER event_log_no_truncate
    BEFORE TRUNCATE ON event_log
    FOR EACH STATEMENT EXECUTE FUNCTION event_log_is_append_only();

GRANT SELECT, INSERT, UPDATE, DELETE ON review_state TO medextract_app;
GRANT SELECT, INSERT ON event_log TO medextract_app;
SQL
