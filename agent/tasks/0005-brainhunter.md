status: done
branch: agent/0005-brainhunter

# 0005: Brainhunter (PHSA's job site) in enrichment

**Goal:** Scout reads the Provincial Health Services Authority's jobs. PHSA (BC Cancer, BCCDC,
BC Children's and Women's, BC Emergency Health Services, BC Shared Health Services and its
other agencies) is one of the largest employers in Metro Vancouver, and Russell wants health
jobs first (the digest now opens with them). PHSA's public front is `jobs.phsa.ca`; the jobs
themselves are on Brainhunter, a job site many employers share, each under one or more site
codes. **PHSA's site codes aren't certain:** WorkBC links to PHSA jobs were seen with `pl359`
(2026-12-08) and `pl355` (2026-12-18). Job links look like
`https://www.brainhunter.com/frontoffice/seekerViewJobDetailAction.do?sitecode=pl355&jobId=<number>&page=search&external=`.
Like the other boards:
- the WorkBC postings that link there get a description, location and workplace;
- other matching PHSA jobs in Metro Vancouver, or remote in Canada, are saved as board-only
  jobs.

Check `boards.csv` for today's count of postings linking to Brainhunter or to `jobs.phsa.ca`
(on 2026-12-02 about 5 PHSA postings were `custom` with no details).

This will probably take more than one session. Commit after each step and keep `handoff.md`
current.

**What we know:**
- **robots.txt** (seen from chat 2026-12-08 and 2026-12-18; check it again yourself first): it
  blocks `/cgi-bin/`, `.js` and `.css` files, some site-code and id strings (e.g. `pl394`,
  `pl595`), `CandidateSummary` and `Routed` paths, and directories such as `/EN/`, `/FR/`,
  `/web/` and `/CareerSite/`. On 12-18 no rule named `pl355`, `pl359` or
  `seekerViewJobDetailAction`. Never request a disallowed path, and never send
  anything that would sign in or apply. If robots.txt now disallows the search or job pages
  you need, stop: write "brainhunter: restricted by robots.txt" under "Needs your attention".
  That ends the task.
- **Links:** add a rule to `links.py`. A link to `brainhunter.com` (with or without `www.`)
  whose path ends in `seekerViewJobDetailAction.do` and whose query has `jobId` and `sitecode`
  (in either order, often with others such as `page=search&external=`) gets `ats`
  `brainhunter`, board = the site code (lowercase, e.g. `pl355`), and posting id = the `jobId`
  number. Keep `canonical_url` exactly as it is today for these links (it keeps `jobId` and
  drops the rest), because duplicate detection uses it. The `ats` column is free text (no
  migration). Each sweep rewrites a posting's `ats` from its link.
  - **First, from `boards.csv`:** list every site code with its employers and posting counts.
    PHSA's site codes are those whose WorkBC employer is PHSA or one of its agencies (BC
    Cancer, BCCDC, BC Children's and Women's, BCEHS, BCMHSUS, BC Transplant, BC Renal, BC
    Shared Health Services). Other site codes become `brainhunter` boards too (job pages only,
    see below).
  - Report in your handoff what the `jobs.phsa.ca` links in `boards.csv` look like and whether
    each one leads to a Brainhunter job id. If they carry the same job id in a fixed place,
    give them the same rule; if not, leave them `custom` and say why.
- **Search:** find out from real responses how a PHSA site code's job list is searched (a
  keyword parameter, paging, maybe a location filter, maybe a feed). It's unofficial: check
  responses yourself. Search only PHSA's site codes, at most two; if two codes show the same
  list, search one. Other site codes get job pages for their WorkBC postings, no search.
- **Job pages:** look for a schema.org `JobPosting` JSON-LD block first; if there isn't one,
  parse the description section of the HTML with the standard library (`html.parser`), no new
  packages. Report where the location, closing date and pay are on the page.
- **Board-only jobs:** give them links in the same form as above
  (`…seekerViewJobDetailAction.do?jobId=<id>&sitecode=<code>`), so the site code stays
  visible: the digest's health section recognises PHSA jobs by it (`config/health.json`
  `link_contains`, which isn't yours to edit: report a PHSA site code missing there).

**Bound the requests, as for Workday and Avature** (read the module docstring in
`src/scout/sources/ats.py`):
- One search per configured term (`cfg.terms`), limited to the area if the site has a location
  filter that covers Metro Vancouver. With no such filter, search without one. Either way, at
  most 3 pages per term, so the result is the same set every run (`_mark_board_missed` treats it
  as complete).
- Job pages only for postings Scout would keep (a WorkBC posting on the board, or a title that
  matches a term in Metro Vancouver or remote), and not for those whose description is already
  saved (`have_details`, as extended for Avature in task 0004).
- A WorkBC posting that isn't in the search results: fetch its job page straight from its link.
- 1 second between requests. If the site answers 429, stop that board for the run.

**Lessons from tasks 0002–0004:**
- Skip a single unusable result item and count it (`BoardResult.skipped`) rather than failing
  the board. Fail only when the page shape is wrong or every item is unusable.
- Failure outcomes as for the other boards: 401/403 → `restricted`, 404 or an unexpected shape
  → `structural`, timeouts/429/5xx → `transient`.
- Send Scout's own User-Agent, as every board does. If the site only answers a browser's, don't
  imitate one: stop, describe what you saw under "Needs your attention" (lululemon, 0004).
- Discovery: at most **10 requests in total** before you write code, and **start coding within
  your first 10 turns** of the second session at the latest. Save real pages in
  `/workspace/scratch/` and read them with `grep`/`head`, never whole.
- When the code is complete, say so on the first line of your handoff after the rules line, so
  the task can be closed in review.

**Allowed paths:** the usual list, plus `src/scout/cli.py` (only the `enrich` help text).
`trust.py` is not yours: Claude decides in review how Brainhunter links count for trust.

**Done when:**
- `brainhunter` is in `SUPPORTED`, and `links.py` has the Brainhunter rule. There are tests for
  links with and without `www.`, with the query parameters in either order, a different site
  code, and a link missing `jobId` (stays `custom`), with the canonical URL unchanged.
- Each PHSA site-code board gives `BoardPosting`s with title, link, posting id, location, workplace when
  the site says it, description (plain text, clipped like the others) and published date when
  available.
- There are tests with synthetic fixtures (a made-up site code like `zz999`, ids and titles;
  the real page structure) for: the search parser, pagination and the page cap, the search
  terms used, the job-page parser (JSON-LD or HTML, whichever the site has), a job page for a
  WorkBC posting on another site code, skipping a bad item, and each failure outcome. All
  existing tests pass unchanged.
- Your handoff gives a dry run from `scratch/`: requests made, jobs found, and how many of
  `boards.csv`'s Brainhunter and `jobs.phsa.ca` postings it would match and give a description
  to.

**Hints:**
- Start your branch from `origin/main`: `git -C /workspace/repo switch -c agent/0005-brainhunter
  origin/main`.
- Follow how Avature plugs in (task 0004, on main): its fetch function and branch in
  `fetch_board`, and the `avature` cases next to `workday` in `enrich.py`'s board loop. Like
  Amazon and Avature, the board needs no host from the database (the host is always
  `www.brainhunter.com`).
- `boards.csv` has quoted commas: read it with Python's `csv` module.
- The rules are `scout-rules-3`: your handoff's first line is `rules: scout-rules-3`.
