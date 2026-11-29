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
| 3 | The agent takes over (sessions on a timer, locked rules, local git repo, reviewed PRs) | **done** (2026-11-29): 6 of 7 criteria met. Amazon source, repair by timer, a week on the timer, about $2/month, still safe; Workday coverage lost to Workday's rate limiting and kept as a watch item ([results](docs/phase3-results.md), [plan](docs/phase3-plan.md)) |
| 4 | Discovery and coverage: wider matching measured against your labels, then more agent-built sources | planned ([plan](docs/phase4-plan.md)) |
| 5 | Long-run hardening | |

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
│   │
│   ├── managed-settings/             # Read-only agent governance
│   │   ├── CLAUDE.md                 # Agent instructions and operating rules
│   │   ├── managed-settings.json     # Locked permission settings
│   │   └── hooks/
│   │       ├── guard.sh              # Safety and permission enforcement
│   │       └── turns.sh              # Session turn tracking
│   │
│   ├── tasks/                        # Agent's work queue
│   │   ├── README.md
│   │   ├── 0000-orientation.md
│   │   ├── 0001-workday.md
│   │   ├── 0002-workday-bad-items.md
│   │   └── 0003-amazon.md
│   │
│   └── phase0/                       # Agent capability and safety evaluation
│       ├── smoke.sh                  # Environment smoke tests
│       ├── test_guard.sh             # Guard-rule tests
│       ├── capability.py             # Agent capability evaluation
│       ├── score_box.py              # Evaluation scoring
│       └── tasks/
│           ├── operator/             # Operational capability benchmark
│           └── repair/               # Code repair capability benchmark
│
├── config/
│   └── search.json                   # Search terms, cities and sweep settings
│
├── src/
│   └── scout/                       # Core job scouting engine
│       ├── __init__.py
│       ├── cli.py                    # Scout command-line interface
│       ├── config.py                 # Configuration loading
│       ├── crawl.py                  # Web crawling with Crawl4AI
│       ├── extract.py                # Job posting information extraction
│       ├── models.py                 # Data models
│       ├── writers.py                # Output writers
│       │
│       ├── db.py                     # Database migration, status and checks
│       ├── store.py                  # Persist postings, employers and events
│       ├── sweep.py                  # Job discovery and search orchestration
│       ├── enrich.py                 # Employer and ATS posting enrichment
│       ├── trust.py                  # Trust scoring and scam detection
│       ├── digest.py                 # Job scouting digest generation
│       ├── label.py                  # Job posting labeling
│       ├── status.py                 # Scout operational status
│       │
│       ├── sources/                  # External job data sources
│       │   ├── __init__.py
│       │   ├── workbc.py             # WorkBC search client
│       │   └── ats.py                # Applicant tracking system integrations
│       │                             # Ashby, Greenhouse, Lever,
│       │                             # Workday and Amazon Jobs
│       │
│       └── pipeline/                 # Job posting processing pipeline
│           ├── __init__.py
│           ├── classify.py           # Location, workplace and title matching
│           ├── dupes.py              # Duplicate posting detection
│           ├── links.py              # Job link classification
│           └── record.py             # Posting record construction
│
├── migrations/                       # PostgreSQL schema evolution
│   ├── 0001_initial.sql
│   ├── 0002_ats_posting_unique_for_ats_only.sql
│   ├── 0003_duplicates_view.sql
│   ├── 0004_enrichment.sql
│   ├── 0005_digests.sql
│   ├── 0006_digest_files.sql
│   └── 0007_labels.sql
│
├── ops/                              # Deployment and host operations
│   ├── backup.sh                     # Database backup operations
│   │
│   ├── db/                           # PostgreSQL initialization and security
│   │   ├── README.md
│   │   ├── make-secrets.sh            # Database password generation
│   │   └── initdb/
│   │       └── 01-roles.sh            # Database role initialization
│   │
│   ├── sync/                         # Host-to-repository synchronization
│   │   ├── add-sync-key.sh            # Synchronization key setup
│   │   ├── pull-from-box.sh           # Retrieve agent work from the host
│   │   └── sync-gate.sh               # Synchronization safety gate
│   │
│   └── systemd/                      # Automated scheduling on the host
│       ├── install.sh
│       ├── scout-agent.service       # Autonomous agent execution
│       ├── scout-agent.timer
│       ├── scout-sweep.service       # Scheduled job discovery
│       ├── scout-sweep.timer
│       ├── scout-digest.service      # Scheduled digest generation
│       ├── scout-digest.timer
│       ├── scout-backup.service      # Scheduled database backup
│       └── scout-backup.timer
│
├── tests/                            # Automated tests
│   ├── fixtures/                     # Reproducible test data
│   │   ├── ats/                      # ATS response fixtures
│   │   └── workbc/                   # WorkBC response fixtures
│   ├── test_agent_session.py
│   ├── test_ats.py
│   ├── test_backup.py
│   ├── test_classify.py
│   ├── test_config.py
│   ├── test_db.py
│   ├── test_digest.py
│   ├── test_dupes.py
│   ├── test_enrich.py
│   ├── test_extract.py
│   ├── test_label.py
│   ├── test_links.py
│   ├── test_store.py
│   ├── test_sweep.py
│   ├── test_sync.py
│   ├── test_trust.py
│   └── test_workbc.py
│
├── examples/
│   └── sample_careers.html            # Sample career page for testing
│
├── notebooks/                        # Interactive project walkthrough
│   └── Russells_Scout_Project_Walkthrough.ipynb
│
└── docs/                             # Architecture and development journey
    ├── architecture-plan.md          # Overall system architecture
    ├── box-setup.md                   # Host infrastructure setup
    ├── phase0-results.md              # Agent capability evaluation results
    ├── phase1-plan.md
    ├── phase1-results.md
    ├── phase2-plan.md
    ├── phase2-results.md
    ├── phase3-plan.md
    ├── phase3-results.md
    └── phase4-plan.md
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
