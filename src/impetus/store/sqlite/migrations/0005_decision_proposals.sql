-- The proposals each decision was made from. With the decision's snapshot and
-- its trigger event, they are everything needed to replay the decision.
-- Decisions recorded before this migration have none.

ALTER TABLE decisions ADD COLUMN proposals TEXT NOT NULL DEFAULT '[]'
    CHECK (json_valid(proposals));
