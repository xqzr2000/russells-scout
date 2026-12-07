"""`scout label`: you mark postings yes / maybe / no (Phase 4, task 4.2).

Your labels are the measure for the relevance rules (docs/phase4-plan.md §3, §6). They stay in
the database on the box, in `labels`, one current label per posting.

Postings come in a fixed order, newest first within each group, and only those not labelled
yet:

  1 strong     active, Metro Vancouver or remote, a term as a whole phrase in the title
  2 possible   active, in the area, found by a main term but only a loose title match
  3 explore    active, in the area, found only by explore terms
  4 removed    closed in the last 30 days, in the area (did Scout miss judging these?)

At each posting, type y, m or n (optionally followed by a note: `n hardware, not data`),
s to skip it for now, u to undo the last label, or q to stop. Labelling can be spread over
several sittings; `--stats` shows how far you are. `--group explore` offers one group only.

The same queue, save and undo are behind the phone page too (`notebooks/label_app.py`, a
marimo app the box serves on the home network: `ops/label-app.sh start`).

The same job is often saved twice: from WorkBC, and again from the employer's job board.
Those share a `dup_group_id`, and a label is copied to the other postings of its group
(note "same job as #id"), so each job is asked once. Undo removes the copies too.
"""

from __future__ import annotations

import textwrap
from collections import Counter
from collections.abc import Callable

from scout import config, db

GROUPS = {1: "strong", 2: "possible", 3: "explore", 4: "removed"}
ANSWERS = {"y": "yes", "m": "maybe", "n": "no"}
REMOVED_DAYS = 30
NOTE_MAX = 500
COPY_NOTE = "same job as #"

_GROUP_SQL = f"""
CASE
  WHEN p.area NOT IN ('metro', 'remote') THEN NULL
  WHEN p.status = 'active' AND p.match_quality = 'exact' THEN 1
  WHEN p.status = 'active' AND (cardinality(p.matched_terms) = 0
                                OR NOT p.matched_terms <@ %(explore)s::text[]) THEN 2
  WHEN p.status = 'active' THEN 3
  WHEN p.status = 'removed' AND p.last_seen_at > now() - interval '{REMOVED_DAYS} days' THEN 4
END
"""

QUEUE_SQL = f"""
SELECT * FROM (
  SELECT p.id, {_GROUP_SQL} AS grp, p.title, COALESCE(e.name, p.employer_name) AS employer,
         p.city, p.area, p.workplace, p.matched_terms, p.jump_url, p.description,
         p.trust_score, p.found_via, p.first_seen_at, p.dup_group_id
  FROM postings p
  LEFT JOIN employers e ON e.id = p.employer_id
  LEFT JOIN labels l ON l.posting_id = p.id
  WHERE l.posting_id IS NULL
) q
WHERE grp IS NOT NULL AND (%(grp)s::int IS NULL OR grp = %(grp)s::int)
ORDER BY grp, first_seen_at DESC, id DESC
"""

STATS_SQL = f"""
SELECT {_GROUP_SQL} AS grp, l.label, coalesce(l.note LIKE '{COPY_NOTE}%%', false) AS copy
FROM postings p
LEFT JOIN labels l ON l.posting_id = p.id
"""

COPY_SQL = """
INSERT INTO labels (posting_id, label, note)
SELECT p.id, %(label)s, %(note)s FROM postings p
WHERE p.dup_group_id = %(group)s AND p.id <> %(id)s
ON CONFLICT (posting_id) DO NOTHING
RETURNING posting_id
"""


COLUMNS = (
    "id", "grp", "title", "employer", "city", "area", "workplace", "matched_terms",
    "jump_url", "description", "trust_score", "found_via", "first_seen_at", "dup_group_id",
)  # fmt: skip


def group_number(name: str | None) -> int | None:
    """'explore' -> 3; None (every group, in order) -> None."""
    if name is None:
        return None
    for n, g in GROUPS.items():
        if g == name:
            return n
    raise ValueError(f"unknown group {name!r}; expected one of {', '.join(GROUPS.values())}")


def queue(conn, cfg: config.SearchConfig, group: str | None = None) -> list[dict]:
    """The postings still to label, in the fixed order (one group, if given)."""
    rows = conn.execute(
        QUEUE_SQL, {"explore": list(cfg.explore_terms), "grp": group_number(group)}
    ).fetchall()
    return [dict(zip(COLUMNS, r, strict=True)) for r in rows]


def record(conn, row: dict, answer: str, note: str | None = None) -> list[int]:
    """Save one label (replacing an earlier one) and copy it to the rest of the job's dup
    group. Returns the ids of the copies made."""
    if answer not in ANSWERS.values():
        raise ValueError(f"label must be yes, maybe or no, not {answer!r}")
    note = (note or "").strip()[:NOTE_MAX] or None
    conn.execute(
        "INSERT INTO labels (posting_id, label, note) VALUES (%s, %s, %s)"
        " ON CONFLICT (posting_id) DO UPDATE"
        " SET label = EXCLUDED.label, note = EXCLUDED.note, labelled_at = now()",
        (row["id"], answer, note),
    )
    if row["dup_group_id"] is None:
        return []
    cur = conn.execute(
        COPY_SQL,
        {"label": answer, "note": f"{COPY_NOTE}{row['id']}", "group": row["dup_group_id"],
         "id": row["id"]},
    )  # fmt: skip
    return [r[0] for r in cur]


def undo(conn, ids: list[int]) -> None:
    """Remove labels: a posting's own and the copies `record` made for it."""
    conn.execute("DELETE FROM labels WHERE posting_id = ANY(%s)", (list(ids),))


def _show(row: dict, n: int, total: int, out) -> None:
    out("")
    out(f"[{n}/{total}] {GROUPS[row['grp']]}  #{row['id']}")
    out(f"  {row['title']}")
    out(f"  {row['employer'] or '(no employer)'} | {row['city'] or '-'} | {row['area']}"
        f" | {row['workplace']}")  # fmt: skip
    found = ", ".join(row["matched_terms"] or []) or "-"
    out(f"  found by: {found} ({row['found_via']}) | trust {row['trust_score'] or 0:+d}")
    if row["jump_url"]:
        out(f"  {row['jump_url']}")
    if row["description"]:
        text = " ".join(row["description"].split())[:400]
        for line in textwrap.wrap(text, 92):
            out(f"    {line}")


def parse_answer(text: str) -> tuple[str, str | None]:
    """'n hardware, not data' -> ('no', 'hardware, not data'); also 's', 'u', 'q'."""
    text = text.strip()
    if not text:
        return "", None
    key, _, note = text.partition(" ")
    key = key.casefold()
    if key in ANSWERS:
        return ANSWERS[key], (note.strip()[:NOTE_MAX] or None)
    return key, None


def label(
    conn,
    cfg: config.SearchConfig,
    *,
    ask: Callable[[str], str] = input,
    out=print,
    limit: int | None = None,
    group: str | None = None,
) -> Counter:
    """The interactive loop. Returns what was recorded this sitting."""
    todo = queue(conn, cfg, group)
    if limit:
        todo = todo[:limit]
    done: Counter = Counter()
    history: list[tuple[int, list[int]]] = []  # queue index, copies made
    labelled: set[int] = set()  # this sitting, copies included
    out(f"{len(todo)} posting(s) to label. y / m / n [note], s skip, u undo, q quit.")
    i = 0
    while i < len(todo):
        row = todo[i]
        if row["id"] in labelled:  # a copy of a job labelled earlier in this sitting
            i += 1
            continue
        _show(row, i + 1, len(todo), out)
        try:
            answer, note = parse_answer(ask("  > "))
        except EOFError:
            break
        if answer == "q":
            break
        if answer == "s":
            i += 1
            continue
        if answer == "u":
            if not history:
                out("  nothing to undo")
                continue
            last, copies = history.pop()
            ids = [todo[last]["id"], *copies]
            undo(conn, ids)
            labelled.difference_update(ids)
            out(f"  undone: #{todo[last]['id']}" + (f" (and {len(copies)} copy)" if copies else ""))
            i = last
            continue
        if answer not in ANSWERS.values():
            out("  type y, m or n (a note may follow), s, u or q")
            continue
        copies = record(conn, row, answer, note)
        if copies:
            out(f"  also for the same job: {', '.join(f'#{c}' for c in copies)}")
        done[answer] += 1
        labelled.update([row["id"], *copies])
        history.append((i, copies))
        i += 1
    out("")
    out("this sitting: " + (", ".join(f"{k} {v}" for k, v in done.items()) or "nothing"))
    return done


def stats(conn, cfg: config.SearchConfig, out=print) -> dict:
    rows = conn.execute(STATS_SQL, {"explore": list(cfg.explore_terms)}).fetchall()
    table: dict[str, Counter] = {}
    copies = 0
    for grp, lab, copy in rows:
        if grp is None:
            continue
        if copy:
            copies += 1
            continue
        table.setdefault(GROUPS[grp], Counter())[lab or "unlabelled"] += 1
    out(f"  {'group':10} {'yes':>5} {'maybe':>6} {'no':>5} {'to do':>6}")
    total = Counter()
    for name in GROUPS.values():
        c = table.get(name, Counter())
        total.update(c)
        out(f"  {name:10} {c['yes']:>5} {c['maybe']:>6} {c['no']:>5} {c['unlabelled']:>6}")
    labelled = total["yes"] + total["maybe"] + total["no"]
    extra = f"; plus {copies} copies of the same jobs" if copies else ""
    out(f"  labelled: {labelled} (target 150, at least 30 from explore){extra}")
    return table


def run(show_stats: bool = False, limit: int | None = None, group: str | None = None) -> int:
    try:
        cfg = config.load()
        conn = db.connect("ingest", autocommit=True)
    except (config.ConfigError, db.DbError) as e:
        print(f"ERROR: {e}")
        return 1
    with conn:
        if show_stats:
            stats(conn, cfg)
        else:
            label(conn, cfg, limit=limit, group=group)
            stats(conn, cfg)
    return 0
