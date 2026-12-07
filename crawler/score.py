"""Race score from public signals: an interim score out of 100 until finishers can rate races.

Four groups, each worth a share of 100:
    record       30  editions held; whether last year's edition ran on its announced date
    finishers    25  finisher counts per edition from public results pages, and their trend
    reports      25  what runners wrote in the last 12 months (Reddit, via its Data API)
    credentials  20  course certificate or ITRA/UTMB listing, chip timing partner, medical cover

Every item of evidence carries the date it was published or checked and a link. Evidence older than
two editions is dropped; runner reports older than 12 months are dropped. A group with no evidence is
left out and the others are scaled to 100; a race needs at least two groups to get a score.
Star ratings from other sites are never read or copied. Runner reports are summarised as counts of
themes in our own words, with links to the originals.

Runner reports also come from blogs and race-report sites found and read by hand ("web" items in the
cache, same shape as Reddit items: link, date, source, tone, themes).

Cache: data/signals.json, keyed by race name without the year, so a race's history carries over from
one edition to the next. Finisher counts: data/finishers.json (filled from results pages; see README).
"""
from __future__ import annotations

import base64
import json
import math
import os
import re
import time
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path

from .common import USER_AGENT, Event, Fetcher, links
from .details import page_text

WEIGHTS = {"record": 30, "finishers": 25, "reports": 25, "credentials": 20}
MIN_GROUPS = 2
PAGE_RECHECK_DAYS = 28
REPORT_MONTHS = 12

ORD = r"(\d{1,2})(?:st|nd|rd|th)"
EDITION = [
    re.compile(ORD + r"\s+(?:edition|season|year)\b", re.I),
    re.compile(r"\b(?:edition|season)\s*(?:no\.?\s*|#\s*)?(\d{1,2})\b", re.I),
]
NAME_SEASON = re.compile(r"\b(?:S|Season\s*|Edition\s*)(\d{1,2})\b|\b(\d{1,2})\.0\b|" + ORD + r"\s+edition", re.I)
FIRST_YEAR = re.compile(r"\b(?:since|started in|first (?:held|edition) in|inaugurated in|began in|established in|est\.?)\s*((?:19|20)\d\d)\b", re.I)
TIMERS = {
    "Sportstimingsolutions": r"sports\s*timing\s*solutions|sportstimingsolutions",
    "MySamay": r"my\s*samay",
    "iFinish": r"\bifinish\b",
    "Timing Technologies": r"timing\s+technologies",
    "ChronoTrack": r"chronotrack",
    "Race Result": r"race\s*result\b",
    "Index Timing": r"index\s+timing",
    "MyRace": r"myrace\s*(?:india|timing)|myraceindia",
}
CHIP = re.compile(r"chip[\s-]*tim(?:ed|ing)|timing\s+chip|rfid\s+(?:bib|tag|chip)|timed\s+by", re.I)
MEDICAL = re.compile(r"ambulance|medical\s+(?:support|team|aid|cover|staff|station|tent|assistance)|doctors?\s+(?:on|at)|paramedic|first[\s-]aid\s+(?:station|team|post)|physio(?:therapy)?\s+(?:support|station|team)", re.I)
NEGATION = re.compile(r"\b(no|not|without|isn'?t)\b[\w\s-]{0,15}$", re.I)
LABEL = re.compile(r"world\s+athletics\s+(platinum|gold|elite|label)", re.I)

# runner reports: tone words and the themes runners talk about
POS = re.compile(r"\b(well[\s-]organi[sz]ed|well[\s-]marked|great|amazing|awesome|loved|love it|recommend|brilliant|fantastic|superb|excellent|beautiful|scenic|smooth|best race|top[\s-]notch|kudos|enjoyed|perfect)\b", re.I)
NEG = re.compile(r"\b(poorly|badly|chaos|chaotic|mismanag\w*|disappoint\w*|worst|ran out|run out|lack of|no water|overpriced|refund|unsafe|got lost|wrong turn|wrong route|delayed|scam|pathetic|terrible|horrible|avoid|never again|mess)\b", re.I)
THEMES = {
    "Course marking": r"marking|marked|signage|got lost|wrong turn|wrong route|markers?\b",
    "Aid stations": r"aid station|hydration|water station|electrolyte|refreshment|food\b|nutrition",
    "Organisation": r"organi[sz]|management|mismanag|volunteer|bib collection|expo|start line|logistics",
    "Course and scenery": r"scenic|view|course|route|terrain|climb|beautiful",
    "Timing and results": r"timing|results?\b|chip|certificate",
    "Transport and parking": r"parking|bus\b|transport|shuttle|cab\b|traffic",
    "Medical and safety": r"medical|ambulance|safety|unsafe|injur|heat",
    "Price and goodies": r"price|expensive|overpriced|fee\b|medal|t-?shirt|goodie",
}
THEMES = {k: re.compile(v, re.I) for k, v in THEMES.items()}


def key(name: str) -> str:
    """Race name without the year, season or edition numbers: the same key every year."""
    n = re.sub(r"\b20\d\d\b|\bS\d{1,2}\b|\b\d{1,2}\.0\b|\b\d{1,2}(?:st|nd|rd|th)\s+edition\b|\bseason\s*\d+\b", " ", name, flags=re.I)
    return "".join(re.findall(r"[a-z0-9]+", n.lower()))


def _days(a: str, b: str) -> int:
    return (date.fromisoformat(a) - date.fromisoformat(b)).days


def _clean(n: float) -> float:
    return round(max(0.0, min(1.0, n)), 2)


# ---------- reading the race's own pages ----------

def read_pages(text: str, name: str, url: str, today: str) -> dict:
    """Editions, first year, timing partner and medical cover stated on a race's pages."""
    t = " ".join((text or "").split())
    out: dict = {"checked": today, "from": url}
    eds = []
    for rx in EDITION:
        eds += [int(m.group(1)) for m in rx.finditer(t) if not NEGATION.search(t[max(0, m.start() - 20):m.start()])]
    m = NAME_SEASON.search(name or "")
    if m:
        eds.append(int(next(g for g in m.groups() if g)))
    eds = [e for e in eds if 1 <= e <= 60]
    if eds:
        out["editions"] = max(eds)
    yrs = [int(m.group(1)) for m in FIRST_YEAR.finditer(t)]
    yrs = [y for y in yrs if 1980 <= y <= int(today[:4])]
    if yrs:
        out["firstYear"] = min(yrs)
    timers = [n for n, rx in TIMERS.items() if re.search(rx, t, re.I)]
    if timers:
        out["timing"] = timers[0]
    elif CHIP.search(t):
        out["timing"] = "chip"
    lab = LABEL.search(t)
    if lab:
        out["label"] = "World Athletics " + (lab.group(1).title() + " Label" if lab.group(1).lower() != "label" else "Label") + " road race"
    med = [m for m in MEDICAL.finditer(t) if not NEGATION.search(t[max(0, m.start() - 20):m.start()])]
    if med:
        out["medical"] = sorted({m.group(0).lower() for m in med})[:3]
    return out


# ---------- results pages (Sportstimingsolutions) ----------

STS_LIST = "https://sportstimingsolutions.in/results"


def sts_events(html: str) -> list[dict]:
    """Result pages listed on Sportstimingsolutions: links carry base64 JSON {e_name, e_id}."""
    out, seen = [], set()
    for href, _ in links(html, STS_LIST):
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(href).query).get("q")
        if not q or "sportstimingsolutions" not in href:
            continue
        try:
            raw = q[0] + "=" * (-len(q[0]) % 4)
            d = json.loads(base64.b64decode(raw).decode("utf-8"))
        except Exception:  # noqa: BLE001 - not a results token
            continue
        if d.get("e_id") in seen or not d.get("e_name"):
            continue
        seen.add(d["e_id"])
        y = re.search(r"\b(20\d\d)\b", d["e_name"])
        out.append({"name": d["e_name"], "id": d["e_id"], "year": int(y.group(1)) if y else None, "url": href})
    return out


# ---------- runner reports (Reddit Data API) ----------

class Reddit:
    """Reddit's Data API with an app-only OAuth token. Needs REDDIT_CLIENT_ID, REDDIT_CLIENT_SECRET and
    REDDIT_USER_AGENT (e.g. "script:mynextrun-crawler:0.1 (by /u/yourname)"), from the environment or from
    ~/.mynextrun/reddit.json ({"client_id", "client_secret", "user_agent"}) on the crawl machine, so the
    secret never goes in the repository. Without them Reddit is skipped."""

    CRED_FILE = Path(os.environ.get("REDDIT_CREDENTIALS_FILE", "~/.mynextrun/reddit.json")).expanduser()

    def __init__(self, delay: float = 1.0):
        try:
            cred = json.loads(self.CRED_FILE.read_text()) if self.CRED_FILE.exists() else {}
        except (OSError, ValueError):
            cred = {}
        self.id = os.environ.get("REDDIT_CLIENT_ID") or cred.get("client_id")
        self.secret = os.environ.get("REDDIT_CLIENT_SECRET") or cred.get("client_secret")
        self.ua = os.environ.get("REDDIT_USER_AGENT") or cred.get("user_agent") or USER_AGENT
        self.delay = delay
        self.token = None
        self._last = 0.0

    @property
    def ready(self) -> bool:
        return bool(self.id and self.secret)

    def _token(self):
        auth = base64.b64encode(f"{self.id}:{self.secret}".encode()).decode()
        req = urllib.request.Request("https://www.reddit.com/api/v1/access_token", data=b"grant_type=client_credentials",
                                     headers={"Authorization": "Basic " + auth, "User-Agent": self.ua})
        with urllib.request.urlopen(req, timeout=30) as r:
            self.token = json.loads(r.read())["access_token"]

    def get(self, path: str, **params):
        if not self.token:
            self._token()
        wait = self.delay - (time.time() - self._last)
        if wait > 0:
            time.sleep(wait)
        url = "https://oauth.reddit.com" + path + "?" + urllib.parse.urlencode({**params, "raw_json": 1})
        req = urllib.request.Request(url, headers={"Authorization": "Bearer " + self.token, "User-Agent": self.ua})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read())
        finally:
            self._last = time.time()

    def search(self, name: str) -> list[dict]:
        """Posts from the last year that name the race, with their top comments that mention it too."""
        res = self.get("/search", q=f'"{name}"', t="year", sort="relevance", limit=25, type="link")
        posts = [c["data"] for c in res.get("data", {}).get("children", [])]
        items = []
        for p in posts:
            body = f"{p.get('title', '')} {p.get('selftext', '')}"
            if not mentions(body, name):
                continue
            items.append(_item(p["id"], body, "https://www.reddit.com" + p["permalink"], p["created_utc"], p.get("subreddit"), p.get("title")))
            if p.get("num_comments", 0) and len(items) < 15:
                tree = self.get(f"/comments/{p['id']}", limit=40, depth=1, sort="top")
                for c in (tree[1]["data"]["children"] if len(tree) > 1 else []):
                    c = c.get("data", {})
                    if c.get("body") and len(c["body"]) > 60:
                        items.append(_item(c["id"], c["body"], "https://www.reddit.com" + c.get("permalink", p["permalink"]),
                                           c.get("created_utc", p["created_utc"]), p.get("subreddit"), p.get("title")))
        return items


def mentions(text: str, name: str) -> bool:
    words = [w for w in re.findall(r"[a-z0-9]+", re.sub(r"\b20\d\d\b", "", name.lower())) if len(w) > 2 and w not in {"the", "run", "race", "and"}]
    t = text.lower()
    return bool(words) and sum(w in t for w in words) >= max(1, math.ceil(len(words) * .7))


def tone(text: str) -> str:
    p, n = len(POS.findall(text)), len(NEG.findall(text))
    return "pos" if p > n else "neg" if n > p else "mix"


def _item(id_: str, text: str, url: str, ts: float, sub: str | None, title: str | None) -> dict:
    d = time.strftime("%Y-%m-%d", time.gmtime(ts))
    themes = {}
    for sent in re.split(r"(?<=[.!?])\s+|\n+", text):
        for k, rx in THEMES.items():
            if rx.search(sent):
                themes.setdefault(k, tone(sent))
    return {"id": id_, "u": url, "d": d, "src": f"r/{sub}" if sub else "Reddit", "title": (title or "")[:90],
            "tone": tone(text), "themes": themes}


# ---------- the score ----------

def score(ev: Event, ent: dict, finishers: dict, today: str) -> dict | None:
    """The score record for one race from its cached signals; None when fewer than MIN_GROUPS groups have evidence."""
    year = int(ev.start[:4])
    oldest = (date.fromisoformat(ev.start) - timedelta(days=2 * 366)).isoformat()  # two editions back
    groups = {}

    pages = ent.get("pages") or {}
    eds = pages.get("editions")
    if not eds and pages.get("firstYear"):
        eds = year - pages["firstYear"] + 1  # upper bound: assumes one edition a year
    rec_items, parts = [], []
    if eds and eds > 1:
        parts.append(min(1.0, math.log2(eds) / math.log2(10)))  # 2nd edition 0.3, 5th 0.7, 10th+ 1.0
        txt = f"{_ordinal(eds)} edition" + (f", first held in {pages['firstYear']}" if pages.get("firstYear") else "")
        rec_items.append({"t": txt, "u": pages.get("from"), "d": pages.get("dated") or pages.get("checked")})
    elif eds == 1:
        rec_items.append({"t": "First edition", "u": pages.get("from"), "d": pages.get("checked"), "no": True})
    last = (ent.get("editions") or {}).get(str(year - 1))
    res_last = (ent.get("results") or {}).get(str(year - 1))
    if last and last.get("lastSeen", "") >= (date.fromisoformat(last["announced"]) - timedelta(days=14)).isoformat():
        moved = abs(_days(last["last"], last["announced"]))
        parts.append(1.0 if moved <= 1 else 0.4)
        rec_items.append({"t": f"{year - 1} edition ran on its announced date, {_fmt(last['last'])}" if moved <= 1
                          else f"{year - 1} edition moved by {moved} days, to {_fmt(last['last'])}",
                          "u": (res_last or {}).get("url") or ev.url, "d": last["lastSeen"]})
    elif res_last:
        parts.append(1.0)
        rec_items.append({"t": f"{year - 1} edition held: results published", "u": res_last["url"], "d": res_last.get("checked")})
    if parts:
        groups["record"] = {"f": _clean(sum(parts) / len(parts)), "items": rec_items}
    elif rec_items:
        groups["record"] = {"f": None, "items": rec_items}

    fin = {int(y): v for y, v in {**(ent.get("results") or {}), **(finishers or {})}.items()
           if isinstance(v, dict) and v.get("n") and int(y) >= year - 2}
    if fin:
        ys = sorted(fin)
        n = fin[ys[-1]]["n"]
        size = min(1.0, math.log10(max(n, 10)) / math.log10(5000))  # 100 finishers 0.54, 1,000 0.81, 5,000+ 1.0
        f = size
        if len(ys) > 1:
            g = n / fin[ys[-2]]["n"] - 1
            trend = 1.0 if g >= .1 else .75 if g >= -.1 else .4 if g >= -.3 else .1
            f = .6 * size + .4 * trend
        groups["finishers"] = {"f": _clean(f), "years": [{"y": y, "n": fin[y]["n"], "u": fin[y].get("u") or fin[y].get("url")} for y in ys]}

    cutoff = (date.fromisoformat(today) - timedelta(days=REPORT_MONTHS * 30)).isoformat()
    items = [i for i in (ent.get("reddit") or {}).get("items", []) + (ent.get("web") or {}).get("items", [])
             if i["d"] >= cutoff and i["d"] >= oldest]
    if items:
        c = {t: sum(i["tone"] == t for i in items) for t in ("pos", "mix", "neg")}
        f = (c["pos"] + .5 * c["mix"] + 1.5) / (len(items) + 3)  # few reports pull towards the middle
        themes = []
        for k in THEMES:
            hits = [i["themes"][k] for i in items if k in i["themes"]]
            if len(hits) >= 2 or (hits and len(items) <= 3):
                good, bad = hits.count("pos"), hits.count("neg")
                half = len(hits) / 2
                verdict = ("praised" if good > bad and good >= half else
                           "raised as a problem" if bad > good and bad >= half else "mentioned, views mixed")
                themes.append({"t": f"{k}: {verdict}", "n": len(hits)})
        themes.sort(key=lambda x: -x["n"])
        posts = sorted({i["u"].split("/comment/")[0]: i for i in items if i.get("title")}.values(), key=lambda i: i["d"], reverse=True)
        groups["reports"] = {"f": _clean(f) if len(items) >= 3 else None, "n": len(items), **c, "themes": themes[:4],
                             "links": [{"t": i["title"], "u": i["u"], "d": i["d"], "src": i["src"]} for i in posts[:4]]}

    cred, cf = [], []
    if ev.courseCert:
        cred.append({"t": f"{ev.courseCert}-certified course", "u": ev.detailsFrom})
        cf.append(.4)
    elif pages.get("label"):
        cred.append({"t": pages["label"], "u": pages.get("credFrom") or pages.get("from"), "d": pages.get("dated") or pages.get("checked")})
        cf.append(.4)
    elif ev.itraPoints or ev.utmbIndex:
        cred.append({"t": f"ITRA-listed, {ev.itraPoints} ITRA point{'s' if (ev.itraPoints or 0) > 1 else ''}" if ev.itraPoints else "UTMB Index race", "u": ev.detailsFrom})
        cf.append(.4)
    if pages.get("timing"):
        cred.append({"t": "Chip timing" + (f" by {pages['timing']}" if pages["timing"] != "chip" else ""), "u": pages.get("from"), "d": pages.get("checked")})
        cf.append(.3)
    if pages.get("medical"):
        cred.append({"t": "Medical cover stated: " + ", ".join(pages["medical"]), "u": pages.get("credFrom") or pages.get("from"), "d": pages.get("checked")})
        cf.append(.3)
    if cred:
        groups["credentials"] = {"f": _clean(sum(cf)), "items": cred}

    scored = {k: g for k, g in groups.items() if g.get("f") is not None}
    if len(scored) < MIN_GROUPS:
        return {"v": None, "checked": today, "groups": groups} if groups else None
    v = round(100 * sum(g["f"] * WEIGHTS[k] for k, g in scored.items()) / sum(WEIGHTS[k] for k in scored))
    return {"v": v, "checked": today, "groups": groups}


def _ordinal(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _fmt(d: str) -> str:
    x = date.fromisoformat(d)
    return f"{x.day} {x.strftime('%b %Y')}"


# ---------- the weekly step ----------

def add_scores(events: list[Event], f: Fetcher, data_dir: Path, today: str, reddit: Reddit | None = None, log=print) -> dict:
    """Collect signals for each race, cache them in data/signals.json and set ev.score."""
    path = data_dir / "signals.json"
    cache = json.loads(path.read_text()) if path.exists() else {}
    fin_path = data_dir / "finishers.json"
    finishers = json.loads(fin_path.read_text()) if fin_path.exists() else {}
    stale = (date.fromisoformat(today) - timedelta(days=PAGE_RECHECK_DAYS)).isoformat()
    reddit = reddit if reddit is not None else Reddit()
    stats = {"pagesRead": 0, "redditSearches": 0, "resultsMatched": 0}

    sts = f.safe(f.text, STS_LIST, "results") or ""
    listed = sts_events(sts) if sts else []

    for ev in events:
        k = key(ev.name)
        ent = cache.setdefault(k, {})
        # edition history: the date first announced and the latest date seen, per year
        y = ev.start[:4]
        ed = ent.setdefault("editions", {}).setdefault(y, {"announced": ev.start, "last": ev.start, "lastSeen": today})
        ed["last"], ed["lastSeen"] = ev.start, today

        if (ent.get("pages") or {}).get("checked", "") < stale:
            texts = []
            for url in dict.fromkeys(u for u in (ev.url, ev.detailsFrom) if u):
                html = f.safe(f.text, url, "signals")
                if html:
                    texts.append(page_text(html))
            if texts:
                old_pages = ent.get("pages") or {}
                ent["pages"] = read_pages(" | ".join(texts), ev.name, ev.url, today)
                for k2 in ("editions", "firstYear", "dated", "label", "medical", "credFrom"):  # keep facts read earlier from other public pages
                    if k2 in old_pages and k2 not in ent["pages"]:
                        ent["pages"][k2] = old_pages[k2]
                if "editions" in old_pages and ent["pages"].get("editions") == old_pages["editions"]:
                    ent["pages"]["from"] = old_pages.get("from", ent["pages"]["from"])
                stats["pagesRead"] += 1

        for r in listed:
            if r["year"] and key(r["name"]) == k:
                res = ent.setdefault("results", {}).setdefault(str(r["year"]), {})
                res.update({"url": r["url"], "checked": today})
                stats["resultsMatched"] += 1

        if reddit.ready and (ent.get("reddit") or {}).get("checked") != today:
            try:
                found = reddit.search(ev.name)
                old = {i["id"]: i for i in (ent.get("reddit") or {}).get("items", [])}
                old.update({i["id"]: i for i in found})
                cutoff = (date.fromisoformat(today) - timedelta(days=REPORT_MONTHS * 30)).isoformat()
                ent["reddit"] = {"checked": today, "items": [i for i in old.values() if i["d"] >= cutoff]}
                stats["redditSearches"] += 1
            except Exception as e:  # noqa: BLE001 - Reddit down or token refused: keep last week's reports
                f.errors.append({"source": "reddit", "url": ev.name, "error": f"{type(e).__name__}: {e}"[:300]})

        ev.score = score(ev, ent, finishers.get(k) or {}, today)

    # forget races not seen for three years
    old = (date.fromisoformat(today) - timedelta(days=3 * 366)).isoformat()
    cache = {k: v for k, v in cache.items() if max((e.get("lastSeen", "") for e in v.get("editions", {}).values()), default=today) >= old}
    path.write_text(json.dumps(cache, indent=1, ensure_ascii=False, sort_keys=True))
    stats["scored"] = sum(1 for e in events if e.score and e.score.get("v") is not None)
    stats["redditConfigured"] = reddit.ready
    log(f"scores: {stats}")
    return stats
