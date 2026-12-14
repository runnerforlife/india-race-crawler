"""Expected editions: annual races whose next date has not been announced yet.

Most races from March to November open registration 2 to 6 months ahead, so in December the calendar
for late 2027 looks empty although those races will happen. For each annual race we know of, this adds
the next edition as an "expected" record: same weekday 52 weeks after the last edition, shown by the
site as a month ("Usually late November"), never as a confirmed date and never with a deadline.

Known annual races come from two places:
- data/annual.json: races and their last edition, gathered by hand from public calendars and race pages
  (seed list, December 2026). Add a race here when you know it repeats.
- data/history.json: every race the crawler has listed, written by each run. When a listed race's date
  passes and no next edition is found, it becomes an expected edition the following year by itself.

An expected record is dropped as soon as a listed race with the same name is found within ~8 months
of the projected date (races change month), and once the projected date is past.
"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from pathlib import Path

from .common import Event, find_state, title_case
from .dedupe import squash, tokens

MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December"]
WINDOW_DAYS = 250    # a listed race with the same name this close to the projection is that edition (dates move)
MAX_GAP_YEARS = 2    # races not seen for longer are assumed discontinued


def part_of_month(d: date) -> str:
    return "early" if d.day <= 10 else "mid" if d.day <= 20 else "late"


def project(last: str, today: str) -> date | None:
    """Next edition on or after today: same weekday, about a year after each edition."""
    first, t = date.fromisoformat(last), date.fromisoformat(today)
    if (t - first).days > 366 * MAX_GAP_YEARS:
        return None
    d, n = first, 0
    while d < t:
        n += 1
        d = first + timedelta(weeks=52 * n)
        try:
            anniversary = first.replace(year=first.year + n)
        except ValueError:  # 29 February
            anniversary = first.replace(year=first.year + n, day=28)
        while (anniversary - d).days > 3:  # 52 weeks drifts a day earlier each year
            d += timedelta(weeks=1)
        while d.month != first.month:  # keep last year's month (the site shows the month, not the day)
            d += timedelta(weeks=1 if d < anniversary else -1)
    return d


def _fmt(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d.day} {MONTHS[d.month - 1][:3]} {d.year}"


def same_name(a: str, b: str) -> bool:
    if squash(a) == squash(b):
        return True
    ta, tb = tokens(a), tokens(b)
    return bool(ta and tb) and len(ta & tb) / min(len(ta), len(tb)) >= 0.75 and len(ta | tb) > 1


def listed_match(name: str, when: date, listed: list) -> bool:
    for ev in listed:
        if abs((date.fromisoformat(ev.start) - when).days) <= WINDOW_DAYS and same_name(name, ev.name):
            return True
    return False


def usable_history(r: dict) -> bool:
    from . import clean  # late import: clean imports dedupe, which this module also uses
    url = (r.get("url") or "").rstrip("/")
    return not (clean.GENERIC.match(r["name"].strip()) or clean.host(url) == "capitaltrails.in"
                or url in {u.rstrip("/") for u in clean.EXCLUDE_URLS})


def known_races(data_dir: Path) -> list[dict]:
    """annual.json plus history.json, one entry per race name (the latest edition wins)."""
    out: dict[str, dict] = {}
    for fname in ("annual.json", "history.json"):
        p = data_dir / fname
        if not p.exists():
            continue
        items = json.loads(p.read_text())
        items = items.get("races", []) if isinstance(items, dict) else items
        for r in items:
            # annual.json entries count only once their last edition is checked against the race's own
            # site or a news report (verified: <url>); the seed calendar had wrong dates (Satara: May vs 6 Sep)
            if fname == "annual.json" and not r.get("verified"):
                continue
            # history.json is crawl-learned: skip page headings read as names and calendar-only dates
            if fname == "history.json" and not usable_history(r):
                continue
            k = squash(r["name"])
            if k and (k not in out or r["lastStart"] > out[k]["lastStart"]):
                out[k] = {**out.get(k, {}), **{key: v for key, v in r.items() if v not in (None, "", [])}}
    return list(out.values())


def expected_editions(known: list[dict], listed: list, today: str, horizon_days: int = 400) -> list[Event]:
    out = []
    t = date.fromisoformat(today)
    for r in known:
        if r["lastStart"] >= today:  # not held yet: nothing to project from (the listing itself shows it)
            continue
        nxt = project(r["lastStart"], today)
        if not nxt or (nxt - t).days > horizon_days:
            continue
        if listed_match(r["name"], nxt, listed):
            continue
        month = MONTHS[nxt.month - 1]
        url = r.get("url") or ""
        if re.search(r"20\d\d|district\.in/events|zenmountain\.in/event|/e/|konfhub\.com/", url):
            url = ""  # a page for last year's edition: the site shows a search link instead
        ev = Event(
            name=r["name"], start=nxt.isoformat(), source="expected", url=url,
            city=title_case(r.get("city")), state=r.get("state") or find_state(r.get("city") or ""),
            terrain=r.get("terrain"), distancesKm=r.get("distancesKm") or [], organiser=r.get("organiser"),
            regStatus="not_open", expected=True, sourceUrl=r.get("evidence"),
            dateNote=f"Date not finalised: usually {part_of_month(nxt)} {month}; {nxt.year} date not announced yet "
                     f"(last edition {_fmt(r['lastStart'])})",
        )
        ev.finish(today)
        ev.id = f"{ev.id}-expected"
        out.append(ev)
    return out


def update_history(data_dir: Path, listed: list) -> int:
    """Remember every listed race (latest edition per name) so it can be projected next year."""
    p = data_dir / "history.json"
    hist = {squash(r["name"]): r for r in (json.loads(p.read_text()) if p.exists() else [])}
    for ev in listed:
        if ev.expected:
            continue
        k = squash(ev.name)
        if not k or (k in hist and hist[k]["lastStart"] >= ev.start):
            continue
        hist[k] = {"name": ev.name, "lastStart": ev.start, "city": ev.city, "state": ev.state,
                   "terrain": ev.terrain, "distancesKm": ev.distancesKm, "url": ev.url,
                   "organiser": ev.organiser, "evidence": ev.sourceUrl or ev.url}
    p.write_text(json.dumps(sorted(hist.values(), key=lambda r: r["lastStart"]), indent=1, ensure_ascii=False))
    return len(hist)


def distances(text: str) -> list:
    km = []
    for part in text.split(","):
        m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*", part)
        if m:
            km.append(float(m.group(1)) if "." in m.group(1) else int(m.group(1)))
    return sorted(set(km))
