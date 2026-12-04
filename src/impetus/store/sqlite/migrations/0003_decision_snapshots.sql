-- The state each decision was made from. Snapshots are keyed by a hash of
-- their contents, so a state seen by several decisions is stored once.

CREATE TABLE snapshots (
    id       TEXT PRIMARY KEY,
    taken_at TEXT NOT NULL,
    body     TEXT NOT NULL CHECK (json_valid(body))
) STRICT;

ALTER TABLE decisions ADD COLUMN snapshot_id TEXT REFERENCES snapshots (id);
