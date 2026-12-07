-- 0009: the views use the relevance rules instead of the exact/loose title match (Phase 4,
-- task 4.4; docs/phase4-plan.md §3). Switched 2026-12-07, after `scout label --report` showed
-- precision 89% (old match 51%), coverage 99%, strong coverage 89%; Russell accepted ~89%.
--
-- v_new_relevant_7d  strong postings, once per duplicate group (the group's first-seen
--                    posting, as the digest counts them; it used to show both copies), with
--                    the reasons at the end
-- v_review           possible postings, with the reasons
-- A posting not judged yet (relevance NULL) counts as possible.

SET search_path = scout;

CREATE OR REPLACE VIEW v_new_relevant_7d AS
SELECT p.id, p.first_seen_at, p.title, COALESCE(e.name, p.employer_name) AS employer,
       p.city, p.area, COALESCE(NULLIF(p.ats_workplace, 'unknown'), p.workplace) AS workplace,
       p.salary_text, p.date_posted, p.is_job_bank,
       p.jump_url, p.trust_score, p.dup_group_id, p.matched_terms,
       p.pay_min, p.pay_max, p.pay_currency, p.pay_period, p.found_via,
       p.relevance_reasons
FROM postings p
LEFT JOIN employers e ON e.id = p.employer_id
WHERE p.status = 'active'
  AND p.area IN ('metro', 'remote')
  AND p.relevance = 'strong'
  AND p.first_seen_at > now() - interval '7 days'
  AND NOT EXISTS (SELECT 1 FROM postings q WHERE q.dup_group_id = p.dup_group_id
                  AND q.id <> p.id AND (q.first_seen_at, q.id) < (p.first_seen_at, p.id))
ORDER BY p.first_seen_at DESC;

CREATE OR REPLACE VIEW v_review AS
SELECT p.id, p.first_seen_at, p.title, COALESCE(e.name, p.employer_name) AS employer,
       p.city, p.area, p.matched_terms, p.jump_url,
       p.relevance_reasons
FROM postings p
LEFT JOIN employers e ON e.id = p.employer_id
WHERE p.status = 'active'
  AND p.area IN ('metro', 'remote')
  AND COALESCE(p.relevance, 'possible') = 'possible'
ORDER BY p.first_seen_at DESC;
