"""Tests for `scout label` (Phase 4, task 4.2). Database tests run with SCOUT_TEST_DB=1 and are
rolled back. Postings are made up, from the synthetic WorkBC fixture."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from scout import config, db, label, store
from scout.pipeline import relevance
from scout.pipeline.record import build
from scout.sources import workbc

REPO = Path(__file__).resolve().parents[1]
CFG = config.load(REPO / "config" / "search.json")
TEMPLATE = json.loads(
    (Path(__file__).parent / "fixtures" / "workbc" / "page_mixed.json").read_text()
)["result"][0]


def job(n, title, city="Vancouver"):
    url = f"https://jobs.ashbyhq.com/northwind/00000000-0000-0000-0000-{n:012d}"
    return {**TEMPLATE, "JobId": f"cmlabel{n:04d}", "Title": title, "City": city,
            "ExternalSource": {"Source": [{"Source": "jobs.ashbyhq.com", "Url": url}]}}  # fmt: skip


JOBS = {
    "data scientist": [
        job(1, "Data Scientist"),  # strong
        job(2, "AI Platform Lead"),  # possible: a weaker role
        job(3, "Data Scientist (Okanagan)", city="Kelowna"),  # outside the area: never asked
        job(4, "Senior Data Scientist"),  # strong, then closed: removed
    ],
    "statistician": [job(5, "Payroll Coordinator")],  # the rules say no
}


def test_parse_answer():
    assert label.parse_answer("n  hardware, not data ") == ("no", "hardware, not data")
    assert label.parse_answer("Y") == ("yes", None)
    assert label.parse_answer("m x" + "y" * 600)[1] == "x" + "y" * (label.NOTE_MAX - 1)
    assert label.parse_answer("q") == ("q", None)
    assert label.parse_answer("  ") == ("", None)


needs_db = pytest.mark.skipif(
    os.environ.get("SCOUT_TEST_DB") != "1", reason="set SCOUT_TEST_DB=1 to run database tests"
)


@pytest.fixture
def conn():
    db.migrate(out=lambda _line: None)
    with db.connect("ingest", autocommit=True) as c, c.transaction(force_rollback=True):

        def post(url, body):
            found = JOBS.get(body["Keyword"], [])
            return json.dumps({"result": found, "count": len(found)}).encode()

        result = workbc.sweep(list(JOBS), page_size=50, max_pages=1, delay=0.5, post=post,
                              sleep=lambda s: None)  # fmt: skip
        records = [build(j, result.matched_terms[i], CFG) for i, j in result.jobs.items()]
        store.save_sweep(c, result, records, CFG, all_terms=False)
        c.execute("UPDATE postings SET status = 'removed' WHERE title = 'Senior Data Scientist'")
        c.execute(
            "UPDATE postings SET description = 'Build models in Python.'"
            " WHERE title = 'AI Platform Lead'"
        )
        yield c


def answers(*items):
    it = iter(items)

    def ask(_prompt):
        try:
            return next(it)
        except StopIteration:
            raise EOFError from None

    return ask


def labels(conn):
    rows = conn.execute(
        "SELECT p.title, l.label, l.note FROM labels l JOIN postings p ON p.id = l.posting_id"
        " ORDER BY p.title"
    ).fetchall()
    return [tuple(r) for r in rows]


@needs_db
def test_queue_order_and_labels(conn):
    lines: list[str] = []
    done = label.label(conn, CFG, ask=answers("y", "n not a data role", "m"), out=lines.append)
    text = "\n".join(lines)
    assert "4 posting(s) to label" in text  # Kelowna is never asked
    order = [line.split("  ", 1)[1].strip() for line in lines if line.startswith("  ") and
             lines[lines.index(line) - 1].startswith("[")]  # fmt: skip
    assert order == ["Data Scientist", "AI Platform Lead", "Payroll Coordinator",
                     "Senior Data Scientist"]  # fmt: skip
    assert "[3/4] no" in text and "[4/4] removed" in text
    assert "Build models in Python." in text  # the description, when there is one
    assert done == {"yes": 1, "no": 1, "maybe": 1}
    assert labels(conn) == [
        ("AI Platform Lead", "no", "not a data role"),
        ("Data Scientist", "yes", None),
        ("Payroll Coordinator", "maybe", None),
    ]
    # The next sitting only offers what's left.
    lines.clear()
    label.label(conn, CFG, ask=answers("q"), out=lines.append)
    assert "1 posting(s) to label" in lines[0]


@needs_db
def test_skip_undo_and_bad_input(conn):
    lines: list[str] = []
    label.label(conn, CFG, ask=answers("s", "x", "y", "u", "n", "q"), out=lines.append)
    text = "\n".join(lines)
    assert "type y, m or n" in text and "undone: #" in text
    # Skipped the first; labelled the second yes, undid it, then labelled it no.
    assert labels(conn) == [("AI Platform Lead", "no", None)]


@needs_db
def test_stats(conn):
    label.label(conn, CFG, ask=answers("y", "n"), out=lambda _l: None)
    lines: list[str] = []
    table = label.stats(conn, CFG, out=lines.append)
    assert table["strong"] == {"yes": 1}
    assert table["possible"] == {"no": 1}
    assert table["no"] == {"unlabelled": 1} and table["removed"] == {"unlabelled": 1}
    assert "labelled: 2" in "\n".join(lines)


@needs_db
def test_limit(conn):
    lines: list[str] = []
    label.label(conn, CFG, ask=answers("y", "y"), out=lines.append, limit=1)
    assert "1 posting(s) to label" in lines[0]
    assert len(labels(conn)) == 1


@needs_db
def test_a_label_covers_every_copy_of_the_same_job(conn):
    # WorkBC and the employer's job board often save the same job twice (one dup group).
    ids = dict(conn.execute("SELECT title, id FROM postings").fetchall())
    conn.execute(
        "UPDATE postings SET dup_group_id = %s WHERE id IN (%s, %s)",
        (ids["Data Scientist"], ids["Data Scientist"], ids["AI Platform Lead"]),
    )
    lines: list[str] = []
    label.label(conn, CFG, ask=answers("y", "q"), out=lines.append)
    text = "\n".join(lines)
    assert f"also for the same job: #{ids['AI Platform Lead']}" in text
    assert labels(conn) == [
        ("AI Platform Lead", "yes", f"same job as #{ids['Data Scientist']}"),
        ("Data Scientist", "yes", None),
    ]
    # The copy isn't asked again, now or next time; stats count jobs, not copies.
    assert "[2/4]" not in text and "[3/4] no" in text  # the copy (2nd) is passed over
    out: list[str] = []
    table = label.stats(conn, CFG, out=out.append)
    assert table["strong"]["yes"] == 1 and "yes" not in table.get("possible", {})
    assert "labelled: 1; plus 1 copies" in "\n".join(out)
    lines.clear()
    label.label(conn, CFG, ask=answers("q"), out=lines.append)
    assert "2 posting(s) to label" in lines[0]


@needs_db
def test_undo_removes_the_copies_too(conn):
    ids = dict(conn.execute("SELECT title, id FROM postings").fetchall())
    conn.execute(
        "UPDATE postings SET dup_group_id = %s WHERE id IN (%s, %s)",
        (ids["Data Scientist"], ids["Data Scientist"], ids["AI Platform Lead"]),
    )
    lines: list[str] = []
    label.label(conn, CFG, ask=answers("y", "u", "q"), out=lines.append)
    assert "(and 1 copy)" in "\n".join(lines)
    assert labels(conn) == []


@needs_db
def test_one_group_only(conn):
    assert [r["title"] for r in label.queue(conn, CFG, "no")] == ["Payroll Coordinator"]
    assert [r["title"] for r in label.queue(conn, CFG, "removed")] == ["Senior Data Scientist"]
    assert len(label.queue(conn, CFG)) == 4
    lines: list[str] = []
    label.label(conn, CFG, ask=answers("y"), out=lines.append, group="no")
    assert "1 posting(s) to label" in lines[0]
    assert labels(conn) == [("Payroll Coordinator", "yes", None)]
    with pytest.raises(ValueError):
        label.queue(conn, CFG, "nonsense")


@needs_db
def test_record_and_undo_for_the_phone_page(conn):
    ids = dict(conn.execute("SELECT title, id FROM postings").fetchall())
    conn.execute(
        "UPDATE postings SET dup_group_id = %s WHERE id IN (%s, %s)",
        (ids["Data Scientist"], ids["Data Scientist"], ids["AI Platform Lead"]),
    )
    first = label.queue(conn, CFG)[0]
    assert first["title"] == "Data Scientist"
    copies = label.record(conn, first, "no", "  sales, not data  ")
    assert copies == [ids["AI Platform Lead"]]
    assert labels(conn)[1] == ("Data Scientist", "no", "sales, not data")
    # Both copies are out of the queue; a second answer replaces the first.
    assert [r["title"] for r in label.queue(conn, CFG)] == ["Payroll Coordinator",
                                                           "Senior Data Scientist"]  # fmt: skip
    label.record(conn, first, "yes", "")
    assert labels(conn)[1] == ("Data Scientist", "yes", None)
    label.undo(conn, [first["id"], *copies])
    assert labels(conn) == []
    with pytest.raises(ValueError):
        label.record(conn, first, "y")


@needs_db
def test_a_saved_sweep_gets_relevance(conn):
    rows = dict(conn.execute("SELECT title, relevance FROM postings").fetchall())
    assert rows["Data Scientist"] == "strong"
    assert rows["AI Platform Lead"] == "possible"  # a weaker role
    assert rows["Payroll Coordinator"] == "no"
    reasons = conn.execute(
        "SELECT relevance_reasons FROM postings WHERE title = 'Data Scientist'"
    ).fetchone()[0]
    assert reasons == ["role: data scientist"]
    # The fixture gave AI Platform Lead a description after the save: one change, its reasons.
    counts, changed = relevance.rescore(conn)
    assert changed == 1 and sum(counts.values()) == 5
    assert relevance.rescore(conn)[1] == 0  # then nothing left to write


@needs_db
def test_report_scores_the_rules_against_the_labels(conn):
    label.label(conn, CFG, ask=answers("n made-up reason", "y", "y", "y"), out=lambda _l: None)
    lines: list[str] = []
    res = label.report(conn, CFG, out=lines.append)
    text = "\n".join(lines)
    # Strong: Data Scientist (no), Senior Data Scientist (yes). Yes: AI Platform Lead
    # (possible), Payroll Coordinator (no), Senior Data Scientist (strong).
    assert res["strong"] == 2 and res["yes"] == 3
    assert "precision: 50% of strong are yes (maybe = half; n=2): NOT met (target 90%)" in text
    assert "coverage:  67% of yes are strong or possible (n=3): NOT met (target 90%)" in text
    assert "== You said yes, the rules say no (1)" in text
    assert "== Strong, but you said no (1)" in text and "[your note: made-up reason]" in text
    assert "== You said yes, the rules say possible (1)" in text
    # Term yields: Kelowna is outside the area; configured explore terms found nothing here.
    assert any(line.split()[:6] == ["data", "scientist", "3", "3", "2", "2"] for line in lines)
    dead = next(line for line in lines if "explore terms with no yes so far" in line)
    assert "analytics" in dead and "data scientist" not in dead
    # A rules file edit shows at once, without writing anything.
    strict = relevance.parse(
        {
            **json.loads((REPO / "config" / "relevance.json").read_text()),
            "no": ["senior"],
        }  # fmt: skip
    )
    res = label.report(conn, CFG, strict, out=lambda _l: None)
    assert (res["strong"], res["precision"]) == (1, 0)
