"""Tests for job-board enrichment (task 1.8). Database tests run with SCOUT_TEST_DB=1 and are
rolled back. Boards are the synthetic ones in tests/fixtures/ats/."""

from __future__ import annotations

import json
import os
from dataclasses import replace
from pathlib import Path

import pytest

from scout import config, db, enrich, store
from scout.pipeline import classify
from scout.pipeline.record import build
from scout.sources import ats, workbc
from scout.sources.ats import BoardPosting
from scout.sources.workbc import HttpError

REPO = Path(__file__).resolve().parents[1]
CFG = config.load(REPO / "config" / "search.json")
FIX = Path(__file__).parent / "fixtures" / "ats"

ASHBY_URL = ats.ASHBY.format(board="northwind")
GH_URL = ats.GREENHOUSE.format(board="contoso")
LEVER_URL = ats.LEVER.format(board="fabrikam")
LEVER_EU_URL = ats.LEVER_EU.format(board="fabrikam")
ASANA_URL = ats.GREENHOUSE.format(board="asana")
ASANA_JOB_URL = ats.GREENHOUSE_JOB.format(board="asana", job_id="8275149")
ASANA_BOARD = json.dumps(
    {"jobs": [{"id": 8275149, "title": "Data Scientist", "absolute_url": "https://x",
               "location": {"name": "Vancouver"}, "content": "&lt;p&gt;Hi&lt;/p&gt;"}]}
).encode()  # fmt: skip


def boards(**overrides):
    base = {
        ASHBY_URL: (FIX / "ashby_northwind.json").read_bytes(),
        GH_URL: (FIX / "greenhouse_contoso.json").read_bytes(),
        LEVER_EU_URL: (FIX / "lever_fabrikam.json").read_bytes(),  # global host: 404
        ASANA_URL: ASANA_BOARD,
        ASANA_JOB_URL: json.dumps({"id": 8275149, "title": "Data Scientist"}).encode(),
    }
    base.update(overrides)

    def get(url):
        body = base.get(url)
        if body is None:
            raise HttpError(404)
        if isinstance(body, Exception):
            raise body
        return body

    return get


def wjob(n, title, employer, url, city="Vancouver"):
    return {"JobId": f"w{n}", "Title": title, "City": city, "EmployerName": employer,
            "ExternalSource": {"Source": [{"Source": "x", "Url": url}]}}  # fmt: skip


WORKBC = [
    wjob(1, "Senior Data Scientist", "Northwind",
         "https://jobs.ashbyhq.com/northwind/11111111-2222-3333-4444-555555555555"),
    wjob(2, "Sr. Data Scientist, Pricing", "Contoso",
         "https://job-boards.greenhouse.io/contoso/jobs/8525610002"),
    wjob(3, "Data Engineer", "Fabrikam",
         "https://jobs.lever.co/fabrikam/abcdef12-3456-7890-abcd-ef1234567890"),
    wjob(4, "Data Scientist", "Asana", "https://www.asana.com/jobs/apply/8275149?gh_jid=8275149"),
]  # fmt: skip


# --------------------------------------------------------------------------- unit


@pytest.mark.parametrize(
    ("location", "city", "country", "workplace", "area"),
    [
        ("Vancouver, BC", "Vancouver", "Canada", "hybrid", "metro"),
        ("Burnaby, BC", "Burnaby", "CA", "onsite", "metro"),
        ("Remote (Canada)", "Remote", "Canada", "remote", "remote"),
        ("Remote - Canada", "Remote", None, "remote", "remote"),
        ("Remote", "Remote", None, "remote", "remote"),
        ("Remote (US)", "Remote", "United States", "remote", "outside"),
        ("Remote - EMEA", "Remote", None, "remote", "outside"),
        ("Remote", "Remote", "US", "remote", "outside"),
        ("Seattle, WA", "Seattle", "United States", "onsite", "outside"),
        ("Toronto, Ontario, Canada", "Toronto", None, "unknown", "outside"),
        ("Ontario", "Ontario", None, "remote", "remote"),
        ("Remote - Anywhere", "Remote", None, "remote", "remote"),
        # seen live 2026-10-31: remote abroad must not pass
        (
            "Pakistan - Remote; Remote - Islamabad; Remote - Lahore",
            "Pakistan",
            None,
            "remote",
            "outside",
        ),
        ("Remote - Sweden", "Remote", None, "remote", "outside"),
    ],
)
def test_ats_area(location, city, country, workplace, area):
    bp = BoardPosting("ashby", "b", "1", "Data Scientist", None, location, city, country, workplace)
    assert enrich.ats_area(bp, CFG.area.metro) == area


def test_term_hits_like_workbc_search():
    assert classify.term_hits("Engineer, Data Platform", CFG.terms) == ("data engineer",)
    assert classify.term_hits("Office Manager", CFG.terms) == ()
    assert classify.term_hits("Senior Machine Learning Engineer", CFG.terms) == (
        "machine learning",
    )
    assert classify.term_hits("AI Engineer", CFG.terms) == ("AI engineer",)
    assert classify.term_hits("Data Scientists", CFG.terms) == ("data scientist",)


@pytest.mark.parametrize(
    "title",
    [  # seen live 2026-10-31: "AI" alone is not "artificial intelligence" when finding jobs
        "Senior Product Manager, AI Operations",
        "AI Automation Co-op (Spring 2027)",
        "Senior Pre-Sales Solutions Architect – AI Agent & Workload Security",
        "Manager, Engineering - AI/BI",
        "Continuous Improvement & AI Intelligence Automation Lead",
    ],
)
def test_term_hits_ai_alone_finds_nothing(title):
    assert classify.term_hits(title, (*CFG.terms, "artificial intelligence")) == ()


# --------------------------------------------------------------------------- database

needs_db = pytest.mark.skipif(
    os.environ.get("SCOUT_TEST_DB") != "1", reason="set SCOUT_TEST_DB=1 to run database tests"
)


@pytest.fixture
def conn():
    db.migrate(out=lambda _line: None)
    with db.connect("ingest", autocommit=True) as c, c.transaction(force_rollback=True):
        yield c


def sweep_save(conn, jobs=WORKBC):
    def post(url, body):
        if body["Keyword"] == "data scientist":
            return json.dumps({"result": jobs, "count": len(jobs)}).encode()
        return json.dumps({"result": [], "count": 0}).encode()

    result = workbc.sweep(["data scientist", "data engineer"], page_size=50, max_pages=2,
                          delay=0.5, post=post, sleep=lambda s: None)  # fmt: skip
    records = [build(j, result.matched_terms[i], CFG) for i, j in result.jobs.items()]
    return store.save_sweep(conn, result, records, CFG, all_terms=False)


def run(conn, get=None, **kw):
    return enrich.enrich(conn, CFG, get=get or boards(), sleep=lambda s: None, **kw)


def one(conn, sql, *params):
    return conn.execute(sql, params).fetchone()


def test_report_shows_skipped_items(capsys):
    stats = enrich.EnrichStats(
        boards=[enrich.BoardStats("workday", "fabrikam/Careers", on_board=1, skipped=2)]
    )
    enrich.report(stats)
    line = next(
        line for line in capsys.readouterr().out.splitlines()
        if "workday:fabrikam/Careers" in line
    )  # fmt: skip
    assert line.split()[:4] == ["workday:fabrikam/Careers", "ok", "1", "2"]


@needs_db
def test_enrichment_matches_adds_and_discovers(conn):
    sweep_save(conn)
    s = run(conn)

    assert s.discovered == [("Asana", "asana")]
    by_board = {f"{b.ats}:{b.board}": b for b in s.boards}
    assert set(by_board) == {"ashby:northwind", "greenhouse:contoso", "lever:fabrikam",
                             "greenhouse:asana"}  # fmt: skip
    assert all(b.outcome == "ok" for b in s.boards)

    # WorkBC postings got the board's details
    row = one(conn, "SELECT description, pay_min, pay_period, ats_workplace, enriched_at IS NOT NULL"
                    " FROM postings WHERE workbc_job_id = 'w1'")  # fmt: skip
    assert row == ("Build risk models. Python and SQL.", 140000, "year", "hybrid", True)
    assert one(conn, "SELECT workplace FROM v_new_relevant_7d WHERE title = 'Senior Data Scientist'"
               ) == ("hybrid",)  # fmt: skip
    assert one(conn, "SELECT ats_board, enriched_at IS NOT NULL FROM postings"
                     " WHERE workbc_job_id = 'w4'") == ("asana", True)  # fmt: skip
    assert one(conn, "SELECT ats, ats_board FROM employers WHERE name_norm = 'asana'") \
        == ("greenhouse", "asana")  # fmt: skip

    # board-only postings that match a term, in Metro Vancouver or remote in Canada
    added = {
        r[0]: r[1:]
        for r in conn.execute(
            "SELECT title, area, ats, match_quality, workbc_job_id FROM postings"
            " WHERE found_via = 'ats'"
        )
    }
    assert added == {
        "Machine Learning Engineer": ("remote", "ashby", "exact", None),
        "Data Analyst": ("remote", "greenhouse", "exact", None),
        "Quantitative Analyst": ("metro", "lever", "exact", None),
    }
    assert sum(b.new for b in s.boards) == 3
    assert sum(b.matched for b in s.boards) == 4


@needs_db
def test_rerun_and_sweep_keep_everything_stable(conn):
    sweep_save(conn)
    run(conn)
    events = one(conn, "SELECT count(*) FROM posting_events")[0]
    s = run(conn)
    assert s.discovered == []  # board already known: no probing
    assert sum(b.new for b in s.boards) == 0 and sum(b.seen_again for b in s.boards) == 3
    assert one(conn, "SELECT count(*) FROM posting_events")[0] == events
    sweep_save(conn)  # the WorkBC link names no board: the discovered one must stay
    assert one(conn, "SELECT ats_board FROM postings WHERE workbc_job_id = 'w4'") == ("asana",)


def test_report_notes_detail_pages_that_didnt_load(capsys):
    stats = enrich.EnrichStats(boards=[
        enrich.BoardStats("workday", "remitly/Careers", on_board=21, details_failed=6),
        enrich.BoardStats("workday", "acme/Jobs", "transient", "HTTP 429", details_failed=1),
    ])  # fmt: skip
    enrich.report(stats)
    out = capsys.readouterr().out
    assert "6 detail page(s) didn't load" in out
    assert "HTTP 429; 1 detail page(s) didn't load" in out


@needs_db
def test_details_that_dont_load_keep_what_was_saved(conn, monkeypatch):
    # 2026-11-19: a throttled Workday detail page leaves description and workplace empty;
    # the next run must not wipe what an earlier run saved.
    sweep_save(conn)
    run(conn)
    before = one(conn, "SELECT description, ats_workplace, location_text FROM postings"
                       " WHERE workbc_job_id = 'w1'")  # fmt: skip
    board_only = "SELECT description, workplace FROM postings WHERE found_via = 'ats'" \
        " AND description IS NOT NULL ORDER BY id LIMIT 1"  # fmt: skip
    saved = one(conn, board_only)
    assert before[0] and saved and saved[0]

    real = ats.fetch_board

    def no_details(*a, **kw):
        res = real(*a, **kw)
        res.postings = [
            replace(p, description=None, workplace="unknown", location=None) for p in res.postings
        ]
        return res

    monkeypatch.setattr(ats, "fetch_board", no_details)
    run(conn)
    after = one(conn, "SELECT description, ats_workplace, location_text FROM postings"
                      " WHERE workbc_job_id = 'w1'")  # fmt: skip
    assert after == before
    assert one(conn, board_only) == saved


@needs_db
def test_failing_board_does_not_stop_the_others(conn):
    sweep_save(conn)
    s = run(conn, get=boards(**{ASHBY_URL: HttpError(503)}))
    by_board = {f"{b.ats}:{b.board}": b for b in s.boards}
    assert by_board["ashby:northwind"].outcome == "transient"
    assert by_board["greenhouse:contoso"].matched == 1
    assert one(conn, "SELECT description FROM postings WHERE workbc_job_id = 'w1'") == (None,)
    assert one(conn, "SELECT ok, terms_failed FROM scout_runs WHERE kind = 'enrich'") == (False, 1)
    assert one(
        conn,
        "SELECT r.outcome FROM run_source_results r JOIN sources s ON s.id = r.source_id"
        " WHERE s.name = 'ashby:northwind'",
    ) == ("transient",)


@needs_db
def test_board_postings_removed_after_three_misses(conn, monkeypatch):
    monkeypatch.setattr(store, "UNSEEN_BEFORE_REMOVED", "0 seconds")  # the clock stands still here
    sweep_save(conn)
    run(conn)
    ashby = json.loads((FIX / "ashby_northwind.json").read_text())
    ashby["jobs"] = [j for j in ashby["jobs"] if j["title"] != "Machine Learning Engineer"]
    gone = boards(**{ASHBY_URL: json.dumps(ashby).encode()})
    for _ in range(2):
        run(conn, get=gone)
    assert one(conn, "SELECT status, missed_runs FROM postings"
                     " WHERE title = 'Machine Learning Engineer'") == ("active", 2)  # fmt: skip
    s = run(conn, get=gone)
    assert sum(b.removed for b in s.boards) == 1
    assert one(conn, "SELECT status FROM postings WHERE title = 'Machine Learning Engineer'") \
        == ("removed",)  # fmt: skip
    # a failing board marks nothing
    run(conn, get=boards(**{GH_URL: HttpError(500)}))
    assert one(conn, "SELECT missed_runs FROM postings WHERE title = 'Data Analyst'") == (0,)


@needs_db
def test_dry_run_writes_nothing(conn):
    sweep_save(conn)
    before = one(conn, "SELECT (SELECT count(*) FROM postings), (SELECT count(*) FROM scout_runs),"
                       " (SELECT count(*) FROM postings WHERE enriched_at IS NOT NULL)")  # fmt: skip
    s = run(conn, dry_run=True)
    after = one(conn, "SELECT (SELECT count(*) FROM postings), (SELECT count(*) FROM scout_runs),"
                      " (SELECT count(*) FROM postings WHERE enriched_at IS NOT NULL)")  # fmt: skip
    assert before == after
    assert s.discovered == [("Asana", "asana")]
    assert len([c for b in s.boards for c in b.candidates]) == 3
    assert one(conn, "SELECT ats_board FROM postings WHERE workbc_job_id = 'w4'") == (None,)


@needs_db
def test_enrichment_passes_workday_host(conn, monkeypatch):
    """The board is tenant/site; the host comes from the WorkBC posting's link."""
    jobs = WORKBC + [
        wjob(5, "Data Scientist", "Fabrikam",
             "https://fabrikam.wd3.myworkdayjobs.com/Careers/job/Vancouver-BC/Data-Scientist_R123")
    ]  # fmt: skip
    sweep_save(conn, jobs)
    calls = []

    def fake_fetch_board(ats_name, board, **kw):
        calls.append((ats_name, board, kw))
        return ats.BoardResult(ats_name, board)

    monkeypatch.setattr(ats, "fetch_board", fake_fetch_board)
    run(conn)
    workday = [c for c in calls if c[0] == "workday"]
    assert len(workday) == 1
    _, board, kw = workday[0]
    assert board == "fabrikam/Careers"
    assert kw["host"] == "fabrikam.wd3.myworkdayjobs.com"
    assert kw["keep_ids"] == {"R123"}
    assert kw["terms"] == CFG.terms and kw["metro"] == CFG.area.metro


@needs_db
def test_enrichment_passes_avature_ids_paths_and_saved_details(conn, monkeypatch):
    """An Avature board is the link's host; its WorkBC ids and link paths are passed along."""
    jobs = WORKBC + [
        wjob(5, "Data Scientist", "Fabrikam",
             "https://careers.fabrikam.example/en_US/careers/JobDetail/Data-Scientist/7001")
    ]  # fmt: skip
    sweep_save(conn, jobs)
    calls = []

    def fake_fetch_board(ats_name, board, **kw):
        calls.append((ats_name, board, kw))
        return ats.BoardResult(ats_name, board)

    monkeypatch.setattr(ats, "fetch_board", fake_fetch_board)
    run(conn)
    avature = [c for c in calls if c[0] == "avature"]
    assert len(avature) == 1
    _, board, kw = avature[0]
    assert board == "careers.fabrikam.example"
    assert kw["keep_ids"] == {"7001"}
    assert kw["keep_paths"] == {"7001": "/en_US/careers/JobDetail/Data-Scientist/7001"}
    assert kw["have_details"] == set()
    assert kw["terms"] == CFG.terms and kw["metro"] == CFG.area.metro
    conn.execute("UPDATE postings SET description = 'saved' WHERE ats_posting_id = '7001'")
    calls.clear()
    run(conn)
    _, _, kw = [c for c in calls if c[0] == "avature"][0]
    assert kw["have_details"] == {"7001"}


@needs_db
def test_enrichment_passes_brainhunter_ids_and_saved_details(conn, monkeypatch):
    """A Brainhunter board is the link's site code; its WorkBC ids and saved details pass along."""
    jobs = WORKBC + [
        wjob(5, "Data Scientist", "Fabrikam",
             "https://www.brainhunter.com/frontoffice/seekerViewJobDetailAction.do"
             "?sitecode=zz999&jobId=9001&page=search&external=")
    ]  # fmt: skip
    sweep_save(conn, jobs)
    calls = []

    def fake_fetch_board(ats_name, board, **kw):
        calls.append((ats_name, board, kw))
        return ats.BoardResult(ats_name, board)

    monkeypatch.setattr(ats, "fetch_board", fake_fetch_board)
    run(conn)
    bh = [c for c in calls if c[0] == "brainhunter"]
    assert len(bh) == 1
    _, board, kw = bh[0]
    assert board == "zz999"
    assert kw["keep_ids"] == {"9001"}
    assert kw["keep_paths"] == {}
    assert kw["have_details"] == set()
    assert kw["terms"] == CFG.terms and kw["metro"] == CFG.area.metro
    conn.execute("UPDATE postings SET description = 'saved' WHERE ats_posting_id = '9001'")
    calls.clear()
    run(conn)
    _, _, kw = [c for c in calls if c[0] == "brainhunter"][0]
    assert kw["have_details"] == {"9001"}


@needs_db
def test_brainhunter_pay_survives_a_run_that_skips_the_job_page(conn, monkeypatch):
    """Pay is only on the job page, which later runs don't fetch: the saved pay stays, for the
    WorkBC posting and for the board-only one (seen in review of task 0005)."""
    monkeypatch.setattr(ats, "BRAINHUNTER_SITE_CODES", ("zz999",))
    detail = (FIX / "brainhunter_detail.html").read_bytes()
    search = ats.BRAINHUNTER.format(board="zz999", location=ats.BRAINHUNTER_LOCATION_BC, page=1)
    calls = []
    base = boards(**{
        search: (FIX / "brainhunter_search.html").read_bytes(),
        **{ats.BRAINHUNTER_JOB.format(posting_id=i, board="zz999"): detail
           for i in ("9001", "9050")},
    })  # fmt: skip

    def get(url):
        calls.append(url)
        return base(url)

    sweep_save(conn, WORKBC + [
        wjob(5, "Data Scientist", "Fabrikam Health",
             "https://www.brainhunter.com/frontoffice/seekerViewJobDetailAction.do"
             "?sitecode=zz999&jobId=9050&page=search&external=")
    ])  # fmt: skip
    pay = (
        "SELECT ats_posting_id, found_via, employer_name, pay_min, pay_max, pay_currency,"
        " pay_period, description IS NOT NULL FROM postings WHERE ats = 'brainhunter' ORDER BY 1"
    )
    want = [
        ("9001", "ats", "Fabrikam Health", 90770, 130481, "CAD", "year", True),
        ("9050", "workbc", "Fabrikam Health", 90770, 130481, "CAD", "year", True),
    ]
    run(conn, get=get)
    assert conn.execute(pay).fetchall() == want
    assert sum("seekerViewJobDetailAction" in u for u in calls) == 2
    calls.clear()
    run(conn, get=get)
    assert conn.execute(pay).fetchall() == want
    assert [u for u in calls if "brainhunter" in u] == [search]  # one request, no job pages


@needs_db
def test_enrichment_leaves_skipped_boards_alone(conn, monkeypatch):
    """A board in search.json's enrich_skip_boards isn't tried and records no failure."""
    jobs = WORKBC + [
        wjob(5, "Data Scientist", "Fabrikam",
             "https://careers.fabrikam.example/en_US/careers/JobDetail/Data-Scientist/7001")
    ]  # fmt: skip
    sweep_save(conn, jobs)
    calls = []

    def fake_fetch_board(ats_name, board, **kw):
        calls.append((ats_name, board))
        return ats.BoardResult(ats_name, board, "transient", error="timed out")

    monkeypatch.setattr(ats, "fetch_board", fake_fetch_board)
    cfg = replace(CFG, enrich_skip_boards=("avature:careers.fabrikam.example",))
    stats = enrich.enrich(conn, cfg, get=boards(), sleep=lambda s: None)
    assert ("avature", "careers.fabrikam.example") not in calls and calls
    assert stats.skipped == ["avature:careers.fabrikam.example"]
    assert (
        conn.execute(
            "SELECT count(*) FROM sources WHERE name = 'avature:careers.fabrikam.example'"
        ).fetchone()[0]
        == 0
    )
    notes = conn.execute("SELECT notes FROM scout_runs WHERE id = %s", (stats.run_id,)).fetchone()[
        0
    ]
    assert notes.endswith(", 1 skipped by config")
    lines = []
    enrich.report(stats, out=lines.append)
    assert any("enrich_skip_boards: 1 (avature:careers.fabrikam.example)" in x for x in lines)
    # Naming the board tries it anyway.
    calls.clear()
    stats = enrich.enrich(
        conn, cfg, get=boards(), sleep=lambda s: None, only=["avature:careers.fabrikam.example"]
    )
    assert calls == [("avature", "careers.fabrikam.example")] and stats.skipped == []


WORKDAY_JOBS = [
    wjob(5, "Data Scientist", "Contoso",
         "https://contoso.wd3.myworkdayjobs.com/Jobs/job/Vancouver-BC/Data-Scientist_R7"),
    wjob(6, "Data Analyst", "Fabrikam",
         "https://fabrikam.wd3.myworkdayjobs.com/Careers/job/Vancouver-BC/Data-Analyst_R8"),
    wjob(7, "ML Engineer", "Northwind",
         "https://northwind.wd5.myworkdayjobs.com/External/job/Vancouver-BC/ML-Engineer_R9"),
]  # fmt: skip


def fake_workday(monkeypatch, answers):
    """Workday boards answer from `answers` (board -> BoardResult); others are real."""
    real = ats.fetch_board
    tried: list[str] = []

    def fake(ats_name, board, **kw):
        tried.append(f"{ats_name}:{board}")
        if ats_name != "workday":
            return real(ats_name, board, **kw)
        return replace(answers[board], board=board)

    monkeypatch.setattr(ats, "fetch_board", fake)
    return tried


THROTTLED = ats.BoardResult("workday", "", "transient", error="HTTP 429", throttled=True)
OK = ats.BoardResult("workday", "")


@needs_db
def test_a_throttling_platform_is_not_tried_again_in_the_same_run(conn, monkeypatch, capsys):
    # 2026-11-20: Workday answered 429 to every board; trying the rest only kept the throttle
    # going. After two throttled boards in a row, the rest of that platform's boards wait for
    # the next run, with no failure recorded; other platforms carry on.
    sweep_save(conn, WORKBC + WORKDAY_JOBS)
    answers = dict.fromkeys(["contoso/Jobs", "fabrikam/Careers", "northwind/External"], THROTTLED)
    tried = fake_workday(monkeypatch, answers)
    s = run(conn)

    workday = [t for t in tried if t.startswith("workday:")]
    assert workday == ["workday:contoso/Jobs", "workday:fabrikam/Careers"]
    assert "greenhouse:contoso" in tried  # other platforms carry on
    assert s.deferred == ["workday:northwind/External"]
    fails = dict(conn.execute(
        "SELECT name, consecutive_failures FROM sources WHERE name LIKE 'workday:%'"
    ).fetchall())  # fmt: skip
    assert fails == {"workday:contoso/Jobs": 1, "workday:fabrikam/Careers": 1}
    assert one(
        conn,
        "SELECT ok, notes FROM scout_runs WHERE kind = 'enrich' ORDER BY id DESC LIMIT 1",
    ) == (False, f"{len(s.boards) + 1} job boards, 1 not tried: workday throttling")

    enrich.report(s)
    out = capsys.readouterr().out
    assert "not tried, the platform is throttling (HTTP 429): 1 (workday:northwind/External)" in out

    # Next run (a day later, past the cool-down): northwind goes first, then the others.
    conn.execute("UPDATE scout_runs SET started_at = started_at - interval '21 hours'")
    tried.clear()
    run(conn)
    assert [t for t in tried if t.startswith("workday:")][:2] == [
        "workday:northwind/External", "workday:contoso/Jobs",
    ]  # fmt: skip


@needs_db
def test_one_throttled_board_doesnt_hold_back_the_others(conn, monkeypatch):
    # 11-19 to 11-24: accenture, first in name order, answered 429 in every run and kept 14
    # other Workday boards from being tried. One employer's 429 isn't the platform's.
    sweep_save(conn, WORKBC + WORKDAY_JOBS)
    answers = {"contoso/Jobs": THROTTLED, "fabrikam/Careers": OK, "northwind/External": OK}
    tried = fake_workday(monkeypatch, answers)
    s = run(conn)
    assert [t for t in tried if t.startswith("workday:")] == [
        "workday:contoso/Jobs", "workday:fabrikam/Careers", "workday:northwind/External",
    ]  # fmt: skip
    assert s.deferred == []


@needs_db
def test_boards_take_turns_when_runs_stop_early(conn, monkeypatch):
    # 11-24 to 11-27: ordering by failure streak let the healthy boards go first every run,
    # so the boards stuck at 1 or 5 failures were never reached. The boards tried longest
    # ago go first, so a run that stops early hands the next run the boards it left.
    sweep_save(conn, WORKBC + WORKDAY_JOBS)
    answers = dict.fromkeys(["contoso/Jobs", "fabrikam/Careers", "northwind/External"], THROTTLED)
    tried = fake_workday(monkeypatch, answers)
    order = []
    for _ in range(4):
        # A day apart: with every board throttled, the cool-down would skip the next run.
        conn.execute("UPDATE scout_runs SET started_at = started_at - interval '21 hours'")
        tried.clear()
        run(conn)
        order.append([t.split(":", 1)[1] for t in tried if t.startswith("workday:")])
    boards = {"contoso/Jobs", "fabrikam/Careers", "northwind/External"}
    assert order[0] == ["contoso/Jobs", "fabrikam/Careers"]
    for before, now in zip(order, order[1:]):
        (left,) = boards - set(before)
        assert now[0] == left  # the board a run left out goes first in the next one


@needs_db
def test_a_platform_refusing_everything_is_tried_once_a_day(conn, monkeypatch):
    # 11-20 to 11-28: every Workday request got a 429, even at one or two boards a run.
    sweep_save(conn, WORKBC + WORKDAY_JOBS)
    answers = dict.fromkeys(["contoso/Jobs", "fabrikam/Careers", "northwind/External"], THROTTLED)
    tried = fake_workday(monkeypatch, answers)
    run(conn)  # two boards, both 429: the breaker trips

    def workday_tried():
        tried.clear()
        s = run(conn)
        return [t for t in tried if t.startswith("workday:")], s

    workday, s = workday_tried()  # the evening run: cooling down, Workday left alone
    assert workday == [] and len(s.deferred) == 3
    assert "greenhouse:contoso" in tried  # other platforms carry on
    assert one(
        conn, "SELECT notes FROM scout_runs WHERE kind = 'enrich' ORDER BY id DESC LIMIT 1"
    ) == (f"{len(s.boards) + 3} job boards, 3 not tried: workday throttling",)

    # The next morning (over COOL_DOWN_HOURS since the last run that tried Workday): a probe.
    conn.execute("UPDATE scout_runs SET started_at = started_at - interval '21 hours'")
    answers.update(dict.fromkeys(answers, OK))
    workday, s = workday_tried()
    assert len(workday) == 3 and s.deferred == []  # it got through: the cool-down is over
    workday, _ = workday_tried()
    assert len(workday) == 3


@needs_db
def test_one_ok_board_means_no_cool_down(conn, monkeypatch):
    sweep_save(conn, WORKBC + WORKDAY_JOBS)
    answers = {"contoso/Jobs": THROTTLED, "fabrikam/Careers": OK, "northwind/External": THROTTLED}
    tried = fake_workday(monkeypatch, answers)
    run(conn)
    tried.clear()
    run(conn)
    assert len([t for t in tried if t.startswith("workday:")]) == 3


@needs_db
def test_a_board_asked_for_by_name_is_tried_while_cooling(conn, monkeypatch):
    sweep_save(conn, WORKBC + WORKDAY_JOBS)
    answers = dict.fromkeys(["contoso/Jobs", "fabrikam/Careers", "northwind/External"], THROTTLED)
    tried = fake_workday(monkeypatch, answers)
    run(conn)
    tried.clear()
    run(conn, only=["workday:northwind/External"])
    assert tried == ["workday:northwind/External"]


@needs_db
def test_saved_workday_details_arent_fetched_again(conn, monkeypatch):
    # Detail pages are most of a board's requests and what Workday throttled on 11-26.
    sweep_save(conn, WORKBC + WORKDAY_JOBS[:1])
    conn.execute("UPDATE postings SET description = 'Saved.' WHERE workbc_job_id = 'w5'")
    calls = []

    def fake_fetch_board(ats_name, board, **kw):
        calls.append((ats_name, kw))
        return ats.BoardResult(ats_name, board)

    monkeypatch.setattr(ats, "fetch_board", fake_fetch_board)
    run(conn)
    (kw,) = [kw for name, kw in calls if name == "workday"]
    assert kw["have_details"] == {"R7"} and kw["keep_ids"] == {"R7"}
    assert one(conn, "SELECT description FROM postings WHERE workbc_job_id = 'w5'") == ("Saved.",)


@needs_db
def test_enrichment_passes_workday_links_for_postings_the_search_may_miss(conn, monkeypatch):
    jobs = WORKBC + [
        wjob(5, "Data Scientist", "Fabrikam",
             "https://fabrikam.wd3.myworkdayjobs.com/en-US/Careers/job/Vancouver-BC/Data-Scientist_R123"),
    ]  # fmt: skip
    sweep_save(conn, jobs)
    calls = []

    def fake_fetch_board(ats_name, board, **kw):
        calls.append((ats_name, kw))
        return ats.BoardResult(ats_name, board)

    monkeypatch.setattr(ats, "fetch_board", fake_fetch_board)
    run(conn)
    (kw,) = [kw for name, kw in calls if name == "workday"]
    assert kw["keep_ids"] == {"R123"}
    assert kw["keep_paths"] == {"R123": "/job/Vancouver-BC/Data-Scientist_R123"}


@needs_db
def test_amazon_end_to_end_from_a_workbc_link(conn):
    """A WorkBC posting linking to amazon.jobs is classified by links.py, matched on the
    Amazon search (one page per configured term) and gets its description, and the same job
    isn't saved a second time as board-only."""
    sweep_save(conn, WORKBC + [
        wjob(9, "Data Scientist, Fabrikam Analytics", "Amazon",
             "https://www.amazon.jobs/en/jobs/10000001"),
    ])  # fmt: skip
    assert one(conn, "SELECT ats, ats_board, ats_posting_id FROM postings"
               " WHERE workbc_job_id = 'w9'") == ("amazon", "amazon", "10000001")  # fmt: skip
    search = (FIX / "amazon_search.json").read_bytes()
    base = boards()
    urls = []

    def get(url):
        if url.startswith("https://www.amazon.jobs/en/search.json?"):
            urls.append(url)
            return search
        return base(url)

    run(conn, get=get)
    assert len(urls) == len(CFG.terms)  # one page per configured term
    desc, workplace = one(conn, "SELECT description, ats_workplace FROM postings"
                          " WHERE workbc_job_id = 'w9'")  # fmt: skip
    assert desc and workplace == "unknown"
    assert one(conn, "SELECT count(*) FROM postings WHERE ats = 'amazon'"
               " AND ats_posting_id = '10000001'") == (1,)  # fmt: skip


@needs_db
def test_workday_host_ignores_a_non_workday_careers_host(conn):
    # Contoso's first link (so its careers_host) is a Lever page; its Workday posting's own
    # link must decide the Workday host.
    jobs = [
        wjob(7, "Data Analyst", "Contoso", "https://jobs.lever.co/contoso/abc-123"),
        wjob(8, "Data Scientist", "Contoso",
             "https://contoso.wd5.myworkdayjobs.com/en-US/External/job/Burnaby/DS_R9"),
    ]  # fmt: skip
    sweep_save(conn, jobs)
    hosts = {(a, b): h for a, b, h in enrich._boards(conn, None, [])}
    assert hosts[("workday", "contoso/External")] == "contoso.wd5.myworkdayjobs.com"


@needs_db
def test_only_one_board(conn):
    sweep_save(conn)
    s = run(conn, only=["lever:fabrikam"])
    assert [f"{b.ats}:{b.board}" for b in s.boards] == ["lever:fabrikam"]


@pytest.fixture
def clean_db():
    db.migrate(out=lambda _line: None)
    yield
    with db.connect("migrate", autocommit=True) as c:
        c.execute(
            "TRUNCATE labels, posting_events, run_source_results, postings, employers, scout_runs,"
            " sources RESTART IDENTITY"
        )


@needs_db
def test_scout_sweep_saves_then_enriches(clean_db):
    """End to end through `scout sweep`, committed: save, then the job boards."""
    from scout import sweep

    def post(url, body):
        jobs = WORKBC if body["Keyword"] == "data scientist" else []
        return json.dumps({"result": jobs, "count": len(jobs)}).encode()

    lines: list[str] = []
    code = sweep.run(False, out=lines.append, post=post, sleep=lambda s: None, save_raw=False,
                     ats_get=boards())  # fmt: skip
    text = "\n".join(lines)
    assert code == 0, text
    assert "new 4, changed 0" in text
    assert "Greenhouse boards found from company links: asana (Asana)" in text
    assert "WorkBC postings matched on their boards: 4" in text
    assert "from boards: new 3" in text
    with db.connect("reader") as c:
        # The board-only "Machine Learning Engineer" is a possible match under the rules.
        assert c.execute("SELECT count(*) FROM v_new_relevant_7d").fetchone()[0] == 6


@needs_db
def test_second_sweep_is_skipped_while_one_runs(clean_db):
    """A timer sweep and a hand-run sweep must never write at the same time."""
    from scout import sweep

    def post(url, body):
        raise AssertionError("a skipped sweep must not contact WorkBC")

    with db.connect("ingest", autocommit=True) as holder:
        assert db.try_run_lock(holder)
        lines: list[str] = []
        code = sweep.run(False, out=lines.append, post=post, sleep=lambda s: None, save_raw=False)
        assert code == 0
        assert "Another sweep or enrichment is running; this one is skipped." in lines
    with db.connect("reader") as c:
        assert c.execute("SELECT count(*) FROM scout_runs").fetchone()[0] == 0
    with db.connect("ingest", autocommit=True) as again:  # released when the holder closed
        assert db.try_run_lock(again)


@needs_db
def test_enrich_is_skipped_while_a_sweep_runs(clean_db, capsys):
    from scout import cli

    with db.connect("ingest", autocommit=True) as holder:
        assert db.try_run_lock(holder)
        assert cli.run_enrich(False, None) == 0
    assert "this one is skipped" in capsys.readouterr().out
    with db.connect("reader") as c:
        assert c.execute("SELECT count(*) FROM scout_runs").fetchone()[0] == 0
