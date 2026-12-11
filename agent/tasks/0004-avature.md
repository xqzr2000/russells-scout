status: open
branch: agent/0004-avature

# 0004: Avature career sites (EA and lululemon) in enrichment

**Goal:** Scout reads EA's and lululemon's own career sites. Both run on Avature (EA's robots.txt
covers `ea.avature.net`, and lululemon's lists `lululemoninc.avature.net`), and job links on
both look like `https://<host>/en_US/careers/JobDetail/<Title-Slug>/<numeric id>`. They are the
largest group Scout can't read yet: on 2026-12-02 there were 24 such jobs (EA 13, lululemon
11), with no details. Check `boards.csv` for today's count. Like the other boards:
- those WorkBC postings get a description, location and workplace;
- other matching jobs at these employers in Metro Vancouver, or remote in Canada, are saved as
  board-only jobs.

This will probably take more than one session. Commit after each step and keep `handoff.md`
current.

**What we know:**
- **robots.txt** (seen from chat 2026-12-11; check it again yourself first): both sites allow
  their `/careers` paths and disallow any URL with a `qtvc=` parameter. Never send `qtvc=`.
  If robots.txt now disallows the search or job pages you need, stop: write
  "avature: restricted by robots.txt" under "Needs your attention". That ends the task.
- **Links:** add a rule to `links.py`. A link whose path is
  `/<locale>/careers/JobDetail/<slug>/<id>` (and the same without the locale) gets `ats`
  `avature`, board = the link's host (lowercase, e.g. `jobs.ea.com`), and posting id = the
  numeric id. Keep `canonical_url` exactly as it is today for these links, because duplicate
  detection uses it. The `ats` column is free text (no migration). Each sweep rewrites a
  posting's `ats` from its link, so existing postings switch on the next sweep.
  - Two links with different slugs and the same id are the same job. EA's "AI Engineer Intern"
    216223 is listed twice by WorkBC with different titles; say in your handoff whether both
    links now give the same posting id.
  - List in your handoff any other hosts in `boards.csv` whose links match this pattern; they
    become `avature` boards too.
- **Search:** Avature sites are server-rendered HTML. The search page is usually
  `/<locale>/careers/SearchJobs` with a keyword parameter, an offset and a page size, and some
  sites also offer a location filter or an RSS/JSON feed of the same results. Find out what
  these two sites actually do from real responses. It's unofficial: check responses yourself.
- **Job pages:** `JobDetail` pages hold the description. Look for a schema.org `JobPosting`
  JSON-LD block first (title, description, datePosted, jobLocation, jobLocationType); if
  there isn't one, parse the description section of the HTML with the standard library
  (`html.parser`), no new packages.

**Bound the requests, as for Workday** (read the module docstring in `src/scout/sources/ats.py`):
- One search per configured term (`cfg.terms`), limited to the area if the site has a
  location filter that covers Metro Vancouver (EA's studio is in Burnaby; lululemon's head
  office is in Vancouver). With no such filter, search without one. Either way, at most 3 pages
  per term, so the result is the same set every run (`_mark_board_missed` treats it as
  complete).
- Job pages only for postings Scout would keep (a WorkBC posting on the board, or a title that
  matches a term in Metro Vancouver or remote), and not for those whose description is already
  saved (the Workday code's `have_details`).
- A WorkBC posting that isn't in the search results: fetch its job page straight from its link.
- 1 second between requests. If the site answers 429, stop that board for the run.

**Lessons from tasks 0002 and 0003:**
- Skip a single unusable result item and count it (`BoardResult.skipped`) rather than failing
  the board. Fail only when the page shape is wrong or every item is unusable.
- Failure outcomes as for the other boards: 401/403 → `restricted`, 404 or an unexpected shape
  → `structural`, timeouts/429/5xx → `transient`.
- Discovery: at most **10 requests in total** across both sites before you write code, and
  **start coding within your first 10 turns** of the second session at the latest. Save real
  pages in `/workspace/scratch/` and read them with `grep`/`head`, never whole.

**Allowed paths:** the usual list, plus `src/scout/cli.py` (only the `enrich` help text).

**Done when:**
- `avature` is in `SUPPORTED`, and `links.py` has the Avature rule. There are tests for links
  with and without a locale and with a different slug for the same id, with the canonical URL
  unchanged.
- An Avature board gives `BoardPosting`s with title, link, posting id, location, workplace when
  the site says it, description (plain text, clipped like the others) and published date when
  available.
- There are tests with synthetic fixtures (made-up hosts like `careers.fabrikam.example`, ids
  and titles; the real page structure) for: the search parser, pagination and the page cap,
  the search terms used, the job-page parser (JSON-LD and HTML), skipping a bad item, and each
  failure outcome. All existing tests pass unchanged.
- Your handoff gives a dry run from `scratch/`: requests made per site, jobs found, and how many
  of `boards.csv`'s EA and lululemon postings it would match and give a description to.

**Hints:**
- Start your branch from `origin/main`: `git -C /workspace/repo switch -c agent/0004-avature
  origin/main`.
- Follow how Amazon plugs in (task 0003: `_fetch_amazon` and its branch in `fetch_board`). The
  host is the board name, so like Amazon it needs no host from the database.
- `enrich.py` works out `keep_ids`, `keep_paths` and `have_details` only for `workday` today
  (around the `if ats == "workday":` block in the board loop). Extend that to `avature` rather
  than copying it.
- `boards.csv` has quoted commas: read it with Python's `csv` module.
- The rules changed to `scout-rules-3`: your handoff's first line is `rules: scout-rules-3`.
