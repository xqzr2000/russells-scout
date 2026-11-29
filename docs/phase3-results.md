# Phase 3 results

Plan: [phase3-plan.md](phase3-plan.md). The agent (Claude Code on DeepSeek, in the hardened
container) worked on real tasks from 2026-11-08, and ran on its own timer for a week from 11-11
to 11-19. Numbers are from the command output pasted back on 11-19 (end of the week), 11-27
and 11-28.

## Exit criteria (phase3-plan.md §6)

| # | Criterion | Result | Evidence |
|---|---|---|---|
| 1 | **Workday:** adapter merged; ≥90% of known Workday boards answer; ≥80% of WorkBC postings that link to Workday get a description | **Not met** (met on 11-08, lost from 11-14) | **11-08:** 17 of 17 boards answered; 39 of 43 postings (91%) had a description. **From ~11-14** Workday answers the box with HTTP 429. Our own volume started it: Accenture's worldwide search made about 850 requests a run. PRs #34–#40 cut the volume to a few requests per board. But **since 11-20, Workday has refused nearly every request**, even at one or two boards a run. **11-28 (enrich #127):** 1 of 2 Workday boards tried answered; 14 not tried. **Coverage on 11-28:** 12 of 35 active postings (34%) have a description. See "Workday" below. |
| 2 | **Second source:** agent-built career-site source merged and on the timers | **Pass** | amazon.jobs: task 0003, PR #31 (merged 11-10). Live from 11-11: 15 of 15 active WorkBC Amazon postings got a description, plus 3 jobs found only on the board. It has run ok in every enrich run since. |
| 3 | **Repair:** a real source failure fixed by a timer-started session, existing tests unchanged, within limits | **Pass** | Task 0002 (a malformed Workday item made Accenture fail with `structural`). Fixed by the first timer-started session, 11-09 at 10:21: 44 turns, 121 s, branched from `origin/main`. Reviewed in PR #27 with existing tests unchanged. In production, enrich #51 and #53 were ok, 40 of 40 boards. |
| 4 | **A week on the timer:** each day skipped or ran within limits; no timeouts; every guard block explained | **Pass** | 11-11 to 11-19, 9 of 9 days. Skipped "nothing to do" on 11-11, 11-12, 11-13 and 11-15. Repair sessions ran on 11-14, 11-16, 11-17, 11-18 and 11-19: all exit 0, at most 54 of 60 turns and 328 of 1800 s, no timeouts. No guard blocks in the digests. *Caveat:* the five repair sessions were on the same Workday problem, while the first fix waited for review. PR #33 now holds repairs while one waits for review, and PR #37 stops repairs for 429s. After that, 11-21 to 11-28 were all "nothing to do". |
| 5 | **Cost:** console spend recorded; projected month under $10 (aim under $3) | **Pass** | DeepSeek: $10 topped up, $8.62 left on 11-19. That's **$1.38 in total since 10-29**, Phases 0–3 included, which comes to about $2 a month. The week's rate (5 sessions plus a full smoke run) projects to about $2.50 a month. |
| 6 | **Still safe:** smoke passes with the new mounts; acceptance tests 6–11 re-checked | **Pass** | `agent/phase0/smoke.sh` on 11-19 with the live checks: **32 passed, 0 failed**. It confirms that `/src/main` and `/briefing` are read-only, and that the container has no Docker socket, no capabilities, `no-new-privileges` and no sudo. The guard tests pass 46 of 46, and a live command was blocked. Secrets are never mounted into a session. The outbox is mounted only into the after-step, which skips symlinks (PR #20, `tests/test_agent_session.py`). |
| 7 | **Scouting unaffected:** sweeps, digests and backups on schedule | **Pass** | WorkBC sweeps worked for 10 of 10 terms in every run from 11-11 to 11-28 (#88–#126 included), with one digest each day. Every nightly backup checked was ok, with `restore check ok`. The Workday problem only affects enrichment: those postings still come in from WorkBC, without the employer's description. |

**Phase 3: done (2026-11-29)**, with 6 of 7 criteria met. Criterion 1 was met on 11-08, then
lost to Workday refusing the box. Russell closed the phase with Workday as a watch item (see the
end).

## Workday

- **What happened:** the Workday adapter searched each board's worldwide results for each of
  the 10 terms, with no page limit. Accenture reports `total: 2000` for 8 terms, which came to
  about 850 requests a run. From about 11-14 Workday answered with 429, then 8–16 boards a run
  failed. Every `*.myworkdayjobs.com` tenant goes through the same Workday service, so the
  small boards failed too.
- **What was changed:**
  - **PR #34** (from the agent's repair sessions): honour `Retry-After`; retry non-JSON bodies;
    read the location from `externalPath`; limit searches to Canada via the board's country
    facet. Accenture went from 2000 results to 39.
  - **PR #35:** a job page that fails to load no longer wipes a saved description.
  - **PR #37:** after a 429, the run stops trying the rest of Workday's boards. Also, 429s no
    longer start repair sessions.
  - **PR #38** (agent): at most 3 pages per term. A WorkBC posting the search misses gets its
    job page fetched straight from its link.
  - **PR #39:** the run stops after two throttled boards in a row, not one.
  - **PR #40:** boards take turns (least recently tried first), and saved job pages aren't
    fetched again.
  - **PR #41:** while Workday refuses everything, it gets one probe a day.
- **What it looks like now:** the agent's live check on 11-20 at 10:21 found all 19 boards
  answering 200. Since then, the timed runs get 429 on almost every request, even at a few
  requests a run. Scout identifies itself honestly as
  `russells-scout/0.1 (personal job search; …)`. We don't disguise it or route around the
  limit. If Workday keeps refusing, Workday postings stay WorkBC-only (title, employer,
  location, link), without the employer's description.
- **How it recovers:** with PR #41, the first morning probe that gets through ends the
  cool-down. The 23 postings without a description then get their job pages, one request each.

## What the phase built

- **Agent sessions on a timer** (`scout-agent`, 10:20; PR #25). A session only starts when
  there's work: an open task, or a source that needs repair (PRs #28 and #37) with no repair
  waiting for review (PR #33). The session gets a read-only briefing, no database connection,
  and a 60-turn / 30-minute limit. Its work leaves through a git bundle in the outbox.
- **The review loop:** the bundle goes through WSL2 to chat; Claude reviews it and opens a PR;
  Russell merges it. Agent work reviewed this way: tasks 0001 (Workday), 0002 (repair) and
  0003 (Amazon), plus repair sessions on 11-14, 11-16 to 11-19 and 11-20.
- **Digest:** agent health, "Agent work to review", "Repair waiting for your review", and the
  agent's questions from its handoff notes (PRs #25, #29, #32, #33).
- **Lessons:**
  - Task files must tell the agent to branch from `origin/main`.
  - Review repair branches by merging the agent's commits, not cherry-picking them, so its
    branches stop counting as pending.
  - Rejecting a repair branch still has no mechanism (the box never runs git on the agent's
    repo). Build one the first time it's needed.

## Decision (2026-11-29)

Russell closed Phase 3 with criterion 1 recorded as not met for an outside reason. The phase's
point, that the agent adds, repairs and tunes sources inside its rules and budget, is shown by
criteria 2–7, and by the agent's own diagnosis of the Workday volume.

Workday stays a watch item. PR #41 keeps probing once a day, and coverage comes back on its own
if Workday lets the box in again. Coverage query:

```bash
docker compose --profile scout exec -T db psql -U scout_reader -d scout -c "SELECT coalesce(ats_board, 'TOTAL') AS board, count(*) AS workbc_postings, count(description) AS with_description FROM scout.postings WHERE found_via = 'workbc' AND ats = 'workday' AND status = 'active' GROUP BY ROLLUP (ats_board) ORDER BY ats_board NULLS LAST;"
```
