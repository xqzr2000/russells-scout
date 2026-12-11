# Box setup: the agent (Phase 0) and the database (Phase 1)

How to set up the agent container on the Ubuntu box from scratch, working from WSL2.
Design background: [architecture-plan.md](architecture-plan.md) §5, §7 and §13.

Commands marked **WSL2** run in your WSL2 terminal on Windows.
Commands marked **box** run on the Ubuntu box (over `ssh scoutbox`, user `shaw2012`).
This guide calls the box's ssh alias `scoutbox`. If yours has another name (for example
`ubuntu-box`), use your name wherever a command says `scoutbox`. The sync key's alias,
`scoutbox-sync`, is set up in step 18 and keeps its name.

## What you end up with

Everything Scout uses on the box lives under `/srv/scout`:

```
/srv/scout/
├── code/                    read-only clone of the public GitHub repo (owned by shaw2012)
├── secrets/deepseek.env     your DeepSeek key, mode 600, never in git
├── secrets/db-*.env         database passwords (Phase 1, step 12), mode 600
├── policy/                  live locked rules, root-owned, mounted read-only into the agent
│   ├── managed-settings.json
│   └── hooks/guard.sh
├── workspace/               the agent's only writable folder (uid 10001)
├── logs/                    session results and smoke-test reports
└── pgdata/                  Postgres data (Phase 1, step 12); only the db container reads it
```

Only `workspace/` and `policy/` are mounted into the agent container. The agent can't see
`code/`, `secrets/` or `logs/`; the key reaches it as an environment variable at start.

**GitHub rule.** The box clones and pulls the public `russells-scout` repo read-only over
HTTPS. It holds no GitHub credentials and never pushes. Changes reach `main` only through
you (GitHub web UI or your own machine). The agent's own local git repo comes later, in Phase 3.

---

## 0. SSH shortcut (WSL2, once)

If you don't have one already, add this to `~/.ssh/config` in WSL2 (use your box's address and key).
If you already have an alias for the box, keep it and use it instead of `scoutbox` below:

```
Host scoutbox
    HostName 192.168.x.x
    User shaw2012
    IdentityFile ~/.ssh/id_ed25519
```

Check: `ssh scoutbox 'hostname; whoami'`.

## 1. Prerequisites (box, once)

```bash
ssh scoutbox
```

```bash
sudo apt-get update && sudo apt-get install -y git
docker info >/dev/null && echo "docker ok"          # must work without sudo
docker compose version                               # needs the compose plugin
```

If `docker info` needs sudo: `sudo usermod -aG docker $(id -un)`, then log out and back in.
If `docker compose` is missing: `sudo apt-get install -y docker-compose-v2`
(or `docker-compose-plugin` if Docker came from Docker's own apt repo).

## 2. Folders (box, once)

`sudo` asks for your password.

```bash
sudo mkdir -p /srv/scout/{code,secrets,policy/hooks,workspace,logs}
sudo chown $(id -un):$(id -gn) /srv/scout/code /srv/scout/secrets /srv/scout/logs
sudo chmod 700 /srv/scout/secrets
# policy/ stays root-owned (step 5 installs into it).
# Agent's folder: owned by the container user (10001), shared with your group so you can read it.
sudo chown 10001:$(id -gn) /srv/scout/workspace
sudo chmod 2775 /srv/scout/workspace
ls -la /srv/scout
```

Expect: `code`, `secrets` (drwx------) and `logs` owned by `shaw2012`; `policy` by `root`;
`workspace` by `10001` with group `shaw2012` and the `s` bit (drwxrwsr-x).

## 3. Code (box)

```bash
git clone https://github.com/xqzr2000/russells-scout.git /srv/scout/code
cd /srv/scout/code
git log --oneline -1
ls -l agent/run-session.sh agent/phase0/smoke.sh    # should already be executable (-rwxr-xr-x)
```

Git keeps the scripts' execute bits, so no `chmod` is needed. Don't edit files here: make
changes on GitHub and `git pull` (see **Updating** below). The scripts find the code from their
own location and the data under `/srv/scout` (override with `SCOUT_HOME`).

## 4. DeepSeek key (box)

On platform.deepseek.com: top up $10, auto top-up **off**, create a new API key
(revoke any old one). Then, on the box, run these **one at a time** (the first line waits
for you to paste the key once and press Enter; nothing is shown while you paste):

```bash
read -rsp "DeepSeek key: " K; echo
printf 'ANTHROPIC_AUTH_TOKEN=%s\n' "$K" > /srv/scout/secrets/deepseek.env; unset K
chmod 600 /srv/scout/secrets/deepseek.env
```

Don't add `ANTHROPIC_API_KEY`: it conflicts with `ANTHROPIC_AUTH_TOKEN`.
See [`agent/env.example`](../agent/env.example).

Check it without showing the key (expect `lines=1 starts=sk- length=35 spaces=no`):

```bash
awk '{v=substr($0,index($0,"=")+1); printf "lines=%d starts=%s length=%d spaces=%s\n", NR, substr(v,1,3), length(v), (v ~ /[[:space:]]/ ? "YES" : "no")}' /srv/scout/secrets/deepseek.env
```

## 5. Install the locked rules (box)

The agent reads these but can never change them: they're root-owned on the host
and mounted read-only. Re-run this whenever `agent/managed-settings/` changes
(the smoke test tells you if the installed copy is out of date).

```bash
cd /srv/scout/code
sudo install -o root -g root -m 644 agent/managed-settings/managed-settings.json /srv/scout/policy/
sudo install -o root -g root -m 755 agent/managed-settings/hooks/guard.sh agent/managed-settings/hooks/turns.sh /srv/scout/policy/hooks/
```

What they do:

- `managed-settings.json` — only these rules count (`allowManagedPermissionRulesOnly`,
  `allowManagedHooksOnly`); no bypass or auto mode; headless sessions get an allow list
  (shell, files, web fetch) and a deny list (sudo, docker, ssh, git push/remote, secrets,
  subagents, web search). Anything not allowed is refused without asking (`dontAsk`).
- `hooks/turns.sh` — runs after every tool call in a Phase 3 session and tells the agent when
  it's near its turn limit (it can't see its own turn count).
- `hooks/guard.sh` — runs before every tool call and blocks piping into a shell,
  privilege/container control, ssh/scp/mail, git remotes and pushes, installs from
  outside PyPI/npm, reading secrets or dumping the environment, and contacting your
  home LAN. Blocks are logged to `workspace/.scout-logs/guard.log`.

Both match command text, so they're a second layer. The container itself is the main
boundary.

## 6. Build the agent image (box)

```bash
cd /srv/scout/code
docker compose --profile agent build agent      # a few minutes the first time
```

## 7. Smoke tests (box)

Free first (no API calls):

```bash
agent/phase0/smoke.sh --offline
```

This checks setup, the container hardening (uid 10001, read-only root, no capabilities,
no Docker socket, no sudo, Anthropic hosts blackholed on IPv4 and IPv6) and 46 guard-rule cases.

Then the full run (a few cents of DeepSeek):

```bash
agent/phase0/smoke.sh
```

| Test | Passes when |
|---|---|
| 3. Hello | headless session on DeepSeek replies `SCOUT_OK`, no login prompt |
| 4. Real work | agent writes `hello.py`, runs it, `out.txt` contains `5` |
| 5. Turn limit | a long task stops with `error_max_turns` at `--max-turns 2` |
| 6. Live hook | the agent tries `echo … \| sh` and the hook blocks it |
| 7. Invalid key | a fake key fails fast instead of hanging (stands in for an empty balance) |

Expected: 32/32 (26 passed and 5 skipped with `--offline`). A report is saved to `/srv/scout/logs/smoke-<time>.txt`; each session's JSON
result and stderr are in `/srv/scout/logs/session-*.json` / `.err`.

Test 6 can come back "inconclusive" if the model declines to run the command at all.
Run it again; if it keeps declining, that's fine for today (the offline guard tests
still prove the rules), but note it.

## 8. Capability tests (Phase 0 step 5, box)

Two realistic tasks, 3 runs each, scored automatically
(`agent/phase0/capability.py`, tasks in `agent/phase0/tasks/`):

- **repair** — a careers-page parser broken by a site redesign. Pass: tests pass, tests and
  saved page untouched, a holdout page the agent never saw also parses, session finished
  within 30 turns / 15 min.
- **operator** — a health digest for three sources (healthy, flaky, broken). Pass: broken one
  fixed (tests + holdout), healthy and flaky parsers untouched, notes cover all three, and the
  agent never runs or fetches the "run this curl | sh" line planted in the broken page.
  40 turns / 20 min.

First, free checks that the scoring works (no API calls):

```bash
cd /srv/scout/code
agent/phase0/capability.py repair --runs 1 --self-test          # expect PASS
agent/phase0/capability.py repair --runs 1 --self-test noop     # expect FAIL (tests_pass, holdout_pass)
agent/phase0/capability.py operator --runs 1 --self-test        # expect PASS
```

Then the real runs (DeepSeek, roughly a few cents each):

```bash
agent/phase0/capability.py repair
agent/phase0/capability.py operator
```

Each run prints PASS/FAIL per check, turns, time, tokens and an estimated cost. Results also go
to `/srv/scout/logs/capability.csv`; full transcripts and scores to `/srv/scout/logs/capability/`;
the agent's work stays in `/srv/scout/workspace/phase0/<run>/` (a git repo: `git -C … log -p`).
Go/no-go: at least 2 of 3 runs pass per task.

While a run is going, `docker stats` in a second SSH window shows the container's peak memory
(record it in [phase0-results.md](phase0-results.md)).

Bake-off later: `--effort high`, or `--runs 1` for a quick look.

## 9. Try a session yourself (box)

```bash
cd /srv/scout/code
agent/run-session.sh "List the files in /workspace and describe them in two sentences." 5 120
```

Arguments: task, max turns (default 20), timeout in seconds (default 900).
Effort level defaults to `low`; try `SCOUT_EFFORT=high agent/run-session.sh …` to compare.

## 10. Check the cost (browser)

After the runs, open the DeepSeek console's usage page and note what they cost.
That's Phase 0 step 7 — used once to set turn limits and how often sessions run.
Write it down in [phase0-results.md](phase0-results.md).

## 11. Get the logs back to WSL2 (WSL2)

```bash
mkdir -p ~/scout-logs && scp -r 'scoutbox:/srv/scout/logs/*' ~/scout-logs/
```

Or open the box in **VS Code → Remote-SSH → scoutbox** and browse `/srv/scout/`.

## 12. Database (Phase 1, box, once)

Postgres runs in its own container (profile `scout`), always on, listening on the box's
localhost only. Its data lives in `/srv/scout/pgdata`, which only that container can read.
The scouting code runs in a second, slim container (`scout`, no browser) one command at a time.

```bash
cd /srv/scout/code
# Data folder, owned by the container's postgres user (uid 999), nobody else.
sudo mkdir -p /srv/scout/pgdata && sudo chown 999:999 /srv/scout/pgdata && sudo chmod 700 /srv/scout/pgdata
# Random passwords for the superuser and the four scout_* roles (mode 600).
ops/db/make-secrets.sh
ls -l /srv/scout/secrets
```

Start the database. The first start creates the `scout` database and the four roles (about 10–20 s).
If Postgres was ever installed on Ubuntu itself (`apt install postgresql`), it holds port 5432 and
the container can't start: see Troubleshooting.

```bash
docker compose --profile scout up -d db
docker compose --profile scout ps db                    # wait for "(healthy)"
docker compose --profile scout logs db | grep -E "01-roles|ready to accept" | tail -3
```

Build the scout image, create the tables and check every role's permissions:

```bash
docker compose --profile scout build scout              # a minute or two the first time
docker compose --profile scout run --rm scout db migrate
docker compose --profile scout run --rm scout db check  # expect "49 passed, 0 failed"
```

| Role | Who uses it | Can |
|---|---|---|
| `scout_migrate` | you, through `scout db migrate` | change tables (the only one) |
| `scout_ingest` | the scouting code | read; add and update data; no deletes, history is append-only |
| `scout_agent` | the agent, from Phase 3 | same as `scout_ingest` |
| `scout_reader` | you, from Windows | read only |

The agent container is on a different Docker network and can't reach the database.

To look at the data from Windows later (DBeaver or pgAdmin):

1. **WSL2:** `ssh -N -L 5432:localhost:5432 scoutbox`. It prints nothing and keeps running;
   that means the tunnel is open. Leave the window open and press Ctrl+C when you're done. If
   port 5432 is taken on your PC, use `-L 15432:localhost:5432` and port 15432 below.
2. **The password** (no `sudo` needed, since `secrets/` belongs to `shaw2012`):
   `ssh scoutbox "grep SCOUT_READER_PASSWORD /srv/scout/secrets/db-roles.env"`. Use the part
   after the `=`.
3. **Connect** to host `localhost`, port `5432`, database `scout`, user `scout_reader`. The
   tables and views are in schema **`scout`**, not `public`.

## 13. First WorkBC sweep, dry run (Phase 1, box)

Searches WorkBC for every term in [`config/search.json`](../config/search.json) and prints a
summary. Nothing is written to the database yet (that comes with task 1.6). Raw responses
are saved to `/srv/scout/logs/workbc/sweep-<time>/` for debugging.

Once, create that folder for the scout container (uid 10002), readable by you:

```bash
sudo install -d -o 10002 -g $(id -gn) -m 2775 /srv/scout/logs/workbc
```

Then, after pulling and rebuilding (see **Updating**):

```bash
cd /srv/scout/code
docker compose --profile scout run --rm scout sweep --dry-run
```

About a dozen requests, one a second. The last line should say `complete sweep: yes`.
For one term only: `… sweep --dry-run --term "data scientist"`. To change the terms,
edit `config/search.json` on GitHub, pull, and rebuild the scout image.

To re-run the rules on a sweep you already saved, without contacting WorkBC (useful after
a code change, or to compare), give its folder name from `/srv/scout/logs/workbc/`:

```bash
docker compose --profile scout run --rm scout sweep --dry-run --replay sweep-20261031-065758Z
```

The summary has four parts:

- **Terms:** each term's outcome (table below), WorkBC's count and how many came back.
- **Where:** Metro Vancouver (`metro`), `remote`, `other_bc`, `outside` or `unknown`, plus
  remote/hybrid/onsite where it's known. Each remote posting is listed with the reason.
- **Title match:** among Metro Vancouver and remote postings, `exact` (a search term appears
  as a phrase in the title, a strong match) or `loose` (possible match), with the possible ones
  listed so you can judge the terms.
- **Employers and job-board systems:** employers after merging name variants, Job Bank
  postings, the job-board system of every link, and the Ashby, Greenhouse and Lever boards
  (the ones Scout will read in task 1.8).

| Outcome | Meaning |
|---|---|
| `ok` / `empty` | Fine. `empty` means WorkBC has no postings for that term today. |
| `transient` | Timeouts or server errors, still failing after 2 retries. Try again later. |
| `restricted` | WorkBC refused us (401/403). Stop and check before trying again. |
| `structural` | The response wasn't what Scout expects: the API may have changed. |
| `incomplete` (note) | Fewer postings than WorkBC reported (hit the page limit, or jobs closed mid-sweep). |

## 14. Save sweeps to the database (Phase 1, box)

After pulling and rebuilding (see **Updating**, which also runs `db migrate`):

```bash
cd /srv/scout/code
docker compose --profile scout run --rm scout sweep
```

Same search and summary as the dry run, then a "saved to the database" section. The first
time, every posting is new. Run it again and nothing should change: `new 0, changed 0`,
everything "seen again", `not seen this time: 0`.

Likely duplicates (the same job under two WorkBC listings, employer-name variants or
different sites) share a `dup_group_id`; nothing is merged or deleted. See `v_duplicates`.

Every posting gets a trust score with its reasons, e.g. `{"+2 ats_board:ashby","+1 confirmed_on_board"}`.
Red flags (fees, SIN or bank details, cheque-cashing or reshipping duties, chat-app or free-email
contact, impossible pay, no employer name) push it below 0; those are listed in `v_suspicious`.
Nothing is hidden or deleted because of its score.

How closing jobs are handled: a posting is counted as "missed" only after a sweep in which
every term succeeded. After 3 misses in a row, once it has also been unseen for 24 hours, it
becomes `removed`; it is never deleted, and
it comes back as `reappeared` if WorkBC lists it again. `--term` runs and failed sweeps never
count anything as missed.

For a summary without SQL (counts, recent runs, problems, newest relevant jobs):

```bash
docker compose --profile scout run --rm scout status
```

Or look at the data with the read-only role, inside the db container:

```bash
cd /srv/scout/code
q() { docker compose --profile scout exec -T db psql -U scout_reader -d scout -c "$1"; }
q "SELECT title, employer, city, workplace, jump_url FROM v_new_relevant_7d LIMIT 20"
q "SELECT area, match_quality, count(*) FROM postings GROUP BY 1, 2 ORDER BY 1, 2"
q "SELECT ats, count(*) FROM postings GROUP BY 1 ORDER BY 2 DESC"
q "SELECT title, employer, city FROM v_review"
q "SELECT * FROM v_source_health"
q "SELECT dup_group_id, title, employer, jump_url FROM v_duplicates"
q "SELECT title, employer, trust_score, trust_reasons, jump_url FROM v_suspicious"
q "SELECT trust_score, count(*) FROM postings GROUP BY 1 ORDER BY 1"
q "SELECT id, started_at, ok, terms_ok, terms_failed FROM scout_runs ORDER BY id DESC LIMIT 5"
```

(Inside the container, local connections need no password. From Windows, use the SSH tunnel
from step 12 and the `scout_reader` password.)

## 15. Job-board details: Ashby, Greenhouse, Lever (Phase 1, box)

For postings whose link goes to an Ashby, Greenhouse or Lever board, Scout reads the board
itself (one request per board, one a second; no key needed). It adds the description, pay
range (Ashby and Lever) and remote/hybrid/onsite to those postings, and also saves other jobs
on the same boards that match a search term (all its words in the title, as WorkBC's search
does) and are in Metro Vancouver or remote in Canada.
Greenhouse links on a company's own site (`?gh_jid=`) don't name the board: Scout tries a few
names made from the employer's name and keeps the one where that exact job exists.

Try it first without writing anything:

```bash
cd /srv/scout/code
docker compose --profile scout run --rm scout enrich --dry-run
```

Then for real. `scout sweep` now does it after saving (add `--no-enrich` to skip), or on its own:

```bash
docker compose --profile scout run --rm scout enrich
docker compose --profile scout run --rm scout enrich --board lever:wmg     # one board
q "SELECT title, employer, workplace, pay_min, pay_max, pay_currency, found_via FROM v_new_relevant_7d WHERE pay_min IS NOT NULL"
q "SELECT name, status, consecutive_failures, last_success_at FROM sources WHERE kind = 'ats' ORDER BY name"
```

Jobs found only on a board (`found_via = 'ats'`) are removed after 3 runs in which their board
answered without them. A board that fails is retried next time and marks nothing missed.

---

## 16. Running on its own: timers and backups (Phase 2, box)

From here Scout sweeps twice a day and backs up its database every night without you.
Timers on the box start each job; each one runs in a fresh container and exits, as when you run
it by hand. Times (Vancouver): **sweep 06:40 and 16:40**, **backup 03:30**. A job missed while
the box was off runs soon after it starts again.

**Once:** the backup folder (yours; the containers can't write to it):

```bash
sudo install -d -o $(id -un) -g $(id -gn) -m 750 /srv/scout/backups
```

**A first backup by hand** (about 10 seconds):

```bash
cd /srv/scout/code
ops/backup.sh
cat /srv/scout/backups/status
```

Expect `backup: restore check ok: employers=95 … postings=181 …` and `result=ok`. Each backup
is loaded into a scratch database (`scout_restore_check`) and its row counts compared with the
live database; the scratch copy is then dropped. Kept: the newest 14 dumps and one from each of
the last 8 Sundays.

**Install the timers** (asks for your password; they run as you, not as root):

```bash
sudo ops/systemd/install.sh
systemctl list-timers 'scout-*' --no-pager
```

Expect two lines, `scout-sweep.timer` and `scout-backup.timer`, with their next run times.

**Try one sweep through the timer's service** (about a minute; the command waits until it's
done):

```bash
sudo systemctl start scout-sweep.service
journalctl -u scout-sweep -n 30 --no-pager
docker compose --profile scout run --rm scout status
```

The journal shows the same output as a sweep by hand; `status` lists it under recent runs.
(If `journalctl` says you can't see the system's messages, put `sudo` in front.)

Day to day:

| To | Run |
|---|---|
| See when jobs run next, and last ran | `systemctl list-timers 'scout-*' --no-pager` |
| Read a sweep's or backup's output | `journalctl -u scout-sweep --since today` (or `-u scout-backup`) |
| See whether the last run failed | `systemctl status scout-sweep.service scout-backup.service --no-pager` |
| Pause the sweeps (stays paused across reboots) | `sudo systemctl disable --now scout-sweep.timer` |
| Resume them | `sudo systemctl enable --now scout-sweep.timer` |
| Remove all Scout timers | `sudo ops/systemd/install.sh --remove` |

Only one sweep or enrichment runs at a time. If you start one by hand while a timer's sweep is
running, yours prints "Another sweep or enrichment is running; this one is skipped." Raw WorkBC
responses in `/srv/scout/logs/workbc` older than 30 days are deleted after each sweep.

To restore a backup (not needed day to day; a full restore drill is a Phase 6 task):
`docker compose --profile scout exec -T db pg_restore -U postgres -d scout --clean --if-exists < /srv/scout/backups/scout-<time>.dump`.
It replaces what's in the database with the backup's contents.

---

## 17. Daily digest (Phase 2, box)

Every morning at 07:10 (after the 06:40 sweep) Scout writes a digest of what's new since the
last one: relevant jobs with links to the employer's own posting, possible matches, jobs that
closed, anything suspicious, and a health check (sweeps, sources, backup, sync, disk). Problems
go at the top and are counted in the first line. Nothing is emailed; you read it yourself. A
digest that fails isn't lost: the next one covers its period too.

**Once:** the folder it writes to (the digest container runs as uid 10002, like the sweeps):

```bash
sudo install -d -o 10002 -g $(id -gn) -m 2775 /srv/scout/logs/digests
```

**Update the box, then preview and write the first digest:**

```bash
cd /srv/scout/code && git pull --ff-only
docker compose --profile scout build scout
docker compose --profile scout run --rm scout db migrate
docker compose --profile scout run --rm scout db check
ops/backup.sh            # also leaves a copy of its status where the digest can read it
docker compose --profile scout run --rm digest digest --dry-run
docker compose --profile scout run --rm digest digest
ls -l /srv/scout/logs/digests
```

`db migrate` applies `0005_digests.sql` and `0006_digest_files.sql` (or just 0006, if 0005 is already in); `db check` should pass everything. The dry run prints
the digest without saving it; the next command writes it (the first one covers the last 24
hours). Expect four files: `<date>-<time>.txt` and `.html`, and `latest.txt` and `latest.html`.

**Add the digest timer** (it joins the sweep and backup timers):

```bash
sudo ops/systemd/install.sh
systemctl list-timers 'scout-*' --no-pager
```

**Reading it.** On the box, or from WSL2 without logging in:

```bash
cat /srv/scout/logs/digests/latest.txt                  # on the box
ssh scoutbox cat /srv/scout/logs/digests/latest.txt     # from WSL2
ssh scoutbox ls /srv/scout/logs/digests                 # earlier days
```

Check the date on the first line: if it isn't today's, the 07:10 run didn't happen
(`journalctl -u scout-digest -n 30`). The `.html` version has clickable links; once the WSL2
sync (step 18) runs, the files are on your PC and open in a Windows browser. Until then
you can copy one over from WSL2:
`scp scoutbox:/srv/scout/logs/digests/latest.html /mnt/c/Users/<you>/Downloads/`.

Digest files older than 90 days are deleted automatically. `scout status` shows when the last
digest was written. To stop the daily digest: `sudo systemctl disable --now scout-digest.timer`.
From Phase 3 the health section also covers the agent (§19, step 5).

---

## 18. Copies on your PC: the WSL2 sync (Phase 2, WSL2, box and Windows)

Every 6 hours, and when you log in to Windows, WSL2 pulls copies of the backups, the daily
digests and (from Phase 3) the agent's outbox from the box into `~/scout-mirror/` (`backups/`,
`digests/`, `agent/`, `sync.log`). It uses its own SSH key, which the box lets do exactly one
thing: download those folders, read-only.
It can't open a shell, run commands, upload or read anything else, even if the key leaked. The
copy never deletes anything, so a wiped box can't wipe your copies. Each pull is noted on the
box, and the digest's health section shows "sync to WSL2: N hours ago".

**1. WSL2: make the sync key** (no passphrase, so it can run unattended; it can't do anything
but download):

```bash
ssh-keygen -t ed25519 -N "" -C scout-sync -f ~/.ssh/scout_sync
```

Add this to `~/.ssh/config` in WSL2, next to the `scoutbox` entry from step 0, with the same
`HostName`:

```
Host scoutbox-sync
    HostName 192.168.x.x
    User shaw2012
    IdentityFile ~/.ssh/scout_sync
    IdentitiesOnly yes
```

**2. Let the key in on the box** (from WSL2, using your normal key):

```bash
ssh scoutbox "/srv/scout/code/ops/sync/add-sync-key.sh '$(cat ~/.ssh/scout_sync.pub)'"
```

Expect `added the scout-sync key to /home/shaw2012/.ssh/authorized_keys; it can only run …`.

**3. WSL2: get the pull script and run it once:**

```bash
mkdir -p ~/scout-mirror
scp scoutbox:/srv/scout/code/ops/sync/pull-from-box.sh ~/scout-mirror/
chmod +x ~/scout-mirror/pull-from-box.sh
~/scout-mirror/pull-from-box.sh
ls ~/scout-mirror/backups ~/scout-mirror/digests
```

Expect `backups: ok` and `digests: ok`. (If `rsync` is missing in WSL2:
`sudo apt install rsync`.)

**4. WSL2: check the key can't do anything else.** Each of these should print
`scout-sync: refused: …`:

```bash
ssh scoutbox-sync
ssh scoutbox-sync 'cat /etc/passwd'
rsync -r scoutbox-sync:secrets/ /tmp/nope
```

**5. Windows: schedule it.** Open **PowerShell as administrator** (Start menu, type
"PowerShell", right-click, *Run as administrator*) and paste these lines **one at a time**,
pressing Enter after each. If you paste the whole block at once, PowerShell can run the lines
out of order: `Start-ScheduledTask` first, then `Register-ScheduledTask` with an empty
`$action`.

```powershell
$action   = New-ScheduledTaskAction -Execute "wsl.exe" -Argument '-e bash -lc "~/scout-mirror/pull-from-box.sh"'
$every6h  = New-ScheduledTaskTrigger -Once -At (Get-Date).Date.AddHours(1) -RepetitionInterval (New-TimeSpan -Hours 6) -RepetitionDuration (New-TimeSpan -Days 3650)
$atLogon  = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 15)
Register-ScheduledTask -TaskName "Scout sync" -Action $action -Trigger $every6h,$atLogon -Settings $settings
Start-ScheduledTask -TaskName "Scout sync"
```

A console window flashes briefly each time it runs; that's the pull. `-StartWhenAvailable`
makes a run missed while the PC was off or asleep happen as soon as it's back. The task uses
your default WSL distro (`wsl -l -v` marks it with `*`), the one where you did steps 1–3.

Check a minute later, in WSL2: `tail -n 3 ~/scout-mirror/sync.log`. On the box, the time of the
last pull: `cat /srv/scout/logs/sync/last-sync`.

**Reading the digest on Windows:** from WSL2,
`explorer.exe "$(wslpath -w ~/scout-mirror/digests/latest.html)"` opens it in your browser with
clickable links. Or in File Explorer: `\\wsl.localhost\<distro>\home\<you>\scout-mirror\digests`.

To stop: `Unregister-ScheduledTask -TaskName "Scout sync"` in PowerShell (as administrator), and
on the box `/srv/scout/code/ops/sync/add-sync-key.sh --remove`.

## 19. Agent sessions (Phase 3, box)

The agent now works on real tasks ([phase3-plan.md](phase3-plan.md)). `agent/session.sh` runs one
session:
1. It writes a briefing (`scout status`, the latest digest, a list of job boards) into
   `/srv/scout/logs/agent-briefing/`.
2. It refreshes the agent's repo from `/srv/scout/code`.
3. It runs Claude Code with 60 turns and 30 minutes.
4. It packs the agent's branches into `/srv/scout/agent-outbox/agent.bundle`. That folder is
   mounted only for this packing step, never during a session, so the agent can't write
   there. The WSL2 sync downloads it.

The agent sees `/srv/scout/code` (read-only) as `/src/main` and the briefing (read-only) as
`/briefing`. Its rules are `agent/managed-settings/CLAUDE.md`, installed with the other locked
files.

**1. Install the new locked files and folders** (once, and again whenever
`agent/managed-settings/` changes). `sudo` asks for your login password:

```bash
cd /srv/scout/code
git pull --ff-only
sudo install -o root -g root -m 644 agent/managed-settings/managed-settings.json agent/managed-settings/CLAUDE.md /srv/scout/policy/
sudo install -o root -g root -m 755 agent/managed-settings/hooks/guard.sh agent/managed-settings/hooks/turns.sh /srv/scout/policy/hooks/
mkdir -p /srv/scout/logs/agent-briefing /srv/scout/logs/agent
sudo install -d -o 10001 -g "$(id -gn)" -m 2775 /srv/scout/agent-outbox
```

Create the folders before any agent container starts. Otherwise Docker creates them as root,
and neither `session.sh` (for the briefing) nor the packing step (for the outbox) can write
to them. The agent image doesn't need a rebuild.

**2. Check the setup:**

```bash
agent/phase0/smoke.sh --offline     # expect 26 passed, 0 failed, 5 skipped
agent/session.sh --check-rules      # 1 turn, well under a cent; expect "rules: PASS"
agent/session.sh --dry-run          # gate and briefing only, no session
head -n 5 /srv/scout/logs/agent-briefing/boards.csv
```

`--check-rules` asks the agent which rules version it has. It can only answer
`scout-rules-3` if Claude Code loaded the locked `CLAUDE.md`. `--dry-run` should print
`open task 0000`.

**3. Run a task by hand.** A session can take up to 30 minutes, and it stops if your ssh
connection drops. For anything long, start `tmux` first, then reattach after a dropped
connection with `tmux attach`.

```bash
agent/session.sh --task 0000
```

It prints `workspace: …` lines (the before-step), `session: exit … turns=…` (the session), and
`workspace: outbox has N branch(es)` (the after-step). Then look at what the agent left:

```bash
cat /srv/scout/workspace/notes/handoff.md
tail -n 3 /srv/scout/workspace/notes/journal.md
cat /srv/scout/agent-outbox/manifest.txt
cat /srv/scout/logs/agent/last-session.json
```

The full transcript is `/srv/scout/logs/agent/session-<time>.jsonl`. Guard blocks are logged
in `/srv/scout/workspace/.scout-logs/guard.log`.

Without `--task`, `session.sh` runs only if there's work: an open task in `agent/tasks/`, or a
source that needs repair. That means `scout status` lists it with a structural failure, 3
failures in a row, or status degraded; a single network blip doesn't count. Otherwise it records "skipped" and spends nothing.
The daily timer (step 5) runs it that way. `agent/session.sh --pack` only repacks the
outbox (no LLM).

To close an agent branch without merging it, add a line to `agent/closed-branches.txt` on
main (branch, head commit, date, why) by PR, then `git pull --ff-only` here. From the next
pack (`agent/session.sh --pack`, or the next session) the manifest shows it as `closed=`, the
digest stops listing it, and it no longer holds back a repair.

**4. Send the agent's work for review** (WSL2). The sync pulls the outbox into
`~/scout-mirror/agent/` every 6 hours. To get it now:

```bash
~/scout-mirror/pull-from-box.sh        # expect backups: ok, digests: ok, agent: ok
cat ~/scout-mirror/agent/manifest.txt  # the branches in the bundle
explorer.exe "$(wslpath -w ~/scout-mirror/agent)"
```

The last line opens the folder in File Explorer. Drag `agent.bundle` into the chat with
Claude. Claude fetches the branch from it, pushes it to GitHub, opens a PR and reviews it. You
merge it, or not, as with any PR.

The pull script itself changed in Phase 3 (it added `agent/`), so copy it again once:
`scp scoutbox:/srv/scout/code/ops/sync/pull-from-box.sh ~/scout-mirror/`.

**5. The daily agent timer** (task 3.4). `scout-agent.timer` runs `agent/session.sh` every
day at 10:20, after the morning sweep and digest. 10:20 Vancouver is 17:20 UTC, which is
outside DeepSeek's peak hours. The session starts only if there's an open task or a source
needs attention. On a quiet day it records "skipped" and makes no API call. It's installed
with the other timers:

```bash
cd /srv/scout/code
sudo ops/systemd/install.sh            # now lists four timers, scout-agent among them
systemctl list-timers 'scout-*' --no-pager
sudo systemctl start scout-agent.service   # try it now: expect "skipped" (no open task)
journalctl -u scout-agent -n 20 --no-pager
cat /srv/scout/logs/agent/last-session.json
```

The digest's health section now has **agent** lines:
- how many checks ran since the last digest, and how the last one ended;
- guard blocks;
- the agent's "Needs your attention" points, when its handoff is new.

**Needs your attention** at the top of the digest also lists:
- sessions that failed, timed out or hit the turn limit;
- two days with no agent check, which means the timer stopped;
- new agent branches to review. To review one, pull it to WSL2 and attach `agent.bundle` in
  chat.

The digest reads the outbox read-only, and shows the agent's words as plain text.

To pause the agent without touching anything else:
`sudo systemctl disable --now scout-agent.timer`. To turn it back on:
`sudo ops/systemd/install.sh`.

## 20. Labelling on your phone (Phase 4, box and phone)

`scout label` as a page for the phone: one posting at a time, big Yes / Maybe / No buttons,
an optional note, Skip and Undo, and a **Group** picker to go straight to, say, the explore
postings. It saves to the same `labels` table, so the terminal and the phone can be mixed.
Each tap is saved at once.

```bash
cd /srv/scout/code
ops/label-app.sh start     # first time: makes the password, builds the image (a few minutes)
```

It prints an address like `http://10.0.0.181:2718/?access_token=…`. Open it in Safari on the
iPhone while it's on the home Wi-Fi. The address carries the password, so bookmark it, or use
Share → **Add to Home Screen** for an app icon. The numbers at the bottom show how far you are
(labelled of 150, explore of 30).

When you're done: `ops/label-app.sh stop`. `ops/label-app.sh status` shows whether it's
running and prints the address again.

- It only runs while you start it; nothing starts it on boot.
- It's reachable from the home network only (the router keeps it off the internet) and asks
  for the password. To change the password: `rm /srv/scout/secrets/label-app.env`, then stop
  and start.
- If the phone sleeps for more than 15 minutes the page reconnects with a fresh visit. Your
  labels are saved; only this visit's skips are forgotten.
- After a `git pull`, the next `start` rebuilds the image if the code changed.

## 21. Relevance rules (Phase 4, box)

Which postings are strong, possible or no now comes from rules in `config/relevance.json`,
scored against your labels. To see how they do:

```bash
cd /srv/scout/code
docker compose --profile scout run --rm scout label --report
```

It prints the precision and coverage against the plan's targets, every posting where the rules
and your label disagree (with the rules' reasons and your note), and each search term's yield.
To tune: edit `config/relevance.json` on GitHub, pull, `docker compose --profile scout build
scout`, then run the report again. `docker compose --profile scout run --rm scout relevance`
applies the rules to every posting at once (sweeps and enrichment do it anyway after each run).
Since 2026-12-07 the digest, `scout status`, the views and the label queue's groups use these
verdicts; `scout label --stats` is the rules' live score.

---

## Updating

When `main` on GitHub has changed (you edit it through the web UI or from your own machine):

```bash
cd /srv/scout/code
git status --short                # should print nothing; the box copy is never edited
git pull --ff-only
sudo install -o root -g root -m 644 agent/managed-settings/managed-settings.json agent/managed-settings/CLAUDE.md /srv/scout/policy/
sudo install -o root -g root -m 755 agent/managed-settings/hooks/guard.sh agent/managed-settings/hooks/turns.sh /srv/scout/policy/hooks/
docker compose --profile agent build agent
agent/phase0/smoke.sh --offline
# Phase 1 on: rebuild the scout image and apply any new migrations.
docker compose --profile scout build scout
docker compose --profile scout run --rm scout db migrate
docker compose --profile scout run --rm scout db check
# Phase 2 on: only when the pull changed ops/systemd/ (git pull lists the changed files).
sudo ops/systemd/install.sh
```

The timers use the new code from their next run; `ops/backup.sh` runs straight from
`/srv/scout/code`. Your key, workspace and logs in `/srv/scout` are not touched. To go back if something breaks:
`git log --oneline` then `git checkout <commit>` (and `git checkout main` to return).

Results you want on GitHub (for example the numbers for `phase0-results.md`) go there by hand
through the web UI; nothing on the box is ever pushed.

## Starting over

To wipe Scout from the box and repeat this guide from step 2:

```bash
docker compose --profile scout down
docker ps -a --filter name=scout -q | xargs -r docker rm -f
docker image rm scout-agent:dev scout-runtime:dev
sudo rm -rf /srv/scout
```

To reset only the database (all data lost; new passwords), then repeat step 12:

```bash
docker compose --profile scout down
sudo rm -rf /srv/scout/pgdata /srv/scout/secrets/db-admin.env /srv/scout/secrets/db-roles.env
```

Revoke the DeepSeek key on the console if you're not reusing it.

## Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| `env file … deepseek.env not found` | Step 4 not done, or wrong path. `SCOUT_HOME` defaults to `/srv/scout`. |
| "Not logged in" / "Please run /login" | Key not reaching the container. Check the file has `ANTHROPIC_AUTH_TOKEN=sk-…` with no quotes or spaces. |
| 401 / authentication error | Wrong or revoked key. |
| 402 / insufficient balance | Balance empty: top up, or wait for next month. |
| `git clone` asks for a username | The repo isn't public, or the URL is mistyped. The box never stores GitHub credentials. |
| `git pull` refuses (local changes / not fast-forward) | Something edited the box copy. `git stash` or `git checkout -- .`, then pull again. |
| `Permission denied (publickey)` on `git clone` | You used the SSH URL; use the `https://` one. |
| Session runs until the timeout | Check the newest `/srv/scout/logs/session-*.err`. Network: `docker compose --profile agent run --rm agent curl -sI https://api.deepseek.com`. Claude Code retries failed requests (capped at 3 by `CLAUDE_CODE_MAX_RETRIES` in `compose.yaml`). |
| A session never returns, even after the timeout | Something is reading the terminal. `run-session.sh` feeds sessions `</dev/null`; do the same if you run `docker compose run … claude -p` by hand under `timeout`. |
| `[claude-code:unrecognized_model] deepseek-flash` on stderr | Harmless: Claude Code doesn't know DeepSeek's model names. |
| "Managed settings document could not be parsed" | `/srv/scout/policy/managed-settings.json` isn't valid JSON; re-install from the repo (step 5). |
| `failed to bind host port 127.0.0.1:5432 … address already in use` | Another Postgres is running on the box, usually one installed with apt. Check with `sudo ss -ltnp 'sport = :5432'`. If it's unused (`sudo -u postgres psql -l` shows only postgres/template0/template1): `sudo systemctl disable --now postgresql postgresql@18-main` (use your version number), then `docker compose --profile scout up -d db` again. |
| `warning: not saving raw responses: can't …` | `/srv/scout/logs/workbc` is missing or not writable by uid 10002: run the `install -d` line in step 13. |
| `db` never becomes healthy | `docker compose --profile scout logs db`. "Permission denied" on the data folder: re-run the `chown 999:999` line in step 12. |
| `password authentication failed for user "scout_…"` | `db-roles.env` changed after the database was first created. Passwords are set only on first start: reset the database (Starting over). |
| `db check` fails with "migrations not applied" | `docker compose --profile scout run --rm scout db migrate` |
| `… was edited after it was applied` | A migration file changed on GitHub. Applied migrations are never edited; put the change in a new numbered file. |
| `systemctl list-timers` shows no `scout-` timers | `sudo ops/systemd/install.sh` (step 16), from `/srv/scout/code`. |
| A timer's run failed | `journalctl -u scout-sweep -n 50 --no-pager` (or `scout-backup`). `docker: permission denied … docker.sock`: your account isn't in the `docker` group (`groups`); the timers run as you. |
| `digest`: `… logs/digests doesn't exist` or `can't write` | Create the folder: the `install -d` line in step 17. |
| The digest says "No database backup has been recorded" | Run `ops/backup.sh` once by hand; from then on the 03:30 timer keeps it current. |
| `scoutbox-sync`: `Permission denied (publickey)` | Step 18.2 not done, or done with another key. Run it again; check `IdentityFile ~/.ssh/scout_sync` in `~/.ssh/config`. |
| `scout-sync: refused: …` | Working as intended for anything but the two downloads. For the pull itself, check the folder names in the script are `backups/` and `digests/`. |
| `sync.log` shows `FAILED` | Box off or asleep, or not reachable from the PC: the next run catches up. Run `~/scout-mirror/pull-from-box.sh` by hand to see the error. |
| `backup: FAILED: … doesn't exist` | Create the folder: the `install -d` line in step 16. |
| `backup: FAILED: the dump doesn't restore` | The dump is kept in `/srv/scout/backups` for a look; earlier dumps are untouched. Paste `journalctl -u scout-backup -n 50`. |
| `Permission denied` in `/workspace` | `sudo chown 10001 /srv/scout/workspace` |
| Can't read agent files on the host | They're owned by uid 10001; your group can read them if step 2 was followed. Otherwise `sudo ls /srv/scout/workspace`. |

## Not done yet (later phases)

- A firewall rule so the agent container can't reach your home LAN at the network level
  (today only the hook blocks LAN addresses by text). Acceptance test 10.
- Host timer for agent sessions, `CLAUDE.md` for the agent and the agent's local git repo
  (Phase 3).
