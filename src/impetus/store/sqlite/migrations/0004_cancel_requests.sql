-- Requests to stop running attempts, written with the transition that made
-- them unwanted and sent to the executor after commit, like dispatches.

CREATE TABLE cancel_requests (
    seq          INTEGER PRIMARY KEY,
    attempt_id   TEXT    NOT NULL UNIQUE,
    goal_id      TEXT    NOT NULL REFERENCES goals (id),
    reason       TEXT    NOT NULL,
    requested_at TEXT    NOT NULL,
    sent_at      TEXT
) STRICT;

CREATE INDEX cancel_requests_unsent ON cancel_requests (seq) WHERE sent_at IS NULL;
