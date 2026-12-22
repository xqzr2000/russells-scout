"""Health employers: whose jobs the digest shows first (Phase 4.6; decided 2026-12-08).

Russell wants health-sector jobs first: the health authorities are among the largest
employers in Metro Vancouver. A posting is at a health employer when

  - a phrase from `employers` appears as whole words in the employer's name, case and
    punctuation ignored ("Fraser Health", "BC Children's Hospital", or just "health"), or
  - its job link's host is one of `domains` or a subdomain of one, or
  - its job link contains one of `link_contains` (a site code on a job site that many
    employers share, like Brainhunter's `sitecode=pl355` for PHSA).

This only sorts postings: whether a job is relevant is still the relevance rules' call, so a
nurse's posting at Fraser Health stays out of the digest. Plain rules, no tokens; the list
lives in config/health.json, so adding an employer is an edit there.

Location: $SCOUT_HEALTH_CONFIG, or health.json next to search.json.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from scout.config import ConfigError, default_path

KEYS = {"employers", "domains", "link_contains"}
_DOMAIN = re.compile(r"[a-z0-9-]+(\.[a-z0-9-]+)+")


def _words(text: str) -> str:
    """Lowercase words joined by single spaces, padded: " bc children s hospital "."""
    return " " + " ".join(re.findall(r"[a-z0-9]+", text.casefold())) + " "


@dataclass(frozen=True)
class HealthEmployers:
    employers: tuple[str, ...]
    domains: tuple[str, ...]
    link_contains: tuple[str, ...]
    path: Path

    def match(self, employer: str | None, link: str | None) -> str | None:
        """Why this posting is at a health employer ("employer: Fraser Health"), or None."""
        if employer:
            name = _words(employer)
            for phrase in self.employers:
                if _words(phrase) in name:
                    return f"employer: {phrase}"
        if link:
            low = link.casefold()
            host = (urlsplit(low).hostname or "") if "://" in low else ""
            for d in self.domains:
                if host == d or host.endswith("." + d):
                    return f"link: {d}"
            for part in self.link_contains:
                if part in low:
                    return f"link: {part}"
        return None


def config_path() -> Path:
    env = os.environ.get("SCOUT_HEALTH_CONFIG")
    if env:
        return Path(env)
    return default_path().with_name("health.json")


def load(path: Path | str | None = None) -> HealthEmployers:
    path = Path(path) if path else config_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"{path}: file not found") from None
    except json.JSONDecodeError as e:
        raise ConfigError(f"{path}: not valid JSON (line {e.lineno}, column {e.colno})") from None
    return parse(raw, path)


def parse(raw: object, path: Path | str = "health.json") -> HealthEmployers:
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

    def strings(field: str, key=lambda s: s, check=None) -> tuple[str, ...]:
        value = raw[field]
        if not isinstance(value, list):
            raise fail(field, "must be a list of strings")
        out, seen = [], set()
        for i, item in enumerate(value):
            if not isinstance(item, str) or not item.strip():
                raise fail(f"{field}[{i}]", "must be a non-empty string")
            if check and not check(item):
                raise fail(f"{field}[{i}]", f"isn't valid: {item!r}")
            k = key(item)
            if k in seen:
                raise fail(f"{field}[{i}]", f"repeats {item!r}")
            seen.add(k)
            out.append(" ".join(item.split()))
        return tuple(out)

    employers = strings("employers", key=_words, check=lambda s: _words(s).strip() != "")
    domains = strings(
        "domains", key=str.casefold, check=lambda s: bool(_DOMAIN.fullmatch(s.casefold()))
    )
    link_contains = strings("link_contains", key=str.casefold)
    return HealthEmployers(
        employers=employers,
        domains=tuple(d.casefold() for d in domains),
        link_contains=tuple(p.casefold() for p in link_contains),
        path=path,
    )
