# Phase 5 plan: requirements report

Status: **draft** (2026-12-02). It's built after Phase 4 closes. Long-run hardening moves to
Phase 6. Architecture plan: [architecture-plan.md](architecture-plan.md) §13.

**Goal:** measure what the jobs Scout finds ask for: years of experience, skills and tools, and
domain (lab, scientific, manufacturing). Russell checks his study roadmap against the result
([Russell-Study-ML README §2](https://github.com/xqzr2000/Russell-Study-ML#2-turning-scouts-output-into-evidence)).
**Exit:** the report runs by hand on the box, and `docs/phase5-results.md` holds its aggregate
tables, **by 2027-03-15**. The roadmap decides a flex slot on 03-29 from it (§6).

## 1. Why

The postings keep asking for **5+ years of experience**. Russell has none under a data
scientist or ML engineer title. His plan is not to fabricate anything. His lab years (instrument
data → SQL → LIMS, automated analysis) count as related experience, and projects prove the
modern ML and agent part. Scout's job is to measure the bar instead of guessing it:
- how many jobs ask for less than 5 years;
- how many accept a related field or equivalent experience;
- which skills come up most;
- whether lab or scientific experience is valued anywhere.

Scout's job stays narrow: it finds jobs and reports on them. Building projects from the result
happens in the roadmap, not here.

## 2. Decisions (2026-12-02)

- **Its own phase, not a Phase 4 task.** It needs three things from Phase 4: the relevance
  rules (migration 0008), Russell's labels, and the descriptions the new sources bring. Phase
  4's last step, 4.7, is already "two weeks on the timers, then results".
- **Rules only, zero tokens**, like the rest of Scout: a regex for years, and a keyword
  dictionary for skills and domains.
- **Data stays on the box.** The public results show only counts, rates and group sizes: no
  quotes from postings and no employer names. Tests and the notebook use made-up postings.
- **Run by hand, quarterly** (`scout requirements`), not on a timer.

## 3. What the data allows (checked 2026-12-02)

All counts are **jobs**: the copies in a duplicate group count once. Metro Vancouver or remote,
everything seen since 2026-10-30.

| | Jobs | With a description |
|---|---|---|
| Active | 220 | 93 (42%) |
| Removed | 101 | 37 (37%) |
| **All** | **321** | **130 (40%)** |

Descriptions come only from job-board enrichment. WorkBC's own job record has no description
text: its open-source job-detail endpoint returns structured fields only (bcgov/workbc-jb,
`SearchController.GetJobDetail`). By platform:

| Platform | Jobs | With a description | Why not |
|---|---|---|---|
| Employer's own site (custom) | 97 | 1 | No adapter (Amazon's is counted separately) |
| Workday | 89 | 49 | Workday's rate limiting (Phase 3 watch item) |
| Greenhouse | 35 | 21 | Unknown; to check (§4) |
| Ashby, Amazon, Lever | 62 | 59 | |
| Job Bank, Oracle, Workable, Rippling, SmartRecruiters, 3 others | 38 | 0 | No adapter |

The custom-site jobs are EA (13) and lululemon (11); Huawei (6); the health authorities (PHSA 5,
Fraser Health 3, Vancouver Coastal Health 3); then about 40 employers with 1–3 jobs each.

What follows:
- **Years and skills:** 130 jobs gives a rate to about ±9 points. Splits by label are weaker:
  50 jobs gives about ±14. About 100 jobs turn over a month, so expect roughly 250 jobs with a
  description by mid-March (an estimate).
- **Domain is the weakest question.** Few employers have names that suggest the domain
  (a health-tech firm, a battery maker, an earth-observation firm, PHSA), and most of their jobs
  have no description. Scout's title search may also miss domain roles altogether. So the
  report counts domain signals in titles and employer names too, as a separate, weaker column,
  and the gaps get worked on during Phase 4 (§4).

## 4. Before Phase 5 (during Phase 4)

- **4.5 as planned:** task 0004 (EA and lululemon) brings descriptions for 24 of the 97
  custom-site jobs.
- **4.6, re-counted:** Workable is down to 6 jobs. The candidates are:
  - Oracle (9);
  - the three health authorities (11; first check whether they share a platform);
  - or a **generic reader for the long tail**. Many career pages embed a schema.org
    `JobPosting` in JSON-LD, description included, so one rule-based reader could serve any of
    those sites. The agent checks first how many of the custom-site links have one.

  Decide when 4.6 starts.
- **Domain terms, dry run:** try 3–4 domain titles, such as "LIMS", "laboratory", "scientific
  data" and "chemist". `scout sweep --dry-run --term` refuses terms that aren't configured, so
  this needs a small option (or the terms added as explore terms first). Terms with a yield go
  in when 4.4's report drops the dead explore terms, which keeps the sweep within twice today's
  requests.
- **Greenhouse:** find out why 14 of 35 jobs have no description (closed before enrichment
  reached them? boards Scout doesn't know?).

## 5. The report (tasks 5.1–5.4)

**5.1 Rules** (`pipeline/requirements.py`, dictionaries in `config/requirements.json`):
- **Years.** A number (digits, or a word from one to fifteen), an optional range ("3–5", "3 to
  5") or "+", "or more", "at least", "minimum", followed within a few words by "year(s)" and
  "experience".
  - Each statement counts by its low end. A job's bucket is its **highest required minimum**:
    the bar it screens on. "5+ years in data science, 2+ with Spark" is 5+.
  - Buckets: ≤2, 3–4, 5+, not stated.
  - A statement marked "preferred", "nice to have", "an asset" or "bonus" is reported
    separately and doesn't set the bucket.
  - Flags: **related** ("or a related field", "or equivalent experience") and **degree
    substitute** ("PhD or 2 years", "Master's plus 3").
  - The matched phrases are kept for the hand check.
- **Skills and tools:** a canonical name with its patterns, matched on word boundaries, present
  or absent per job. For example: SQL, Python, R, statistics, A/B testing and experimentation,
  causal inference, scikit-learn, PyTorch, TensorFlow, Spark, Databricks, dbt, Airflow,
  Snowflake, BigQuery, Redshift, Tableau, Power BI, Looker, AWS, GCP, Azure, Docker, Kubernetes,
  MLOps, LLMs and GenAI, RAG, agents. Short names (R, Go) need their own patterns.
- **Domains:** lab or laboratory, chemistry, scientific, manufacturing, pharma or biotech,
  environmental, LIMS, instrument data, QA/QC. Matched in the description, and separately in the
  title and employer name for jobs without one.

**5.2 `scout requirements`** prints, for jobs first seen in the window (`--since`, default the
last 90 days), copies counted once:
- group sizes and the share with a description, by platform and by group;
- the years buckets, the related and degree-substitute flags, and preferred years;
- skill frequency, and the 15 pairs that appear together most;
- domain matches (description; title or employer only).

Groups: relevance (strong / possible), Russell's labels (yes / maybe / no), and role family.
Every rate shows its count, and groups under 10 jobs show counts only.

**5.3 Hand check.** `scout requirements --sample 30` prints 30 jobs with the phrases matched and
the bucket and flags given. Russell checks them on the box; the output is never committed.

**5.4 Results.** `docs/phase5-results.md` with aggregate tables only, and a section in the
walkthrough notebook running the rules on made-up postings.

## 6. Exit criteria

1. **Runs:** `scout requirements` runs on the box by hand, with zero tokens.
2. **Right:** the years bucket matches Russell's reading on at least 27 of the 30 jobs he checks
   (90%), and no domain flag in the sample is wrong.
3. **Honest about coverage:** the report states the share of jobs with a description, per
   platform and per group, and the domain answer includes the jobs without one.
4. **Private:** the results doc has aggregates only; tests and the notebook use made-up postings.
5. **On time:** results by 2027-03-15.
6. **Scouting unaffected:** sweeps, digests and backups keep their schedule.

## 7. Not in Phase 5

- A model or DeepSeek reading descriptions.
- A timer: the report is quarterly, by hand.
- Building projects from the results (the roadmap, in Russell-Study-ML).
- The BaseAgent test (ask BaseAgent's data scientist the report's questions and grade it against
  these rules). Parked until after DABStep and Spider, on a synthetic or local copy.
- Long-run hardening, now Phase 6.
