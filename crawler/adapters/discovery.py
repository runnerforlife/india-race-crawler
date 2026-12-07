"""Discovery: race calendars and organiser websites.

Calendars give name, date and place. Organiser sites give schema.org Event data where they publish it,
and, more usefully, links to the registration platform pages, which carry deadlines and prices.
Pages that look like races but have no machine-readable data become review candidates, never events.
"""
from __future__ import annotations

import re
import urllib.parse

from ..common import Fetcher, Event, links, parse_human_date, is_running
from .pages import page_event
from .platforms import fetch_platform_link, from_jsonld, route

URC_PAGES = ["https://ultraracecalendar.com/calendar/all/ultras/india/"]  # page 2 uses ?page=, which robots.txt disallows

RACE_LINK = re.compile(r"marathon|run|trail|ultra|race|event|register|registration|edition|calendar|20\d\d", re.I)
SKIP_LINK = re.compile(r"\.(pdf|jpe?g|png|gif|zip|mp4)$|facebook|instagram|twitter|x\.com|youtube|linkedin|whatsapp|wa\.me|maps\.google|strava", re.I)


def ultraracecalendar(f: Fetcher, today: str) -> list[Event]:
    out = []
    for url in URC_PAGES:
        html = f.safe(f.text, url, "ultraracecalendar")
        if not html:
            continue
        for ev in from_jsonld(html, url, "ultraracecalendar", today, require_running=False):
            ev.regUrl = None  # a calendar listing, not a place to register
            ev.terrain = "trail" if re.search(r"trail|ultra|sky|mountain", ev.name, re.I) else ev.terrain
            out.append(ev)
    return out


def organiser_sites(f: Fetcher, seeds: list[str], today: str, max_pages: int = 12) -> tuple[list[Event], list[dict]]:
    events: list[Event] = []
    candidates: list[dict] = []
    seen_platform: set[str] = set()
    for seed in seeds:
        host = urllib.parse.urlsplit(seed).netloc
        queue, seen = [seed], set()
        while queue and len(seen) < max_pages:
            url = queue.pop(0)
            if url in seen:
                continue
            seen.add(url)
            html = f.safe(f.text, url, f"organiser:{host}")
            if not html:
                continue
            found = from_jsonld(html, url, f"organiser:{host}", today)
            events += found
            for href, text in links(html, url):
                if SKIP_LINK.search(href):
                    continue
                name, _ = route(href)
                if name:
                    key = href.rstrip("/")
                    if key not in seen_platform:
                        seen_platform.add(key)
                        events += fetch_platform_link(f, href, today)
                elif urllib.parse.urlsplit(href).netloc == host and href not in seen and (RACE_LINK.search(href) or RACE_LINK.search(text)):
                    queue.append(href)
            if not found:  # no structured data: read the race date from the page's own words
                ev = page_event(html, url, f"organiser:{host}", today)
                if ev:
                    events.append(ev)
                    found = [ev]
            if not found:
                cand = candidate(html, url, today)
                if cand:
                    candidates.append(cand)
    return events, candidates


def candidate(html: str, url: str, today: str) -> dict | None:
    """A page that mentions a race and a future date but has no structured data: for human review."""
    title = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
    title = " ".join(title.group(1).split()) if title else url
    if not is_running(title):
        return None
    text = re.sub(r"<[^>]+>", " ", re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I))
    dates = sorted({d for d in (parse_human_date(m) for m in re.findall(
        r"\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]{3,9}\.?,?\s+20\d\d|[A-Za-z]{3,9}\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+20\d\d", text)) if d and d >= today})
    if not dates:
        return None
    return {"url": url, "title": title[:150], "futureDatesOnPage": dates[:6]}
