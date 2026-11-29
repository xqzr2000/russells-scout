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
several sittings; `--stats` shows how far you are.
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
         p.trust_score, p.found_via, p.first_seen_at
  FROM postings p
  LEFT JOIN employers e ON e.id = p.employer_id
  LEFT JOIN labels l ON l.posting_id = p.id
  WHERE l.posting_id IS NULL
) q
WHERE grp IS NOT NULL
ORDER BY grp, first_seen_at DESC, id DESC
"""

STATS_SQL = f"""
SELECT {_GROUP_SQL} AS grp, l.label
FROM postings p
LEFT JOIN labels l ON l.posting_id = p.id
"""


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
) -> Counter:
    """The interactive loop. Returns what was recorded this sitting."""
    rows = conn.execute(QUEUE_SQL, {"explore": list(cfg.explore_terms)}).fetchall()
    cols = [
        "id", "grp", "title", "employer", "city", "area", "workplace", "matched_terms",
        "jump_url", "description", "trust_score", "found_via", "first_seen_at",
    ]  # fmt: skip
    queue = [dict(zip(cols, r, strict=True)) for r in rows]
    if limit:
        queue = queue[:limit]
    done: Counter = Counter()
    history: list[int] = []
    out(f"{len(queue)} posting(s) to label. y / m / n [note], s skip, u undo, q quit.")
    i = 0
    while i < len(queue):
        row = queue[i]
        _show(row, i + 1, len(queue), out)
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
            last = history.pop()
            conn.execute("DELETE FROM labels WHERE posting_id = %s", (queue[last]["id"],))
            out(f"  undone: #{queue[last]['id']}")
            i = last
            continue
        if answer not in ANSWERS.values():
            out("  type y, m or n (a note may follow), s, u or q")
            continue
        conn.execute(
            "INSERT INTO labels (posting_id, label, note) VALUES (%s, %s, %s)"
            " ON CONFLICT (posting_id) DO UPDATE"
            " SET label = EXCLUDED.label, note = EXCLUDED.note, labelled_at = now()",
            (row["id"], answer, note),
        )
        done[answer] += 1
        history.append(i)
        i += 1
    out("")
    out("this sitting: " + (", ".join(f"{k} {v}" for k, v in done.items()) or "nothing"))
    return done


def stats(conn, cfg: config.SearchConfig, out=print) -> dict:
    rows = conn.execute(STATS_SQL, {"explore": list(cfg.explore_terms)}).fetchall()
    table: dict[str, Counter] = {}
    for grp, lab in rows:
        if grp is None:
            continue
        table.setdefault(GROUPS[grp], Counter())[lab or "unlabelled"] += 1
    out(f"  {'group':10} {'yes':>5} {'maybe':>6} {'no':>5} {'to do':>6}")
    total = Counter()
    for name in GROUPS.values():
        c = table.get(name, Counter())
        total.update(c)
        out(f"  {name:10} {c['yes']:>5} {c['maybe']:>6} {c['no']:>5} {c['unlabelled']:>6}")
    labelled = total["yes"] + total["maybe"] + total["no"]
    out(f"  labelled: {labelled} (target 150, at least 30 from explore)")
    return table


def run(show_stats: bool = False, limit: int | None = None) -> int:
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
            label(conn, cfg, limit=limit)
            stats(conn, cfg)
    return 0
