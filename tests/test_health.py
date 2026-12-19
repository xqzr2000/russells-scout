"""Tests for health employers (Phase 4.6): config/health.json and pipeline/health.py."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from scout.config import ConfigError
from scout.pipeline import health

REPO = Path(__file__).resolve().parents[1]


def rules(**over):
    raw = {"employers": ["Fraser Health", "BC Cancer", "BC Children's Hospital", "hospital"],
           "domains": ["phsa.ca"], "link_contains": ["sitecode=pl359"]}  # fmt: skip
    raw.update(over)
    return health.parse(raw)


def test_the_repo_config_loads_and_knows_the_health_authorities():
    h = health.load(REPO / "config" / "health.json")
    for name in ("Fraser Health", "Vancouver Coastal Health", "Provincial Health Services Authority",
                 "BC Cancer", "Providence Health Care", "PHSA", "LifeLabs"):  # fmt: skip
        assert h.match(name, None), name
    assert h.match("Northwind Analytics", "https://jobs.lever.co/northwind/1") is None
    assert h.match("Doctors of BC", None)
    assert h.match(None, "https://www.brainhunter.com/x.do?sitecode=pl355&jobId=2&page=search")
    assert h.match(
        None,
        "https://www.brainhunter.com/frontoffice/seekerViewJobDetailAction.do?jobId=1&sitecode=pl359",
    )
    assert (
        h.match(None, "https://careers-vch.icims.com/jobs/123/job") == "link: careers-vch.icims.com"
    )


def test_employer_phrases_are_whole_words_case_and_punctuation_ignored():
    h = rules()
    assert h.match("FRASER HEALTH AUTHORITY", None) == "employer: Fraser Health"
    assert h.match("BC Children’s & Women’s Hospital", None) == "employer: hospital"
    assert h.match("BC Children's Hospital Foundation", None) == "employer: BC Children's Hospital"
    assert h.match("Fraserhealthy Foods", None) is None  # not whole words
    assert h.match("Hospitality Group", None) is None


def test_links_by_domain_or_text():
    h = rules()
    assert h.match("Brainhunter", "https://jobs.phsa.ca/job/1") == "link: phsa.ca"
    assert h.match(None, "https://PHSA.CA/careers") == "link: phsa.ca"
    assert h.match(None, "https://notphsa.ca/x") is None
    assert h.match(None, "https://phsa.ca.example.com/x") is None
    assert h.match(None, "https://x.example/a?SITECODE=PL359") == "link: sitecode=pl359"
    assert h.match(None, "https://x.example/a?sitecode=pl394") is None
    assert h.match(None, None) is None


@pytest.mark.parametrize(
    "over, message",
    [
        ({"employers": "Fraser Health"}, "employers must be a list"),
        ({"employers": ["Fraser Health", "fraser  HEALTH"]}, "employers[1] repeats"),
        ({"employers": ["..."]}, "employers[0] isn't valid"),
        ({"domains": ["https://phsa.ca"]}, "domains[0] isn't valid"),
        ({"link_contains": [""]}, "link_contains[0] must be a non-empty string"),
        ({"extra": []}, "unknown key(s): extra"),
    ],
)
def test_bad_config_names_the_field(over, message):
    with pytest.raises(ConfigError, match=re.escape(message)):
        rules(**over)


def test_missing_key_and_comments(tmp_path):
    with pytest.raises(ConfigError, match="is missing: link_contains"):
        health.parse({"employers": [], "domains": []})
    f = tmp_path / "health.json"
    f.write_text(json.dumps({"_comment": "x", "employers": [], "domains": [], "link_contains": []}))
    assert health.load(f).match("Fraser Health", None) is None
    with pytest.raises(ConfigError, match="file not found"):
        health.load(tmp_path / "nope.json")
