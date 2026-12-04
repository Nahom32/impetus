-- Index outcome events by attempt, so applying an outcome can see what was
-- already reported for the same attempt (settled once, stale progress ignored).

ALTER TABLE events ADD COLUMN attempt_id TEXT;

UPDATE events SET attempt_id = json_extract(body, '$.outcome.attempt_id')
    WHERE kind = 'outcome';

CREATE INDEX events_by_attempt ON events (attempt_id, seq) WHERE attempt_id IS NOT NULL;
