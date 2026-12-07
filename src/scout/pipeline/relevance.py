"""Relevance: is a posting the kind of job Russell wants? (Phase 4, task 4.3; plan §3)

Replaces the exact/loose title test with a small rule set, measured against his own labels
(`scout label --report`). Plain rules, no tokens. The rules live in config/relevance.json, so
tuning is an edit there; every verdict carries readable reasons, like the trust score.

  no        a "no" phrase is in the title (intern, co-op, a lab or hardware job, ...),
            or nothing in the title looks like a data role
  strong    a strong role phrase is in the title (data scientist, data analyst, ...), or
            all the words of a strong pair anywhere in it ("Data & Systems Analyst"), and
            no "not the role" phrase (software engineer, DevOps, ...)
  possible  everything else that looks like a data role: a strong role inside a software
            title, a weaker role (AI engineer, research scientist, ...), or "data" /
            "analyst" / "analytics" somewhere in the title. The description's data tools
            (Python, SQL, ...) are listed in the reasons. With description.upgrade_at set,
            a possible posting naming that many becomes strong (unless its title is a
            "not the role" one); null turns that off (2026-12-07: it made AI-engineer jobs
            strong, because their descriptions name Python and machine learning).

Titles are compared word by word, case and punctuation ignored, "ML" = "machine learning",
"AI" = "artificial intelligence", a plural "s" allowed on a phrase's last word (the same
reading as the title match in classify.py).

Location: $SCOUT_RELEVANCE_CONFIG, or relevance.json next to search.json.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from scout.config import ConfigError, default_path
from scout.pipeline.classify import _words

VERDICTS = ("strong", "possible", "no")
KEYS = {
    "no",
    "strong_roles",
    "strong_pairs",
    "not_the_role",
    "possible_roles",
    "data_words",
    "description",
}


@dataclass(frozen=True)
class Rules:
    no: tuple[str, ...]
    strong_roles: tuple[str, ...]
    strong_pairs: tuple[tuple[str, ...], ...]
    not_the_role: tuple[str, ...]
    possible_roles: tuple[str, ...]
    data_words: tuple[str, ...]
    description_keywords: tuple[str, ...]
    description_upgrade_at: int | None  # None: keywords are reasons only
    path: Path


def rules_path() -> Path:
    env = os.environ.get("SCOUT_RELEVANCE_CONFIG")
    if env:
        return Path(env)
    return default_path().with_name("relevance.json")


def load(path: Path | str | None = None) -> Rules:
    path = Path(path) if path else rules_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"{path}: file not found") from None
    except json.JSONDecodeError as e:
        raise ConfigError(f"{path}: not valid JSON (line {e.lineno}, column {e.colno})") from None
    return parse(raw, path)


def parse(raw: object, path: Path | str = "relevance.json") -> Rules:
    path = Path(path)

    def fail(field: str, problem: str) -> ConfigError:
        return ConfigError(f"{path.name}: {field} {problem}")

    if not isinstance(raw, dict):
        raise fail("the file", "must be an object")
    raw = {k: v for k, v in raw.items() if not k.startswith("_")}  # "_comment" keys
    unknown = sorted(set(raw) - KEYS)
    if unknown:
        raise fail("the file", f"has unknown key(s): {', '.join(unknown)}")
    missing = sorted(KEYS - set(raw))
    if missing:
        raise fail("the file", f"is missing: {', '.join(missing)}")

    def phrases(value: object, field: str) -> tuple[str, ...]:
        if not isinstance(value, list) or not value:
            raise fail(field, "must be a non-empty list of strings")
        out, seen = [], set()
        for i, item in enumerate(value):
            if not isinstance(item, str) or not _words(item):
                raise fail(f"{field}[{i}]", "must be a string with at least one word")
            key = " ".join(_words(item))
            if key in seen:
                raise fail(f"{field}[{i}]", f"repeats {item!r}")
            seen.add(key)
            out.append(" ".join(item.split()))
        return tuple(out)

    pairs = raw["strong_pairs"]
    if not isinstance(pairs, list):
        raise fail("strong_pairs", "must be a list of word lists")
    strong_pairs = []
    for i, pair in enumerate(pairs):
        if not isinstance(pair, list) or len(pair) < 2:
            raise fail(f"strong_pairs[{i}]", "must be a list of two or more words")
        strong_pairs.append(phrases(pair, f"strong_pairs[{i}]"))

    desc = raw["description"]
    if not isinstance(desc, dict) or set(desc) != {"keywords", "upgrade_at"}:
        raise fail("description", "must be an object with keywords and upgrade_at")
    upgrade_at = desc["upgrade_at"]
    if upgrade_at is not None and (
        isinstance(upgrade_at, bool) or not isinstance(upgrade_at, int) or upgrade_at < 1
    ):
        raise fail(
            "description.upgrade_at", f"must be null or a whole number ≥ 1 (got {upgrade_at!r})"
        )
    return Rules(
        no=phrases(raw["no"], "no"),
        strong_roles=phrases(raw["strong_roles"], "strong_roles"),
        strong_pairs=tuple(strong_pairs),
        not_the_role=phrases(raw["not_the_role"], "not_the_role"),
        possible_roles=phrases(raw["possible_roles"], "possible_roles"),
        data_words=phrases(raw["data_words"], "data_words"),
        description_keywords=phrases(desc["keywords"], "description.keywords"),
        description_upgrade_at=upgrade_at,
        path=path,
    )


def _text(text: str | None) -> str:
    return " " + " ".join(_words(text or "")) + " "


def found(phrases: Iterable[str], text: str) -> list[str]:
    """The phrases that appear in `text` (already through `_text`), whole words only."""
    hits = []
    for p in phrases:
        w = " ".join(_words(p))
        if f" {w} " in text or f" {w}s " in text:
            hits.append(p)
    return hits


@dataclass(frozen=True)
class Verdict:
    relevance: str  # strong | possible | no
    reasons: tuple[str, ...]


def judge(title: str, description: str | None, rules: Rules) -> Verdict:
    t = _text(title)
    no = found(rules.no, t)
    if no:
        return Verdict("no", (f"no: {', '.join(no)}",))
    strong = found(rules.strong_roles, t)
    if not strong:
        strong = [" + ".join(pr) for pr in rules.strong_pairs if len(found(pr, t)) == len(pr)]
    other = found(rules.not_the_role, t)
    reasons: list[str] = []
    if strong and not other:
        return Verdict("strong", (f"role: {', '.join(strong)}",))
    if strong:
        reasons += [f"role: {', '.join(strong)}", f"not the role: {', '.join(other)}"]
    else:
        weaker = found(rules.possible_roles, t)
        if weaker:
            reasons.append(f"weaker role: {', '.join(weaker)}")
        else:
            data = found(rules.data_words, t)
            if not data:
                return Verdict("no", ("no data role in the title",))
            reasons.append(f"data word: {', '.join(data)}")
        if other:
            reasons.append(f"not the role: {', '.join(other)}")
    if description:
        kw = found(rules.description_keywords, _text(description))
        if kw:
            reasons.append(f"description: {', '.join(kw)}")
            at = rules.description_upgrade_at
            if at is not None and not other and len(kw) >= at:
                return Verdict("strong", tuple(reasons))
    return Verdict("possible", tuple(reasons))


def rescore(conn, rules: Rules | None = None) -> tuple[dict[str, int], int]:
    """Judge every posting; write only changes. Returns (count per verdict, changed)."""
    rules = rules or load()
    rows = conn.execute(
        "SELECT id, title, description, relevance, relevance_reasons FROM postings"
    ).fetchall()
    counts = dict.fromkeys(VERDICTS, 0)
    changes = []
    for pid, title, description, old, old_reasons in rows:
        v = judge(title, description, rules)
        counts[v.relevance] += 1
        if v.relevance != old or list(v.reasons) != list(old_reasons or []):
            changes.append((v.relevance, list(v.reasons), pid))
    if changes:
        with conn.cursor() as cur:
            cur.executemany(
                "UPDATE postings SET relevance = %s, relevance_reasons = %s WHERE id = %s",
                changes,
            )
    return counts, len(changes)
