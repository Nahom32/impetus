-- Initial schema for the goal store.
--
-- Conventions:
--   * Timestamps are ISO-8601 strings with a UTC offset.
--   * Columns named in JSON form hold values encoded by impetus.store.codec.
--   * Constraints mirror the core invariants, so the database rejects
--     inconsistent state even if application checks are bypassed.

CREATE TABLE objectives (
    id          TEXT    PRIMARY KEY,
    priority    INTEGER NOT NULL,
    created_at  TEXT    NOT NULL,
    deadline    TEXT,
    body        TEXT    NOT NULL CHECK (json_valid(body))
) STRICT;

CREATE TABLE goals (
    id                  TEXT    PRIMARY KEY,
    objective_id        TEXT    NOT NULL REFERENCES objectives (id),
    state               TEXT    NOT NULL CHECK (state IN (
                                    'candidate', 'ready', 'active', 'suspended',
                                    'blocked', 'satisfied', 'closed')),
    dedup_key           TEXT    NOT NULL,
    target_outcome      TEXT    NOT NULL,
    success_check       TEXT    NOT NULL,
    required_capability TEXT    NOT NULL,
    estimated_cost      TEXT    NOT NULL CHECK (json_valid(estimated_cost)),
    unlocks             TEXT    NOT NULL CHECK (json_valid(unlocks)),
    wake_conditions     TEXT    NOT NULL CHECK (json_valid(wake_conditions)),
    attempts            INTEGER NOT NULL CHECK (attempts >= 0),
    closure_reason      TEXT    CHECK (closure_reason IN (
                                    'cancelled', 'expired', 'failed', 'partial_delivery')),
    closure_note        TEXT    NOT NULL DEFAULT '',
    CHECK ((state = 'closed') = (closure_reason IS NOT NULL))
) STRICT;

CREATE INDEX goals_by_objective ON goals (objective_id);

-- One foreground goal.
CREATE UNIQUE INDEX one_active_goal ON goals (state) WHERE state = 'active';

-- Proposals for the same outcome merge into one open goal.
CREATE UNIQUE INDEX one_open_goal_per_dedup_key ON goals (dedup_key)
    WHERE state IN ('candidate', 'ready', 'active', 'suspended', 'blocked');

CREATE TABLE goal_dependencies (
    goal_id    TEXT NOT NULL REFERENCES goals (id) ON DELETE CASCADE,
    depends_on TEXT NOT NULL REFERENCES goals (id),
    PRIMARY KEY (goal_id, depends_on),
    CHECK (goal_id <> depends_on)
) STRICT, WITHOUT ROWID;

CREATE INDEX goal_dependencies_by_target ON goal_dependencies (depends_on);

CREATE TABLE checkpoints (
    goal_id  TEXT PRIMARY KEY REFERENCES goals (id) ON DELETE CASCADE,
    summary  TEXT NOT NULL,
    saved_at TEXT NOT NULL,
    data     TEXT NOT NULL CHECK (json_valid(data))
) STRICT;

CREATE TABLE evidence (
    goal_id     TEXT    NOT NULL REFERENCES goals (id) ON DELETE CASCADE,
    position    INTEGER NOT NULL,
    source      TEXT    NOT NULL,
    claim       TEXT    NOT NULL,
    observed_at TEXT    NOT NULL,
    refs        TEXT    NOT NULL CHECK (json_valid(refs)),
    data        TEXT    NOT NULL CHECK (json_valid(data)),
    PRIMARY KEY (goal_id, position)
) STRICT, WITHOUT ROWID;

-- The allowance a goal holds. Kept until the goal's final usage is known.
CREATE TABLE reservations (
    goal_id TEXT PRIMARY KEY REFERENCES goals (id) ON DELETE CASCADE,
    amount  TEXT NOT NULL CHECK (json_valid(amount))
) STRICT;

-- An external job is outstanding on at most one goal.
CREATE TABLE outstanding_jobs (
    job_id  TEXT PRIMARY KEY,
    goal_id TEXT NOT NULL REFERENCES goals (id) ON DELETE CASCADE
) STRICT;

CREATE INDEX outstanding_jobs_by_goal ON outstanding_jobs (goal_id);

CREATE TABLE decisions (
    seq          INTEGER PRIMARY KEY,
    id           TEXT    NOT NULL UNIQUE,
    trigger_id   TEXT    NOT NULL,
    action       TEXT    NOT NULL CHECK (action IN (
                             'dispatch', 'continue', 'wait', 'deliver', 'deliver_partial')),
    goal_id      TEXT    REFERENCES goals (id),
    objective_id TEXT    REFERENCES objectives (id),
    decided_at   TEXT    NOT NULL,
    rationale    TEXT    NOT NULL,
    budgets      TEXT    NOT NULL CHECK (json_valid(budgets)),
    alternatives TEXT    NOT NULL CHECK (json_valid(alternatives))
) STRICT;

-- Every applied event, keyed by ID so each is applied exactly once. No foreign
-- keys: callbacks may arrive for goals that are closed or not yet known.
CREATE TABLE events (
    seq          INTEGER PRIMARY KEY,
    id           TEXT    NOT NULL UNIQUE,
    kind         TEXT    NOT NULL CHECK (kind IN (
                             'user_request', 'observation', 'outcome', 'timer', 'cancellation')),
    occurred_at  TEXT    NOT NULL,
    recorded_at  TEXT    NOT NULL,
    objective_id TEXT,
    goal_id      TEXT,
    body         TEXT    NOT NULL CHECK (json_valid(body))
) STRICT;

CREATE INDEX events_by_goal ON events (goal_id) WHERE goal_id IS NOT NULL;

-- Dispatch requests are written with the decision that caused them and marked
-- sent once the executor accepts them; unsent rows are replayed after restart.
CREATE TABLE pending_dispatches (
    seq          INTEGER PRIMARY KEY,
    attempt_id   TEXT    NOT NULL UNIQUE,
    goal_id      TEXT    NOT NULL REFERENCES goals (id),
    decision_id  TEXT    NOT NULL REFERENCES decisions (id),
    allowance    TEXT    NOT NULL CHECK (json_valid(allowance)),
    requested_at TEXT    NOT NULL,
    sent_at      TEXT
) STRICT;

CREATE INDEX pending_dispatches_unsent ON pending_dispatches (seq) WHERE sent_at IS NULL;
