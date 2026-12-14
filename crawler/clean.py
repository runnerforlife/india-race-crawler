"""Last checks on crawled races before they go on the site.

The page-text extractor sometimes takes a site-wide heading as the race name ("Trail Races of India",
"Race Policy", "Full Marathon"), organiser sites list one race on several pages, and the Capital Trails
calendar carries projected dates that disagree with organisers (Umling La 20 Jul vs 10 Jul on its own site).
"""
from __future__ import annotations

import re
from datetime import date
from urllib.parse import urlparse

from .common import Event
from .dedupe import squash

GENERIC = re.compile(
    r"^(trail races of india|race polic(y|ies)|full marathon|half marathon|run for fun|amat[e]?a?ur run|"
    r"mountain trail run series|western ghats running foundation|race day info box.*|register|"
    r"terms.*|tandc|race information|home|events?)$", re.I)
# Hosts that list many organisers' races: sharing one of these says nothing about being the same race.
PLATFORMS = {"district.in", "bookmyrace.in", "zenmountain.in", "konfhub.com", "kheldwar.com", "capitaltrails.in",
             "ultraracecalendar.com", "townscript.com", "ifinish.in", "mysamay.in", "racesindia.com",
             "indiarunning.com", "happeningnext.com"}
# Calendars whose dates are not trusted on their own: used to find races, not to date them.
DISCOVERY_ONLY = {"capitaltrails"}
# Pages checked by hand (14 Dec 2026) that the crawler reads wrongly. Drop when the page is fixed.
EXCLUDE_URLS = {
    "https://www.district.in/events/mumbai-green-marathon-mar28-2026-buy-tickets",  # page gives 14 Feb, 25 Oct 2026 and 28 Mar 2026
    "https://kheldwar.com/event/araku-ultra",  # same race as arakuultrarun.com (12-14 Feb 2027), names differ
    "https://bookmyrace.in/events/lakshya-run-for-a-circular-1st-edition",  # 5K, tickets not live; extractor read 50 km
}


def host(url: str | None) -> str:
    h = urlparse(url or "").netloc.lower()
    return h[4:] if h.startswith("www.") else h


def _days(a: str, b: str) -> int:
    return abs((date.fromisoformat(a) - date.fromisoformat(b)).days)


def slug_name(url: str | None) -> str | None:
    seg = [s for s in urlparse(url or "").path.split("/") if s]
    if not seg:
        return None
    slug = re.sub(r"\.(php|html?|aspx?)$", "", seg[-1])
    if not re.search(r"[-_]", slug):  # one run-together word ("westernghtasultramarathon") is not a name
        return None
    name = " ".join(w.capitalize() for w in re.split(r"[-_]+", slug) if w)
    name = re.sub(r"\s+\d{4,}$", "", name).strip()
    return None if len(name) < 4 or GENERIC.match(name) else name


def tidy(manual: list[Event], crawled: list[Event]) -> list[Event]:
    by_host: dict[str, list[Event]] = {}
    for m in manual:
        h = host(m.url)
        if h and h not in PLATFORMS:
            by_host.setdefault(h, []).append(m)
    kept: list[Event] = []
    for e in crawled:
        if e.source in DISCOVERY_ONLY or (e.url or "").rstrip("/") in {u.rstrip("/") for u in EXCLUDE_URLS}:
            continue
        if GENERIC.match(e.name.strip()):
            name = slug_name(e.url)
            if not name:
                continue
            e.name = name
        h = host(e.url)
        mine = by_host.get(h, [])
        # A hand-checked record from the same organiser site already covers this race: same race if it is
        # within a week, and a stale or wrong date if it carries the same name further away.
        if any(_days(e.start, m.start) <= 7 or squash(m.name) in squash(e.name) or squash(e.name) in squash(m.name)
               for m in mine):
            continue
        kept.append(e)
    # One organiser site, several pages of the same event (Pangong: main page plus a page per distance).
    kept.sort(key=lambda e: (host(e.url), len(urlparse(e.url or "").path)))
    out: list[Event] = []
    for e in kept:
        h = host(e.url)
        if h and h not in PLATFORMS and any(host(o.url) == h and _days(o.start, e.start) <= 3 for o in out):
            continue
        out.append(e)
    return out
