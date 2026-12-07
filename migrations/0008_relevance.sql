-- 0008: relevance from rules, next to the old exact/loose title match (Phase 4, task 4.3;
-- docs/phase4-plan.md §3).
--
-- postings.relevance          strong / possible / no, from src/scout/pipeline/relevance.py
--                             and config/relevance.json; recomputed after every sweep and
--                             enrichment (and by `scout relevance`), so a rule change applies
--                             to every posting. NULL until the first run after this migration.
-- postings.relevance_reasons  why, e.g. {"role: data analyst"} or {"no: intern"}
--
-- match_quality stays as it is: the digest, `scout status` and the views keep using it until
-- `scout label --report` shows the rules meet the plan's targets (§6), then they switch.

SET search_path = scout;

ALTER TABLE postings
    ADD COLUMN relevance text CHECK (relevance IN ('strong', 'possible', 'no')),
    ADD COLUMN relevance_reasons text[] NOT NULL DEFAULT '{}';
