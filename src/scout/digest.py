"""`scout digest`: the daily digest, saved as files on the box (Phase 2, task 2.3).

  scout digest              build the digest, write it to files, record it in `digests`
  scout digest --dry-run    print it; write nothing, record nothing

The digest covers everything since the last digest written (the first one: the last 24
hours): new jobs at health employers (Phase 4.6: strong and possible ones, listed first and
not again below), new relevant jobs, new possible matches, jobs that closed, suspicious
postings, and a health section about Scout itself (sweeps, sources, backup, sync to WSL2,
disk). Problems are listed at the top and counted in the title line. Health employers are
config/health.json (pipeline/health.py).

Files, in $SCOUT_DIGESTS_DIR (default /data/digests; /srv/scout/logs/digests on the box):
  <YYYY-MM-DD-HHMM>.txt and .html   one pair per digest, Vancouver time
  latest.txt, latest.html           copies of the newest pair
Pairs older than KEEP_DAYS are deleted. Nothing leaves the box: there is no email.

Reads the database as scout_reader; records the digest as scout_ingest. Box files it reads
(mounted read-only under $SCOUT_LOGS_DIR, default /data/logs):
  backup-status        written by ops/backup.sh
  sync/last-sync       written each time WSL2 pulls the backups (task 2.6)
  agent/sessions.log   one JSON line per agent session or skip, by agent/session.sh (Phase 3)
and from the agent's outbox ($SCOUT_AGENT_OUTBOX, default /data/agent-outbox, read-only;
written only by the no-LLM after-step, docs/phase3-plan.md §4):
  manifest.txt         the agent's branches; `pending=` ones (commits beyond main, task not
                       done) updated since the last digest need review
  notes/handoff.md     its "Needs your attention" section, shown when the handoff is new
  guard.log            guard-hook blocks
Everything from the outbox was written by the agent: it is shown as plain text, never acted
on, and clipped. A pending branch whose task is `status: done` in the box's copy of main
($SCOUT_AGENT_TASKS, default /data/agent-tasks: agent/tasks, read-only) is already reviewed:
the manifest was packed before the task was closed.
"""

from __future__ import annotations

import html
import json
import os
import re
import shutil
from dataclasses import dataclass, field
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from scout import db
from scout.config import ConfigError
from scout.pipeline import health as health_employers
from scout.status import _money

LIST_LIMIT = 25
FIRST_WINDOW = "24 hours"
WORKBC_JOB_URL = "https://www.workbc.ca/find-job/search-jobs#/job-details/{}"
NO_SWEEP_HOURS = 24
BACKUP_MAX_HOURS = 36
SYNC_MAX_HOURS = 48
DISK_MIN_GB = 5.0
AGENT_MAX_HOURS = 48  # the agent timer checks daily (skipped or ran), so 2 days means it stopped
AGENT_BAD = ("failed", "timeout", "turn_limit")
AGENT_LINE_MAX = 200
KEEP_DAYS = 90
STAMP_RE = r"^\d{4}-\d{2}-\d{2}-\d{4}$"


class DigestError(Exception):
    """A problem worth a one-line message."""


# --------------------------------------------------------------------------- content


@dataclass
class Job:
    title: str
    employer: str
    where: str
    link: str | None
    pay: str = ""
    note: str = ""  # a warning, e.g. the trust flags of a suspicious posting
    tag: str = ""  # plain information, e.g. "possible match" in the health employers section

    def line(self) -> str:
        parts = [self.title, self.employer or "?", self.where]
        if self.pay:
            parts.append(self.pay)
        text = " — ".join(p for p in parts if p)
        text += f"  ({self.tag})" if self.tag else ""
        return text + (f"  [{self.note}]" if self.note else "")


@dataclass
class Section:
    title: str
    hint: str
    jobs: list[Job]
    total: int


@dataclass
class Digest:
    covers_from: datetime
    covers_to: datetime
    day: str  # e.g. "Sun Nov 1", in Vancouver time
    stamp: str  # e.g. "2026-11-01-0710": the file name
    since: str  # e.g. "Sat Oct 31 07:10"
    first: bool
    relevant_open: int
    sections: list[Section]
    health: list[str]
    problems: list[str] = field(default_factory=list)
    health_open: int = 0  # of relevant_open, at health employers
    health_strong: int = 0  # of the HEALTH_JOBS section, strong matches (the rest: possible)

    def count(self, title: str) -> int:
        return next((s.total for s in self.sections if s.title == title), 0)

    def section(self, title: str) -> Section | None:
        return next((s for s in self.sections if s.title == title), None)

    @property
    def title(self) -> str:
        health, sus = self.count(HEALTH_JOBS), self.count(SUSPICIOUS)
        new = self.count(NEW) + health
        jobs = "no new jobs" if new == 0 else f"{new} new job{'s' if new != 1 else ''}"
        if health:
            jobs += f" ({health} at health employers)"
        parts = [jobs, f"{sus} suspicious"]
        if self.problems:
            parts.append(f"{len(self.problems)} problem{'s' if len(self.problems) != 1 else ''}")
        return f"Scout: {', '.join(parts)} ({self.day})"

    def text(self) -> str:
        lines: list[str] = [self.title, ""]
        since = "the last 24 hours (first digest)" if self.first else f"since {self.since}"
        lines.append(f"Scout digest for {self.day}: {since}.")
        lines.append(f"Relevant jobs open right now: {self.relevant_open}{self._health_open()}.")
        if self.problems:
            lines += ["", "NEEDS YOUR ATTENTION"]
            lines += [f"  ! {p}" for p in self.problems]
        for s in self.sections:
            lines += ["", f"{s.title.upper()} ({s.total})    {s.hint}"]
            if not s.jobs:
                lines.append("  none")
            for j in s.jobs:
                lines.append(f"  {j.line()}")
                if j.link:
                    lines.append(f"    {j.link}")
            if s.total > len(s.jobs):
                lines.append(f"  … and {s.total - len(s.jobs)} more (`scout status`)")
        lines += ["", "HEALTH"] + [f"  {h}" for h in self.health]
        lines += ["", f"Written by Scout on the box ({self.stamp})."]
        return "\n".join(lines) + "\n"

    def _health_open(self) -> str:
        return f" ({self.health_open} at health employers)" if self.health_open else ""

    def html(self) -> str:
        e = html.escape
        since = "the last 24 hours (first digest)" if self.first else f"since {e(self.since)}"
        out = [
            (
                f'<!DOCTYPE html><html><head><meta charset="utf-8"><title>{e(self.title)}</title>'
                '</head><body style="font-family:-apple-system,Segoe UI,Arial,'
                'sans-serif;font-size:14px;line-height:1.45;color:#222;max-width:720px">'
            ),
            f"<h2>{e(self.title)}</h2>",
            (
                f"<p>Scout digest for <b>{e(self.day)}</b>: {since}.<br>"
                f"Relevant jobs open right now: <b>{self.relevant_open}</b>"
                f"{e(self._health_open())}.</p>"
            ),
        ]
        if self.problems:
            out.append('<h3 style="color:#b00020;margin-bottom:4px">Needs your attention</h3><ul>')
            out += [f"<li>{e(p)}</li>" for p in self.problems]
            out.append("</ul>")
        for s in self.sections:
            out.append(
                f'<h3 style="margin-bottom:2px">{e(s.title)} ({s.total})</h3>'
                f'<div style="color:#666;font-size:12px">{e(s.hint)}</div>'
            )
            if not s.jobs:
                out.append("<p>none</p>")
                continue
            out.append('<ul style="padding-left:20px">')
            for j in s.jobs:
                title = e(j.title)
                if j.link:
                    title = f'<a href="{e(j.link, quote=True)}">{title}</a>'
                rest = " — ".join(e(x) for x in (j.employer or "?", j.where, j.pay) if x)
                tag = f' <span style="color:#666">({e(j.tag)})</span>' if j.tag else ""
                note = f' <span style="color:#b00020">[{e(j.note)}]</span>' if j.note else ""
                out.append(f"<li>{title} — {rest}{tag}{note}</li>")
            if s.total > len(s.jobs):
                out.append(
                    f"<li>… and {s.total - len(s.jobs)} more (<code>scout status</code>)</li>"
                )
            out.append("</ul>")
        out.append('<h3 style="margin-bottom:4px">Health</h3><ul>')
        out += [f"<li>{e(h)}</li>" for h in self.health]
        out.append('</ul><p style="color:#888;font-size:12px">Sent automatically by Scout.</p>')
        out.append("</body></html>")
        return "\n".join(out)


HEALTH_JOBS = "New at health employers"
NEW = "New relevant jobs"
POSSIBLE = "New possible matches"
CLOSED = "Closed"
SUSPICIOUS = "Suspicious"


# --------------------------------------------------------------------------- gathering

_JOB_COLUMNS = (
    "p.title, COALESCE(e.name, p.employer_name), COALESCE(p.city, ''),"
    " COALESCE(NULLIF(p.ats_workplace, 'unknown'), p.workplace),"
    " p.pay_min, p.pay_max, p.pay_currency, p.pay_period, p.jump_url, p.workbc_job_id,"
    " p.trust_score, p.trust_reasons, p.relevance"
)
_FROM = " FROM postings p LEFT JOIN employers e ON e.id = p.employer_id"
_IN_AREA = " p.area IN ('metro', 'remote')"
# Relevance rules (Phase 4, pipeline/relevance.py), not the old exact/loose title match.
# Postings the rules call "no" are left out; one not judged yet counts as possible.
_STRONG = "p.relevance = 'strong'"
_POSSIBLE = "COALESCE(p.relevance, 'possible') = 'possible'"
# The same job can arrive twice: first from a company's job board (found_via 'ats'), then
# from WorkBC a sweep or two later. Duplicate grouping (task 1.7) puts both in one
# dup_group_id. A job counts as new only for its group's first-seen posting, and "open right
# now" counts groups.
_FIRST_OF_GROUP = (
    " AND NOT EXISTS (SELECT 1 FROM postings q WHERE q.dup_group_id = p.dup_group_id"
    " AND q.id <> p.id AND (q.first_seen_at, q.id) < (p.first_seen_at, p.id))"
)


def _job(row, note: str = "") -> Job:
    title, employer, city, workplace, lo, hi, cur, period, jump, jid, *_ = row
    pay = ""
    if lo is not None or hi is not None:
        pay = f"{cur or ''} {_money(lo)}–{_money(hi)}".strip()
        pay += f"/{period}" if period and period != "year" else ""
    where = city if workplace in (None, "unknown") else f"{city} ({workplace})".strip()
    link = jump or (WORKBC_JOB_URL.format(jid) if jid else None)
    return Job(title=title, employer=employer, where=where, link=link, pay=pay, note=note)


def _hours_ago(when: datetime, now: datetime) -> float:
    return (now - when).total_seconds() / 3600


def _ago(hours: float) -> str:
    if hours < 1:
        return "less than an hour ago"
    if hours < 48:
        return f"{hours:.0f} hour{'s' if round(hours) != 1 else ''} ago"
    return f"{hours / 24:.0f} days ago"


def read_keyvalue(path: Path) -> dict[str, str] | None:
    try:
        text = path.read_text()
    except OSError:
        return None
    return dict(line.split("=", 1) for line in text.splitlines() if "=" in line)


def _backup_health(logs: Path, now: datetime, health: list[str], problems: list[str]) -> None:
    s = read_keyvalue(logs / "backup-status")
    if s is None:
        health.append("backup: no backup recorded yet")
        problems.append("No database backup has been recorded (ops/backup.sh, box-setup §16).")
        return
    try:
        when = datetime.fromisoformat(s.get("time", ""))
    except ValueError:
        health.append("backup: status file unreadable")
        problems.append("The backup status file can't be read.")
        return
    hours = _hours_ago(when, now)
    size = int(s.get("bytes", "0") or 0)
    if s.get("result") != "ok":
        health.append(f"backup: FAILED {_ago(hours)}: {s.get('message', '')}")
        problems.append(f"The last backup failed: {s.get('message', '')}")
        return
    health.append(f"backup: {_ago(hours)}, {size / 1e6:.1f} MB, {s.get('message', 'ok')}")
    if hours > BACKUP_MAX_HOURS:
        problems.append(f"The last good backup is {_ago(hours)}.")


def _sync_health(logs: Path, now: datetime, health: list[str], problems: list[str]) -> None:
    stamp = logs / "sync" / "last-sync"
    try:
        text = stamp.read_text().strip()
    except OSError:
        health.append("sync to WSL2: not set up yet")
        return
    try:
        when = datetime.fromisoformat(text)
    except ValueError:
        when = datetime.fromtimestamp(stamp.stat().st_mtime, UTC)
    hours = _hours_ago(when, now)
    health.append(f"sync to WSL2: {_ago(hours)}")
    if hours > SYNC_MAX_HOURS:
        problems.append(f"WSL2 hasn't pulled the backups for {_ago(hours).removesuffix(' ago')}.")


def _disk_health(logs: Path, health: list[str], problems: list[str]) -> None:
    try:
        free = shutil.disk_usage(logs).free / 1e9
    except OSError:
        return
    health.append(f"disk: {free:.0f} GB free")
    if free < DISK_MIN_GB:
        problems.append(f"Only {free:.1f} GB of disk left on the box.")


def _when(value: object) -> datetime | None:
    try:
        when = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def _clip(text: object, n: int = AGENT_LINE_MAX) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"


def _agent_sessions(logs: Path) -> list[tuple[datetime, dict]] | None:
    try:
        lines = (logs / "agent" / "sessions.log").read_text(errors="replace").splitlines()
    except OSError:
        return None
    out = []
    for line in lines[-1000:]:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        when = _when(entry.get("time")) if isinstance(entry, dict) else None
        if when:
            out.append((when, entry))
    return out


def _handoff_asks(path: Path) -> list[str]:
    """The lines under "## Needs your attention" in the agent's handoff, minus "nothing"."""
    try:
        text = path.read_text(errors="replace")[:65536]
    except OSError:
        return []
    asks, inside = [], False
    for line in text.splitlines():
        if line.startswith("## "):
            inside = line[3:].strip().casefold() == "needs your attention"
            continue
        item = line.strip().lstrip("-* ").strip()
        if inside and item and item.casefold().rstrip(".") != "nothing":
            if line[:1] in "-*" or not asks:
                asks.append(item)
            else:  # a wrapped continuation line
                asks[-1] += " " + item
    return [_clip(a) for a in asks[:5]]


def _task_done(tasks: Path | None, branch: str) -> bool:
    """agent/NNNN-… whose task file in main says `status: done`."""
    m = re.match(r"agent/(\d{4})-", branch)
    if not m or tasks is None:
        return False
    for f in tasks.glob(f"{m[1]}-*.md"):
        try:
            if "status: done" in f.read_text(errors="replace")[:4096].splitlines():
                return True
        except OSError:
            continue
    return False


# How agent/session.sh words a skip while a repair branch waits for review.
REPAIR_WAITS = "repair waits for review: "


def _agent_health(
    logs: Path, outbox: Path, frm: datetime, to: datetime, health: list[str],
    problems: list[str], tasks: Path | None = None,
) -> None:  # fmt: skip
    """Agent sessions since the last digest, and what the agent left for review."""
    sessions = _agent_sessions(logs)
    if not sessions:
        health.append("agent: no sessions yet")
        return
    recent = [(w, e) for w, e in sessions if frm < w <= to]
    counts = Counter(str(e.get("outcome")) for _w, e in recent)
    order = ["ran", "skipped", *AGENT_BAD]
    summary = ", ".join(f"{k} {counts[k]}" for k in order + sorted(set(counts) - set(order))
                        if counts[k])  # fmt: skip
    last_w, last = sessions[-1]
    last_text = f"{last.get('outcome')} {_ago(_hours_ago(last_w, to))}"
    if last.get("task"):
        last_text += f", task {last.get('task')}"
    if last.get("turns") is not None:
        last_text += f", {last.get('turns')} turns"
    health.append(
        f"agent: {len(recent)} check(s) since the last digest"
        + (f" ({summary})" if summary else "")
        + f"; last: {last_text}"
    )
    for w, e in recent:
        if e.get("outcome") in AGENT_BAD:
            problems.append(
                f"An agent session ended with {e.get('outcome')} ({_ago(_hours_ago(w, to))},"
                f" task {e.get('task')}): {_clip(e.get('detail', ''), 120)}."
                " See /srv/scout/logs/agent/last-session.json and its transcript."
            )
    # The gate holds back repairs while one waits for review: say so every day, not only on
    # the day the branch was written.
    waiting: set[str] = set()
    detail = str(last.get("detail") or "")
    if last.get("outcome") == "skipped" and detail.startswith(REPAIR_WAITS):
        waiting = set(detail[len(REPAIR_WAITS) :].split())
        problems.append(
            f"Repair waiting for your review: {_clip(' '.join(sorted(waiting)), 120)}. No new"
            " repair session starts until it's merged or closed. Pull it to WSL2 and attach"
            " ~/scout-mirror/agent/agent.bundle in chat with Claude."
        )
    if _hours_ago(last_w, to) > AGENT_MAX_HOURS:
        problems.append(
            f"No agent check for {_ago(_hours_ago(last_w, to)).removesuffix(' ago')}:"
            " is scout-agent.timer running? (`systemctl list-timers 'scout-*'`)"
        )

    # From the outbox: what the agent wrote. Plain text only, clipped.
    blocks = 0
    try:
        for line in (outbox / "guard.log").read_text(errors="replace").splitlines():
            try:
                when = _when(json.loads(line).get("time"))
            except (ValueError, AttributeError):
                continue
            if when and frm < when <= to:
                blocks += 1
    except OSError:
        pass
    if blocks:
        health.append(f"agent: the guard blocked {blocks} action(s) since the last digest")
    handoff = outbox / "notes" / "handoff.md"
    try:
        handoff_new = datetime.fromtimestamp(handoff.stat().st_mtime, UTC) > frm
    except OSError:
        handoff_new = False
    if handoff_new:
        for ask in _handoff_asks(handoff):
            health.append(f"agent asks: {ask}")
    try:
        manifest = (outbox / "manifest.txt").read_text(errors="replace").splitlines()
    except OSError:
        manifest = []
    pending = {line[len("pending=") :].strip() for line in manifest if line.startswith("pending=")}
    for line in manifest:
        if not line.startswith("branch="):
            continue
        parts = line[len("branch=") :].split(" ", 3)
        when = _when(parts[2]) if len(parts) >= 3 else None
        if parts[0] in waiting:
            continue
        if parts[0] in pending and when and frm < when <= to and not _task_done(tasks, parts[0]):
            subject = _clip(parts[3], 100) if len(parts) == 4 else ""
            problems.append(
                f"Agent work to review: {_clip(parts[0], 80)} ({subject}). Pull it to WSL2 and"
                " attach ~/scout-mirror/agent/agent.bundle in chat with Claude."
            )


def gather(
    conn, logs_dir: Path | None = None, limit: int = LIST_LIMIT, outbox_dir: Path | None = None
) -> Digest:
    tz = os.environ.get("SCOUT_TZ", "America/Vancouver")
    logs = logs_dir or Path(os.environ.get("SCOUT_LOGS_DIR", "/data/logs"))
    outbox = outbox_dir or Path(os.environ.get("SCOUT_AGENT_OUTBOX", "/data/agent-outbox"))
    tasks = Path(os.environ.get("SCOUT_AGENT_TASKS", "/data/agent-tasks"))

    def one(sql, *params):
        return conn.execute(sql, params).fetchone()

    def rows(sql, *params):
        return conn.execute(sql, params).fetchall()

    to, last = one("SELECT now(), (SELECT max(covers_to) FROM digests)")
    first = last is None
    frm = one(f"SELECT now() - interval '{FIRST_WINDOW}'")[0] if first else last
    day, since, stamp = one(
        "SELECT to_char(%s::timestamptz AT TIME ZONE %s, 'Dy Mon FMDD'),"
        " to_char(%s::timestamptz AT TIME ZONE %s, 'Dy Mon FMDD HH24:MI'),"
        " to_char(%s::timestamptz AT TIME ZONE %s, 'YYYY-MM-DD-HH24MI')",
        to, tz, frm, tz, to, tz,
    )  # fmt: skip
    window = " AND p.first_seen_at > %s AND p.first_seen_at <= %s"

    def section(title, hint, where, params, order="p.first_seen_at DESC, p.title", note=None):
        total = one(f"SELECT count(*){_FROM} WHERE {where}", *params)[0]
        found = rows(
            f"SELECT {_JOB_COLUMNS}{_FROM} WHERE {where} ORDER BY {order} LIMIT %s",
            *params, limit,
        )  # fmt: skip
        jobs = [_job(r, note(r) if note else "") for r in found]
        return Section(title, hint, jobs, total)

    problems: list[str] = []
    try:
        hp = health_employers.load()
    except ConfigError as e:
        hp = None
        problems.append(f"Health employers not shown first: {e}")

    def is_health(row) -> bool:  # row: _JOB_COLUMNS
        return hp is not None and hp.match(row[1], row[8]) is not None

    active_in_area = f"p.status = 'active' AND {_IN_AREA}"
    trusted = " AND COALESCE(p.trust_score, 0) >= 0"  # suspicious ones get their own section
    # New strong and possible jobs, split three ways in Python: health employers first (both
    # kinds, tagged), then the rest by relevance. A day's new jobs are a few dozen rows.
    new_rows = rows(
        f"SELECT {_JOB_COLUMNS}{_FROM} WHERE {active_in_area}"
        f" AND ({_STRONG} OR {_POSSIBLE}){trusted}{window}{_FIRST_OF_GROUP}"
        " ORDER BY p.first_seen_at DESC, p.title",
        frm, to,
    )  # fmt: skip
    at_health = [r for r in new_rows if is_health(r)]
    others = [r for r in new_rows if not is_health(r)]

    def listed(title, hint, found, tag=None):
        jobs = [_job(r) for r in found[:limit]]
        if tag:
            for j, r in zip(jobs, found):
                j.tag = tag(r)
        return Section(title, hint, jobs, len(found))

    sections = [
        listed(
            HEALTH_JOBS, "health-sector employers (config/health.json), strong and possible",
            at_health, tag=lambda r: f"{r[12] or 'possible'} match",
        ),
        listed(
            NEW, "Metro Vancouver or remote, a strong match by the relevance rules",
            [r for r in others if r[12] == "strong"],
        ),
        listed(
            POSSIBLE, "possible match by the relevance rules: worth a glance",
            [r for r in others if r[12] != "strong"],
        ),
        section(
            CLOSED, "gone from WorkBC or the job board (missed 3 sweeps over 24 hours)",
            f"{_IN_AREA} AND p.status = 'removed' AND EXISTS (SELECT 1 FROM posting_events ev"
            " WHERE ev.posting_id = p.id AND ev.kind = 'removed' AND ev.at > %s AND ev.at <= %s)",
            (frm, to), order="p.title",
        ),
        section(
            SUSPICIOUS, "red flags outweigh good signs; kept, not hidden (v_suspicious)",
            f"p.status = 'active' AND p.trust_score < 0{window}", (frm, to),
            note=lambda r: f"{r[10]:+d}: " + ", ".join(r[11] or []),
        ),
    ]  # fmt: skip
    open_rows = rows(
        f"SELECT COALESCE(p.dup_group_id, p.id), COALESCE(e.name, p.employer_name), p.jump_url"
        f"{_FROM} WHERE {active_in_area} AND {_STRONG}{trusted}"
    )
    relevant_open = len({g for g, _e, _l in open_rows})
    health_open = len(
        {g for g, emp, link in open_rows if hp is not None and hp.match(emp, link) is not None}
    )

    health: list[str] = []
    total, ok = one(
        "SELECT count(*), count(*) FILTER (WHERE ok) FROM scout_runs"
        " WHERE kind = 'sweep' AND started_at > %s AND started_at <= %s",
        frm, to,
    )  # fmt: skip
    last_ok, last_ok_text = one(
        "SELECT max(finished_at), to_char(max(finished_at) AT TIME ZONE %s, 'Dy HH24:MI')"
        " FROM scout_runs WHERE kind = 'sweep' AND ok",
        tz,
    )
    period = "in the last 24 hours" if first else "since the last digest"
    health.append(
        f"sweeps: {ok} of {total} ok {period}"
        + (f"; last good sweep {last_ok_text}" if last_ok else "; no good sweep yet")
    )
    if last_ok is None or _hours_ago(last_ok, to) > NO_SWEEP_HOURS:
        problems.append(
            "No successful sweep in the last 24 hours. Check `systemctl list-timers 'scout-*'`"
            " and `journalctl -u scout-sweep -n 50`."
        )
    elif total > ok:
        problems.append(f"{total - ok} sweep(s) since the last digest didn't finish cleanly.")

    trouble = rows(
        "SELECT name, status, consecutive_failures FROM v_source_health"
        " WHERE status <> 'active' OR consecutive_failures > 0 ORDER BY name"
    )
    if trouble:
        names = ", ".join(f"{n} ({s}, {f} failure(s))" for n, s, f in trouble)
        health.append(f"sources needing attention: {names}")
        if any(s != "active" for _n, s, _f in trouble):
            problems.append("Some sources are degraded or blocked; see `scout status`.")
    else:
        health.append(
            "sources: all ok ("
            + str(one("SELECT count(*) FROM sources WHERE kind = 'ats'")[0])
            + " job boards and WorkBC)"
        )
    sus_open = one("SELECT count(*) FROM v_suspicious WHERE status = 'active'")[0]
    if sus_open:
        health.append(f"suspicious postings open in total: {sus_open} (v_suspicious)")

    _backup_health(logs, to, health, problems)
    _sync_health(logs, to, health, problems)
    _disk_health(logs, health, problems)
    _agent_health(logs, outbox, frm, to, health, problems, tasks)

    return Digest(
        covers_from=frm, covers_to=to, day=day, stamp=stamp, since=since, first=first,
        relevant_open=relevant_open, sections=sections, health=health, problems=problems,
        health_open=health_open, health_strong=sum(1 for r in at_health if r[12] == "strong"),
    )  # fmt: skip


# --------------------------------------------------------------------------- files


def shown(path: Path) -> str:
    """The path as it is on the box, not inside the container."""
    base, host = os.environ.get("SCOUT_DIGESTS_DIR"), os.environ.get("SCOUT_DIGESTS_DIR_HOST")
    if base and host:
        try:
            return str(Path(host) / path.relative_to(base))
        except ValueError:
            pass
    return str(path)


def _write(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.chmod(0o644)
    tmp.replace(path)


def write_files(d: Digest, folder: Path) -> Path:
    """Write <stamp>.txt/.html and latest.txt/.html; returns the .txt path."""
    if not folder.is_dir():
        raise DigestError(f"{shown(folder)} doesn't exist (box-setup §17 creates it)")
    text, page = d.text(), d.html()
    try:
        for name, content in (
            (f"{d.stamp}.txt", text), (f"{d.stamp}.html", page),
            ("latest.txt", text), ("latest.html", page),
        ):  # fmt: skip
            _write(folder / name, content)
    except OSError as e:
        raise DigestError(f"can't write to {shown(folder)}: {e.strerror or e}") from e
    return folder / f"{d.stamp}.txt"


def prune(folder: Path, today: datetime, keep_days: int = KEEP_DAYS) -> int:
    """Delete <stamp>.txt/.html older than keep_days; returns how many files."""
    removed = 0
    for f in folder.iterdir():
        if f.suffix not in (".txt", ".html") or not re.match(STAMP_RE, f.stem):
            continue
        try:
            when = datetime.strptime(f.stem[:10], "%Y-%m-%d").replace(tzinfo=UTC)
        except ValueError:
            continue
        if (today - when).days > keep_days:
            f.unlink(missing_ok=True)
            removed += 1
    return removed


# --------------------------------------------------------------------------- command


def run(
    dry_run: bool = False,
    out=print,
    logs_dir: Path | None = None,
    digests_dir: Path | None = None,
    outbox_dir: Path | None = None,
) -> int:
    try:
        reader = db.connect("reader")
    except db.DbError as e:
        out(f"ERROR: {e}")
        return 1
    with reader:
        d = gather(reader, logs_dir=logs_dir, outbox_dir=outbox_dir)

    if dry_run:
        out(d.text().rstrip("\n"))
        out("")
        out("(dry run: nothing written, nothing recorded)")
        return 0

    folder = digests_dir or Path(os.environ.get("SCOUT_DIGESTS_DIR", "/data/digests"))
    try:
        path = write_files(d, folder)
    except DigestError as e:
        out(f"ERROR: {e}")
        out("Nothing recorded: the next digest will cover this period too.")
        return 1
    pruned = prune(folder, d.covers_to)
    try:
        with db.connect("ingest") as conn:
            conn.execute(
                "INSERT INTO digests (covers_from, covers_to, title, file, new_relevant,"
                " new_possible, closed, suspicious, problems)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (d.covers_from, d.covers_to, d.title, path.name,
                 d.count(NEW) + d.health_strong,
                 d.count(POSSIBLE) + d.count(HEALTH_JOBS) - d.health_strong,
                 d.count(CLOSED), d.count(SUSPICIOUS), len(d.problems)),
            )  # fmt: skip
    except db.DbError as e:
        out(f"Written, but couldn't record it ({e}); the next digest will repeat this period.")
        return 1
    out(f"{d.title}")
    out(f"Written: {shown(path)} (and latest.txt / latest.html)")
    if pruned:
        out(f"Deleted {pruned} digest file(s) older than {KEEP_DAYS} days.")
    return 0
