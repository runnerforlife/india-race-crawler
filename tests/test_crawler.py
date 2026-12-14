"""Offline tests: parsers and merging, using pages saved from the live sites on 6 Dec 2026."""
import json
import unittest
from pathlib import Path

from crawler.adapters import platforms, discovery
from crawler.common import Event, distances, parse_human_date, to_ist_date, Fetcher
from crawler.dedupe import dedupe

FIX = Path(__file__).parent / "fixtures"
TODAY = "2026-12-06"


class FakeFetcher(Fetcher):
    def __init__(self, routes):
        super().__init__(delay=0)
        self.routes = routes

    def allowed(self, url):
        return True

    def json(self, url):
        for k, v in self.routes.items():
            if url.endswith(k):
                return v
        raise KeyError(url)

    def text(self, url):
        return self.routes[url]


class Helpers(unittest.TestCase):
    def test_distances(self):
        self.assertEqual(distances("100 Miles | 100 Kms | 50 Kms | 25K | 10K"), [10, 25, 50, 100, 160.9])
        self.assertEqual(distances("Half Marathon, 10K and 5K fun run"), [5, 10, 21.1])

    def test_dates(self):
        self.assertEqual(to_ist_date("2026-12-03T23:59:00Z"), "2026-12-04")
        self.assertEqual(parse_human_date("Sun, 31st January 2027"), "2027-01-31")
        self.assertEqual(parse_human_date("January 24, 2027"), "2027-01-24")


class District(unittest.TestCase):
    def test_jsonld_event(self):
        html = (FIX / "district_run2cure.html").read_text()
        evs = platforms.from_jsonld(html, "https://www.district.in/events/x", "district", TODAY)
        self.assertEqual(len(evs), 1)
        e = evs[0]
        self.assertEqual((e.name, e.start, e.city, e.state), ("Run2Cure Marathon", "2027-01-31", "Mumbai", "Maharashtra"))
        self.assertEqual(e.distancesKm, [1, 3, 5, 10, 21])
        self.assertEqual((e.regClose, e.regCloseConfirmed, e.regStatus), ("2027-01-30", True, "open"))
        self.assertEqual(e.priceFromInr, 1200)


def district_live_pages():
    """Event data captured from 43 live District pages on 6 Dec 2026, rebuilt as schema.org JSON-LD pages."""
    import json
    rows = json.loads((FIX / "district_live_2026-12-06.json").read_text())
    for r in rows:
        ld = {"@context": "https://schema.org", "@type": "Event", "name": r["n"], "startDate": r["s"], "endDate": r["e"],
              "url": "https://www.district.in/events/" + r["u"], "description": r["d"],
              "location": {"@type": "Place", "address": r["a"]}, "organizer": {"name": r["o"]} if r["o"] else None,
              "offers": {"@type": "AggregateOffer", "offers": [{"name": o[0], "price": o[1], "availabilityEnds": o[2]} for o in r["of"]]}}
        yield ld["url"], '<script type="application/ld+json">' + json.dumps(ld) + "</script>"


class DistrictLive(unittest.TestCase):
    def test_live_pages(self):
        evs = [e for url, html in district_live_pages() for e in platforms.from_jsonld(html, url, "district", TODAY)]
        names = [e.name for e in evs]
        self.assertEqual(len(evs), 42)                      # 43 pages minus the motorsport "Valley Run"
        self.assertNotIn("The Valley Run | 17th Edition", names)
        kochi = next(e for e in evs if e.name.startswith("Federal Bank Kochi"))
        self.assertEqual((kochi.start, kochi.state), ("2027-02-14", "Kerala"))
        self.assertIn(42.2, kochi.distancesKm)
        sbi = next(e for e in evs if e.name == "SBI Green Marathon S7 | Mumbai")
        self.assertEqual((sbi.regCloseConfirmed, sbi.regCloseBasis), (False, "sale_end_after_race_day_capped"))
        self.assertTrue(all(e.state for e in evs), [e.name for e in evs if not e.state])


class UltraRaceCalendar(unittest.TestCase):
    def test_itemlist(self):
        f = FakeFetcher({discovery.URC_PAGES[0]: (FIX / "urc_india.html").read_text()})
        evs = discovery.ultraracecalendar(f, TODAY)
        self.assertEqual([e.name for e in evs], ["Dudhsagar Ultra Trail, Goa", "Deccan Ultra"])
        self.assertEqual(evs[1].state, "Maharashtra")
        self.assertIsNone(evs[0].regUrl)


class ZenMountain(unittest.TestCase):
    def test_event_with_bad_sale_end(self):
        f = FakeFetcher({
            "/api/v1/events/deccan-ultra": {"event": {
                "eventID": 58, "slug": "deccan-ultra", "title": "Deccan Ultra", "startDate": "2027-01-24T00:00:00Z",
                "endDate": "2027-01-24T00:00:00Z", "eventStartAtUTC": None, "city": "AHMEDNAGAR", "state": "Maharashtra",
                "subCategoryName": "Trail Running", "organizerName": "Grand Indian Trails", "websiteURL": None,
                "bookTicketsOnWebsite": True, "regDeadline": None, "description": "", "rules": ""}},
            "/api/v1/events/58/tickets": {"tickets": [
                {"name": "115 KM - Race Fees", "price": 6950, "saleEnd": "2027-01-17T18:00:00Z", "availableQty": 48},
                {"name": "21 KM - Race Fees", "price": 1950, "saleEnd": "2027-01-25T18:00:00Z", "availableQty": 49}]},
        })
        e = platforms.zenmountain_event(f, "deccan-ultra", TODAY)
        self.assertEqual((e.start, e.city, e.end), ("2027-01-24", "Ahmednagar", None))
        self.assertEqual(e.distancesKm, [21, 115])
        self.assertEqual((e.regClose, e.regCloseConfirmed), ("2027-01-17", True))
        self.assertEqual(e.priceFromInr, 1950)


class Dedupe(unittest.TestCase):
    def test_merge_platform_and_calendar(self):
        a = Event(name="Deccan Ultra", start="2027-01-24", source="ultraracecalendar", url="u", city="Ahilyanagar").finish(TODAY)
        b = Event(name="Deccan Ultra 2027", start="2027-01-24", source="zenmountain", url="https://www.zenmountain.in/event/deccan-ultra",
                  regClose="2027-01-17", regCloseConfirmed=True, regCloseBasis="ticket_sale_end", distancesKm=[21, 115]).finish(TODAY)
        c = Event(name="Mysuru Marathon", start="2027-01-24", source="organiser:x", url="m").finish(TODAY)
        out = dedupe([a, b, c])
        self.assertEqual(len(out), 2)
        deccan = next(e for e in out if e.name == "Deccan Ultra")
        self.assertEqual(deccan.sources, ["zenmountain", "ultraracecalendar"])
        self.assertEqual(deccan.regClose, "2027-01-17")
        self.assertEqual(deccan.city, "Ahilyanagar")


class SeriesNotMerged(unittest.TestCase):
    def test_same_series_other_city(self):
        a = Event(name="SBI Green Marathon S7 | Pune", start="2027-01-31", source="district", url="a", city="Pune", state="Maharashtra").finish(TODAY)
        b = Event(name="SBI Green Marathon S7 | Bengaluru", start="2027-01-31", source="district", url="b", city="Bengaluru", state="Karnataka").finish(TODAY)
        self.assertEqual(len(dedupe([a, b])), 2)


class StaleDate(unittest.TestCase):
    def test_same_name_other_date_merges_but_monthly_series_does_not(self):
        a = Event(name="Ladakh Umling La Challenge", start="2027-07-10", source="organiser:ladakhumlinglachallenge.sarmang.com", url="o").finish(TODAY)
        b = Event(name="Ladakh Umlingla Challenge", start="2027-07-20", source="manual", url="c").finish(TODAY)
        out = dedupe([a, b])
        self.assertEqual([e.start for e in out], ["2027-07-10"])
        m1 = Event(name="Cubbon Park Monthly 10K", start="2027-01-10", source="district", url="1").finish(TODAY)
        m2 = Event(name="Cubbon Park Monthly 10K", start="2027-02-07", source="district", url="2").finish(TODAY)
        self.assertEqual(len(dedupe([m1, m2])), 2)


class Thumbs(unittest.TestCase):
    def test_og_image_crop_and_shared_logo(self):
        import io, json, tempfile
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow not installed")
        from crawler.thumbs import add_thumbs, image_url

        self.assertEqual(image_url('<meta property="og:image" content="/img/a.jpg">', "https://x.in/race/"), "https://x.in/img/a.jpg")
        self.assertEqual(image_url('<meta name="twitter:image" content="https://cdn.x/b.png">', "https://x.in/"), "https://cdn.x/b.png")

        def png(w, h):
            b = io.BytesIO()
            Image.new("RGB", (w, h), (200, 30, 30)).save(b, "PNG")
            return b.getvalue()
        pages = {"https://a.in/": '<meta property="og:image" content="https://a.in/hero.jpg">',
                 "https://b.in/": '<meta property="og:image" content="https://b.in/tiny.png">',
                 "https://c.in/": '<meta property="og:image" content="https://site.in/brand.png">',
                 "https://d.in/": '<meta property="og:image" content="https://site.in/brand.png">'}
        imgs = {"https://a.in/hero.jpg": png(1200, 630), "https://b.in/tiny.png": png(200, 100), "https://site.in/brand.png": png(800, 800)}

        class F(FakeFetcher):
            def _raw(self, url, check=True, accept="*/*"):
                return imgs[url]
        f = F(pages)
        evs = [Event(name=n, start="2027-02-01", source="district", url=u).finish(TODAY)
               for n, u in [("Alpha Run", "https://a.in/"), ("Beta Run", "https://b.in/"), ("Gamma Run", "https://c.in/"), ("Delta Run", "https://d.in/")]]
        with tempfile.TemporaryDirectory() as d:
            stats = add_thumbs(evs, f, Path(d), log=lambda *_: None)
            self.assertEqual(stats["withThumb"], 1)
            self.assertEqual(evs[0].thumb, f"thumbs/{evs[0].id}.webp")
            self.assertEqual(evs[0].thumbCredit, "https://a.in/")
            self.assertEqual(Image.open(Path(d) / evs[0].thumb).size, (480, 300))
            self.assertIsNone(evs[2].thumb)
            # second run reuses the cache without fetching pages
            f.routes = {}
            self.assertEqual(add_thumbs(evs, f, Path(d), log=lambda *_: None)["reused"], 1)
            json.loads((Path(d) / "thumbs" / "index.json").read_text())


class Details(unittest.TestCase):
    def test_trail_race_info_page(self):
        from crawler import details
        d = details.extract(details.page_text((FIX / "race_info_trail.html").read_text()))
        self.assertEqual(d["elevationGainM"], 4350)                     # not the 1,200 m start altitude
        self.assertEqual(d["cutoffs"], [{"km": 21, "hours": 4.5}, {"km": 50, "hours": 12.0}, {"km": 100, "hours": 28.0}])
        self.assertEqual((d["itraPoints"], d["utmbIndex"]), (4, "100K"))
        self.assertEqual(d["qualifiers"], ["utmb"])                     # "not a Western States qualifier" is ignored
        self.assertNotIn("courseCert", d)

    def test_road_race(self):
        from crawler import details
        d = details.extract(details.page_text((FIX / "race_info_road.html").read_text()))
        self.assertEqual(d["qualifiers"], ["boston", "comrades"])
        self.assertEqual(d["courseCert"], "AIMS")
        self.assertEqual(d["elevationGainM"], 120)
        self.assertEqual(d["cutoffs"], [{"km": 21.1, "hours": 3.0}, {"km": 42.2, "hours": 6.0}])

    def test_race_calendar_layout(self):
        from crawler import details
        html = ('<h3>55K</h3><dl><dt>Distance</dt><dd>55 km</dd><dt>Elevation gain</dt><dd>3,236 m</dd>'
                '<dt>Elevation loss</dt><dd>3,300 m</dd><dt>Cutoff time</dt><dd>-</dd></dl><img src="/img/utmb-index.svg" alt="">')
        d = details.extract(details.page_text(html))
        self.assertEqual(d, {"elevationGainM": 3236, "utmbIndex": "yes"})

    def test_nothing_stated(self):
        from crawler import details
        self.assertEqual(details.extract("Run 5K and 10K at Cubbon Park. Venue at 900 m altitude. Reporting time 5:30 am."), {})

    def test_feet_and_unknown_distance(self):
        from crawler import details
        d = details.extract("Total ascent 9,800 ft. Overall cut-off of 36 hours.")
        self.assertEqual(d["elevationGainM"], 2987)
        self.assertEqual(d["cutoffs"], [{"km": None, "hours": 36.0}])

    def test_crawl_follows_race_info_link_and_caches(self):
        import tempfile
        from crawler import details
        home = '<a href="/race-info">Race info</a><a href="/gallery">Gallery</a><p>Welcome</p>'
        f = FakeFetcher({"https://ridge.in/": home, "https://ridge.in/race-info": (FIX / "race_info_trail.html").read_text()})
        ev = Event(name="Sahyadri Ridge Ultra", start="2027-02-01", source="organiser:ridge.in", url="https://ridge.in/").finish(TODAY)
        with tempfile.TemporaryDirectory() as d:
            stats = details.add_details([ev], f, Path(d), TODAY, log=lambda *_: None)
            self.assertEqual((stats["pagesRead"], ev.itraPoints, ev.detailsFrom), (1, 4, "https://ridge.in/race-info"))
            ev2 = Event(name="Sahyadri Ridge Ultra", start="2027-02-01", source="organiser:ridge.in", url="https://ridge.in/").finish(TODAY)
            f.routes = {}
            self.assertEqual(details.add_details([ev2], f, Path(d), TODAY, log=lambda *_: None)["pagesRead"], 0)
            self.assertEqual(ev2.elevationGainM, 4350)

    def test_dedupe_keeps_details_and_record_omits_empty(self):
        a = Event(name="Deccan Ultra", start="2027-01-24", source="zenmountain", url="z", itraPoints=3).finish(TODAY)
        b = Event(name="Deccan Ultra", start="2027-01-24", source="organiser:x", url="o", elevationGainM=1800,
                  cutoffs=[{"km": 115, "hours": 22.0}], detailsFrom="o").finish(TODAY)
        e = dedupe([a, b])[0]
        self.assertEqual((e.itraPoints, e.elevationGainM, e.cutoffs[0]["hours"]), (3, 1800, 22.0))
        plain = Event(name="X Run", start="2027-01-24", source="district", url="u").finish(TODAY).as_dict()
        self.assertNotIn("qualifiers", plain)


class Site(unittest.TestCase):
    def test_build_site(self):
        import json, tempfile
        from scripts import build_site
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "public"
            build_site.main(str(out))  # absolute path: ROOT / out == out
            html = (out / "index.html").read_text()
            races = json.loads((out / "races.json").read_text())
            self.assertNotIn("/*EVENTS*/", html)
            self.assertRegex(html, r'id="events-data">\s*\[')
            self.assertTrue(races and all(r.get("id") for r in races))
            self.assertEqual(len({r["id"] for r in races}), len(races))


class Expected(unittest.TestCase):
    def test_projects_unannounced_annual_races(self):
        from crawler.expected import expected_editions, project
        self.assertEqual(project("2026-11-22", "2026-12-14"), __import__("datetime").date(2027, 11, 21))  # same weekday
        self.assertIsNone(project("2023-11-19", "2026-12-14"))  # not seen for years: assume discontinued
        known = [{"name": "Malnad Ultra", "lastStart": "2026-11-22", "city": "Mallanduru", "state": "Karnataka", "distancesKm": [50, 100]},
                 {"name": "Bison Ultra Yercaud", "lastStart": "2026-06-07", "city": "Yercaud"}]
        listed = [Event(name="Bison Ultra", start="2027-06-06", source="zenmountain", url="b").finish(TODAY)]
        out = expected_editions(known, listed, TODAY)
        self.assertEqual([e.name for e in out], ["Malnad Ultra"])  # Bison's 2027 date is already listed
        e = out[0]
        self.assertTrue(e.expected)
        self.assertEqual((e.start, e.regStatus, e.regClose), ("2027-11-21", "not_open", None))
        self.assertIn("late November", e.dateNote)
        self.assertEqual(project("2026-03-01", TODAY).month, 3)  # stays in last year's month
        self.assertTrue(e.id.endswith("-expected"))

    def test_listed_race_wins_merge(self):
        from crawler.expected import expected_editions
        ex = expected_editions([{"name": "Deccan Ultra", "lastStart": "2026-01-25"}], [], TODAY)[0]
        real = Event(name="Deccan Ultra", start="2027-01-24", source="ultraracecalendar", url="u").finish(TODAY)
        out = dedupe([ex, real])
        self.assertEqual(len(out), 1)
        self.assertFalse(out[0].expected)


class States(unittest.TestCase):
    def test_state_name_inside_a_word(self):
        from crawler.common import find_state
        self.assertEqual(find_state("Atal Bihari Vajpayee Stadium, HSR Layout, Bengaluru"), "Karnataka")
        self.assertEqual(find_state("Gandhi Maidan, Patna, Bihar"), "Bihar")


class Robots(unittest.TestCase):
    def test_skip_list(self):
        f = Fetcher(delay=0)
        self.assertFalse(f.allowed("https://www.indiarunning.com/events/x"))
        self.assertIn("indiarunning.com", f.skipped)


if __name__ == "__main__":
    unittest.main()


class Score(unittest.TestCase):
    def test_pages(self):
        from crawler import score
        p = score.read_pages("Welcome to the 6th edition, held since 2021. Chip timing by Sports Timing Solutions. "
                             "Ambulance at start and finish; medical support at every aid station.", "Ridge Run S6", "u", TODAY)
        self.assertEqual((p["editions"], p["firstYear"], p["timing"]), (6, 2021, "Sportstimingsolutions"))
        self.assertIn("ambulance", p["medical"])
        self.assertNotIn("medical", score.read_pages("There is no medical support on course.", "X", "u", TODAY))

    def test_key_drops_year_and_season(self):
        from crawler import score
        self.assertEqual(score.key("Dosti Thane Half Marathon S5 2026"), score.key("Dosti Thane Half Marathon S6"))

    def test_sts_listing(self):
        import base64, json
        from crawler import score
        tok = base64.b64encode(json.dumps({"e_name": "Ridge Run 2026", "e_id": 9}).encode()).decode().rstrip("=")
        html = f'<a href="https://sportstimingsolutions.in/results?q={tok}">Ridge Run 2026</a><a href="/about">x</a>'
        self.assertEqual(score.sts_events(html)[0]["year"], 2026)

    def test_score_needs_two_groups_and_scales(self):
        from crawler import score
        ev = Event(name="Ridge Run", start="2027-02-14", source="organiser:x", url="https://ridge.in/", itraPoints=2).finish(TODAY)
        ent = {"pages": {"checked": TODAY, "from": "https://ridge.in/", "editions": 6, "timing": "MySamay", "medical": ["ambulance"]},
               "editions": {"2026": {"announced": "2026-02-15", "last": "2026-02-15", "lastSeen": "2026-02-10"}}}
        s = score.score(ev, ent, {"2025": {"n": 588}, "2026": {"n": 731, "u": "r"}}, TODAY)
        self.assertEqual(set(s["groups"]), {"record", "finishers", "credentials"})
        self.assertTrue(60 <= s["v"] <= 100, s["v"])
        self.assertEqual(s["groups"]["credentials"]["f"], 1.0)
        only = score.score(Event(name="New Run", start="2027-02-14", source="d", url="u").finish(TODAY),
                           {"pages": {"checked": TODAY, "editions": 1}}, {}, TODAY)
        self.assertIsNone(only["v"])

    def test_reports_summarised_without_copying(self):
        from crawler import score
        items = [score._item(str(i), t, f"https://www.reddit.com/r/running/comments/{i}/x/", 1767225600 + i, "running", "Ridge Run report")
                 for i, t in enumerate(["Great race, course marking was excellent.", "Loved it. Well marked trail.",
                                        "Aid stations ran out of water after 30K. Disappointing.", "Scenic course, smooth organisation."])]
        ev = Event(name="Ridge Run", start="2027-02-14", source="d", url="u", courseCert="AIMS").finish(TODAY)
        s = score.score(ev, {"reddit": {"items": items}}, {}, TODAY)
        r = s["groups"]["reports"]
        self.assertEqual((r["n"], r["pos"], r["neg"]), (4, 3, 1))
        self.assertIn("Course marking: praised", [t["t"] for t in r["themes"]])
        self.assertNotIn("text", json.dumps(r))

    def test_add_scores_caches_and_skips_reddit_without_keys(self):
        import json as _j, tempfile
        from crawler import score
        f = FakeFetcher({"https://ridge.in/": "<p>The 4th edition. Timed by MySamay. Ambulance on course.</p>",
                         score.STS_LIST: ""})
        ev = Event(name="Ridge Run", start="2027-02-14", source="organiser:x", url="https://ridge.in/").finish(TODAY)
        with tempfile.TemporaryDirectory() as d:
            r = score.Reddit()
            r.id = r.secret = None
            st = score.add_scores([ev], f, Path(d), TODAY, reddit=r, log=lambda *_: None)
            self.assertEqual((st["pagesRead"], st["scored"]), (1, 1))
            self.assertEqual(ev.score["v"] is not None, True)
            cache = _j.loads((Path(d) / "signals.json").read_text())
            self.assertIn("ridge", "".join(cache))


class CleanTest(unittest.TestCase):
    def ev(self, name, start, url, source="organiser:x"):
        from crawler.common import Event
        return Event(name=name, start=start, url=url, source=source)

    def test_generic_names_renamed_or_dropped(self):
        from crawler import clean
        out = clean.tidy([], [self.ev("Mountain Trail Run Series", "2027-09-18", "https://thejumpinggorilla.com/satmal-fortline-ultra/"),
                              self.ev("Race Policy", "2027-07-10", "https://x.example/race-policies.php"),
                              self.ev("Trail Races of India", "2027-07-20", "https://www.capitaltrails.in/trail-races-in-india/lalkot", "capitaltrails")])
        self.assertEqual([e.name for e in out], ["Satmal Fortline Ultra"])

    def test_hand_checked_record_from_same_site_wins(self):
        from crawler import clean
        hand = [self.ev("Bison Ultra", "2027-06-06", "https://bisonultra.com", "manual")]
        out = clean.tidy(hand, [self.ev("Bison Ultra", "2027-03-21", "https://bisonultra.com/register.html"),
                                self.ev("Pangong Frozen Lake Marathon", "2027-02-22", "https://pangongfrozenlakemarathon.com/"),
                                self.ev("Pangong Ice Ultra", "2027-02-24", "https://pangongfrozenlakemarathon.com/pangong-ice-ultra/")])
        self.assertEqual([e.name for e in out], ["Pangong Frozen Lake Marathon"])
