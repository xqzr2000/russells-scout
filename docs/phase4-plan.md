# Phase 4 plan: discovery and coverage

Status: **in progress** (planned 2026-11-29; 4.1–4.4 done 2026-12-07, 4.5 merged 2026-12-15; 4.6 started 2026-12-18; then 4.7). Architecture plan: [architecture-plan.md](architecture-plan.md)
§9, §13, §17 (discussions 3 and 4: wider matching and scouting tools).

**Goal:** Scout finds the relevant jobs its 10 title terms miss, and stops calling irrelevant
ones strong. After that, the agent adds the next career-site sources. **Exit:** measured against
jobs you've labelled yourself, the matching is both precise and complete (§6); and at least one
more agent-built source runs on the timers.

Scouting still uses zero tokens, and paid tools stay deferred (decided 2026-11-29).

## 1. Where matching stands

- **Finding jobs:** the WorkBC search runs on job titles only (`SearchInField: "title"`), with
  10 terms (`config/search.json`). Job boards only add postings whose title has every word of
  some term (`classify.term_hits`).
- **Judging them:** a posting is **strong** (in "relevant now" and the digest's new jobs) when
  it's in Metro Vancouver or remote and a term appears as a whole phrase in its title. It's
  **possible** (the digest's "possible matches") when the title merely contains the term's
  words. "ML" counts as "machine learning" and "AI" as "artificial intelligence".
- **Too generous:** 159 of 188 active postings were strong on 11-27. "AI" makes titles like
  "System Design Engineer – AI and Data Center" strong, and so would "Data Center Technician".
- **Missing jobs:** unknown, and measuring it is the first step. Likely misses are titles
  without any of the terms, for example:
  - analytics engineer, BI developer, insights or reporting analyst;
  - statistician, research or applied scientist;
  - MLOps, NLP, computer vision or LLM engineer;
  - quantitative researcher.

## 2. Decisions (2026-11-29)

- **Rules only, zero tokens.** Relevance is plain, explainable code: title patterns plus
  keywords in the description, when a job board gave one. No model and no DeepSeek in the
  daily runs. (The choices offered were rules, a small local model, or a DeepSeek call per
  posting.)
- **Paid tools** (Firecrawl, Tavily) stay deferred; the agent keeps using the job boards'
  public APIs.
- **Wider matching first.** Claude builds it through PRs, because classification is outside
  the agent's paths. **New sources second**, as agent tasks on the timer, using the Phase 3
  loop.
- **You are the measure.** You label a sample of postings as yes, maybe or no; the rules are
  tuned and scored against your labels.
  - Labels and postings stay in the database on the box. WorkBC data never goes into the
    public repo; tests use made-up postings.
  - The results doc reports only counts and rates.
- **WorkBC stays a polite guest.** A sweep may use at most twice today's requests. A new term
  costs 1–2 requests a sweep, and terms that never find a job you'd want are dropped.

## 3. Wider matching (tasks 4.1–4.4, Claude)

**4.1 A wider net.**
- Add `explore_terms` to `config/search.json`: about 20–30 candidate titles from §1, each run
  like the main terms.
- Postings found only by an explore term are stored as **possible**. They're tagged with the
  term that found them, so each term's yield can be measured.
- Check on the box, with one dry run, whether WorkBC's search accepts a non-title
  `SearchInField` (e.g. all fields). If it does, add 3–5 skill phrases ("machine learning",
  "Python SQL", "statistical modelling") searched that way.

*4.1 checked on the box, 2026-11-29:*
- **The 10 main terms** took 11 requests.
- **The 16 explore terms** took 16 requests and found 66 postings that no main term found (63 in
  Metro Vancouver or remote). Analytics found 30 of them, applied scientist 9, and statistician,
  research scientist, NLP, quantitative researcher and data architect 3–4 each.
- **Five explore terms found nothing** and were dropped: BI developer, BI analyst, computer
  vision, deep learning and insights analyst. That leaves 11 explore terms and about 22 requests,
  twice the main terms, which is the §2 limit.
- **WorkBC accepts `SearchInField: "all"`.** It searches descriptions too: data scientist went
  from 16 postings to 205, and machine learning from 18 to 314. That's far too broad for the
  timed sweeps (5–7 pages per term, mostly jobs that only mention the words). It stays a dry-run
  option, to revisit only if the labels show the title search missing many jobs.

**4.2 Labelling.**
- Migration 0007: a `labels` table (posting, `yes` / `maybe` / `no`, when, optional note),
  written by the ingest role.
- `scout label` on the box shows one posting at a time: title, employer, city, how it was
  found, and the first lines of the description if there is one. It records y, m or n.
- It offers postings in a set order: the current strong ones, then the possible ones, then
  the ones found by explore terms, then a sample of recently removed ones. About 150 labels
  take roughly 20–30 minutes, and can be done in several sittings.
- Added 2026-12-07: the same queue as a phone page (`notebooks/label_app.py`, marimo, served
  on the home network by `ops/label-app.sh`; box-setup §20), with a group picker.
  `scout label --group explore` does the same in the terminal.

**4.3 Relevance rules.**
- Replace the exact/loose test with a small scored rule set in `pipeline/relevance.py`:
  - **role patterns:** data scientist, data/analytics/ML engineer, data analyst, BI developer,
    statistician, …;
  - **qualifiers:** senior, lead, intern;
  - **negative patterns:** data center, data entry, sales, hardware design, …;
  - **description keywords** when there's a description: Python, SQL, modelling, statistics,
    pandas, Spark, ….
- The result is **strong**, **possible** or **no**, with readable reasons, like the trust
  score. Migration 0008 stores `relevance` and `relevance_reasons`.
- The digest, `scout status` and the views use relevance instead of `match_quality`. The old
  column stays for comparison until the results are in.

**4.4 Scoring.** `scout label --report`:
- compares the rules with your labels (precision, recall, and every disagreement listed);
- shows each search term's yield: postings found, labelled yes, and found only by that term.

Tuning means editing the rules and running the report again. When the targets in §6 hold,
switch the digest over and drop the dead explore terms.

*4.3 done 2026-12-07:* 339 jobs labelled, 50 of them from explore terms.

*4.4 built 2026-12-07* (`src/scout/pipeline/relevance.py`, `config/relevance.json`, migration
0008):
- Checks in order: a **no** phrase (intern, co-op, lab and hardware words) → no; a **strong
  role** (data scientist / analyst / engineer, analytics, BI, ML engineer, applied scientist,
  MLOps, …) or a **strong pair** (both "data" and "analyst" anywhere) → strong, unless a
  **not the role** phrase (software engineer, DevOps, security, …) makes it possible; a
  **weaker role** (AI, machine learning, statistician, research scientist, …) or a **data
  word** → possible; otherwise no. A possible job whose description names 3 or more data tools
  (Python, SQL, …) becomes strong.
- First rules tuned on the 179 labels of the 12-07 sitting (the chat log; the labels stay on
  the box): precision 90%, coverage 100%, strong coverage 92%. The box report over all 339
  labels decides.
- `scout relevance` re-judges every posting now; sweeps and enrichment do it after every run.
- **Box report 2026-12-07** (319 labelled jobs): precision 80% (old exact match 51%), coverage
  99%, strong coverage 93%. Most strong-no's came from the description upgrade (AI-engineer
  descriptions name Python and machine learning), most strong-maybe's from machine learning
  engineer and data engineer titles. Tuning 1: the upgrade off (keywords stay as reasons),
  ML engineer titles possible, "instructor" a no word, "quantitative" + "analyst" a strong pair.
  Explore terms with no yes: statistician, research scientist, NLP, LLM, reporting analyst,
  quantitative researcher, data architect (dropped with the switch-over).
- **Main terms 10 → 8** (Russell, 2026-12-07): `ML engineer` (11 labelled, 0 yes) and
  `artificial intelligence` (5 labelled, 0 yes) dropped; `AI engineer` kept (5 yes of 91; its
  software jobs are possible under the rules). Two fewer WorkBC requests a sweep. Postings only
  those terms found are marked removed after the usual 3 misses and 24 hours.
- **Box report after tuning 1** (2026-12-07, 319 jobs): precision **89%** (old 51%), coverage
  99%, strong coverage 89%. What's left is where the labels themselves split: 16 of the 23
  strong-maybe's are Data Engineer titles worded like ones labelled yes, and two postings from
  one team were labelled yes and no. Closing the last point would need employer- or team-specific
  rules, so **Russell accepted ~89%** and the switch went ahead.
- **Switched 2026-12-07** (migration 0009): the digest's "New relevant jobs" / "New possible
  matches", `scout status`, `v_new_relevant_7d` (now once per duplicate group) and `v_review`
  use `relevance`; the label queue's groups are the rules' verdicts (strong, possible, no,
  removed), so `--stats` reads as a live score; the sweep summary judges titles with the rules.
  "applied" + "scientist" became a strong pair. The 7 explore terms with no yes were dropped
  (11 → 4: analytics, business intelligence, applied scientist, MLOps). `match_quality` stays
  in the table, unused by the views.
- 4.7's two weeks then show the rules on new postings: label a few new ones each week (phone
  page or `scout label --group possible`), and `--report` keeps the number honest.

## 4. New sources (tasks 4.5–4.6, the agent)

- **4.5 Task 0004:** EA and lululemon, which use the same career-site platform
  (`/en_US/careers/JobDetail/`; about 18 postings). This follows the same pattern as task 0003
  (Amazon): robots.txt first, search per term limited to the area, synthetic fixtures, and
  read-only requests at most 1 per second.
- **4.6 Task 0005:** the next largest group not covered on the day (Workable, 9 postings, on
  11-01; to be re-counted from `boards.csv`). Re-counted 2026-12-02: Workable 6, Oracle 9, the
  health authorities 11, or a generic JSON-LD reader for the long tail of employer sites;
  see [phase5-plan.md](phase5-plan.md) §4.
  **Chosen 2026-12-08: health employers first.** The goal is to *see* health jobs first, not
  only to cover more of them. Two parts:
  - **Claude (2026-12-18):** `config/health.json` (employer phrases, domains, link text such as
    Brainhunter's `sitecode=pl359`) and `pipeline/health.py`. The digest opens with "New at
    health employers": their strong *and* possible new jobs, tagged, and not listed again
    below; the title line and "open right now" say how many are at health employers. The
    relevance rules call health-sector data titles possible (decision support,
    epidemiologist, biostatistician, health economist, informatics, health system
    intelligence). `sweep --dry-run --term` may try a title that isn't configured yet, to
    measure it on WorkBC before it becomes an explore term.
  - **The agent, task 0005:** Brainhunter, PHSA's job site (sitecode `pl359`), as a board:
    search per term and description pages for WorkBC postings that link there. Then iCIMS
    (Vancouver Coastal Health and Providence Health Care share it) and Fraser Health, as
    later tasks.
  - **Health titles on WorkBC (dry run 2026-12-18, 5 requests):** epidemiologist 1,
    biostatistician 0, decision support 2, informatics 13, health economist 2; 10 in Metro
    Vancouver or remote. All but biostatistician became explore terms (12 → 16 terms, about
    18 requests a sweep, within §2's limit); 4.7's labels decide which stay. Nurse and
    pharmacist titles (clinical informatics specialists) are "no". PHSA's WorkBC links use
    Brainhunter site code `pl355` as well as `pl359`: both are in `config/health.json`, and
    task 0005 finds PHSA's codes from `boards.csv`.
  - **Task 0005 reviewed (2026-12-22):** `pl355` is PHSA's public site; `pl359` is its internal
    one, for PHSA employees, so Scout never lists it. The site's keyword search is loose, so
    Scout reads the full list in one request (about 790 jobs) and matches titles itself.
    Brainhunter counts as a known job board for trust (+2).
- Before 4.5, carry-overs from Phase 3 (both done 2026-12-11, `scout-rules-3`):
  - update the rules wording for `repair_sources` (a rules version bump and reinstall): the
    agent repairs only the sources on `session.txt`'s `repair_sources:` line and never probes
    a 429;
  - add a way to close a rejected agent branch: `agent/closed-branches.txt` on `main`, which
    the after-step honours (a listed branch at that head is `closed=`, not `pending=`); the
    rules tell the agent never to continue a listed branch.

## 5. Build order

| Step | What | Who | Done when |
|---|---|---|---|
| 4.1 | `explore_terms`; the `SearchInField` check | Claude, then a box dry run | The sweep stores explore-only postings as possible, tagged; the request count is reported |
| 4.2 | Migration 0007, `scout label` | Claude | Labels can be recorded and listed on the box |
| 4.3 | You label about 150 postings | Russell | At least 150 labels, at least 30 of them from explore terms |
| 4.4 | `relevance.py`, migration 0008, `--report`, then tuning | Claude | §6 targets 2–3 hold on the labels |
| 4.5 | Task 0004 (EA + lululemon) | Agent, then review | Merged and running |
| 4.6 | Task 0005 | Agent, then review | Merged and running |
| 4.7 | Two weeks on the timers, then `docs/phase4-results.md` | All | §6 checked |

The carry-overs, done along the way:
- the WorkBC sweep honours `Retry-After`;
- the `v_new_relevant_7d` dup-group migration;
- the rules wording and closed-branches items from §4.

## 6. Exit criteria

1. **Labels:** at least 150 postings labelled by you, at least 30 of them found only by explore
   terms.
2. **Precision:** of the labelled postings the rules call strong, at least 90% are labelled yes
   (maybe counts as half).
3. **Coverage:** of the postings labelled yes, at least 90% are strong or possible, and at
   least 80% are strong.
4. **What the wider net is worth:** the report states how many yes-labelled postings the
   original 10 terms missed. Explore terms that found none are dropped.
5. **Still polite and free:** zero tokens in the daily runs; a sweep uses at most twice
   today's requests.
6. **New sources:** at least one more agent-built source (task 0004) is merged and has run on
   the timers for a week, with its WorkBC postings at 80% or more with a description.
7. **Scouting unaffected:** sweeps, digests and backups keep their schedule throughout.

## 7. Not in Phase 4

- A model or DeepSeek judging relevance (decided against on 2026-11-29; revisit only if the
  rules can't reach §6).
- Paid search and scraping tools.
- Any way around Workday's rate limiting. Workday stays a watch item from Phase 3.
- The requirements report: Phase 5 ([phase5-plan.md](phase5-plan.md)). Its §4 lists the
  Phase 4 steps that help it (4.6's target, domain terms, the Greenhouse gap).
- Long-run hardening (Phase 6): the restore test from WSL2, a rebuild on a new box, and
  reviewing flagged listings.
