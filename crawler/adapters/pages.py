"""Races from pages that publish no schema.org data: organiser sites, small registration platforms, trail calendars.

Many Indian races (Auroville Marathon, OotyUltra, Araku Valley Ultra) only say their date in page text or in the
page's title and meta description. This reads that text, conservatively:

- the race date must sit next to words that say it is the race day ("race day", "is on", "will be held on",
  "scheduled for", "date:"), or be the only future date in the page's title and meta description;
- a closing date is kept only when the page says registration closes on it ("registration closes on",
  "last date to register", "registration deadline"), and is then marked confirmed;
- distances come from lines that talk about races or categories, not from "12 km from Puducherry".

Pages where this finds no race date stay review candidates, as before.

Also here: BookMyRace (a registration platform that welcomes AI crawlers in its robots.txt), Capital Trails'
trail race calendar, and Kheldwar event pages.
"""
from __future__ import annotations

import html as htmllib
import re
import urllib.parse
from datetime import date

from .. import details
from ..common import (CITY_STATE, Event, Fetcher, distances, find_state, is_running, links, strip_html, title_case)

MON = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
DAY = r"(\d{1,2})(?:st|nd|rd|th)?"
# 21-Mar-2027 | 21 Mar 2027 | 21st of March, 2027 | 12 - 14 Feb, 2027 | March 21, 2027 | 2027-03-21
DATE_RX = re.compile(
    rf"\b{DAY}(?:\s*(?:-|–|to|&)\s*\d{{1,2}}(?:st|nd|rd|th)?)?[\s-]*(?:of\s+)?({MON})(?:\s*\([^)]{{0,15}}\))?[\s,-]*(20\d\d)\b"
    rf"|\b({MON})\s+{DAY}(?:\s*(?:-|–)\s*\d{{1,2}})?,?\s+(20\d\d)\b"
    rf"|\b(20\d\d)-(\d\d)-(\d\d)\b",
    re.I,
)
MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}

RACE_DAY = re.compile(
    r"(race[\s-]*day|race date|event date|date of (?:the )?(?:race|event|run)|\bis on\b|will be (?:held|conducted|organi[sz]ed) on"
    r"|scheduled (?:for|on)|takes? place on|happening on|flag[\s-]*off|\bdate\s*[:|-]|\bwhen\s*[:|-]|\bon\s+(?:sun|sat|fri)[a-z]*,?)\s*[:|-]?\s*$",
    re.I,
)
REG_CLOSE = re.compile(
    r"(registrations?\s+(?:will\s+)?(?:be\s+)?(?:close[sd]?|ends?|closing)(?:\s+(?:on|by))?|last date (?:to|for|of) regist\w*|registration deadline"
    r"|entries\s+close[sd]?(?:\s+on)?|regular registration closes(?:\s+on)?|closes on)\s*(?:is\s*)?[:|-]?\s*(?:\(?\w+\)?\s*)?$",
    re.I,
)
NOT_RACE_DATE = re.compile(r"regist|deadline|last date|early[\s-]*bird|bib|expo|collection|valid (?:till|until)|open(?:s|ing)?\s*(?:on|from)?\s*$|results?|published", re.I)
FAR = re.compile(r"\bfrom\b|away|drive|airport|station|\baltitude\b|above sea|radius", re.I)


def _iso(m: re.Match) -> str | None:
    g = m.groups()
    try:
        if g[0]:
            d, mon, y = int(g[0]), MONTHS.get(g[1][:3].lower()), int(g[2])
        elif g[3]:
            d, mon, y = int(g[4]), MONTHS.get(g[3][:3].lower()), int(g[5])
        else:
            return date(int(g[6]), int(g[7]), int(g[8])).isoformat()
        return date(y, mon, d).isoformat() if mon else None
    except (ValueError, TypeError):
        return None


def meta(html: str) -> dict:
    """title, og:title, og:description / description, og:site_name."""
    out = {}
    t = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
    if t:
        out["title"] = htmllib.unescape(" ".join(t.group(1).split()))
    for m in re.finditer(r"<meta\b[^>]*>", html, re.I):
        tag = m.group(0)
        k = re.search(r'(?:property|name)\s*=\s*["\']([^"\']+)["\']', tag, re.I)
        v = re.search(r'content\s*=\s*["\']([^"\']*)["\']', tag, re.I)
        if k and v:
            key = k.group(1).lower()
            if key in ("og:title", "og:description", "description", "og:site_name", "twitter:title", "keywords") and key not in out:
                out[key] = htmllib.unescape(" ".join(v.group(1).split()))
    return out


def body_text(html: str) -> str:
    """Visible text with block breaks kept as newlines."""
    h = re.sub(r"<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    h = re.sub(r"<(br|/p|/div|/li|/h\d|/tr|/section|/td|/th)\b[^>]*>", "\n", h, flags=re.I)
    t = htmllib.unescape(re.sub(r"<[^>]+>", " ", h))
    return "\n".join(" ".join(line.split()) for line in t.splitlines() if line.strip())


def race_dates(text: str, today: str) -> tuple[list[str], list[str]]:
    """(race dates, registration closing dates) found in text, by the words just before each date."""
    race, close = [], []
    for m in DATE_RX.finditer(text):
        iso = _iso(m)
        if not iso or iso < today:
            continue
        before = text[max(0, m.start() - 70):m.start()]
        line = before.rsplit("\n", 1)[-1]
        if REG_CLOSE.search(line):
            close.append(iso)
        elif RACE_DAY.search(line) and not NOT_RACE_DATE.search(line[-40:]):
            race.append(iso)
    return race, close


def race_name(m: dict, url: str) -> str:
    raw = m.get("og:title") or m.get("twitter:title") or m.get("title") or ""
    parts = [p.strip() for p in re.split(r"\s+[|–—]\s+|\s+-\s+|\s*::\s*", raw) if p.strip()]
    for p in parts:
        if is_running(p) and not re.fullmatch(r"(home|register|registration|events?)", p, re.I):
            raw = p
            break
    else:
        raw = parts[0] if parts else urllib.parse.urlsplit(url).netloc
    raw = DATE_RX.sub("", raw)
    raw = re.sub(r"\b(registration|register now|book tickets?|official (?:web)?site|home)\b", "", raw, flags=re.I)
    return title_case(" ".join(raw.strip(" -|–,:").split())) or raw


def race_distances(text: str) -> list[float]:
    parts = [p for ln in text.splitlines() for p in re.split(r"(?<=[.!?])\s+", ln)]
    keep = [p for p in parts if re.search(r"\d\s*(?:k\b|km|kms|kilomet|miles?)|marathon", p, re.I)
            and not FAR.search(p) and len(p) < 300]
    return distances("\n".join(keep))


def place(text: str) -> tuple[str | None, str | None]:
    state = find_state(text)
    low = text.lower()
    city = next((c.title() for c in CITY_STATE if re.search(rf"\b{c}\b", low)), None)
    if city and not state:
        state = CITY_STATE[city.lower()]
    return city, state


def page_event(html: str, url: str, source: str, today: str, reg_url: str | None = None) -> Event | None:
    """One race from a page's text and meta tags, or None when the page doesn't clearly say when the race is."""
    m = meta(html)
    head = " \n".join(m.get(k, "") for k in ("og:title", "title", "og:description", "description"))
    text = body_text(html)
    name = race_name(m, url)
    if not is_running(name, head[:400] + " " + text[:600]):
        return None
    race, close = race_dates(head + "\n" + text, today)
    if not race:  # a date in the title or description, when it is the only future one there
        found = sorted({d for d in (_iso(x) for x in DATE_RX.finditer(head)) if d and d >= today} - set(close))
        if len(found) == 1:
            race = found
    if not race:
        return None
    start = min(race)
    ev = Event(name=name, start=start, source=source, url=url, sourceUrl=url, regUrl=reg_url or url,
               distancesKm=race_distances(head + "\n" + text))
    rng = re.search(rf"\b(\d{{1,2}})\s*(?:-|–|to)\s*(\d{{1,2}})(?:st|nd|rd|th)?[\s,-]*(?:of\s+)?({MON})[\s,-]*(20\d\d)", head + "\n" + text, re.I)
    if rng and _iso_parts(rng.group(1), rng.group(3), rng.group(4)) == start:
        ev.end = _iso_parts(rng.group(2), rng.group(3), rng.group(4))
    ev.city, ev.state = place(head + "\n" + text[:1500])
    closes = [c for c in close if c < start]
    if closes:
        ev.regClose, ev.regCloseConfirmed, ev.regCloseBasis = max(closes), True, "page_text"
    ev.terrain = "trail" if re.search(r"trail|ultra|sky|mountain|hill|ghat|forest|himalaya", name + " " + head, re.I) else None
    details.apply(ev, details.extract(text), url)
    return ev.finish(today)


def _iso_parts(d: str, mon: str, y: str) -> str | None:
    try:
        return date(int(y), MONTHS[mon[:3].lower()], int(d)).isoformat()
    except (KeyError, ValueError):
        return None


# ---------------------------------------------------------------- BookMyRace

BMR = "https://bookmyrace.in"
BMR_EVENT = re.compile(r"^https://(?:www\.)?bookmyrace\.in/events/([a-z0-9-]+)/?$")
BMR_NOT = re.compile(r"camp|training|webinar|workshop|walkathon|cyclothon|clinic", re.I)


def bookmyrace(f: Fetcher, today: str) -> list[Event]:
    urls: list[str] = []
    for page in (f"{BMR}/events", f"{BMR}/sitemap.xml"):
        txt = f.safe(f.text, page, "bookmyrace")
        if not txt:
            continue
        urls += [u for u in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", txt) if BMR_EVENT.match(u)]
        urls += [h for h, _ in links(txt, page) if BMR_EVENT.match(h)]
    out = []
    for u in dict.fromkeys(x.rstrip("/") for x in urls):
        if BMR_NOT.search(u.rsplit("/", 1)[-1]):
            continue
        out += f.safe(lambda x: bookmyrace_page(f, x, today), u, "bookmyrace") or []
    return out


def bookmyrace_page(f: Fetcher, url: str, today: str) -> list[Event]:
    from .platforms import from_jsonld
    html = f.text(url)
    evs = from_jsonld(html, url, "bookmyrace", today)
    if evs:
        return evs
    text = body_text(html)
    # a link out to the race's own registration page (India Running, iFinish, ...) is where entries happen
    reg = next((h for h, t in links(html, url) if re.search(r"regist|book|enter|sign up", t, re.I)
                and urllib.parse.urlsplit(h).netloc not in ("", "bookmyrace.in", "www.bookmyrace.in")), None)
    ev = page_event(html, url, "bookmyrace", today, reg_url=reg)
    if not ev:
        return []
    dl = re.search(r"registration deadline\s*[:|-]?\s*(.{0,40})", text, re.I)
    if dl:
        d = DATE_RX.search(dl.group(1))
        iso = _iso(d) if d else None
        if iso and iso < ev.start:
            ev.regClose, ev.regCloseConfirmed, ev.regCloseBasis = iso, True, "platform_deadline"
            ev.regStatus = "closed" if iso < today else "open"
    if re.search(r"registration closed|sold out", text, re.I) and not re.search(r"registration open", text, re.I):
        ev.regStatus = "closed"
    price = [int(p.replace(",", "")) for p in re.findall(r"(?:₹|rs\.?|inr)\s*([\d,]{3,7})", text, re.I)]
    price = [p for p in price if p >= 99]
    if price:
        ev.priceFromInr = min(price)
    return [ev]


# ---------------------------------------------------------------- Capital Trails (trail race calendar)

CT = "https://www.capitaltrails.in/trail-races-in-india"
CT_RACE = re.compile(r"^https://www\.capitaltrails\.in/trail-races-in-india/[^/?#]+$")


def capitaltrails(f: Fetcher, today: str) -> list[Event]:
    html = f.safe(f.text, CT, "capitaltrails")
    if not html:
        return []
    out = []
    for u in dict.fromkeys(h for h, _ in links(html, CT) if CT_RACE.match(h)):
        page = f.safe(f.text, u, "capitaltrails")
        if not page:
            continue
        ev = capitaltrails_page(page, u, today)
        if ev:
            out.append(ev)
    return out


def capitaltrails_page(html: str, url: str, today: str) -> Event | None:
    """A race page on the calendar: name, date, place, distances with climb ("50k/+1210m"). A listing, not a place to register."""
    m = meta(html)
    text = body_text(html)
    name = race_name(m, url)
    dates = sorted({d for d in (_iso(x) for x in DATE_RX.finditer(text[:3000])) if d and d >= today})
    if not dates or not name:
        return None
    ev = Event(name=name, start=dates[0], source="capitaltrails", url=url, sourceUrl=url, terrain="trail",
               distancesKm=distances(" ".join(re.findall(r"\b\d+(?:\.\d+)?\s*k(?:m)?\b(?=\s*/|\s*\+|\s*,|\s*$)", text, re.I | re.M))))
    ev.city, ev.state = place(text[:1500])
    gains = [int(g) for g in re.findall(r"\d+\s*k(?:m)?\s*/\s*\+?\s*(\d{2,5})\s*m\b", text, re.I)]
    if gains:
        ev.elevationGainM = max(gains)
        ev.detailsFrom = url
    ev.regUrl = None
    return ev.finish(today)


# ---------------------------------------------------------------- Kheldwar and other app-style platforms

def meta_page(f: Fetcher, url: str, source: str, today: str) -> list[Event]:
    """Event pages rendered by JavaScript: only the title and meta description are in the HTML."""
    from .platforms import from_jsonld
    html = f.text(url)
    evs = from_jsonld(html, url, source, today)
    if evs:
        return evs
    ev = page_event(html, url, source, today)
    return [ev] if ev else []
