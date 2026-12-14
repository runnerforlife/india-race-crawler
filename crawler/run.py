"""Run every source, merge duplicates and write the results.

    python -m crawler.run                  # full crawl
    python -m crawler.run --only zenmountain,district
    python -m crawler.run --delay 1 --district-limit 50

Writes:
    data/events.json      merged races in the calendar page's events-data format (plus extra fields)
    data/candidates.json  pages that look like races but carry no structured data, for review
    data/report.json      counts per source, sites skipped and why, fetch errors
"""
from __future__ import annotations

import argparse
import json
import time
from datetime import date, datetime, timezone
from pathlib import Path

from .adapters import discovery, pages, platforms
from .common import Fetcher
from .details import add_details
from .score import add_scores
from .dedupe import dedupe
from . import expected
from .thumbs import add_thumbs

ROOT = Path(__file__).resolve().parent.parent


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="", help="comma list: zenmountain,district,bookmyrace,ultraracecalendar,capitaltrails,organisers")
    ap.add_argument("--delay", type=float, default=2.0, help="seconds between requests to the same site")
    ap.add_argument("--district-limit", type=int, default=400)
    ap.add_argument("--out", default=str(ROOT / "data"))
    ap.add_argument("--no-thumbs", action="store_true", help="skip race thumbnails")
    ap.add_argument("--no-scores", action="store_true", help="skip the race score (track record, results, Reddit reports, credentials)")
    ap.add_argument("--no-details", action="store_true", help="skip reading race sites for elevation, cut-offs, ITRA/UTMB, qualifiers")
    args = ap.parse_args(argv)

    today = date.today().isoformat()
    f = Fetcher(delay=args.delay)
    only = {s.strip() for s in args.only.split(",") if s.strip()}
    want = lambda name: not only or name in only  # noqa: E731
    seeds = json.loads((ROOT / "seeds.json").read_text())["organisers"]

    found, per_source, candidates, timings = [], {}, [], {}

    def run(name, fn):
        t0 = time.time()
        res = f.safe(lambda _: fn(), name, name) or []
        timings[name] = round(time.time() - t0)
        per_source[name] = len(res)
        found.extend(res)
        print(f"{name}: {len(res)} races in {timings[name]}s", flush=True)

    if want("zenmountain"):
        run("zenmountain", lambda: platforms.zenmountain(f, today))
    if want("district"):
        run("district", lambda: platforms.district(f, today, args.district_limit))
    if want("bookmyrace"):
        run("bookmyrace", lambda: pages.bookmyrace(f, today))
    if want("capitaltrails"):
        run("capitaltrails", lambda: pages.capitaltrails(f, today))
    if want("ultraracecalendar"):
        run("ultraracecalendar", lambda: discovery.ultraracecalendar(f, today))
    if want("organisers"):
        def org():
            evs, cands = discovery.organiser_sites(f, seeds, today)
            candidates.extend(cands)
            return evs
        run("organisers", org)

    upcoming = [e for e in found if e.start >= today]
    merged = dedupe(upcoming)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    race_details = {} if args.no_details else add_details(merged, f, out, today, prune=not only)
    scores = {} if args.no_scores else add_scores(merged, f, out, today)
    thumbs = {} if args.no_thumbs else add_thumbs(merged, f, out, prune=not only)
    known = expected.update_history(out, merged)  # races seen, for next year's expected editions
    (out / "events.json").write_text(json.dumps([e.as_dict() for e in merged], indent=1, ensure_ascii=False))
    (out / "candidates.json").write_text(json.dumps(candidates, indent=1, ensure_ascii=False))
    report = {
        "ranAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "recordsFound": len(found), "upcomingRaces": len(merged),
        "withConfirmedRegClose": sum(e.regCloseConfirmed for e in merged),
        "onMoreThanOneSource": sum(len(e.sources) > 1 for e in merged),
        "perSource": per_source, "secondsPerSource": timings,
        "skipped": f.skipped, "errors": f.errors[:200], "errorCount": len(f.errors),
        "reviewCandidates": len(candidates), "knownAnnualRaces": known, "thumbs": thumbs, "details": race_details, "scores": scores,
    }
    (out / "report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False))
    print(json.dumps({k: v for k, v in report.items() if k not in ("errors", "skipped")}, indent=1))
    for e in f.errors[:20]:
        print("error:", e["source"], e["url"], e["error"], flush=True)
    for url, why in list(f.skipped.items())[:20]:
        print("skipped:", url, why, flush=True)


if __name__ == "__main__":
    main()
