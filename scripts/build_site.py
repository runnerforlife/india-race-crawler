"""Build the public site: the calendar page with every race baked in, plus races.json for the alerts service.

    python scripts/build_site.py [out_dir]      # default: public/

Races come from data/events.json (the weekly crawl) merged with data/manual.json (hand-added races and the
Zen Mountain browser scrape), using the same merge rules as the crawler. Past races are dropped.
Vercel runs this on every push, so each Monday crawl commit redeploys the site with fresh data.
"""
import json
import re
import shutil
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from crawler.dedupe import dedupe  # noqa: E402
from crawler import clean, details, expected, score  # noqa: E402
from scripts.update_page import to_event  # noqa: E402


def main(out: str = "public"):
    out_dir = ROOT / out
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    today = date.today().isoformat()
    manual_path = ROOT / "data" / "manual.json"
    manual = json.loads(manual_path.read_text()) if manual_path.exists() else []
    crawled = json.loads((ROOT / "data" / "events.json").read_text())
    hand = [to_event(d, "manual") for d in manual]
    found = clean.tidy(hand, [to_event(d, "crawler") for d in crawled])
    print(f"{len(crawled) - len(found)} crawled records dropped by clean.tidy")
    merged = dedupe([e.finish(today) for e in hand + found if e.start >= today])
    template_text = (ROOT / "site" / "template.html").read_text()
    # Expected editions (annual races whose next date isn't announced) go in only once the page knows how
    # to show them as "usually <month>" rather than as a dated race: the template must read e.expected.
    projected = expected.expected_editions(expected.known_races(ROOT / "data"), merged, today)
    if "e.expected" in template_text:
        merged = sorted(merged + projected, key=lambda e: (e.start, e.name))
    print(f"{len(projected)} expected editions {'added' if 'e.expected' in template_text else 'held back (template does not show them yet)'}")
    det_path = ROOT / "data" / "details.json"  # the crawler's race-details cache, plus details read by hand
    det = json.loads(det_path.read_text()) if det_path.exists() else {}
    for e in merged:
        ent = det.get(e.id)
        if ent:
            details.apply(e, ent.get("details") or {}, ent.get("from"))
    sig_path = ROOT / "data" / "signals.json"
    signals = json.loads(sig_path.read_text()) if sig_path.exists() else {}
    for e in merged:  # before the first crawl with scores: cached signals, else what the race name shows
        if not e.score:
            ent = dict(signals.get(score.key(e.name)) or {})
            if not ent.get("pages"):
                ent["pages"] = {**score.read_pages("", e.name, e.url, today), "from": e.url}
            e.score = score.score(e, ent, {}, today)
    records = [e.as_dict() for e in merged]

    thumbs = ROOT / "data" / "thumbs"
    for r in records:  # ship only thumbnails that exist
        if r.get("thumb") and not (thumbs / Path(r["thumb"]).name).exists():
            r.pop("thumb", None)
            r.pop("thumbCredit", None)
    if thumbs.exists():
        (out_dir / "thumbs").mkdir()
        for p in thumbs.glob("*.webp"):
            shutil.copy2(p, out_dir / "thumbs" / p.name)

    body = "\n" + ",\n".join(json.dumps(r, ensure_ascii=False).replace("</", "<\\/") for r in records) + "\n"
    template = (ROOT / "site" / "template.html").read_text()
    if "/*EVENTS*/" not in template:
        sys.exit("site/template.html has no /*EVENTS*/ placeholder")
    html = template.replace("/*EVENTS*/", "[" + body + "]", 1)
    (out_dir / "index.html").write_text(html)
    shutil.copy2(ROOT / "site" / "why.html", out_dir / "why.html")
    (out_dir / "races.json").write_text(json.dumps(records, ensure_ascii=False))
    print(f"{len(manual)} manual + {len(crawled)} crawled -> {len(records)} races in {out_dir}")


if __name__ == "__main__":
    main(*sys.argv[1:])
