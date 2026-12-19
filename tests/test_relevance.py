"""Tests for the relevance rules (Phase 4, task 4.3). Titles are made up."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scout.config import ConfigError
from scout.pipeline import relevance

REPO = Path(__file__).resolve().parents[1]

RAW = {
    "_comment": "ignored",
    "no": ["intern", "co op", "chemist"],
    "strong_roles": ["data scientist", "data analyst", "machine learning engineer"],
    "strong_pairs": [["data", "analyst"]],
    "not_the_role": ["software engineer", "devops"],
    "possible_roles": ["artificial intelligence", "statistician"],
    "data_words": ["data", "analytics"],
    "description": {"keywords": ["python", "sql", "statistics"], "upgrade_at": 2},
}
RULES = relevance.parse(RAW)


def verdict(title, description=None, rules=RULES):
    v = relevance.judge(title, description, rules)
    return v.relevance, v.reasons


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Senior Data Scientists", ("strong", ("role: data scientist",))),
        ("ML Engineer II", ("strong", ("role: machine learning engineer",))),
        ("Data & Reporting Systems Analyst", ("strong", ("role: data + analyst",))),
        ("Data Analyst Co-op (Summer)", ("no", ("no: co op",))),
        ("Analytical Chemist", ("no", ("no: chemist",))),
        ("Internal Auditor", ("no", ("no data role in the title",))),  # "intern" is a word
        (
            "Software Engineer, Data Scientist Tools",
            ("possible", ("role: data scientist", "not the role: software engineer")),
        ),
        ("AI Platform Lead", ("possible", ("weaker role: artificial intelligence",))),
        (
            "DevOps Engineer, AI",
            ("possible", ("weaker role: artificial intelligence", "not the role: devops")),
        ),
        ("Data Platform Lead", ("possible", ("data word: data",))),
        ("Accounts Payable Clerk", ("no", ("no data role in the title",))),
    ],
)
def test_title_rules(title, expected):
    assert verdict(title) == expected


def test_description_can_make_a_possible_job_strong():
    desc = "You will write Python and SQL every day; statistics a plus."
    assert verdict("Statistician II", desc) == (
        "strong",
        ("weaker role: statistician", "description: python, sql, statistics"),
    )
    assert verdict("Statistician II", "Python only.")[0] == "possible"
    # Never for a "not the role" title, and never against a "no".
    assert verdict("DevOps Engineer, AI", desc)[0] == "possible"
    assert verdict("Statistics Intern", desc)[0] == "no"
    # upgrade_at null: the keywords are reasons only.
    off = relevance.parse(
        {**RAW, "description": {"keywords": ["python", "sql"], "upgrade_at": None}}
    )
    assert verdict("Statistician II", desc, off) == (
        "possible",
        ("weaker role: statistician", "description: python, sql"),
    )


def test_parse_errors():
    def bad(**change):
        with pytest.raises(ConfigError) as e:
            relevance.parse({**RAW, **change})
        return str(e.value)

    assert "unknown key" in bad(extra=[])
    assert "strong_roles must be a non-empty list" in bad(strong_roles=[])
    assert "repeats" in bad(no=["intern", "Intern"])
    assert "two or more words" in bad(strong_pairs=[["data"]])
    assert "upgrade_at must be null or a whole number" in bad(
        description={"keywords": ["python"], "upgrade_at": 0}
    )
    missing = {k: v for k, v in RAW.items() if k != "data_words"}
    with pytest.raises(ConfigError, match="is missing: data_words"):
        relevance.parse(missing)


def test_the_repo_rules_load_and_read_sensibly():
    rules = relevance.load(REPO / "config" / "relevance.json")
    assert relevance.judge("Senior Data Engineer", None, rules).relevance == "strong"
    assert relevance.judge("Data Science Intern", None, rules).relevance == "no"
    assert relevance.judge("Software Engineer, AI", None, rules).relevance == "possible"
    assert relevance.judge("Machine Learning Engineer", None, rules).relevance == "possible"
    assert relevance.judge("Quantitative Equity Analyst", None, rules).relevance == "strong"
    assert relevance.judge("Data Science Instructor", None, rules).relevance == "no"
    assert relevance.judge("Payroll Coordinator", None, rules).relevance == "no"


def test_load_finds_the_file_next_to_search_json(tmp_path, monkeypatch):
    (tmp_path / "search.json").write_text("{}")
    (tmp_path / "relevance.json").write_text(json.dumps(RAW))
    monkeypatch.setenv("SCOUT_CONFIG", str(tmp_path / "search.json"))
    monkeypatch.delenv("SCOUT_RELEVANCE_CONFIG", raising=False)
    assert relevance.load().path == tmp_path / "relevance.json"
    (tmp_path / "relevance.json").write_text("{nope")
    with pytest.raises(ConfigError, match="not valid JSON"):
        relevance.load()


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Epidemiologist, Surveillance", "possible"),
        ("Biostatistician II", "possible"),
        ("Decision Support Consultant", "possible"),
        ("Health Economist", "possible"),
        ("Clinical Informatics Specialist", "possible"),
        ("Leader, Health System Intelligence", "possible"),
        # 2026-12-08 worry: "developer" alone isn't a not-the-role phrase, so BI stays strong.
        ("Data Developer, Business Intelligence", "strong"),
        ("Registered Nurse, Emergency", "no"),
        # 2026-12-18 dry run: clinical informatics jobs for nurses and pharmacists.
        ("Nurse, Clinical Informatics Specialist", "no"),
        ("Clinical Informatics Specialist, Pharmacist", "no"),
        ("Lead, Health Informatics", "possible"),
    ],
)
def test_health_sector_titles_with_the_repo_rules(title, expected):
    # Phase 4.6: health employers' data titles; possible until labels say otherwise.
    rules = relevance.load(REPO / "config" / "relevance.json")
    assert relevance.judge(title, None, rules).relevance == expected
