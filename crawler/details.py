"""Race details runners plan around: elevation gain, cut-off times, ITRA points, UTMB Index, qualifiers.

Everything comes from text the organiser or platform publishes (event description, rules, the race's
own site and its "race info" pages). Nothing is inferred: a race only gets a detail its pages state.

Record fields (all optional):
    elevationGainM   largest elevation gain stated, in metres (feet converted)
    cutoffs          [{"km": 50, "hours": 9.5}, ...] (km is null when the page doesn't say which distance)
    itraPoints       highest ITRA points stated for any distance
    utmbIndex        UTMB Index category stated: "20K", "50K", "100K" or "100M" ("yes" when no category)
    qualifiers       subset of ["comrades", "boston", "western_states", "utmb"]
    courseCert       "AIMS" or "AFI" when the page says the course is certified
    detailsFrom      page the details were read from
"""
from __future__ import annotations

import json
import re
import urllib.parse
from datetime import date, timedelta
from pathlib import Path

from .common import DIST_RE, Event, Fetcher, links, strip_html

NUM = r"(\d{1,2}[,.]?\d{3}|\d{2,5})"
UNIT_M = r"(m\b|mtrs?\b|metres?\b|meters?\b|ft\b|feet\b)"
GAIN_WORDS = r"(?:elevation|altitude|vertical|ascent|climb|d\s?\+)"
GAIN_PATTERNS = [
    # "elevation gain of 2,400 m", "total ascent: 1800m", "D+ 2500 m", "vertical gain ~ 3000 metres"
    re.compile(GAIN_WORDS + r"[\w\s()/:~≈-]{0,25}?" + NUM + r"\s?\+?\s?" + UNIT_M, re.I),
    # "2,400 m elevation gain", "2500m D+", "1800 m of climbing", "+1800m"
    re.compile(NUM + r"\s?" + UNIT_M + r"\s?(?:of\s+|\+\s?)?(?:total\s+|cumulative\s+|positive\s+)?(?:elevation|ascent|climb|vertical|gain|d\s?\+)", re.I),
    re.compile(r"(?<![\w.])\+\s?" + NUM + r"\s?" + UNIT_M, re.I),
]
NOT_GAIN = re.compile(r"above sea level|\bamsl\b|\basl\b|altitude of|highest point|max(?:imum)? altitude|situated at|located at", re.I)

CUTOFF = re.compile(
    r"cut[\s-]?off(?:\s+time)?s?\s*(?:is|of|:|-|–)?\s*(?:will be\s+)?(\d{1,3}(?:\.\d+)?|\d{1,2}:\d{2})\s*(hours?|hrs?|h\b|:00)",
    re.I,
)
CUTOFF_REV = re.compile(r"(\d{1,3}(?:\.\d+)?|\d{1,2}:\d{2})\s*(?:hours?|hrs?|h)\s*(?:cut[\s-]?off|time limit)", re.I)
TIME_LIMIT = re.compile(r"time limit\s*(?:is|of|:|-|–)?\s*(\d{1,3}(?:\.\d+)?|\d{1,2}:\d{2})\s*(?:hours?|hrs?|h\b)", re.I)

ITRA = re.compile(r"(\d)\s*itra\s*(?:points?|pts?)|itra\s*(?:points?|pts?)\s*[:=-]?\s*(\d)\b|itra[\s-]*(\d)\b", re.I)
UTMB = re.compile(r"utmb[\s-]*index(?:\s*(?:race|category|:|-|–))?\s*(20\s?k|50\s?k|100\s?k|100\s?m(?:iles?)?)?", re.I)
UTMB_WS = re.compile(r"utmb\s+world\s+series|by\s+utmb\b|running\s+stones?", re.I)

QUAL = {
    "comrades": re.compile(r"comrades[\w\s'’-]{0,30}qualif|qualif\w*[\w\s'’-]{0,30}comrades", re.I),
    "boston": re.compile(r"boston[\w\s'’-]{0,30}qualif|qualif\w*[\w\s'’-]{0,30}boston|\bBQ\b(?!\w)", re.I),
    "western_states": re.compile(r"western\s+states[\w\s'’-]{0,30}qualif|qualif\w*[\w\s'’-]{0,30}western\s+states|\bWSER\b", re.I),
}
CERT = re.compile(r"\b(AIMS|AFI)[\s-]*(?:&\s*AFI\s*)?(?:certified|certification|measured|accredited)", re.I)
NEGATION = re.compile(r"\b(not|no|isn'?t|non)\b[\w\s-]{0,12}$", re.I)

DETAIL_FIELDS = ("elevationGainM", "cutoffs", "itraPoints", "utmbIndex", "qualifiers", "courseCert")
LINK_HINT = re.compile(r"race\s*(info|detail)|detail|rule|course|route|categor|distance|faq|cut[\s-]?off|elevation|about the race|guide", re.I)
RECHECK_DAYS = 28


UTMB_BADGE = re.compile(r"<img[^>]+(?:src|alt|title)=[\"'][^\"']*utmb[\s_-]?index", re.I)


def page_text(html: str) -> str:
    """Visible text of a page, plus JSON-LD descriptions. A UTMB Index badge image counts as saying so."""
    badge = " | UTMB Index race | " if UTMB_BADGE.search(html) else ""
    html = re.sub(r"<(script|style|noscript|svg)\b(?![^>]*ld\+json)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    html = re.sub(r"<br\s*/?>|</(p|div|li|tr|h\d)>", " | ", html, flags=re.I)
    return strip_html(html) + badge


def _hours(v: str) -> float | None:
    if ":" in v:
        h, m = v.split(":")
        val = int(h) + int(m) / 60
    else:
        val = float(v)
    return round(val, 2) if 0.5 <= val <= 200 else None


def _nearest_km(text: str, pos: int, window: int = 90) -> float | None:
    """The distance named closest before a match (same sentence or table row), e.g. '50K ... cut-off 9 hrs'."""
    seg = text[max(0, pos - window):pos]
    seg = re.split(r"\||[.;](?:\s|$)|\n", seg)[-1]  # same sentence or table cell only
    found = DIST_RE.findall(seg)
    km = None
    if found:
        num, unit = found[-1]
        km = float(num) * (1.609 if unit.lower().startswith("mi") else 1)
    elif re.search(r"half[\s-]?marathon", seg, re.I):
        km = 21.1
    elif re.search(r"\bmarathon\b", seg, re.I):
        km = 42.2
    if km is None:
        return None
    km = round(km, 1)
    return int(km) if km == int(km) else km


def extract(text: str) -> dict:
    """Details stated in a page's text; empty dict when it states none."""
    t = " ".join((text or "").split())
    out: dict = {}

    gains = []
    for rx in GAIN_PATTERNS:
        for m in rx.finditer(t):
            ctx = t[max(0, m.start() - 40):m.end() + 10]
            if NOT_GAIN.search(ctx) or re.search(r"loss|descent|down", m.group(0), re.I):
                continue
            v = float(m.group(1).replace(",", "").replace(".", "")) if re.fullmatch(r"\d{1,2}[,.]\d{3}", m.group(1)) else float(m.group(1))
            if m.group(2).lower().startswith(("ft", "feet")):
                v *= 0.3048
            if 50 <= v <= 15000:
                gains.append(round(v))
    if gains:
        out["elevationGainM"] = max(gains)

    cuts, seen = [], set()
    for rx in (CUTOFF, CUTOFF_REV, TIME_LIMIT):
        for m in rx.finditer(t):
            h = _hours(m.group(1))
            if h is None:
                continue
            km = _nearest_km(t, m.start())
            if km is not None and h > 0 and km / h > 25:  # faster than 25 km/h: not this distance's cut-off
                km = None
            if (km, h) not in seen:
                seen.add((km, h))
                cuts.append({"km": km, "hours": h})
    if cuts:
        cuts = [c for c in cuts if c["km"] is not None or not any(abs(c["hours"] - d["hours"]) < .01 for d in cuts if d["km"])]
        out["cutoffs"] = sorted(cuts, key=lambda c: (c["km"] is None, c["km"] or 0, c["hours"]))[:8]

    pts = [int(next(g for g in m.groups() if g)) for m in ITRA.finditer(t)]
    pts = [p for p in pts if 1 <= p <= 6]
    if pts:
        out["itraPoints"] = max(pts)

    cats = []
    for m in UTMB.finditer(t):
        if NEGATION.search(t[max(0, m.start() - 20):m.start()]):
            continue
        c = (m.group(1) or "").upper().replace(" ", "")
        cats.append(c.replace("MILES", "M").replace("MILE", "M") if c else "yes")
    if cats:
        order = ["yes", "20K", "50K", "100K", "100M"]
        out["utmbIndex"] = max(cats, key=order.index)

    quals = []
    for k, rx in QUAL.items():
        for m in rx.finditer(t):
            if not NEGATION.search(t[max(0, m.start() - 20):m.start()]) and not re.search(r"\bnot\b|\bno\b", m.group(0), re.I):
                quals.append(k)
                break
    if UTMB_WS.search(t):
        quals.append("utmb")
    if quals:
        out["qualifiers"] = sorted(set(quals))

    m = CERT.search(t)
    if m and not NEGATION.search(t[max(0, m.start() - 20):m.start()]):
        out["courseCert"] = m.group(1).upper()
    return out


def combine(a: dict, b: dict) -> dict:
    """Merge two detail dicts: largest numbers, union of lists."""
    out = dict(a)
    for k, v in b.items():
        if k not in out or out[k] in (None, [], ""):
            out[k] = v
        elif k in ("elevationGainM", "itraPoints"):
            out[k] = max(out[k], v)
        elif k == "utmbIndex":
            order = ["yes", "20K", "50K", "100K", "100M"]
            out[k] = max(out[k], v, key=lambda x: order.index(x) if x in order else 0)
        elif k == "qualifiers":
            out[k] = sorted(set(out[k]) | set(v))
        elif k == "cutoffs":
            have = {(c["km"], c["hours"]) for c in out[k]}
            out[k] = out[k] + [c for c in v if (c["km"], c["hours"]) not in have]
            if any(c["km"] is not None for c in out[k]):
                out[k] = [c for c in out[k] if c["km"] is not None]
            out[k] = sorted(out[k], key=lambda c: (c["km"] or 0, c["hours"]))[:8]
    return out


def apply(ev: Event, details: dict, page: str | None = None) -> Event:
    have = {k: getattr(ev, k) for k in DETAIL_FIELDS if getattr(ev, k) not in (None, [], "")}
    merged = combine(have, details)
    for k in DETAIL_FIELDS:
        if k in merged:
            setattr(ev, k, merged[k])
    if details and page and not ev.detailsFrom:
        ev.detailsFrom = page
    return ev


def _race_pages(f: Fetcher, url: str, max_extra: int = 3) -> list[tuple[str, str]]:
    """The race's page plus up to max_extra same-site 'race info / rules / course' pages linked from it."""
    html = f.safe(f.text, url, "details")
    if not html:
        return []
    pages = [(url, html)]
    host = f.host(url)
    extra = []
    for href, txt in links(html, url):
        if f.host(href) != host or href.rstrip("/") == url.rstrip("/"):
            continue
        if LINK_HINT.search(txt) or LINK_HINT.search(urllib.parse.urlsplit(href).path):
            extra.append(href)
    for href in list(dict.fromkeys(extra))[:max_extra]:
        h = f.safe(f.text, href, "details")
        if h:
            pages.append((href, h))
    return pages


def add_details(events: list[Event], f: Fetcher, data_dir: Path, today: str, prune: bool = False, log=print) -> dict:
    """Read each race's own site (and its race-info pages) for details; cached in data/details.json.

    A race is re-read every RECHECK_DAYS days, since organisers often publish cut-offs late."""
    path = data_dir / "details.json"
    cache = json.loads(path.read_text()) if path.exists() else {}
    stale = (date.fromisoformat(today) - timedelta(days=RECHECK_DAYS)).isoformat()
    read = 0
    for ev in events:
        ent = cache.get(ev.id)
        if not ent or ent.get("checked", "") < stale:
            found, src = {}, None
            for url in dict.fromkeys(u for u in (ev.url, ev.sourceUrl) if u):
                for page, html in _race_pages(f, url, max_extra=3 if url == ev.url else 0):
                    d = extract(page_text(html))
                    if d:
                        found = combine(found, d)
                        src = src or page
            ent = {"checked": today, "details": found, "from": src}
            cache[ev.id] = ent
            read += 1
        apply(ev, ent.get("details") or {}, ent.get("from"))
    if prune:
        keep = {e.id for e in events}
        cache = {k: v for k, v in cache.items() if k in keep}
    path.write_text(json.dumps(cache, indent=1, ensure_ascii=False))
    stats = {"pagesRead": read, **{k: sum(1 for e in events if getattr(e, k) not in (None, [], "")) for k in DETAIL_FIELDS}}
    log(f"details: {stats}")
    return stats
