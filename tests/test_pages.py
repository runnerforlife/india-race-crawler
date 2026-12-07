"""Races read from page text and meta tags (crawler.adapters.pages). Fixtures named hand_* are hand-made
from text read on the live pages on 7 Dec 2026, because the cloud sandbox can't fetch those sites."""
import unittest
from pathlib import Path

from crawler.adapters import pages
from crawler.common import Event
from crawler.dedupe import dedupe

FIX = Path(__file__).parent / "fixtures"
TODAY = "2026-12-07"


def page(name):
    return (FIX / name).read_text()


class FakeFetcher:
    def __init__(self, routes):
        self.routes = routes

    def text(self, url):
        return self.routes[url]

    def safe(self, fn, arg, source):
        try:
            return fn(arg)
        except KeyError:
            return None


class PageText(unittest.TestCase):
    def test_ootyultra(self):
        ev = pages.page_event(page("hand_ootyultra.html"), "https://ootyultra.com/", "organiser:ootyultra.com", TODAY)
        self.assertEqual(ev.start, "2027-03-21")
        self.assertEqual(ev.distancesKm, [15, 30, 60, 90])  # not "85 km from Coimbatore"
        self.assertEqual(ev.state, "Tamil Nadu")
        self.assertEqual(ev.terrain, "trail")
        self.assertEqual((ev.regClose, ev.regCloseConfirmed), ("2027-02-20", True))
        self.assertEqual(ev.name, "Ootyultra")

    def test_auroville_register_page(self):
        ev = pages.page_event(page("hand_auroville_register.html"), "https://www.aurovillemarathon.com/register/",
                              "organiser:www.aurovillemarathon.com", TODAY)
        self.assertEqual(ev.start, "2027-02-14")  # not the bib collection day
        self.assertEqual((ev.regClose, ev.regCloseConfirmed), ("2026-12-31", True))
        self.assertEqual(ev.distancesKm, [10, 21.1, 42.2])
        self.assertEqual(ev.terrain, "road")
        self.assertIn("Auroville Marathon", ev.name)

    def test_meta_only_platform_page(self):
        ev = pages.page_event(page("hand_kheldwar_araku.html"), "https://kheldwar.com/event/araku-ultra", "kheldwar", TODAY)
        self.assertEqual((ev.start, ev.end), ("2027-02-12", "2027-02-14"))
        self.assertEqual(ev.name, "Araku Ultra")
        self.assertEqual(ev.state, "Andhra Pradesh")
        self.assertFalse(ev.regCloseConfirmed)

    def test_no_race_date_no_event(self):
        # a past edition and a registration-opening date are not a race date
        self.assertIsNone(pages.page_event(page("hand_past_and_opening.html"), "https://x.in/", "organiser:x.in", TODAY))

    def test_bookmyrace_page(self):
        url = "https://bookmyrace.in/events/dhanaulti-ultra-dehradun-2027"
        evs = pages.bookmyrace_page(FakeFetcher({url: page("hand_bookmyrace_dhanaulti.html")}), url, TODAY)
        ev = evs[0]
        self.assertEqual(ev.start, "2027-02-07")
        self.assertEqual(ev.distancesKm, [10, 25, 50, 76])
        self.assertEqual((ev.regClose, ev.regCloseConfirmed), ("2027-01-15", True))
        self.assertEqual(ev.priceFromInr, 2500)
        self.assertEqual(ev.state, "Uttarakhand")
        self.assertEqual(ev.name, "Dhanaulti Ultra")

    def test_capitaltrails_page(self):
        ev = pages.capitaltrails_page(page("hand_capitaltrails_paderu.html"),
                                      "https://www.capitaltrails.in/trail-races-in-india/ultribe-paderu", TODAY)
        self.assertEqual(ev.start, "2027-12-05")
        self.assertEqual(ev.distancesKm, [10, 26, 53, 110])
        self.assertEqual(ev.elevationGainM, 5265)
        self.assertIsNone(ev.regUrl)

    def test_same_name_without_space_merges(self):
        a = Event(name="Ootyultra", start="2027-03-21", source="ultraracecalendar", url="u", city="Ooty").finish(TODAY)
        b = Event(name="Ooty Ultra", start="2027-03-21", source="organiser:ootyultra.com", url="o", city="Ooty").finish(TODAY)
        self.assertEqual(len(dedupe([a, b])), 1)


if __name__ == "__main__":
    unittest.main()
