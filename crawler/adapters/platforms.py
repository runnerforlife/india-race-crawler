"""Registration platforms: Zen Mountain (JSON API), District, KonfHub and any page with schema.org Event data."""
from __future__ import annotations

import re
from datetime import date

from .. import details
from ..common import (STATES, Event, Fetcher, distances, find_state, is_running, jsonld_events, next_data,
                      strip_html, title_case, to_ist_date)

# ---------------------------------------------------------------- Zen Mountain

ZM = "https://www.zenmountain.in"


def zenmountain(f: Fetcher, today: str) -> list[Event]:
    events, page = [], 1
    while True:
        lst = f.json(f"{ZM}/api/v1/events?categoryIDs=running&page={page}&pageSize=50")
        events += lst.get("events") or []
        if page >= (lst.get("totalPages") or 1):
            break
        page += 1
    out = []
    for e in events:
        ev = f.safe(lambda s: zenmountain_event(f, s, today), e["slug"], "zenmountain")
        if ev:
            out.append(ev)
    return out


def zenmountain_event(f: Fetcher, slug_: str, today: str) -> Event:
    d = f.json(f"{ZM}/api/v1/events/{slug_}")["event"]
    tickets = [t for t in (f.json(f"{ZM}/api/v1/events/{d['eventID']}/tickets").get("tickets") or []) if t.get("isActive", True)]
    start = to_ist_date(d.get("eventStartAtUTC")) or d["startDate"][:10]
    end = d["endDate"][:10] if d.get("endDate") else None
    km = distances(" | ".join(t["name"] for t in tickets)) if tickets else []
    if not km:
        km = distances(d["title"] + " " + strip_html(d.get("description")) + " " + strip_html(d.get("rules")))
    per = [{"name": t["name"], "saleEnd": to_ist_date(t.get("saleEnd")), "priceInr": t.get("price"), "left": t.get("availableQty")} for t in tickets]
    valid = sorted(p["saleEnd"] for p in per if p["saleEnd"] and p["saleEnd"] < start)
    page = f"{ZM}/event/{d['slug']}"
    ev = Event(
        name=d["title"], start=start, end=end, source="zenmountain", url=d.get("websiteURL") or page, sourceUrl=page,
        organiser=d.get("organizerName"), city=title_case(d.get("city")), state=d.get("state"),
        terrain="road" if re.search(r"road", d.get("subCategoryName") or "", re.I) else "trail",
        distancesKm=km, regUrl=page if d.get("bookTicketsOnWebsite") else d.get("websiteURL"),
        priceFromInr=min((t["price"] for t in tickets), default=None), perDistanceClose=per,
    )
    if d.get("regDeadline"):
        ev.regClose, ev.regCloseConfirmed, ev.regCloseBasis = to_ist_date(d["regDeadline"]), True, "event_reg_deadline"
    elif valid:
        ev.regClose, ev.regCloseConfirmed, ev.regCloseBasis = valid[-1], True, "ticket_sale_end"
    elif tickets:
        ev.regClose = max(p["saleEnd"] for p in per if p["saleEnd"]) if any(p["saleEnd"] for p in per) else None
    if tickets and all(t.get("availableQty") == 0 for t in tickets):
        ev.regStatus = "sold_out"
    text = " | ".join([d["title"], strip_html(d.get("description")), strip_html(d.get("rules"))] + [t["name"] for t in tickets])
    details.apply(ev, details.extract(text), page)
    return ev.finish(today)


# ---------------------------------------------------------------- schema.org Event pages (District, organiser sites, ...)

def _offers(e: dict) -> list[dict]:
    o = e.get("offers") or []
    if isinstance(o, dict):
        inner = o.get("offers")
        o = (inner if isinstance(inner, list) else [inner]) if inner else [o]
    return [x for x in o if isinstance(x, dict)]


def _place(e: dict) -> tuple[str | None, str | None, str]:
    loc = e.get("location") or {}
    if isinstance(loc, list):
        loc = loc[0] if loc else {}
    if isinstance(loc, str):
        return None, find_state(loc), loc
    addr = loc.get("address") or ""
    city = None
    if isinstance(addr, dict):
        city = addr.get("addressLocality")
        text = " ".join(str(v) for v in addr.values() if isinstance(v, str))
    else:
        text = str(addr)
        parts = [p.strip() for p in text.split(",") if p.strip()]
        # "..., Mumbai, Maharashtra 400075, India" -> Mumbai
        is_state = lambda p: any(st.lower() in p.lower() for st in STATES) or "keralam" in p.lower()  # noqa: E731
        for i, p in enumerate(parts):
            if is_state(p) and i > 0 and not is_state(parts[i - 1]):
                city = re.sub(r"\d+", "", parts[i - 1]).strip()
                break
        if not city and len(parts) >= 2 and parts[-1].lower() == "india":
            city = parts[-2] if not is_state(parts[-2]) else (parts[-3] if len(parts) >= 3 else None)
    text = f"{loc.get('name', '')} {text}"
    return title_case(city), find_state(text), text


def from_jsonld(html: str, page_url: str, source: str, today: str, require_running: bool = True) -> list[Event]:
    out = []
    for e in jsonld_events(html):
        name = strip_html(e.get("name"))
        desc = strip_html(e.get("description"))
        if not name or (require_running and not is_running(name, desc[:400])):
            continue
        start = to_ist_date(e.get("startDate"))
        if not start or start < today:
            continue
        city, state, place_text = _place(e)
        country = ""
        loc = e.get("location")
        if isinstance(loc, dict) and isinstance(loc.get("address"), dict):
            country = str(loc["address"].get("addressCountry") or "")
        if country and country.upper() not in ("IN", "IND", "INDIA"):
            continue
        if not country and "india" not in place_text.lower() and not state and "india" not in desc.lower():
            continue
        offers = _offers(e)
        ends = sorted(filter(None, (to_ist_date(o.get("availabilityEnds") or o.get("validThrough")) for o in offers)))
        prices = [float(o["price"]) for o in offers if str(o.get("price", "")).replace(".", "", 1).isdigit()]
        org = e.get("organizer")
        if isinstance(org, list):
            org = org[0] if org else None
        offer_names = " | ".join(str(o.get("name") or "") for o in offers)
        km = distances(f"{name} | {offer_names}") or distances(desc)
        for o in offers:  # "Marathon (Timed)", "Phase 4 | Full Marathon": no number but a full marathon
            n = str(o.get("name") or "")
            if re.search(r"\bmarathon\b", n, re.I) and not re.search(r"half|\d", n, re.I) and 42.2 not in km:
                km = sorted(km + [42.2])
        if require_running and not km and not re.search(r"marathon|ultra|trail", name, re.I):
            continue  # "run" in a name is not enough: needs a distance or a clear race word
        ev = Event(
            name=name, start=start, end=to_ist_date(e.get("endDate")), source=source,
            url=e.get("url") or page_url, sourceUrl=page_url, organiser=org.get("name") if isinstance(org, dict) else org,
            city=city, state=state, distancesKm=km,
            regUrl=(offers[0].get("url") if offers else None) or page_url,
            priceFromInr=min(prices) if prices else None,
            perDistanceClose=[{"name": o.get("name"), "saleEnd": to_ist_date(o.get("availabilityEnds") or o.get("validThrough")),
                               "priceInr": o.get("price")} for o in offers],
        )
        if ends:
            ev.regClose, ev.regCloseConfirmed, ev.regCloseBasis = ends[-1], True, "offer_availability_ends"
        if offers and all("SoldOut" in str(o.get("availability", "")) for o in offers):
            ev.regStatus = "sold_out"
        if str(e.get("eventStatus", "")).endswith(("Cancelled", "Postponed")):
            continue
        details.apply(ev, details.extract(f"{name} | {offer_names} | {desc}"), page_url)
        out.append(ev.finish(today))
    return out


def jsonld_page(f: Fetcher, url: str, source: str, today: str) -> list[Event]:
    return from_jsonld(f.text(url), url, source, today)


# ---------------------------------------------------------------- District

DISTRICT_SITEMAP = "https://cdn.district.in/sitemap/event-detail-pages.xml"
SLUG_HINT = re.compile(r"marathon|-run-|-run$|runs-|running|trail-?run|ultra|-5k|-10k|-21k|half-|athon|walkathon|-race-", re.I)
SLUG_NOT = re.compile(r"cycl|bike|ride|swim|rc-racing|simulation|kart|cricket|trek|atv|quiz|comedy|concert|racket|padel|walkathon|treasure", re.I)


DISTRICT_CITIES = ["mumbai", "navi-mumbai", "thane", "pune", "bengaluru", "new-delhi", "gurgaon", "noida", "hyderabad",
                   "chennai", "kolkata", "ahmedabad", "jaipur", "chandigarh", "goa", "kochi", "lucknow", "indore", "bhopal",
                   "coimbatore", "guwahati", "nagpur", "surat", "vadodara", "dehradun", "visakhapatnam", "mysuru", "trivandrum"]


def district(f: Fetcher, today: str, limit: int = 400) -> list[Event]:
    """Event links from the sitemap plus the per-city sports and fitness listing pages (the sitemap lags)."""
    urls = []
    xml = f.safe(f.text, DISTRICT_SITEMAP, "district")
    if xml:
        urls += re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", xml)
    for city in DISTRICT_CITIES:
        for genre in ("sports", "fitness-events"):
            html = f.safe(f.text, f"https://www.district.in/events/{genre}-in-{city}-book-tickets", "district")
            if html:
                urls += ["https://www.district.in" + p for p in re.findall(r"/events/[a-z0-9-]+-buy-tickets", html)]
    urls = list(dict.fromkeys(urls))
    cand = [u for u in urls if SLUG_HINT.search(u.rsplit("/", 1)[-1]) and not SLUG_NOT.search(u)]
    # skip editions whose slug date is clearly past, e.g. -oct2-2025-
    year_now = int(today[:4])
    cand = [u for u in cand if not (m := re.search(r"-(20\d\d)-buy-tickets", u)) or int(m.group(1)) >= year_now]
    out = []
    for u in cand[:limit]:
        evs = f.safe(lambda x: jsonld_page(f, x, "district", today), u, "district")
        out += evs or []
    return out


# ---------------------------------------------------------------- KonfHub

def konfhub_page(f: Fetcher, url: str, today: str) -> list[Event]:
    html = f.text(url)
    evs = from_jsonld(html, url, "konfhub", today)
    if evs:
        return evs
    nd = next_data(html) or {}
    # KonfHub keeps event fields in pageProps; key names seen: name, start_date, end_date, end_timestamp
    props = nd.get("props", {}).get("pageProps", {})
    data = props.get("data") or props.get("eventData") or props.get("event") or props
    stack, found = [data], None
    while stack and not found:
        cur = stack.pop()
        if isinstance(cur, dict):
            if "start_date" in cur and ("name" in cur or "event_name" in cur):
                found = cur
                break
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)
    if not found:
        return []
    name = found.get("name") or found.get("event_name")
    desc = strip_html(found.get("description") or "")
    start = to_ist_date(found.get("start_date"))
    if not start or start < today or not is_running(name, desc[:400]):
        return []
    place = " ".join(str(found.get(k) or "") for k in ("location", "venue", "city", "state", "address"))
    ev = Event(name=name, start=start, end=to_ist_date(found.get("end_date")), source="konfhub", url=url, sourceUrl=url,
               regUrl=url, organiser=found.get("organiser_name") or found.get("organizer_name"),
               city=title_case(found.get("city")), state=found.get("state") or find_state(place),
               distancesKm=distances(f"{name} {desc}"))
    details.apply(ev, details.extract(details.page_text(html)), url)
    return [ev.finish(today)]


# ---------------------------------------------------------------- routing for links found while crawling

PLATFORM_ROUTES = [
    (re.compile(r"zenmountain\.in/event/([a-z0-9-]+)"), "zenmountain"),
    (re.compile(r"district\.in/events/[a-z0-9-]+-buy-tickets"), "district"),
    (re.compile(r"konfhub\.com/[a-z0-9-]+/?$"), "konfhub"),
    (re.compile(r"ifinish\.in/running/[A-Za-z0-9_-]+"), "ifinish"),
    (re.compile(r"mysamay\.in/e/[A-Za-z0-9_-]+"), "mysamay"),
    (re.compile(r"bookmyrace\.in/events/[a-z0-9-]+/?$"), "bookmyrace"),
    (re.compile(r"kheldwar\.com/event/[a-z0-9-]+"), "kheldwar"),
]


def route(url: str):
    for rx, name in PLATFORM_ROUTES:
        m = rx.search(url)
        if m:
            return name, m
    return None, None


def fetch_platform_link(f: Fetcher, url: str, today: str) -> list[Event]:
    name, m = route(url)
    if name == "zenmountain":
        ev = f.safe(lambda s: zenmountain_event(f, s, today), m.group(1), "zenmountain")
        return [ev] if ev else []
    if name == "konfhub":
        return f.safe(lambda u: konfhub_page(f, u, today), url, "konfhub") or []
    if name == "bookmyrace":
        from .pages import bookmyrace_page
        return f.safe(lambda u: bookmyrace_page(f, u, today), url, "bookmyrace") or []
    if name == "kheldwar":
        from .pages import meta_page
        return f.safe(lambda u: meta_page(f, u, "kheldwar", today), url, "kheldwar") or []
    if name:
        return f.safe(lambda u: jsonld_page(f, u, name, today), url, name) or []
    return []
