"""Thumbnail per race, from the event page's og:image (or twitter:image).

Each image is cropped to 480x300 WebP (quality 68) and saved as data/thumbs/<id>.webp; the record
gets thumb="thumbs/<id>.webp" and thumbCredit=<page the image came from>. Skipped: images smaller
than 300x160, and an image that several races share (usually the site's logo). Results are cached in
data/thumbs/index.json, so a weekly run only fetches pages for races it has not seen before.
Needs Pillow; without it, thumbnails are skipped and the crawl carries on.
"""
from __future__ import annotations

import io
import json
import re
import urllib.parse
from html.parser import HTMLParser
from pathlib import Path

from .common import Event, Fetcher, Skip

W, H, QUALITY, MIN_W, MIN_H = 480, 300, 68, 300, 160
KEYS = ("og:image:secure_url", "og:image", "og:image:url", "twitter:image", "twitter:image:src")


class _Meta(HTMLParser):
    def __init__(self):
        super().__init__()
        self.found: dict[str, str] = {}

    def handle_starttag(self, tag, attrs):
        if tag != "meta":
            return
        a = dict(attrs)
        key = (a.get("property") or a.get("name") or "").strip().lower()
        if key in KEYS and a.get("content") and key not in self.found:
            self.found[key] = a["content"].strip()


def image_url(html: str, page_url: str) -> str | None:
    p = _Meta()
    try:
        p.feed(html)
    except Exception:  # noqa: BLE001 - broken HTML: use what was parsed
        pass
    for k in KEYS:
        if p.found.get(k):
            u = urllib.parse.urljoin(page_url, p.found[k])
            return u if u.startswith(("http://", "https://")) else None
    return None


def crop(data: bytes) -> bytes | None:
    """480x300 WebP, centre-cropped; None if the image is too small or unreadable."""
    from PIL import Image
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
    except Exception:  # noqa: BLE001
        return None
    if im.width < MIN_W or im.height < MIN_H:
        return None
    im = im.convert("RGB")
    target = W / H
    if im.width / im.height > target:
        nw = round(im.height * target)
        left = (im.width - nw) // 2
        im = im.crop((left, 0, left + nw, im.height))
    else:
        nh = round(im.width / target)
        top = (im.height - nh) // 2
        im = im.crop((0, top, im.width, top + nh))
    im = im.resize((W, H), Image.LANCZOS)
    out = io.BytesIO()
    im.save(out, "WEBP", quality=QUALITY, method=6)
    return out.getvalue()


def add_thumbs(events: list[Event], f: Fetcher, data_dir: Path, prune: bool = False, log=print) -> dict:
    try:
        import PIL  # noqa: F401
    except ImportError:
        log("thumbs: Pillow not installed, skipping")
        return {"skipped": "Pillow not installed"}
    tdir = data_dir / "thumbs"
    tdir.mkdir(parents=True, exist_ok=True)
    index_path = tdir / "index.json"
    index = json.loads(index_path.read_text()) if index_path.exists() else {}

    # 1. find each race's image URL (cached per race id)
    for ev in events:
        if ev.id in index:
            continue
        for page in dict.fromkeys(u for u in (ev.sourceUrl, ev.url) if u):
            html = f.safe(f.text, page, "thumbs")
            img = image_url(html, page) if html else None
            if img:
                index[ev.id] = {"image": img, "credit": page}
                break
        else:
            index[ev.id] = {"image": None, "credit": None}

    # 2. an image shared by several races is a logo or a site default
    users: dict[str, set] = {}
    for ev in events:
        img = (index.get(ev.id) or {}).get("image")
        if img:
            users.setdefault(img, set()).add(ev.id)
    shared = {img for img, ids in users.items() if len(ids) > 1}

    made = reused = 0
    for ev in events:
        ent = index.get(ev.id) or {}
        img, path = ent.get("image"), tdir / f"{ev.id}.webp"
        if not img or img in shared or re.search(r"logo|favicon|placeholder|default", img, re.I):
            path.unlink(missing_ok=True)
            continue
        if not path.exists():
            if ent.get("tooSmall"):
                continue
            try:
                webp = crop(f._raw(img, accept="image/*"))
            except Skip:
                continue
            except Exception as e:  # noqa: BLE001
                f.errors.append({"source": "thumbs", "url": img, "error": f"{type(e).__name__}: {e}"[:300]})
                continue
            if not webp:
                ent["tooSmall"] = True
                continue
            path.write_bytes(webp)
            made += 1
        else:
            reused += 1
        ev.thumb, ev.thumbCredit = f"thumbs/{ev.id}.webp", ent["credit"]

    if prune:  # full runs only: drop thumbnails of races no longer listed
        keep = {e.id for e in events}
        for p in tdir.glob("*.webp"):
            if p.stem not in keep:
                p.unlink()
        index = {k: v for k, v in index.items() if k in keep}
    index_path.write_text(json.dumps(index, indent=1, ensure_ascii=False))
    stats = {"made": made, "reused": reused, "sharedSkipped": len(shared),
             "withThumb": sum(1 for e in events if e.thumb)}
    log(f"thumbs: {stats}")
    return stats
