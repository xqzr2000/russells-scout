"""Public job-board APIs: Ashby, Greenhouse, Lever, Workday, Amazon, Avature, Brainhunter
(docs/phase1-plan.md §3 step 7).

One GET per board returns every open posting on it; nothing needs a key.

  Ashby       GET https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true
  Greenhouse  GET https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true
  Lever       GET https://api.lever.co/v0/postings/{board}?mode=json  (EU host if 404)

Workday has no public board API. Its career site calls an unofficial JSON API; a board is
`tenant/site` and its host (e.g. `fabrikam.wd3.myworkdayjobs.com`) comes from the posting's
link, not the board name:

  search  POST https://{host}/wday/cxs/{tenant}/{site}/jobs
  details GET  https://{host}/wday/cxs/{tenant}/{site}{externalPath}

The search is run once per configured term (all pages of each, 20 per page, at most
`WORKDAY_MAX_PAGES_PER_TERM`) so the result is the same set every run. When the board offers a
country facet with Canada, searches are limited to Canada: the first term whose first page
lists the facet starts again with it, and every later term uses it. A large employer's worldwide
search otherwise runs to thousands of results (accenture: total 2000 for 8 of 10 terms,
~850 requests a run) and gets every Workday board throttled with HTTP 429 (2026-11-14 to
11-19). A board with no such facet is searched worldwide, up to the page cap. Details are only fetched for postings Scout would keep: a WorkBC
posting on the board, or a title that matches a term in Metro Vancouver or remote.

A search item with no title, `externalPath` or posting id is skipped and counted in
`BoardResult.skipped`; the other items on the page still count. A response that has no
`jobPostings` list is structural. A body that is not JSON (an HTML maintenance/outage page,
or an empty body from a throttled request) is retried like a 5xx and is structural only if
every attempt stays non-JSON.

Each board is turned into a list of `BoardPosting` with the same fields whatever the ATS.
Workplace comes from the ATS's own field (Ashby `workplaceType`, Lever `workplaceType`),
never from Ashby's `isRemote`, which is also true for hybrid jobs. Greenhouse's board list
has no workplace or pay fields.

Greenhouse links on a company's own site carry only `?gh_jid=<id>`. `find_greenhouse_board`
tries a few board names made from the employer's name and keeps the one where that exact
job id exists, so a guess can't attach the wrong employer's board.

Amazon has no board API either. Its career-site search calls an unofficial endpoint:

  GET https://www.amazon.jobs/en/search.json?base_query={term}
      &location[]=vancouvervictoria-canada&result_limit={n}&offset={m}&sort=recent

`loc_query` is ignored by the endpoint; `location[]` is the filter that works. The search
is run once per configured term with all pages. It returns the Vancouver/Victoria area (and
a few postings that list Vancouver among their locations); Scout's own area check drops
Victoria. The site's "Work from Home" filter (`location[]=virtual-locations`) returned no
Canadian postings for Scout's terms, so remote jobs are deliberately not searched: there is
no bounded way to get them. Each result has the job's description already, so no job page
is fetched. Items with no title or numeric id are skipped and counted.

Avature career sites (EA, lululemon) are server-rendered HTML, not an API. A board is the
site's host; the search page takes a keyword, `jobRecordsPerPage` and `jobOffset`. It is
searched once per configured term, at most `AVATURE_MAX_PAGES_PER_TERM` pages, and each
result links to a `/careers/JobDetail/<slug>/<id>` page fetched only for postings Scout
would keep (or whose WorkBC link it is, and whose description is not saved yet). The detail
page's schema.org JobPosting JSON-LD is read when present, otherwise the HTML fields
(location, work model, description, created date). A single unusable search item is skipped
and counted; a page with no usable items, or one that is neither results nor a SearchJobs
page, is structural. HTTP 429 stops that board for the run.
Brainhunter is a shared job site; each employer has one or more site codes (`pl355` and `pl359`
are PHSA's external and internal career sites). Its pages are server-rendered HTML, no API and
no schema.org JSON-LD. A board is a site code, and only PHSA's site codes are searched:

  search  GET https://www.brainhunter.com/frontoffice/searchSeekerJobAction.do
              ?sitecode={board}&locationPicker=Y&locationId=5000&keyword={term}
              &search=Search&order=desc&sortField=post_date&sortedit=&currentPage={page}

`locationId=5000` is the form's "Canada-British Columbia-ALL" option (there is no Canada-wide
filter); it is searched once per configured term, at most `BRAINHUNTER_MAX_PAGES_PER_TERM`
pages, following a `gotoPage(n)`/`currentPage=n` pager when the page renders one. Result rows
carry the posting date, title link, location ("Canada-British Columbia-<City>"), agency and job
type on external site codes; internal codes (pl359) have fewer/other columns (closing date, job
id, title, department, work site, city, job type, posting date), and both layouts are read. Job pages are fetched only for postings Scout would keep (or whose WorkBC link it is,
and whose description is not saved yet), and for WorkBC postings on other site codes (job
pages only, no search), with a WorkBC posting the capped search missed fetched straight from
its link. A job page's title, description and fields (Work Site, Salary/Rate, Expiry Date) are
read from the HTML: the title is the `<h2>` in `div.tableheadertext_job_description`, the
description is `div.table_spacing_job_description`, and the footer table pairs
`td.job_header_text_bold` labels with `td.job_header_text` values. There is no workplace field
on the page, and the description is never used to guess one. A single unusable search row is
skipped and counted; a page that is neither results nor an empty-results page is structural.
HTTP 429 stops that board for the run.
"""

from __future__ import annotations

import html
import json
from html.parser import HTMLParser
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from urllib.parse import parse_qs, quote, urljoin, urlparse

from scout.pipeline import classify
from scout.sources.workbc import USER_AGENT, HttpError, TransportError, retry_after_seconds

TIMEOUT_SECONDS = 30
RETRIES = 2
RETRY_WAIT = 5.0
MAX_RETRY_AFTER = 60.0  # don't let one board's Retry-After stall the whole enrich run
MAX_DESCRIPTION = 20_000
WORKDAY_PAGE_SIZE = 20  # the API's maximum
# A backstop: the Canada facet (below) keeps searches small. Without it, cxs reports `total`
# capped at 2000, so a broad term on a large board would page ~100 times per term (accenture:
# ~850 requests for the ten configured terms) and get the whole run throttled. The cap is per
# term, so ten terms still meant up to 100 requests on every board with no Canada facet
# (hpe, mastercard, marvell, equinix: 280-1700 jobs each, 2026-11-20). 60 results per term
# is plenty for a Metro Vancouver search and keeps a whole run to a few hundred requests.
WORKDAY_MAX_PAGES_PER_TERM = 3
WORKDAY_COUNTRY = "Canada"
_FACET_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")

ASHBY = "https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true"
GREENHOUSE = "https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"
GREENHOUSE_JOB = "https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}"
LEVER = "https://api.lever.co/v0/postings/{board}?mode=json"
LEVER_EU = "https://api.eu.lever.co/v0/postings/{board}?mode=json"
# Only real Workday career-site hosts are ever contacted: the host comes from data.
WORKDAY_HOST = re.compile(r"[a-z0-9-]+\.wd[0-9]+\.myworkdayjobs\.com")
WORKDAY_HOST_SQL = r"^[a-z0-9-]+\.wd[0-9]+\.myworkdayjobs\.com$"
WORKDAY = "https://{host}/wday/cxs/{tenant}/{site}/jobs"
WORKDAY_JOB = "https://{host}/wday/cxs/{tenant}/{site}{path}"
AMAZON = (
    "https://www.amazon.jobs/en/search.json?base_query={term}"
    "&location%5B%5D=vancouvervictoria-canada&result_limit={limit}&offset={offset}&sort=recent"
)
AMAZON_PAGE_SIZE = 50
# Avature career sites (EA, lululemon) are server-rendered HTML, not an API. The search page
# takes a keyword, a page size and an offset; a result item links to the JobDetail page that
# holds the description. Both sites use the en_US locale and `jobRecordsPerPage` is a hint
# (lululemon returns 10 a page whatever it is asked for), so paging stops at the page's
# "next" link or the cap below. The board name is the site's host, like Amazon's.
AVATURE_LOCALE = "en_US"
AVATURE = (
    "https://{host}/{locale}/careers/SearchJobs/?search={term}"
    "&jobRecordsPerPage={limit}&jobOffset={offset}"
)
AVATURE_PAGE_SIZE = 20
AVATURE_MAX_PAGES_PER_TERM = 3
# Only real hostnames are ever contacted (the board comes from a posting's link).
AVATURE_HOST = re.compile(r"(?:[a-z0-9-]+\.)+[a-z]{2,}")
AVATURE_ID = re.compile(r"/careers/JobDetail/[^/?#\"]{1,300}/(\d+)")
# Brainhunter job site: shared by employers, each under one or more site codes. Only PHSA's
# site codes are searched; every other site code is read from its WorkBC postings' job pages.
BRAINHUNTER_HOST = "www.brainhunter.com"
BRAINHUNTER_SITE_CODES = ("pl355", "pl359")  # PHSA: external (pl355) and internal (pl359)
BRAINHUNTER_SITE = re.compile(r"[a-z0-9]{1,20}")
BRAINHUNTER_LOCATION_BC = "5000"  # search form's "Canada-British Columbia-ALL"
BRAINHUNTER = (
    "https://" + BRAINHUNTER_HOST + "/frontoffice/searchSeekerJobAction.do"
    "?sitecode={board}&locationPicker=Y&locationId={location}&keyword={term}"
    "&search=Search&order=desc&sortField=post_date&sortedit=&currentPage={page}"
)
BRAINHUNTER_JOB = (
    "https://" + BRAINHUNTER_HOST + "/frontoffice/seekerViewJobDetailAction.do"
    "?jobId={posting_id}&sitecode={board}"
)
BRAINHUNTER_MAX_PAGES_PER_TERM = 3
SUPPORTED = ("ashby", "greenhouse", "lever", "workday", "amazon", "avature", "brainhunter")

Get = Callable[[str], bytes]
Post = Callable[[str, bytes], bytes]


def _open(req: urllib.request.Request) -> bytes:
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:
            return resp.read()
    except urllib.error.HTTPError as e:
        raise HttpError(
            e.code, e.read()[:2000], retry_after_seconds(e.headers.get("Retry-After"))
        ) from None
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        raise TransportError(str(getattr(e, "reason", e))) from None


def http_get(url: str) -> bytes:
    return _open(
        urllib.request.Request(
            url, headers={"Accept": "application/json", "User-Agent": USER_AGENT}
        )
    )


def http_post(url: str, body: bytes) -> bytes:
    return _open(
        urllib.request.Request(
            url,
            data=body,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": USER_AGENT,
            },
            method="POST",
        )
    )


@dataclass(frozen=True)
class BoardPosting:
    ats: str
    board: str
    posting_id: str
    title: str
    url: str | None
    location: str | None = None  # as the board writes it, e.g. "Vancouver, BC"
    city: str | None = None
    country: str | None = None
    workplace: str = "unknown"  # remote | hybrid | onsite | unknown
    description: str | None = None
    pay_min: float | None = None
    pay_max: float | None = None
    pay_currency: str | None = None
    pay_period: str | None = None  # year | month | week | day | hour
    published_at: str | None = None


@dataclass
class BoardResult:
    ats: str
    board: str
    outcome: str = "ok"  # ok | empty | transient | restricted | structural
    postings: list[BoardPosting] = field(default_factory=list)
    error: str | None = None
    url: str | None = None
    skipped: int = 0  # unusable items passed over (Workday search results)
    details_failed: int = 0  # Workday detail pages that didn't load (the list's fields are kept)
    throttled: bool = False  # the board answered HTTP 429 even after the retries

    @property
    def ok(self) -> bool:
        return self.outcome in ("ok", "empty")


def text_from_html(fragment: str | None) -> str | None:
    """Plain text from an HTML fragment (Greenhouse sends it entity-encoded)."""
    if not fragment:
        return None
    s = html.unescape(html.unescape(fragment))
    s = re.sub(r"(?i)<\s*(br|/p|/li|/h[1-6]|/div|/tr)\s*/?>", "\n", s)  # block ends: new line
    s = re.sub(r"<[^>]+>", "", s)  # inline tags vanish
    s = html.unescape(s)
    lines = [re.sub(r"[ \t\xa0]+", " ", line).strip() for line in s.splitlines()]
    s = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return s[:MAX_DESCRIPTION] or None


def _clip(text: str | None) -> str | None:
    text = (text or "").strip()
    return text[:MAX_DESCRIPTION] or None


def _workplace(value: object) -> str:
    v = str(value or "").replace("-", "").replace("_", "").replace(" ", "").casefold()
    return {"remote": "remote", "hybrid": "hybrid", "onsite": "onsite", "inoffice": "onsite"}.get(
        v, "unknown"
    )


_PERIODS = {"year": "year", "month": "month", "week": "week", "day": "day", "hour": "hour"}


def _period(value: object) -> str | None:
    v = str(value or "").casefold()
    for key, period in _PERIODS.items():
        if key in v:
            return period
    return None


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _city(location: str | None) -> str | None:
    if not location:
        return None
    first = re.split(r"[,;(]|\s-\s", location)[0].strip()
    return first or None


def _amazon_id(item: dict) -> str | None:
    path = item.get("job_path")
    if isinstance(path, str):
        m = re.search(r"/jobs/(\d+)(?:/|$)", path)
        if m:
            return m.group(1)
    icims = item.get("id_icims")
    if isinstance(icims, str) and icims.isdigit():
        return icims
    if isinstance(icims, int) and not isinstance(icims, bool):
        return str(icims)
    return None


def _amazon_date(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(" ".join(value.split()), "%B %d, %Y").strftime("%Y-%m-%d")
    except ValueError:
        return None


def _amazon_workplace(location: object, normalized: object) -> str:
    text = f"{location or ''} {normalized or ''}".casefold()
    return "remote" if re.search(r"\b(?:virtual|remote)\b", text) else "unknown"


def parse_amazon_item(item: object) -> BoardPosting:
    """One search result. Raises ValueError when it has no title or posting id."""
    if not isinstance(item, dict):
        raise ValueError("not an object")
    title = item.get("title")
    if not isinstance(title, str) or not title.strip():
        raise ValueError("no title")
    posting_id = _amazon_id(item)
    if not posting_id:
        raise ValueError("no posting id")
    path = item.get("job_path")
    url = f"https://www.amazon.jobs{path}" if isinstance(path, str) and path else None
    normalized = item.get("normalized_location")
    location = normalized if isinstance(normalized, str) and normalized else item.get("location")
    location = location if isinstance(location, str) else None
    country = item.get("country_code")
    return BoardPosting(
        ats="amazon",
        board="amazon",
        posting_id=posting_id,
        title=title.strip(),
        url=url,
        location=location,
        city=_city(location),
        country=country if isinstance(country, str) else None,
        workplace=_amazon_workplace(item.get("location"), normalized),
        description=text_from_html(item.get("description")),
        published_at=_amazon_date(item.get("posted_date")),
    )


_AVATURE_ARTICLE = re.compile(
    r'<article\b[^>]*class="[^"]*\barticle--result\b[^"]*"[^>]*>', re.IGNORECASE
)
_AVATURE_H3 = re.compile(r"<h3\b[^>]*>(.*?)</h3>", re.DOTALL | re.IGNORECASE)
_AVATURE_LOCATION = re.compile(
    r'<span[^>]*class="[^"]*\blist-item-location\b[^"]*"[^>]*>(.*?)</span>',
    re.DOTALL | re.IGNORECASE,
)
_AVATURE_SUBTITLE = re.compile(
    r'<div[^>]*class="[^"]*\barticle__header__text__subtitle\b[^"]*"[^>]*>(.*?)</div>',
    re.DOTALL | re.IGNORECASE,
)
_AVATURE_DETAIL_LOCATION = re.compile(
    r"<strong>\s*Locations?\s*</strong>\s*:\s*(.*?)(?:<br\s*/?>|</div>)",
    re.DOTALL | re.IGNORECASE,
)
_AVATURE_FIELD = re.compile(
    r'<span[^>]*data-map="item-title"[^>]*>(.*?)</span>\s*'
    r'<span[^>]*data-map="item-value"[^>]*>(.*?)</span>',
    re.DOTALL | re.IGNORECASE,
)
_AVATURE_WORK_MODEL = re.compile(
    r"<div[^>]*field__label[^>]*>\s*Work Model\s*</div>\s*"
    r"<div[^>]*field__value[^>]*>(.*?)</div>",
    re.DOTALL | re.IGNORECASE,
)
_AVATURE_ITEMPROP = re.compile(
    r'<div[^>]*itemprop="description"[^>]*>(.*?)</div>', re.DOTALL | re.IGNORECASE
)
_AVATURE_DESCRIPTION_HEAD = re.compile(
    r"Description\s*(?:&amp;|&)\s*Requirements\s*</h3>", re.IGNORECASE
)
_AVATURE_JSONLD = re.compile(
    r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>',
    re.DOTALL | re.IGNORECASE,
)
_AVATURE_CREATED = re.compile(r"created\s+(\d{1,2})-([A-Za-z]{3})-(\d{4})", re.IGNORECASE)
_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}  # fmt: skip


def _avature_text(fragment: str | None) -> str | None:
    return " ".join((text_from_html(fragment) or "").split()) or None


def _avature_articles(page: str) -> list[str]:
    """The result items' inner HTML; ValueError if the page is not a search-results page."""
    items = []
    for m in _AVATURE_ARTICLE.finditer(page):
        end = page.find("</article>", m.end())
        if end < 0:
            raise ValueError("result item is not closed")
        items.append(page[m.end() : end])
    if not items and "SearchJobs" not in page:
        raise ValueError("not a search page")
    return items


def _avature_city(location: str | None, metro: Iterable[str]) -> str | None:
    # lululemon writes "Canada · British Columbia · Vancouver"; Workday's splitter wants
    # commas.
    return _workday_city(re.sub(r"[·•]", ",", location or ""), metro)


def _avature_country(location: str | None) -> str | None:
    loc = (location or "").casefold()
    if "canada" in loc:
        return "Canada"
    if "united states" in loc or re.search(r"\busa?\b", loc):
        return "United States"
    return None


def parse_avature_item(segment: str, board: str) -> BoardPosting:
    """One search result. Raises ValueError when it has no title, link or posting id."""
    heading = _AVATURE_H3.search(segment)
    if not heading:
        raise ValueError("no title")
    link = re.search(r'<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>', heading.group(1), re.DOTALL)
    if not link:
        raise ValueError("no link")
    href = html.unescape(link.group(1))
    title = _avature_text(link.group(2))
    if not title:
        raise ValueError("no title")
    m = AVATURE_ID.search(href)
    if not m:
        raise ValueError("no posting id")
    url = urljoin(f"https://{board}/", href)
    # The job page is fetched later, so only a link on the board's own host is used.
    parsed = urlparse(url)
    if parsed.scheme not in ("https", "http") or (parsed.hostname or "") != board.casefold():
        raise ValueError("link to another host")
    location = None
    found = _AVATURE_LOCATION.search(segment) or _AVATURE_SUBTITLE.search(segment)
    if found:
        location = _avature_text(found.group(1))
    return BoardPosting(
        ats="avature",
        board=board,
        posting_id=m.group(1),
        title=title,
        url=url,
        location=location,
        city=_avature_city(location, ()),
        country=_avature_country(location),
    )


def _avature_jsonld(page: str) -> dict | None:
    def objects(data):
        if isinstance(data, list):
            for item in data:
                yield from objects(item)
        elif isinstance(data, dict):
            graph = data.get("@graph")
            if isinstance(graph, list):
                for item in graph:
                    yield from objects(item)
            yield data

    for m in _AVATURE_JSONLD.finditer(page):
        try:
            data = json.loads(html.unescape(m.group(1)))
        except (json.JSONDecodeError, ValueError):
            continue
        for obj in objects(data):
            if not isinstance(obj, dict):
                continue
            types = obj.get("@type")
            types = types if isinstance(types, list) else [types]
            if any(str(t).casefold() == "jobposting" for t in types):
                return obj
    return None


def _avature_jsonld_location(value: object, metro: Iterable[str]) -> str | None:
    places = value if isinstance(value, list) else [value]
    texts = []
    for place in places:
        if isinstance(place, str):
            if place.strip():
                texts.append(place.strip())
            continue
        if not isinstance(place, dict):
            continue
        address = place.get("address") if isinstance(place.get("address"), dict) else {}
        country = address.get("addressCountry")
        if isinstance(country, dict):
            country = country.get("name")
        parts = [address.get("addressLocality"), address.get("addressRegion"), country]
        text = ", ".join(p.strip() for p in parts if isinstance(p, str) and p.strip())
        if text:
            texts.append(text)
    for text in texts:
        if _workday_metro_city(text, metro):
            return text
    return texts[0] if texts else None


def _avature_iso_date(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    s = value.strip()
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})(?:[T ].*)?", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    m = re.fullmatch(r"(\d{1,2})-([A-Za-z]{3})-(\d{4})", s)
    if m and m.group(2).casefold() in _MONTHS:
        return f"{m.group(3)}-{_MONTHS[m.group(2).casefold()]:02d}-{int(m.group(1)):02d}"
    return None


def _avature_detail_jsonld(info: dict, bp: BoardPosting, metro: Iterable[str]) -> BoardPosting:
    title = " ".join(str(info.get("title") or "").split())
    description = info.get("description")
    description = text_from_html(description) if isinstance(description, str) else None
    if not title and not description:
        raise ValueError("not a job page")
    location = _avature_jsonld_location(info.get("jobLocation"), metro) or bp.location
    remote = str(info.get("jobLocationType") or "").casefold()
    workplace = "remote" if "telecommute" in remote or "remote" in remote else "unknown"
    return replace(
        bp,
        title=title or bp.title,
        url=bp.url or (info.get("url") if isinstance(info.get("url"), str) else None),
        location=location,
        city=_avature_city(location, metro) or bp.city,
        country=_avature_country(location) or bp.country,
        workplace=_workday_workplace(workplace, location),
        description=description or bp.description,
        published_at=_avature_iso_date(info.get("datePosted")) or bp.published_at,
    )


def _avature_detail_html(page: str, bp: BoardPosting, metro: Iterable[str]) -> BoardPosting:
    title = None
    for pattern in (
        r'<h2[^>]*class="[^"]*\bsection__text__title\b[^"]*"[^>]*>(.*?)</h2>',
        r'<h2[^>]*class="[^"]*\bbanner__text__title\b[^"]*"[^>]*>(.*?)</h2>',
    ):
        m = re.search(pattern, page, re.DOTALL | re.IGNORECASE)
        if m:
            title = _avature_text(m.group(1))
            if title:
                break
    location = None
    m = _AVATURE_DETAIL_LOCATION.search(page)
    if m:
        location = _avature_text(m.group(1))
    else:
        parts = []
        for label, value in _AVATURE_FIELD.findall(page):
            label = (_avature_text(label) or "").casefold()
            value = _avature_text(value)
            if value and any(k in label for k in ("location", "city", "province", "state")):
                parts.append(value)
        if parts:
            location = ", ".join(parts)
    description = None
    m = _AVATURE_ITEMPROP.search(page)
    if m:
        description = text_from_html(m.group(1))
    if not description:
        head = _AVATURE_DESCRIPTION_HEAD.search(page)
        if head:
            end = page.find("</article>", head.end())
            description = text_from_html(page[head.end() : end if end >= 0 else None])
    if not title and not description:
        raise ValueError("not a job page")
    work_model = _AVATURE_WORK_MODEL.search(page)
    created = _AVATURE_CREATED.search(page)
    return replace(
        bp,
        title=title or bp.title,
        location=location or bp.location,
        city=_avature_city(location, metro) or bp.city,
        country=_avature_country(location) or bp.country,
        workplace=_workday_workplace(
            _avature_text(work_model.group(1)) if work_model else None, location or bp.location
        ),
        description=description or bp.description,
        published_at=(
            _avature_iso_date(f"{created.group(1)}-{created.group(2)}-{created.group(3)}")
            if created
            else None
        )
        or bp.published_at,
    )


def parse_avature_detail(page: str, bp: BoardPosting, metro: Iterable[str]) -> BoardPosting:
    """A JobDetail page: schema.org JSON-LD when the site has it, the HTML fields otherwise."""
    info = _avature_jsonld(page)
    if info is not None:
        return _avature_detail_jsonld(info, bp, metro)
    return _avature_detail_html(page, bp, metro)


def avature_job_path(url: str | None, posting_id: str) -> str | None:
    """The `/…/careers/JobDetail/<slug>/<id>` path of a WorkBC posting's Avature link."""
    if not url:
        return None
    path = urlparse(url).path.rstrip("/")
    m = re.fullmatch(r"/(?:[a-z]{2}_[A-Z]{2}/)?careers/JobDetail/[^/?#]{1,300}/(\d+)", path)
    if not m or m.group(1) != posting_id or ".." in path:
        return None
    return path


def _fetch_avature(
    board: str,
    *,
    terms: Iterable[str],
    metro: Iterable[str],
    keep_ids: set[str],
    keep_paths: dict[str, str],
    have_details: set[str],
    get: Get,
    sleep,
) -> BoardResult:
    res = BoardResult("avature", board)
    host = board.casefold()
    if not AVATURE_HOST.fullmatch(host):
        res.outcome, res.error = "structural", f"not an Avature host: {board!r}"
        return res
    terms = tuple(terms)
    if not terms:
        res.outcome, res.error = "structural", "avature search needs terms"
        return res
    metro = tuple(metro)
    seen: dict[str, BoardPosting] = {}
    for term in terms:
        offset = 0
        pages = 0
        while True:
            pages += 1
            res.url = AVATURE.format(
                host=host, locale=AVATURE_LOCALE, term=quote(term, safe=""),
                limit=AVATURE_PAGE_SIZE, offset=offset,
            )  # fmt: skip
            raw, error, status = _get_with_retries(res.url, get, sleep)
            if raw is None:
                res.outcome, res.error, res.postings = _outcome_for_status(status), error, []
                res.throttled = status == 429
                return res
            page = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
            try:
                items = _avature_articles(page)
            except ValueError as e:
                res.outcome, res.error, res.postings = (
                    "structural", f"unexpected response: {e}", [],
                )  # fmt: skip
                return res
            usable = 0
            for segment in items:
                try:
                    bp = parse_avature_item(segment, host)
                except ValueError:
                    # A single odd item must not lose the board; a page where every item
                    # is unusable is a real format change (below).
                    res.skipped += 1
                    continue
                usable += 1
                seen.setdefault(bp.posting_id, bp)
            if items and not usable:
                res.outcome = "structural"
                res.error = f"unexpected response: all {len(items)} postings on page are unusable"
                res.postings = []
                return res
            offset += len(items)
            if not items or "paginationNextLink" not in page or pages >= AVATURE_MAX_PAGES_PER_TERM:
                break
            sleep(1.0)
        sleep(1.0)
    # Details only for the postings Scout would keep (and any WorkBC posting on the board),
    # not for those whose description is already saved.
    wanted = [
        p
        for p, bp in seen.items()
        if p not in have_details and (p in keep_ids or _workday_keep(bp, terms, metro))
    ]
    for n, posting_id in enumerate(wanted):
        bp = seen[posting_id]
        sleep(1.0)
        raw, _error, status = _get_with_retries(bp.url, get, sleep)
        if raw is None and status == 429:
            res.throttled = True
            res.details_failed += len(wanted) - n
            break
        if raw is None:
            res.details_failed += 1
            continue
        try:
            seen[posting_id] = parse_avature_detail(
                raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw, bp, metro
            )
        except ValueError:
            res.details_failed += 1
    # WorkBC postings the capped search didn't reach: fetch the job page from their link.
    missing = [
        (p, path)
        for p, path in keep_paths.items()
        if p not in seen and p in keep_ids and p not in have_details
    ]
    for posting_id, path in [] if res.throttled else missing:
        sleep(1.0)
        url = f"https://{host}{path}"
        raw, _error, status = _get_with_retries(url, get, sleep)
        if raw is None:
            res.details_failed += 1
            if status == 429:
                res.throttled = True
                break
            continue
        base = BoardPosting("avature", host, posting_id, title="", url=url)
        try:
            seen[posting_id] = parse_avature_detail(
                raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw, base, metro
            )
        except ValueError:
            res.details_failed += 1
    res.postings = list(seen.values())
    res.outcome, res.error = ("ok" if res.postings else "empty"), None
    return res


# --------------------------------------------------------------------------- Brainhunter

_BRAINHUNTER_ROW = re.compile(r"<tr\b[^>]*>(.*?)</tr>", re.DOTALL | re.IGNORECASE)
_BRAINHUNTER_CELL = re.compile(
    r'<div\b[^>]*class="[^"]*\bjoblisttabletext\b[^"]*"[^>]*>(.*?)</div>',
    re.DOTALL | re.IGNORECASE,
)
_BRAINHUNTER_LINK = re.compile(r'<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.DOTALL | re.IGNORECASE)
_BRAINHUNTER_PAGE_NEXT = re.compile(
    r"gotoPage\(\s*(\d+)\s*\)|(?:[?&;]|&amp;)currentPage=(\d+)", re.IGNORECASE
)


def _brainhunter_text(fragment: str | None) -> str | None:
    return " ".join((text_from_html(fragment) or "").split()) or None


def _brainhunter_city(location: str | None, metro: Iterable[str]) -> str | None:
    """City from "Canada-British Columbia-<City>" or a job page's street address."""
    found = _workday_metro_city(location, metro)
    if found:
        return found
    m = re.match(r"^Canada-[^-]+-(.+)$", (location or "").strip())
    if m:
        candidate = " ".join(m.group(1).split())
        if candidate and candidate.casefold() not in ("all", "remote"):
            return candidate
    return _workday_city(location, ())


def _brainhunter_country(location: str | None) -> str | None:
    text = (location or "").casefold()
    if "canada" in text or re.search(r"(?<![a-z])(?:bc|b\.c\.)(?![a-z])|british columbia", text):
        return "Canada"
    return None


def _brainhunter_workplace(value: str | None) -> str:
    """Workplace only from a location or field the site writes, never the description."""
    loc = (value or "").casefold()
    if re.search(r"(?<![a-z])remote(?![a-z])|telecommut", loc):
        return "remote"
    if re.search(r"(?<![a-z])hybrid(?![a-z])", loc):
        return "hybrid"
    if re.search(r"(?<![a-z])(?:on-?site|in-?office)(?![a-z])", loc):
        return "onsite"
    return "unknown"


def _brainhunter_pay(
    value: str | None,
) -> tuple[float | None, float | None, str | None, str | None]:
    text = " ".join((value or "").split())
    nums = re.findall(r"\$\s*([\d,]+(?:\.\d+)?)", text)
    if not nums:
        nums = re.findall(r"\b(?:CAD|USD|EUR|GBP)\s*([\d,]+(?:\.\d+)?)", text, re.I)
    amounts = []
    for n in nums:
        try:
            amounts.append(float(n.replace(",", "")))
        except ValueError:
            pass
    if not amounts:
        return None, None, None, None
    upper = text.upper()
    if re.search(r"\bUSD\b", upper):
        currency = "USD"
    elif re.search(r"\bEUR\b", upper):
        currency = "EUR"
    elif re.search(r"\bGBP\b", upper):
        currency = "GBP"
    elif "$" in text or "CAD" in upper:
        currency = "CAD"  # a Canadian job site; "$" is Canadian dollars
    else:
        currency = None
    lo, hi = (min(amounts), max(amounts)) if len(amounts) > 1 else (amounts[0], None)
    return lo, hi, currency, _period(text)


def parse_brainhunter_item(row: str, board: str) -> BoardPosting:
    """One search result row. Raises ValueError when it has no title link or posting id.

    External site codes (e.g. pl355) have 5 cells: posting date, title link, location
    ("Canada-British Columbia-<City>"), agency, job type. Internal ones (pl359) have 8:
    closing date, job id, title link, department, work site, job location, job type,
    posting date.
    """
    raw_cells = _BRAINHUNTER_CELL.findall(row)
    cells = [_brainhunter_text(c) for c in raw_cells]
    if len(cells) < 3:
        raise ValueError("fewer than 3 cells")
    link = None
    for raw in raw_cells:
        for m in _BRAINHUNTER_LINK.finditer(raw):
            if urlparse(html.unescape(m.group(1))).path.endswith(
                "seekerViewJobDetailAction.do"
            ):
                link = m
                break
        if link:
            break
    if not link:
        raise ValueError("no title link")
    href = html.unescape(link.group(1))
    title = _brainhunter_text(link.group(2))
    if not title:
        raise ValueError("no title")
    parsed = urlparse(href)
    query = {k.lower(): v[0] for k, v in parse_qs(parsed.query).items() if v}
    posting_id = query.get("jobid", "")
    if not posting_id.isdigit():
        raise ValueError("no posting id")
    if len(cells) >= 8:
        location = cells[5] or cells[4] or None
        published_cell = cells[7]
        country = "Canada" if location else None
    else:
        location = cells[2]
        published_cell = cells[0]
        country = _brainhunter_country(location)
    url = BRAINHUNTER_JOB.format(posting_id=posting_id, board=board)
    published_at = _avature_iso_date(published_cell) if published_cell else None
    return BoardPosting(
        ats="brainhunter",
        board=board,
        posting_id=posting_id,
        title=title,
        url=url,
        location=location,
        city=_brainhunter_city(location, ()),
        country=country,
        workplace=_brainhunter_workplace(location),
        published_at=published_at,
    )


def _brainhunter_rows(page: str) -> list[str]:
    """The search result rows; [] for a valid page with no matches.

    Raises ValueError when the page is neither a search-results page nor its empty form.
    """
    if not any(t in page for t in ("job_list_table", "searchResult", "Search Results")):
        raise ValueError("not a search page")
    return [row for row in _BRAINHUNTER_ROW.findall(page) if "joblisttabletext" in row]


def _brainhunter_has_next(page: str, current: int) -> bool:
    for a, b in _BRAINHUNTER_PAGE_NEXT.findall(page):
        n = a or b
        if n.isdigit() and int(n) > current:
            return True
    return False


class _BrainhunterPageParser(HTMLParser):
    """Reads the job page: title, description div and the footer label/value table."""

    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "table"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title_parts: list[str] = []
        self.description_parts: list[str] = []
        self.fields: list[tuple[str, str]] = []
        self._div_depth = 0
        self._title_depth: int | None = None
        self._desc_depth: int | None = None
        self._td_kind: str | None = None
        self._td_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        classes = (dict(attrs).get("class") or "").split()
        if tag == "div":
            self._div_depth += 1
            if "tableheadertext_job_description" in classes and self._title_depth is None:
                self._title_depth = self._div_depth
            if "table_spacing_job_description" in classes and self._desc_depth is None:
                self._desc_depth = self._div_depth
            if self._desc_depth is not None:
                self.description_parts.append("\n")
        elif tag in self.BLOCK and self._desc_depth is not None:
            self.description_parts.append("\n")
        if tag == "td":
            self._finish_td()
            if "job_header_text_bold" in classes:
                self._td_kind, self._td_parts = "bold", []
            elif "job_header_text" in classes:
                self._td_kind, self._td_parts = "value", []

    def handle_endtag(self, tag: str) -> None:
        if tag == "td":
            self._finish_td()
        elif tag == "div":
            if self._desc_depth is not None:
                self.description_parts.append("\n")
            if self._title_depth is not None and self._div_depth == self._title_depth:
                self._title_depth = None
            if self._desc_depth is not None and self._div_depth == self._desc_depth:
                self._desc_depth = None
            if self._div_depth > 0:
                self._div_depth -= 1
        elif tag in self.BLOCK and self._desc_depth is not None:
            self.description_parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._title_depth is not None:
            self.title_parts.append(data)
        if self._desc_depth is not None:
            self.description_parts.append(data)
        if self._td_kind is not None:
            self._td_parts.append(data)

    def _finish_td(self) -> None:
        if self._td_kind is not None:
            text = " ".join("".join(self._td_parts).split())
            if text:
                self.fields.append((self._td_kind, text))
        self._td_kind, self._td_parts = None, []


def _brainhunter_plain(parts: list[str]) -> str | None:
    lines = [re.sub(r"[ \t\xa0]+", " ", line).strip() for line in "".join(parts).splitlines()]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return text[:MAX_DESCRIPTION] or None


def parse_brainhunter_detail(page: str, bp: BoardPosting, metro: Iterable[str]) -> BoardPosting:
    """A Brainhunter job page (HTML; schema.org JSON-LD if a site ever has one)."""
    info = _avature_jsonld(page)
    if info is not None:
        return _avature_detail_jsonld(info, bp, metro)
    parser = _BrainhunterPageParser()
    parser.feed(page)
    parser.close()
    title = " ".join("".join(parser.title_parts).split()) or None
    description = _brainhunter_plain(parser.description_parts)
    if not title and not description:
        raise ValueError("not a job page")
    fields: dict[str, str] = {}
    pending: str | None = None
    for kind, value in parser.fields:
        if kind == "bold":
            pending = value.casefold()
        elif pending is not None:
            fields[pending] = value
            pending = None
    work_site = fields.get("work site")
    location = work_site or bp.location
    workplace = _brainhunter_workplace(work_site)
    if workplace == "unknown":
        for label, value in fields.items():
            if any(k in label for k in ("workplace", "work arrangement", "work model", "remote")):
                workplace = _brainhunter_workplace(value)
                if workplace != "unknown":
                    break
    if workplace == "unknown":
        workplace = _brainhunter_workplace(bp.location)
    pay_min, pay_max, pay_currency, pay_period = _brainhunter_pay(fields.get("salary/rate"))
    return replace(
        bp,
        title=title or bp.title,
        location=location,
        city=_brainhunter_city(location, metro) or bp.city,
        country=_brainhunter_country(location) or bp.country,
        workplace=workplace if workplace != "unknown" else bp.workplace,
        description=description or bp.description,
        pay_min=pay_min if pay_min is not None else bp.pay_min,
        pay_max=pay_max if pay_max is not None else bp.pay_max,
        pay_currency=pay_currency or bp.pay_currency,
        pay_period=pay_period or bp.pay_period,
        published_at=bp.published_at,
    )


def _fetch_brainhunter(
    board: str,
    *,
    terms: Iterable[str],
    metro: Iterable[str],
    keep_ids: set[str],
    keep_paths: dict[str, str],
    have_details: set[str],
    get: Get,
    sleep,
) -> BoardResult:
    res = BoardResult("brainhunter", board)
    board = board.casefold()
    if not BRAINHUNTER_SITE.fullmatch(board):
        res.outcome, res.error = "structural", f"not a Brainhunter site code: {board!r}"
        return res
    terms = tuple(terms)
    metro = tuple(metro)
    searchable = board in BRAINHUNTER_SITE_CODES
    if searchable and not terms:
        res.outcome, res.error = "structural", "brainhunter search needs terms"
        return res
    seen: dict[str, BoardPosting] = {}
    if searchable:
        for term in terms:
            page_no = 1
            while True:
                res.url = BRAINHUNTER.format(
                    board=board, location=BRAINHUNTER_LOCATION_BC,
                    term=quote(term, safe=""), page=page_no,
                )  # fmt: skip
                raw, error, status = _get_with_retries(res.url, get, sleep)
                if raw is None:
                    res.outcome, res.error, res.postings = (
                        _outcome_for_status(status), error, [],
                    )  # fmt: skip
                    res.throttled = status == 429
                    return res
                page = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
                try:
                    rows = _brainhunter_rows(page)
                except ValueError as e:
                    res.outcome, res.error, res.postings = (
                        "structural", f"unexpected response: {e}", [],
                    )  # fmt: skip
                    return res
                usable = 0
                for row in rows:
                    try:
                        bp = parse_brainhunter_item(row, board)
                    except ValueError:
                        res.skipped += 1
                        continue
                    usable += 1
                    seen.setdefault(bp.posting_id, bp)
                if rows and not usable:
                    res.outcome = "structural"
                    res.error = (
                        f"unexpected response: all {len(rows)} postings on page are unusable"
                    )
                    res.postings = []
                    return res
                if (
                    not rows
                    or not _brainhunter_has_next(page, page_no)
                    or page_no >= BRAINHUNTER_MAX_PAGES_PER_TERM
                ):
                    break
                page_no += 1
                sleep(1.0)
            sleep(1.0)
    # Details only for the postings Scout would keep (and any WorkBC posting on the board),
    # not for those whose description is already saved.
    wanted = [
        p
        for p, bp in seen.items()
        if p not in have_details and (p in keep_ids or _workday_keep(bp, terms, metro))
    ]
    for n, posting_id in enumerate(wanted):
        bp = seen[posting_id]
        sleep(1.0)
        raw, _error, status = _get_with_retries(bp.url, get, sleep)
        if raw is None and status == 429:
            res.throttled = True
            res.details_failed += len(wanted) - n
            break
        if raw is None:
            res.details_failed += 1
            continue
        try:
            seen[posting_id] = parse_brainhunter_detail(
                raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw, bp, metro
            )
        except ValueError:
            res.details_failed += 1
    # WorkBC postings not in the search results (other site codes are never searched, and
    # the capped search can miss one): fetch the job page straight from the link's ids.
    missing = [
        p
        for p in keep_ids
        if p not in seen and p not in have_details
    ]
    for posting_id in [] if res.throttled else sorted(missing):
        sleep(1.0)
        url = BRAINHUNTER_JOB.format(posting_id=posting_id, board=board)
        raw, _error, status = _get_with_retries(url, get, sleep)
        if raw is None:
            res.details_failed += 1
            if status == 429:
                res.throttled = True
                break
            continue
        base = BoardPosting("brainhunter", board, posting_id, title="", url=url)
        try:
            seen[posting_id] = parse_brainhunter_detail(
                raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw, base, metro
            )
        except ValueError:
            res.details_failed += 1
    res.postings = list(seen.values())
    res.outcome, res.error = ("ok" if res.postings else "empty"), None
    return res


def parse_ashby(board: str, data: object) -> list[BoardPosting]:
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        raise ValueError("no jobs list")
    out = []
    for i, j in enumerate(data["jobs"]):
        if not isinstance(j, dict) or not j.get("id") or not j.get("title"):
            raise ValueError(f"job {i} has no id or title")
        if j.get("isListed") is False:
            continue
        postal = ((j.get("address") or {}).get("postalAddress")) or {}
        pay = next(
            (
                c
                for c in ((j.get("compensation") or {}).get("summaryComponents") or [])
                if isinstance(c, dict) and c.get("compensationType") == "Salary"
            ),
            {},
        )
        out.append(
            BoardPosting(
                ats="ashby",
                board=board,
                posting_id=str(j["id"]),
                title=" ".join(str(j["title"]).split()),
                url=j.get("jobUrl"),
                location=j.get("location"),
                city=postal.get("addressLocality") or _city(j.get("location")),
                country=postal.get("addressCountry"),
                workplace=_workplace(j.get("workplaceType")),
                description=_clip(j.get("descriptionPlain"))
                or text_from_html(j.get("descriptionHtml")),
                pay_min=_number(pay.get("minValue")),
                pay_max=_number(pay.get("maxValue")),
                pay_currency=pay.get("currencyCode"),
                pay_period=_period(pay.get("interval")),
                published_at=j.get("publishedAt"),
            )
        )
    return out


def parse_greenhouse(board: str, data: object) -> list[BoardPosting]:
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        raise ValueError("no jobs list")
    out = []
    for i, j in enumerate(data["jobs"]):
        if not isinstance(j, dict) or not j.get("id") or not j.get("title"):
            raise ValueError(f"job {i} has no id or title")
        location = (j.get("location") or {}).get("name")
        out.append(
            BoardPosting(
                ats="greenhouse",
                board=board,
                posting_id=str(j["id"]),
                title=" ".join(str(j["title"]).split()),
                url=j.get("absolute_url"),
                location=location,
                city=_city(location),
                workplace="remote" if re.search(r"(?i)\bremote\b", location or "") else "unknown",
                description=text_from_html(j.get("content")),
                published_at=j.get("first_published") or j.get("updated_at"),
            )
        )
    return out


def parse_lever(board: str, data: object) -> list[BoardPosting]:
    if not isinstance(data, list):
        raise ValueError("not a list of postings")
    out = []
    for i, j in enumerate(data):
        if not isinstance(j, dict) or not j.get("id") or not j.get("text"):
            raise ValueError(f"posting {i} has no id or text")
        cats = j.get("categories") or {}
        parts = [j.get("descriptionPlain") or ""]
        for item in j.get("lists") or []:
            if isinstance(item, dict):
                parts.append(
                    f"{item.get('text') or ''}\n{text_from_html(item.get('content')) or ''}"
                )
        parts.append(j.get("additionalPlain") or "")
        salary = j.get("salaryRange") or {}
        created = j.get("createdAt")
        published = (
            datetime.fromtimestamp(created / 1000, UTC).isoformat()
            if isinstance(created, (int, float)) and not isinstance(created, bool)
            else None
        )
        out.append(
            BoardPosting(
                ats="lever",
                board=board,
                posting_id=str(j["id"]),
                title=" ".join(str(j["text"]).split()),
                url=j.get("hostedUrl"),
                location=cats.get("location"),
                city=_city(cats.get("location")),
                country=j.get("country"),
                workplace=_workplace(j.get("workplaceType")),
                description=_clip("\n\n".join(p for p in parts if p.strip())),
                pay_min=_number(salary.get("min")),
                pay_max=_number(salary.get("max")),
                pay_currency=salary.get("currency"),
                pay_period=_period(salary.get("interval")),
                published_at=published,
            )
        )
    return out


PARSERS = {"ashby": parse_ashby, "greenhouse": parse_greenhouse, "lever": parse_lever}
URLS = {"ashby": [ASHBY], "greenhouse": [GREENHOUSE], "lever": [LEVER, LEVER_EU]}


# --------------------------------------------------------------------------- Workday

_COUNTRIES = {
    "canada", "united states", "united states of america", "usa", "us", "united kingdom",
    "uk", "ireland", "australia", "new zealand", "india", "germany", "france", "spain",
    "netherlands", "singapore", "japan", "china", "brazil", "mexico",
}  # fmt: skip
_REGIONS = {
    "bc", "b.c.", "british columbia", "ab", "alberta", "on", "ontario", "qc", "quebec",
    "québec", "mb", "manitoba", "sk", "saskatchewan", "ns", "nova scotia", "nb",
    "new brunswick", "nl", "newfoundland", "pe", "prince edward island", "yt", "yukon",
    "nt", "northwest territories", "nu", "nunavut", "ca", "wa", "or", "tx", "ny",
}  # fmt: skip


def _workday_metro_city(location: str | None, metro: Iterable[str]) -> str | None:
    """The configured metro municipality named in `location`, in config spelling."""
    text = (location or "").casefold()
    for name in metro:
        key = classify.norm_city(name)
        if key and re.search(rf"(?<![a-z0-9]){re.escape(key)}(?![a-z0-9])", text):
            return name
    return None


def _workday_city(location: str | None, metro: Iterable[str]) -> str | None:
    """City from Workday's location text, which puts the parts in no fixed order:
    "Canada, BC, Vancouver", "Burnaby, British Columbia, Canada", "USA, CA, Pleasanton".
    A configured metro name wins; otherwise the first part that is not a country or region.
    """
    if re.fullmatch(r"\d+\s+locations?", (location or "").strip(), re.IGNORECASE):
        return None  # the list only says "4 Locations"; the detail names them
    found = _workday_metro_city(location, metro)
    if found:
        return found
    for part in re.split(r"[,;/|()]|\s+-\s+", location or ""):
        part = " ".join(part.split()).strip(" .")
        key = part.casefold()
        if (
            part
            and key not in _COUNTRIES
            and key not in _REGIONS
            and not re.fullmatch(r"[A-Z]{2}", part)
        ):
            return part
    return None


def _workday_id(external_path: str) -> str | None:
    """The posting id `links.py` takes: the part after the last `_` in the job slug."""
    slug = [s for s in external_path.split("/") if s]
    if not slug:
        return None
    return slug[-1].rsplit("_", 1)[1] if "_" in slug[-1] else slug[-1]


def _workday_workplace(remote_type: object, location: str | None) -> str:
    workplace = _workplace(remote_type)
    if workplace != "unknown":
        return workplace
    if str(remote_type or "").casefold().strip() == "flex":
        return "hybrid"  # Workday's "Flex" is a flexible, usually hybrid, arrangement
    loc = (location or "").casefold()
    if "remote" in loc:
        return "remote"
    if "hybrid" in loc:
        return "hybrid"
    return "unknown"


def _workday_date(value: object) -> str | None:
    return value if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) else None


def _workday_place(info: dict, bp: BoardPosting, metro: Iterable[str]) -> str | None:
    """The first of the posting's locations that is Metro Vancouver, then remote, then the
    main one. A multi-location posting may name Vancouver only in `additionalLocations`."""
    extra = info.get("additionalLocations")
    candidates = [info.get("location"), *(extra if isinstance(extra, list) else [])]
    candidates = [str(c) for c in candidates if c]
    for location in candidates:
        if _workday_metro_city(location, metro):
            return location
    for location in candidates:
        if "remote" in location.casefold():
            return location
    return candidates[0] if candidates else bp.location


def _workday_detail(info: dict, bp: BoardPosting, metro: Iterable[str]) -> BoardPosting:
    location = _workday_place(info, bp, metro)
    country = info.get("country")
    country_name = country.get("descriptor") if isinstance(country, dict) else None
    if "canada" in (location or "").casefold():
        country_name = "Canada"
    return replace(
        bp,
        title=" ".join(str(info.get("title") or bp.title).split()),
        url=info.get("externalUrl") or bp.url,
        location=location,
        city=_workday_city(location, metro) or bp.city,
        country=country_name or bp.country,
        workplace=_workday_workplace(info.get("remoteType"), location),
        description=text_from_html(info.get("jobDescription")),
        published_at=_workday_date(info.get("startDate")) or bp.published_at,
    )


def _workday_country_facet(facets: object, country: str = WORKDAY_COUNTRY) -> dict | None:
    """`appliedFacets` limiting a search to one country, from a search response's `facets`.

    The country facet is either top level (`{"facetParameter": "locationCountry", "values":
    [{"descriptor": "Canada", "id": "…"}]}`) or inside a group such as `locationMainGroup`.
    None if the board doesn't offer it, or lists no job in that country.
    """
    stack = list(facets) if isinstance(facets, list) else []
    while stack:
        facet = stack.pop(0)
        if not isinstance(facet, dict) or not isinstance(facet.get("values"), list):
            continue
        param, values = facet.get("facetParameter"), facet["values"]
        if isinstance(param, str) and "country" in param.casefold() and _FACET_ID.fullmatch(param):
            for v in values:
                if (
                    isinstance(v, dict)
                    and str(v.get("descriptor", "")).strip().casefold() == country.casefold()
                    and isinstance(v.get("id"), str)
                    and _FACET_ID.fullmatch(v["id"])
                ):
                    return {param: [v["id"]]}
        stack.extend(v for v in values if isinstance(v, dict) and "facetParameter" in v)
    return None


def _workday_path_location(path: str) -> str | None:
    """Location from `externalPath` when the list item omits `locationsText`.

    Workday paths put the location first: `/job/Vancouver-40-King-St-W/Posting_R1` or
    `/job/British-Columbia---Vancouver/Posting_R1`. accenture returns no location text in
    search results, so without this every posting looks locationless and none is kept.
    """
    parts = [p for p in path.split("/") if p]
    if len(parts) >= 2 and parts[0] == "job":
        return " ".join(parts[1].replace("-", " ").split())
    return None


_WORKDAY_PATH = re.compile(r"/job/[^/?#\s]{1,200}/[^/?#\s]{1,300}")


def workday_job_path(url: str | None, posting_id: str) -> str | None:
    """`/job/<location>/<slug>_<id>` from a WorkBC posting's Workday link, if it is one for
    this posting id. Links look like `https://{tenant}.wd3.myworkdayjobs.com/[en-US/]{site}/job/…`.
    """
    if not url:
        return None
    path = urlparse(url).path
    i = path.find("/job/")
    if i < 0:
        return None
    path = path[i:].rstrip("/")
    if not _WORKDAY_PATH.fullmatch(path) or ".." in path or _workday_id(path) != posting_id:
        return None
    return path


def _workday_list_item(
    board: str, host: str, site: str, item: object, metro: Iterable[str], index: int
) -> tuple[BoardPosting, str]:
    if not isinstance(item, dict) or not item.get("title") or not item.get("externalPath"):
        raise ValueError(f"posting {index} has no title or externalPath")
    path = str(item["externalPath"])
    posting_id = _workday_id(path)
    if not posting_id:
        raise ValueError(f"posting {index} has no posting id")
    location = item.get("locationsText") or _workday_path_location(path)
    bp = BoardPosting(
        ats="workday",
        board=board,
        posting_id=posting_id,
        title=" ".join(str(item["title"]).split()),
        url=f"https://{host}/{site}{path}",
        location=location,
        city=_workday_city(location, metro),
        workplace="remote" if "remote" in str(location or "").casefold() else "unknown",
    )
    return bp, path


def _workday_keep(bp: BoardPosting, terms: Iterable[str], metro: Iterable[str]) -> bool:
    """Would Scout keep this posting? (a superset covering WorkBC-linked postings)."""
    if not classify.term_hits(bp.title, terms):
        return False
    location = str(bp.location or "")
    if _workday_metro_city(location, metro):
        return True
    # "4 Locations" may include Vancouver; fetch the detail to find out.
    if re.fullmatch(r"\d+\s+locations?", location.strip(), re.IGNORECASE):
        return True
    loc = location.casefold()
    if "remote" not in loc:
        return False
    if "canada" in loc:
        return True
    # Remote with no country named is treated like the other boards (remote, unstated).
    return not any(re.search(rf"(?<![a-z]){re.escape(c)}(?![a-z])", loc) for c in _COUNTRIES)


def _outcome_for_status(status: int | None) -> str:
    if status in (401, 403):
        return "restricted"
    if status is None or status == 429 or status >= 500:
        return "transient"
    return "structural"


def _fetch_amazon(board: str, *, terms: Iterable[str], get: Get, sleep) -> BoardResult:
    res = BoardResult("amazon", board)
    terms = tuple(terms)
    if not terms:
        res.outcome, res.error = "structural", "amazon search needs terms"
        return res
    seen: dict[str, BoardPosting] = {}
    for term in terms:
        offset = 0
        while True:
            res.url = AMAZON.format(
                term=quote(term, safe=""), limit=AMAZON_PAGE_SIZE, offset=offset
            )
            raw, error, status = _get_with_retries(res.url, get, sleep)
            if raw is None:
                res.outcome, res.error, res.postings = _outcome_for_status(status), error, []
                return res
            try:
                data = json.loads(raw)
            except (json.JSONDecodeError, UnicodeDecodeError) as e:
                res.outcome, res.error, res.postings = "structural", f"unexpected response: {e}", []
                return res
            total = data.get("hits") if isinstance(data, dict) else None
            items = data.get("jobs") if isinstance(data, dict) else None
            if (
                not isinstance(data, dict)
                or not isinstance(items, list)
                or not isinstance(total, int)
                or isinstance(total, bool)
            ):
                res.outcome = "structural"
                res.error = "unexpected response: no jobs list or hits count"
                res.postings = []
                return res
            usable = 0
            for item in items:
                try:
                    bp = parse_amazon_item(item)
                except ValueError:
                    res.skipped += 1
                    continue
                usable += 1
                seen.setdefault(bp.posting_id, bp)
            if items and not usable:
                res.outcome = "structural"
                res.error = f"unexpected response: all {len(items)} postings on page are unusable"
                res.postings = []
                return res
            offset += AMAZON_PAGE_SIZE
            if len(items) < AMAZON_PAGE_SIZE or offset >= total:
                break
            sleep(1.0)
        sleep(1.0)
    res.postings = list(seen.values())
    res.outcome, res.error = ("ok" if res.postings else "empty"), None
    return res


def _fetch_workday(
    board: str,
    *,
    host: str | None,
    terms: Iterable[str],
    metro: Iterable[str],
    keep_ids: set[str],
    keep_paths: dict[str, str],
    have_details: set[str],
    get: Get,
    post: Post,
    sleep,
) -> BoardResult:
    res = BoardResult("workday", board)
    tenant, slash, site = board.partition("/")
    if not host or not slash or not tenant or not site:
        res.outcome, res.error = "structural", "workday board needs tenant/site and a host"
        return res
    if not WORKDAY_HOST.fullmatch(host):
        res.outcome, res.error = "structural", f"not a Workday host: {host!r}"
        return res
    terms = tuple(terms)
    if not terms:
        res.outcome, res.error = "structural", "workday search needs terms"
        return res
    metro = tuple(metro)
    search = WORKDAY.format(host=host, tenant=tenant, site=site)
    res.url = search
    seen: dict[str, BoardPosting] = {}
    paths: dict[str, str] = {}
    applied: dict = {}
    for term in terms:
        offset = 0
        pages = 0
        while True:
            pages += 1
            body = json.dumps(
                {"appliedFacets": applied, "limit": WORKDAY_PAGE_SIZE, "offset": offset,
                 "searchText": term}
            ).encode()  # fmt: skip
            data, raw, error, status = _post_json_with_retries(search, body, post, sleep)
            if raw is None:
                res.outcome, res.error, res.postings = _outcome_for_status(status), error, []
                res.throttled = status == 429
                return res
            if data is None:
                res.outcome, res.error, res.postings = "structural", error, []
                return res
            if not isinstance(data, dict) or not isinstance(data.get("jobPostings"), list):
                res.outcome = "structural"
                res.error = "unexpected response: no jobPostings list"
                res.postings = []
                return res
            if not applied and offset == 0:
                # A first page tells whether the board can be limited to Canada. If so, this
                # term starts again with the facet; nothing from this page is kept. Facets
                # list only countries with hits for the term, so each term looks until one
                # finds it.
                country = _workday_country_facet(data.get("facets"))
                if country:
                    applied = country
                    offset, pages = 0, 0
                    sleep(1.0)
                    continue
            items = data["jobPostings"]
            usable = 0
            for i, item in enumerate(items):
                try:
                    bp, path = _workday_list_item(board, host, site, item, metro, i)
                except ValueError:
                    # Workday sometimes returns an odd item. Skip it: one bad item must not
                    # lose the board. A page where *every* item is unusable is a real
                    # format change, handled below.
                    res.skipped += 1
                    continue
                usable += 1
                if bp.posting_id not in seen:
                    seen[bp.posting_id] = bp
                    paths[bp.posting_id] = path
            if items and not usable:
                res.outcome = "structural"
                res.error = f"unexpected response: all {len(items)} postings on page are unusable"
                res.postings = []
                return res
            offset += WORKDAY_PAGE_SIZE
            total = data.get("total")
            if (
                len(items) < WORKDAY_PAGE_SIZE
                or (isinstance(total, int) and not isinstance(total, bool) and offset >= total)
                or pages >= WORKDAY_MAX_PAGES_PER_TERM
            ):
                break
            sleep(1.0)
        sleep(1.0)
    # Details only for the postings Scout would keep (and any WorkBC posting on the board).
    # Not for those whose details are already saved: the update keeps them.
    wanted = [
        p
        for p, bp in seen.items()
        if p not in have_details and (p in keep_ids or _workday_keep(bp, terms, metro))
    ]
    for n, posting_id in enumerate(wanted):
        bp = seen[posting_id]
        sleep(1.0)
        url = WORKDAY_JOB.format(host=host, tenant=tenant, site=site, path=paths[posting_id])
        raw, _error, status = _get_with_retries(url, get, sleep)
        if raw is None and status == 429:
            # Throttled: the other detail pages would only collect 429s too and keep the
            # throttle going. Keep the list's fields for all of them.
            res.throttled = True
            res.details_failed += len(wanted) - n
            break
        if raw is None:  # keep the list's fields; one bad detail must not lose the board
            res.details_failed += 1
            continue
        try:
            info = json.loads(raw).get("jobPostingInfo")
        except (json.JSONDecodeError, UnicodeDecodeError, AttributeError):
            info = None
        if isinstance(info, dict):
            seen[posting_id] = _workday_detail(info, bp, metro)
        else:
            res.details_failed += 1
    # WorkBC postings the capped search didn't reach (a big board with no Canada facet ranks
    # them past the first pages): their detail page straight from the WorkBC link.
    missing = [
        (p, path)
        for p, path in keep_paths.items()
        if p not in seen and p in keep_ids and p not in have_details
    ]
    for posting_id, path in [] if res.throttled else missing:
        sleep(1.0)
        url = WORKDAY_JOB.format(host=host, tenant=tenant, site=site, path=path)
        raw, _error, status = _get_with_retries(url, get, sleep)
        if raw is None:
            res.details_failed += 1
            if status == 429:
                res.throttled = True
                break
            continue
        try:
            info = json.loads(raw).get("jobPostingInfo")
        except (json.JSONDecodeError, UnicodeDecodeError, AttributeError):
            info = None
        if not isinstance(info, dict) or not str(info.get("title") or "").strip():
            res.details_failed += 1
            continue
        base = BoardPosting(
            "workday", board, posting_id, title="", url=f"https://{host}/{site}{path}",
            location=_workday_path_location(path),
        )  # fmt: skip
        seen[posting_id] = _workday_detail(info, base, metro)
    res.postings = list(seen.values())
    res.outcome, res.error = ("ok" if res.postings else "empty"), None
    return res


def _retry(call: Callable[[], bytes], sleep) -> tuple[bytes | None, str | None, int | None]:
    """(body, error, http_status)"""
    error, status = None, None
    for attempt in range(RETRIES + 1):
        wait = RETRY_WAIT * (attempt + 1)
        try:
            return call(), None, None
        except HttpError as e:
            status, error = e.status, f"HTTP {e.status}"
            if e.status not in (429,) and e.status < 500:
                return None, error, status
            if e.status == 429 and e.retry_after is not None:
                # A throttling board names how long to wait; honour it (capped) instead of
                # coming back too early and collecting another 429.
                wait = min(max(wait, e.retry_after), MAX_RETRY_AFTER)
        except TransportError as e:
            status, error = None, str(e)
        if attempt < RETRIES:
            sleep(wait)
    return None, error, status


def _get_with_retries(url: str, get: Get, sleep) -> tuple[bytes | None, str | None, int | None]:
    return _retry(lambda: get(url), sleep)


def _post_with_retries(
    url: str, body: bytes, post: Post, sleep
) -> tuple[bytes | None, str | None, int | None]:
    return _retry(lambda: post(url, body), sleep)


def _post_json_with_retries(
    url: str, body: bytes, post: Post, sleep
) -> tuple[object | None, bytes | None, str | None, int | None]:
    """POST and parse JSON, retrying a body that isn't JSON.

    Workday answers a search with an HTML maintenance/outage page, or occasionally with an
    empty body, while the tenant is down or a request is throttled. That is not a format
    change, so retry it like a 5xx; only a body that stays non-JSON is structural.
    Returns (parsed, body, error, http_status); parsed is None on failure.
    """
    raw, error, status = None, None, None
    for attempt in range(RETRIES + 1):
        raw, error, status = _post_with_retries(url, body, post, sleep)
        if raw is None:
            return None, raw, error, status
        try:
            return json.loads(raw), raw, None, None
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            error = f"unexpected response: {e}"
        if attempt < RETRIES:
            sleep(RETRY_WAIT * (attempt + 1))
    return None, raw, error, status


def fetch_board(
    ats: str,
    board: str,
    *,
    get: Get = http_get,
    post: Post = http_post,
    sleep=time.sleep,
    host: str | None = None,
    terms: Iterable[str] = (),
    metro: Iterable[str] = (),
    keep_ids: Iterable[str] = (),
    keep_paths: dict[str, str] | None = None,
    have_details: Iterable[str] = (),
) -> BoardResult:
    """Fetch and parse one board. Never raises for HTTP or data problems.

    `host` is used by Workday only (it comes from a posting's link or the employer); `terms`,
    `metro`, `keep_ids`, `keep_paths` and `have_details` are used by Workday, Avature and
    Brainhunter and come from the search config and saved postings (`keep_paths`: posting id
    -> the board path of a WorkBC posting's link, `/job/…` for Workday or
    `/…/careers/JobDetail/…` for Avature; `have_details`: posting ids whose details are
    already saved, so no detail page for them). `brainhunter` uses `keep_ids` not
    `keep_paths` (the job page URL is built from the site code and job id).
    """
    if ats not in SUPPORTED:
        return BoardResult(ats, board, "structural", error=f"unsupported ATS {ats!r}")
    if ats == "amazon":
        return _fetch_amazon(board, terms=terms, get=get, sleep=sleep)
    if ats == "workday":
        return _fetch_workday(
            board, host=host, terms=terms, metro=metro, keep_ids=set(keep_ids),
            keep_paths=dict(keep_paths or {}), have_details=set(have_details),
            get=get, post=post, sleep=sleep,
        )  # fmt: skip
    if ats == "avature":
        return _fetch_avature(
            board, terms=terms, metro=metro, keep_ids=set(keep_ids),
            keep_paths=dict(keep_paths or {}), have_details=set(have_details),
            get=get, sleep=sleep,
        )  # fmt: skip
    if ats == "brainhunter":
        return _fetch_brainhunter(
            board, terms=terms, metro=metro, keep_ids=set(keep_ids),
            keep_paths=dict(keep_paths or {}), have_details=set(have_details),
            get=get, sleep=sleep,
        )  # fmt: skip
    res = BoardResult(ats, board)
    raw = None
    for template in URLS[ats]:
        res.url = template.format(board=quote(board, safe=""))
        raw, error, status = _get_with_retries(res.url, get, sleep)
        if raw is not None:
            break
        if status == 404:  # try the next host (Lever EU) or report the board as gone
            res.outcome, res.error = "structural", "board not found (HTTP 404)"
            continue
        res.outcome = (
            "restricted"
            if status in (401, 403)
            else ("structural" if status and status < 500 and status != 429 else "transient")
        )
        res.error = error
        return res
    if raw is None:
        return res
    try:
        res.postings = PARSERS[ats](board, json.loads(raw))
    except (ValueError, json.JSONDecodeError, UnicodeDecodeError) as e:
        res.outcome, res.error, res.postings = "structural", f"unexpected response: {e}", []
        return res
    res.outcome, res.error = ("ok" if res.postings else "empty"), None
    return res


def greenhouse_board_candidates(
    employer_name: str | None, employer_norm: str | None, link_host: str | None
) -> list[str]:
    """Likely board names for an employer, most likely first (at most 4)."""
    out: list[str] = []

    def add(c: str | None) -> None:
        c = (c or "").strip("-")
        if c and c not in out:
            out.append(c)

    words = (employer_norm or "").split()
    if words:
        add("".join(words))
        add("-".join(words))
        add(words[0])
    if link_host:
        parts = [p for p in link_host.split(".") if p not in ("www", "careers", "jobs")]
        if len(parts) >= 2:
            add(parts[-2])
    return out[:4]


def find_greenhouse_board(
    gh_jid: str, candidates: list[str], *, get: Get = http_get, sleep=time.sleep, delay=1.0
) -> str | None:
    """The first candidate board on which job `gh_jid` exists, or None."""
    for n, board in enumerate(candidates):
        if n:
            sleep(delay)
        url = GREENHOUSE_JOB.format(board=quote(board, safe=""), job_id=quote(gh_jid, safe=""))
        raw, _error, _status = _get_with_retries(url, get, sleep)
        if raw is None:
            continue
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if isinstance(data, dict) and str(data.get("id")) == str(gh_jid):
            return board
    return None


def host_of(url: str | None) -> str | None:
    return urlparse(url).netloc.lower() if url else None
