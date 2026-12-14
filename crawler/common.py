"""Shared pieces: polite fetching with robots.txt checks, parsing helpers, the event record."""
from __future__ import annotations

import gzip
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser

USER_AGENT = "IndiaRaceCalendarBot/0.1 (+running race calendar; respects robots.txt)"
IST = timezone(timedelta(hours=5, minutes=30))

# Sites we never crawl, whatever robots.txt says for our user agent. Each is reported in skipped.json.
SKIP_HOSTS = {
    "indiarunning.com": "robots.txt blocks AI and data crawlers (ClaudeBot, GPTBot, CCBot, Diffbot) and /api; treated as an opt-out",
    "racesindia.com": "robots.txt blocks AI crawlers by name (GPTBot, ClaudeBot, CCBot and others); treated as an opt-out",
    "ahotu.com": "Cloudflare bot challenge (HTTP 403) on listing pages",
    "itra.run": "automated fetches refused in testing",
    "townscript.com": "service shut down; pages show a closure notice",
}

RUNNING_WORDS = re.compile(
    r"marathon|\bhalf\b|\brun\b|\bruns\b|running|\btrail|ultra|\b\d+\s?k\b|\b\d+\s?km\b|athon\b|walkathon|\bdash\b|sky\s?race|vertical kilometer",
    re.I,
)
NOT_RUNNING = re.compile(r"cycl|bike|ride\b|swim|triathlon|duathlon|obstacle|hyrox|trek(?!.*run)|rc racing|kart|cricket|football|chess", re.I)


class Skip(Exception):
    """Raised when a URL must not be fetched (robots.txt or skip list)."""


class Fetcher:
    def __init__(self, delay: float = 2.0, timeout: int = 30):
        self.delay = delay
        self.timeout = timeout
        self._last: dict[str, float] = {}
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self.skipped: dict[str, str] = {}
        self.errors: list[dict] = []
        self._pages: dict[str, str] = {}  # pages read this run, so details and thumbs don't fetch a page twice

    @staticmethod
    def host(url: str) -> str:
        h = urllib.parse.urlsplit(url).hostname or ""
        return h[4:] if h.startswith("www.") else h

    def _robots_for(self, url: str):
        parts = urllib.parse.urlsplit(url)
        key = f"{parts.scheme}://{parts.netloc}"
        if key not in self._robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                body = self._raw(key + "/robots.txt", check=False)
                rp.parse(body.decode("utf-8", "replace").splitlines())
            except urllib.error.HTTPError as e:
                if e.code in (401, 403):
                    rp.disallow_all = True
                else:
                    rp.allow_all = True
            except Exception:
                rp.allow_all = True  # unreachable robots.txt: the fetch itself will fail if the site is down
            self._robots[key] = rp
        return self._robots[key]

    def allowed(self, url: str) -> bool:
        host = self.host(url)
        for skip, why in SKIP_HOSTS.items():
            if host == skip or host.endswith("." + skip):
                self.skipped.setdefault(skip, why)
                return False
        rp = self._robots_for(url)
        if not rp.can_fetch(USER_AGENT, url):
            self.skipped.setdefault(url, "disallowed by robots.txt")
            return False
        return True

    def _raw(self, url: str, check: bool = True, accept: str = "*/*") -> bytes:
        if check and not self.allowed(url):
            raise Skip(url)
        host = self.host(url)
        wait = self.delay - (time.time() - self._last.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept, "Accept-Encoding": "gzip"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                body = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
        finally:
            self._last[host] = time.time()
        return body

    def text(self, url: str) -> str:
        if url not in self._pages:
            if len(self._pages) > 300:
                self._pages.pop(next(iter(self._pages)))
            self._pages[url] = self._raw(url, accept="text/html,application/xml;q=0.9,*/*;q=0.8").decode("utf-8", "replace")
        return self._pages[url]

    def json(self, url: str):
        return json.loads(self._raw(url, accept="application/json"))

    def safe(self, fn, url: str, source: str):
        """Call fn(url); record failures instead of crashing the run."""
        try:
            return fn(url)
        except Skip:
            return None
        except Exception as e:  # noqa: BLE001 - one bad page must not stop a crawl
            self.errors.append({"source": source, "url": url, "error": f"{type(e).__name__}: {e}"[:300]})
            return None


# ---------- parsing helpers ----------

class LinkParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self._href = None
        self._text: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._text = []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href:
            self.links.append((self._href, " ".join("".join(self._text).split())))
            self._href = None


def links(html: str, base: str) -> list[tuple[str, str]]:
    p = LinkParser()
    p.feed(html)
    out = []
    for href, txt in p.links:
        if href.startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        out.append((urllib.parse.urljoin(base, href).split("#")[0], txt))
    return out


def jsonld_events(html: str) -> list[dict]:
    """Every schema.org Event (or subtype) in the page's JSON-LD blocks."""
    out = []
    for block in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', html, re.S | re.I):
        try:
            data = json.loads(block.strip())
        except json.JSONDecodeError:
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            item = stack.pop(0)
            if isinstance(item, list):
                stack.extend(item)
                continue
            if not isinstance(item, dict):
                continue
            t = item.get("@type")
            types = t if isinstance(t, list) else [t]
            if any(isinstance(x, str) and x.endswith("Event") for x in types):
                out.append(item)
            else:  # look inside @graph, ItemList items and other containers
                stack.extend(v for v in item.values() if isinstance(v, (dict, list)))
    # pages often repeat the same block; keep one per @id/name+date
    seen, uniq = set(), []
    for e in out:
        k = e.get("@id") or (e.get("name"), e.get("startDate"))
        if k not in seen:
            seen.add(k)
            uniq.append(e)
    return uniq


def next_data(html: str):
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    return json.loads(m.group(1)) if m else None


def strip_html(h: str | None) -> str:
    t = re.sub(r"<[^>]+>", " ", h or "")
    for a, b in (("&nbsp;", " "), ("&amp;", "&"), ("&#39;", "'"), ("&quot;", '"')):
        t = t.replace(a, b)
    return " ".join(t.split())


DIST_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(k\b|km\b|kms\b|kilomet\w*|miles?\b|mi\b)", re.I)


def distances(text: str) -> list[float]:
    out: list[float] = []

    def add(v):
        if 1 <= v <= 500 and not any(abs(v - o) < 0.5 for o in out):
            out.append(v)

    for num, unit in DIST_RE.findall(text or ""):
        v = float(num)
        if unit.lower().startswith("mi"):
            v = round(v * 1.609, 1)
        add(v)
    if re.search(r"half[\s-]?marathon", text or "", re.I):
        add(21.1)
    if re.search(r"(?<!half )(?<!half-)\bfull marathon\b", text or "", re.I):
        add(42.2)
    return sorted(int(v) if v == int(v) else v for v in out)


def to_ist_date(value) -> str | None:
    """ISO datetime/date string -> YYYY-MM-DD in India time."""
    if not value:
        return None
    s = str(value).strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return s
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        m = re.match(r"(\d{4}-\d{2}-\d{2})", s)
        return m.group(1) if m else None
    if dt.tzinfo is None:
        return dt.date().isoformat()
    return dt.astimezone(IST).date().isoformat()


MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def parse_human_date(s: str) -> str | None:
    """'6 Dec 2026', 'Sun, 31 Jan 2027', 'January 24, 2027' -> ISO date."""
    s = s.replace(",", " ")
    m = re.search(r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3})[a-z]*\.?\s+(\d{4})", s)
    if m:
        d, mon, y = m.groups()
    else:
        m = re.search(r"([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?\s+(\d{4})", s)
        if not m:
            return None
        mon, d, y = m.groups()
    mi = MONTHS.get(mon.lower())
    if not mi:
        return None
    try:
        return date(int(y), mi, int(d)).isoformat()
    except ValueError:
        return None


STATES = [
    "Andhra Pradesh", "Arunachal Pradesh", "Assam", "Bihar", "Chhattisgarh", "Goa", "Gujarat", "Haryana",
    "Himachal Pradesh", "Jharkhand", "Karnataka", "Kerala", "Madhya Pradesh", "Maharashtra", "Manipur",
    "Meghalaya", "Mizoram", "Nagaland", "Odisha", "Punjab", "Rajasthan", "Sikkim", "Tamil Nadu", "Telangana",
    "Tripura", "Uttar Pradesh", "Uttarakhand", "West Bengal", "Delhi", "Jammu and Kashmir", "Ladakh",
    "Puducherry", "Chandigarh",
]


CITY_STATE = {
    "mumbai": "Maharashtra", "pune": "Maharashtra", "thane": "Maharashtra", "nagpur": "Maharashtra", "nashik": "Maharashtra",
    "bengaluru": "Karnataka", "bangalore": "Karnataka", "mysuru": "Karnataka", "hyderabad": "Telangana",
    "chennai": "Tamil Nadu", "coimbatore": "Tamil Nadu", "kolkata": "West Bengal", "ahmedabad": "Gujarat",
    "surat": "Gujarat", "vadodara": "Gujarat", "jaipur": "Rajasthan", "kochi": "Kerala", "trivandrum": "Kerala",
    "thiruvananthapuram": "Kerala", "lucknow": "Uttar Pradesh", "kanpur": "Uttar Pradesh", "meerut": "Uttar Pradesh",
    "noida": "Uttar Pradesh", "gurgaon": "Haryana", "gurugram": "Haryana", "faridabad": "Haryana",
    "dehradun": "Uttarakhand", "bhopal": "Madhya Pradesh", "indore": "Madhya Pradesh", "guwahati": "Assam",
    "visakhapatnam": "Andhra Pradesh", "chandigarh": "Chandigarh",
}


def find_state(text: str) -> str | None:
    t = (text or "").lower()
    if "keralam" in t:
        return "Kerala"
    if "new delhi" in t or re.search(r"\bdelhi\b", t):
        return "Delhi"
    hits = [s for s in STATES if re.search(rf"\b{re.escape(s.lower())}\b", t)]  # "Atal Bihari" is not Bihar
    for c, s in CITY_STATE.items():
        if re.search(rf"\b{c}\b", t) and (not hits or s in hits):
            return s  # a known city beats a state name found elsewhere in the address
    if hits:
        return hits[0]
    for c, s in CITY_STATE.items():
        if re.search(rf"\b{c}\b", t):
            return s
    return None


def title_case(s: str | None) -> str | None:
    if not s:
        return s
    return s if not s.isupper() else re.sub(r"\b\w+", lambda m: m.group(0)[0] + m.group(0)[1:].lower(), s)


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")[:80]


@dataclass
class Event:
    """One race edition, in the calendar page's events-data format plus extra fields."""
    name: str
    start: str
    source: str
    url: str
    organiser: str | None = None
    end: str | None = None
    city: str | None = None
    state: str | None = None
    terrain: str | None = None          # road | trail
    distancesKm: list = field(default_factory=list)
    regClose: str | None = None
    regCloseConfirmed: bool = False
    regCloseBasis: str = "none"
    regUrl: str | None = None
    priceFromInr: float | None = None
    regStatus: str = "unknown"          # open | closed | sold_out | unknown
    perDistanceClose: list = field(default_factory=list)
    sourceUrl: str | None = None
    sources: list = field(default_factory=list)
    id: str | None = None
    thumb: str | None = None            # thumbs/<id>.webp, made by crawler.thumbs
    thumbCredit: str | None = None      # page the image came from
    # race details, see crawler.details
    elevationGainM: int | None = None
    cutoffs: list = field(default_factory=list)
    itraPoints: int | None = None
    utmbIndex: str | None = None
    qualifiers: list = field(default_factory=list)
    courseCert: str | None = None
    detailsFrom: str | None = None
    score: dict | None = None           # race score from public signals, see crawler.score
    expected: bool = False              # next edition of an annual race, date not announced yet (crawler.expected)
    dateNote: str | None = None         # e.g. "Usually late November; 2027 date not announced"

    def finish(self, today: str) -> "Event":
        self.name = re.sub(r"\s*[-|–]?\s*\b20\d\d\b\s*$", "", " ".join(self.name.split())).strip() or self.name
        if self.end and self.end <= self.start:
            self.end = None
        if self.regClose and self.regClose >= self.start:
            # a sale end on or after race day is not a real deadline
            self.regClose = (date.fromisoformat(self.start) - timedelta(days=1)).isoformat()
            self.regCloseConfirmed = False
            self.regCloseBasis = "sale_end_after_race_day_capped"
        if self.regStatus == "unknown" and self.regClose:
            self.regStatus = "closed" if self.regClose < today else "open"
        if not self.terrain:
            self.terrain = "trail" if re.search(r"trail|ultra|sky|mountain|hill|ghat|forest|himalaya", self.name, re.I) else "road"
        if not self.sources:
            self.sources = [self.source]
        self.id = self.id or f"{slug(self.name)}-{self.start[:4]}"
        return self

    def as_dict(self) -> dict:
        d = self.__dict__.copy()
        for k in ("elevationGainM", "cutoffs", "itraPoints", "utmbIndex", "qualifiers", "courseCert", "detailsFrom", "score"):
            if d.get(k) in (None, []):
                d.pop(k)  # keep records small: details only when a page states them
        return d


def is_running(name: str, extra: str = "") -> bool:
    text = f"{name} {extra}"
    return bool(RUNNING_WORDS.search(text)) and not NOT_RUNNING.search(name)
