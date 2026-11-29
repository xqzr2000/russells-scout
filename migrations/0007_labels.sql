-- 0007: Russell's own labels on postings (Phase 4, task 4.2; docs/phase4-plan.md §3).
--
-- One current label per posting: yes (a job he'd want to see), maybe, or no. `scout label`
-- writes them (as scout_ingest); a later label replaces the earlier one, and undo deletes it.
-- They measure the relevance rules (task 4.4) and never leave the box: WorkBC data is private.

SET search_path = scout;

CREATE TABLE labels (
    posting_id  bigint PRIMARY KEY REFERENCES postings (id),
    label       text NOT NULL CHECK (label IN ('yes', 'maybe', 'no')),
    note        text CHECK (length(note) <= 500),
    labelled_at timestamptz NOT NULL DEFAULT now()
);

GRANT INSERT, UPDATE, DELETE ON labels TO scout_ingest;
