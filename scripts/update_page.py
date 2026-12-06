"""Merge crawler output into the calendar page's events-data block.

    python scripts/update_page.py path/to/index.html [data/events.json]

Races already in the page (hand-added or from earlier runs) are kept and merged with crawled ones;
crawled data wins for registration close dates, prices and status. Past races are dropped.
"""
import json
import re
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from crawler.common import Event  # noqa: E402
from crawler.dedupe import dedupe  # noqa: E402

BLOCK = re.compile(r'(<script type="application/json" id="events-data">)(.*?)(</script>)', re.S)
FIELDS = set(Event.__dataclass_fields__)


def to_event(d: dict, default_source: str) -> Event:
    d = {k: v for k, v in d.items() if k in FIELDS}
    d.setdefault("source", default_source)
    d.setdefault("url", d.get("regUrl") or "")
    return Event(**d)


def main(page_path: str, events_path: str = "data/events.json"):
    page = Path(page_path)
    html = page.read_text()
    m = BLOCK.search(html)
    if not m:
        sys.exit("no events-data block found")
    today = date.today().isoformat()
    existing = [to_event(d, "manual") for d in json.loads(m.group(2))]
    crawled = [to_event(d, "crawler") for d in json.loads(Path(events_path).read_text())]
    merged = dedupe([e.finish(today) for e in existing + crawled if e.start >= today])
    body = "\n" + ",\n".join(json.dumps(e.as_dict(), ensure_ascii=False) for e in merged) + "\n"
    page.write_text(html[:m.start(2)] + "[" + body + "]\n" + html[m.end(2):])
    print(f"{len(existing)} on page + {len(crawled)} crawled -> {len(merged)} races")


if __name__ == "__main__":
    main(*sys.argv[1:])
