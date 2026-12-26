# Russell's Scout

Project Scout finds data science, data analysis and ML jobs in Vancouver and stores them in
PostgreSQL. Scouting scripts run on timers with zero LLM tokens; an agent (Claude Code on the
DeepSeek API, in a hardened container) builds and repairs those scripts.
Full design: [docs/architecture-plan.md](docs/architecture-plan.md) (v3.2).

This project uses [Crawl4AI](<https://github.com/unclecode/crawl4ai>) for web data extraction.

## Colab walkthrough

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/xqzr2000/russells-scout/blob/main/notebooks/Russells_Scout_Project_Walkthrough.ipynb)

[Walk through Scout](./notebooks/Russells_Scout_Project_Walkthrough.ipynb) with checked-in fixtures: replay a WorkBC sweep,
inspect ATS adapter failures, score a posting, and render a digest. The core lab needs no
Docker, database server, or API key; the Chromium and live WorkBC labs are opt-in.

## Roadmap

| Phase | What | Status |
|---|---|---|
| 0 | Claude Code on DeepSeek in a hardened container on the box; locked rules; smoke tests; capability tests | **done: GO** (2026-10-29). 26/26 smoke, capability tests 3/3 on repair and operator; `deepseek-flash` at low effort ([results](docs/phase0-results.md), [box setup](docs/box-setup.md)) |
| 1 | Scouting slice: WorkBC job board search, Postgres, Ashby/Greenhouse/Lever enrichment, dedupe, trust scoring (zero tokens) | **done** (2026-10-31): 175 postings, 25 job boards, all exit criteria met ([results](docs/phase1-results.md), [box setup §12–15](docs/box-setup.md#12-database-phase-1-box-once)) |
| 2 | Scout runtime, daily digest, WSL2 sync, backups | **done** (2026-11-07): a week unattended, 14/14 sweeps, 7 digests, 7 backups, sync to WSL2 ([results](docs/phase2-results.md), [plan](docs/phase2-plan.md), [box setup §16–18](docs/box-setup.md#16-running-on-its-own-timers-and-backups-phase-2-box)) |
| 3 | The agent takes over (sessions on a timer, locked rules, local git repo, reviewed PRs) | **done** (2026-11-29): 6 of 7 criteria met. A second career-site source, repair by timer, a week on the timer, about $2/month, still safe; Workday coverage lost to Workday's rate limiting and kept as a watch item ([results](docs/phase3-results.md), [plan](docs/phase3-plan.md)) |
| 4 | Discovery and coverage: wider matching measured against your labels, then more agent-built sources | **in progress**: relevance rules switched over 2026-12-07 (precision 89% and coverage 99% on 319 labelled jobs); search terms 10 → 8 main + 4 explore; tasks 0004 (two career sites) and 0005 (a shared job site) merged 2026-12-11 and 2026-12-22. Left: two weeks on the timers ([plan](docs/phase4-plan.md)) |
| 5 | Requirements report: what the jobs ask for (years, skills, domain), by hand each quarter, aggregates only | planned ([plan](docs/phase5-plan.md)) |
| 6 | Long-run hardening | |

The crawl4ai scaffold below (devcontainer, `src/scout`, sample extraction) is where the Phase 1
code goes. Phase 1 itself doesn't need a browser: WorkBC and the ATS boards return JSON.
Crawl4AI stays for custom career pages later.

## Repository layout

```text
russells-scout/
│
├── README.md                         # Project overview and documentation
├── compose.yaml                      # Docker services: agent, db and scout
├── Dockerfile                        # Scout runtime image
├── pyproject.toml                    # Python project configuration
├── requirements.txt                  # Python dependencies
├── requirements-dev.txt              # Development dependencies
├── requirements-runtime.txt          # Runtime dependencies
├── requirements-label-app.txt        # marimo, for the phone labelling page
├── .dockerignore
├── .gitignore
│
├── .devcontainer/                    # Containerized development environment
│   └── devcontainer.json
│
├── .vscode/                          # VS Code configuration
│   └── launch.json
│
├── agent/                            # Autonomous Claude Code agent
│   ├── Dockerfile                    # Node 22, Claude Code, Python and Git
│   ├── env.example                   # Agent environment configuration
│   ├── run-session.sh                # Headless session with turn/time limits
│   ├── session.sh                    # Session gate, briefing and execution
│   ├── workspace-step.sh             # Workspace operations and Git bundling
│   ├── managed-settings/             # Read-only agent governance
│   ├── tasks/                        # Agent's work queue
│   └── phase0/                       # Agent capability and safety evaluation
│
├── config/
│   └── search.json                   # Search terms, cities and sweep settings
│
├── src/
│   └── scout/                       # Core job scouting engine
│
├── migrations/                       # PostgreSQL schema evolution
│
├── ops/                              # Deployment and host operations
│
├── tests/                            # Automated tests
├── examples/
│   └── sample_careers.html            # Sample career page for testing
│
├── notebooks/                        # Interactive project walkthrough
│   ├── Russells_Scout_Project_Walkthrough.ipynb
│   └── label_app.py                  # Phone labelling page (marimo; ops/label-app.sh)
│
└── docs/                             # Architecture and development journey
```

## Agent on the Ubuntu box

Step by step from WSL2: [docs/box-setup.md](docs/box-setup.md). The box keeps a read-only
clone of this repo in `/srv/scout/code` and never pushes. In short:

```bash
cd /srv/scout/code
docker compose --profile agent build agent
agent/phase0/smoke.sh --offline   # no API calls
agent/phase0/smoke.sh             # a few cents of DeepSeek
agent/run-session.sh "your task" 20 900
```

## crawl4ai scaffold: getting started

### Option A: GitHub Codespaces
1. Push this repo to GitHub.
2. **Code → Codespaces → Create codespace on main.** The first build takes a few minutes
   (it installs Chromium and its system libraries); later starts reuse the image.
3. In the terminal:
   ```bash
   pytest                 # offline tests, a few seconds
   scout sample           # extract jobs from examples/sample_careers.html
   scout smoke            # crawl a real JS-rendered page
   ```
   Results land in `output/` as JSON.

### Option B: local VS Code (e.g. the Ubuntu box)
Needs Docker (Engine or Desktop) and the **Dev Containers** extension.
Open the folder → **Reopen in Container**. Same commands as above.
Locally you can also run `scout --show-browser smoke` to watch Chromium work (needs a display).


## How a crawl works (read `crawl.py` alongside this)

1. **`BrowserConfig`** sets how Chromium launches (headless, user agent, proxy).
2. **`AsyncWebCrawler`** starts the browser once; reuse it for many pages.
3. **`CrawlerRunConfig`** sets what happens per page: cache mode, `check_robots_txt=True`,
   timeouts, and an **extraction strategy**.
4. **`crawler.arun(url, config)`** loads the page, runs its JavaScript, then returns a
   **`CrawlResult`**: `html`, `markdown`, `links`, `metadata`, and `extracted_content`.
5. **`JsonCssExtractionStrategy(schema)`** turns the page into a JSON list using CSS
   selectors: no LLM involved. See `SAMPLE_CAREERS_SCHEMA` in `extract.py`.

Things worth noticing while you study it:
- **Browser vs plain HTTP.** `scout sample` (Chromium) finds 4 jobs; the tests use
  `AsyncHTTPCrawlerStrategy` (no browser) and find only 3, because the 4th is added by JavaScript.
  That's the main reason a careers page needs a real browser.
- **Anti-bot heuristic.** crawl4ai marks near-empty pages (under ~100 bytes) as "blocked by
  anti-bot protection" even when they returned HTTP 200. If a tiny test page fails, that's why.
- **Robots.txt.** `check_robots_txt=True` makes crawl4ai skip pages the site disallows.
  Local `file://` and `raw:` pages have no domain, so they're always allowed.
- **Shared memory.** `--shm-size=1g` in `devcontainer.json` stops Chromium crashing in Docker.

## Debugging into crawl4ai

Open **Run and Debug**, pick a "Scout:" config, set a breakpoint in `src/scout/crawl.py`, and
press F5. `justMyCode` is off, so **Step Into** on `crawler.arun(...)` takes you into crawl4ai
itself (`async_webcrawler.py` is the place to start).

## Updating crawl4ai

Change the pins in `requirements.txt`, then **Dev Containers: Rebuild Container**
(Codespaces: *Rebuild container* from the command palette).

## About this project

Built with a team of agents, who write most of the code.
[More about how I work](https://github.com/xqzr2000#who-we-are).
