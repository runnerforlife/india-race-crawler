"""Merge records of the same race found on several sources."""
from __future__ import annotations

import re
from datetime import date

from . import details
from .common import Event

STOP = {"the", "of", "and", "a", "run", "race", "marathon", "half", "full", "ultra", "trail", "edition", "season", "india", "by", "2026", "2027", "2028"}
# Which source wins for each kind of field. Registration platforms know deadlines and prices;
# organiser sites know their own race; calendars only fill gaps.
RANK = {"zenmountain": 0, "district": 1, "konfhub": 1, "ifinish": 1, "mysamay": 1, "bookmyrace": 1, "kheldwar": 1}


def rank(source: str) -> int:
    if source in RANK:
        return RANK[source]
    if source == "expected":
        return 9  # a projected date never beats a listed one
    return 2 if source.startswith("organiser:") else 3


def tokens(name: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", name.lower())
    return {w for w in words if w not in STOP and not re.fullmatch(r"\d+k?m?", w)} or set(words)


def squash(name: str) -> str:
    """Name with spaces, punctuation and years removed: "Umling La" and "Umlingla" match."""
    return "".join(re.findall(r"[a-z0-9]+", re.sub(r"\b20\d\d\b", "", name.lower())))


def same_race(a: Event, b: Event) -> bool:
    gap = abs((date.fromisoformat(a.start) - date.fromisoformat(b.start)).days)
    if gap > 3:
        # Calendars and hand-entered records sometimes carry a stale date (e.g. Ladakh Umling La:
        # 10 Jul on the organiser site, 20 Jul elsewhere). Same exact name, same year, within a
        # month, and not two registration-platform listings (which can be a monthly series).
        return (gap <= 31 and a.start[:4] == b.start[:4] and max(rank(a.source), rank(b.source)) >= 2
                and not (a.state and b.state and a.state != b.state)
                and squash(a.name) == squash(b.name) and len(squash(a.name)) >= 8)
    if a.state and b.state and a.state != b.state:
        return False  # same series, different city (e.g. SBI Green Marathon Pune vs Bengaluru)
    ca, cb = (a.city or "").lower(), (b.city or "").lower()
    if ca and cb and ca not in cb and cb not in ca and a.state != b.state:
        return False
    if squash(a.name) == squash(b.name) and len(squash(a.name)) >= 6:
        return True  # "OotyUltra" and "Ooty Ultra"
    ta, tb = tokens(a.name), tokens(b.name)
    if not ta or not tb:
        return False
    overlap = len(ta & tb) / min(len(ta), len(tb))
    if overlap >= 0.6:
        return True
    # same day, same city, and some shared word: likely the same race named differently
    if not (gap == 0 and a.city and b.city and a.city.lower() == b.city.lower()):
        return False
    place = set(re.findall(r"[a-z0-9]+", f"{a.city} {a.state or ''} {b.state or ''}".lower()))
    return bool((ta & tb) - place)  # a shared word other than the city's name


def merge(group: list[Event]) -> Event:
    group = sorted(group, key=lambda e: rank(e.source))
    best = group[0]
    for other in group[1:]:
        for f in ("organiser", "end", "city", "state", "regUrl", "priceFromInr"):
            if getattr(best, f) in (None, "", []) and getattr(other, f) not in (None, "", []):
                setattr(best, f, getattr(other, f))
        if not (best.score or {}).get("v") and (other.score or {}).get("v") is not None:
            best.score = other.score
        if not best.thumb and other.thumb:
            best.thumb, best.thumbCredit = other.thumb, other.thumbCredit
        if not best.regCloseConfirmed and other.regCloseConfirmed:
            best.regClose, best.regCloseConfirmed, best.regCloseBasis = other.regClose, True, other.regCloseBasis
            best.perDistanceClose = other.perDistanceClose or best.perDistanceClose
            best.regStatus = other.regStatus
        details.apply(best, {k: getattr(other, k) for k in details.DETAIL_FIELDS if getattr(other, k) not in (None, [], "")},
                      other.detailsFrom)
        if len(other.distancesKm) > len(best.distancesKm):
            best.distancesKm = other.distancesKm
        # an organiser's own site is the best main link
        if (other.source.startswith("organiser:") or other.source == "manual") and other.url and "zenmountain.in/event" in (best.url or ""):
            best.url = other.url
    best.sources = sorted({s for e in group for s in (e.sources or [e.source])}, key=rank)
    return best


def dedupe(events: list[Event]) -> list[Event]:
    groups: list[list[Event]] = []
    for ev in sorted(events, key=lambda e: (e.start, rank(e.source))):
        for g in groups:
            if any(same_race(ev, x) for x in g):
                g.append(ev)
                break
        else:
            groups.append([ev])
    out = [merge(g) for g in groups]
    ids: dict[str, int] = {}
    for e in out:  # keep ids unique
        n = ids.get(e.id, 0)
        ids[e.id] = n + 1
        if n:
            e.id = f"{e.id}-{n + 1}"
    return sorted(out, key=lambda e: (e.start, e.name))
