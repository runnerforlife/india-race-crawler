# India race crawler

Finds running races across India (5K to 100 miles, road and trail) on registration platforms,
organiser websites and race calendars, merges duplicates, and writes them in the calendar page's format.
Standard-library Python only.

## Run

```
python -m unittest discover -s tests -t .     # offline tests on saved pages
python -m crawler.run                          # full crawl, about 20 to 40 minutes at 2 s per request per site
python -m crawler.run --only zenmountain       # one source
python scripts/update_page.py ../prototype/index.html   # merge results into the calendar page
```

GitHub Actions runs it weekly, Mondays at 06:00 India time, (`.github/workflows/crawl.yml`) and commits `data/`.

## Sources

| Source | How | Gives |
| --- | --- | --- |
| Zen Mountain | JSON API | dates, places, distances, close date per distance (ticket sale end), price, places left |
| District | events sitemap, filtered by running words, then each page's schema.org Event data | dates, venue, price, close date (offer `availabilityEnds`) |
| KonfHub, iFinish, MySamay | followed from organiser sites; schema.org or page data | whatever the page publishes |
| Organiser sites (`seeds.json`) | schema.org Event data plus links to registration pages; up to 12 pages per site | races and registration links; pages with no structured data go to `candidates.json` for review |
| Ultra Race Calendar | India ultras list (schema.org ItemList) | name, date, place; used to find races and to cross-check coverage |

## Rules it follows

- Checks robots.txt before every fetch, identifies itself, waits 2 s between requests to the same site.
- Never crawls sites that opt out of AI or data crawlers by name, or block bots: IndiaRunning, RacesIndia,
  Ahotu (Cloudflare challenge), ITRA. Skipped sites are listed in `data/report.json`.
- A close date is "confirmed" only when a platform publishes it. Sale ends on or after race day are
  capped to the day before and marked unconfirmed. Nothing is guessed.

## Output

- `data/events.json`: one record per race: `id, name, organiser, start, end, city, state, terrain, distancesKm,
  regClose, regCloseConfirmed, url` (the page's fields) plus `regUrl, priceFromInr, regStatus, regCloseBasis,
  perDistanceClose, sources, sourceUrl`.
- `data/candidates.json`: race-like pages without structured data, for review.
- `data/report.json`: counts per source, skipped sites, errors.

## Adding coverage

Add organiser URLs to `seeds.json`. For a new registration platform, add a pattern to `PLATFORM_ROUTES`
in `crawler/adapters/platforms.py`; pages with schema.org Event data work with no other code.

## Race details

Elevation gain, cut-off times, ITRA points, UTMB Index category, qualifiers (Comrades, Boston, Western States,
UTMB World Series) and course certification (AIMS, AFI), read from text the race publishes: platform
descriptions and rules, the race's own site, and up to 3 same-site pages linked as race info, rules, course,
categories or FAQ. Nothing is inferred: a field appears only when a page states it, and phrases like
"not a qualifier" or "1,200 m above sea level" are ignored. Record fields (left out when unknown):
`elevationGainM`, `cutoffs` (`[{"km", "hours"}]`, `km` null when the page doesn't tie it to a distance),
`itraPoints`, `utmbIndex` (`20K|50K|100K|100M|yes`), `qualifiers`, `courseCert`, `detailsFrom`.
`data/details.json` caches what was found; each race is read again every 28 days. `--no-details` turns this off.

## Race thumbnails

Each run reads the event page's `og:image` (or `twitter:image`), crops it to 480x300 WebP (quality 68)
and saves it as `data/thumbs/<id>.webp`; the record gets `thumb` and `thumbCredit` (the page it came from).
Images under 300x160, and images shared by several races (usually a logo), are skipped.
`data/thumbs/index.json` caches what was found, so later runs only fetch new races. Needs Pillow
(the workflow installs it); `--no-thumbs` turns this off.

## Site and deadline alerts

The public site is built from this repository on Vercel (free tier). `scripts/build_site.py` merges
`data/events.json` with `data/manual.json` (hand-added races and the Zen Mountain browser scrape), bakes them
into `site/template.html` and writes `public/index.html`, `public/races.json` and `public/thumbs/`.
Every push, including the Monday crawl commit, redeploys the site.

Alerts run on Supabase (free tier, project `mynextrun`), code in `supabase/`:

- `follow` (POST): a runner follows a race, or the current filters. New addresses get one confirmation email first.
- `manage` (GET): confirm, unfollow and unsubscribe links from emails, plus one-click unsubscribe.
- `send-alerts`: called daily at 08:00 India time by `pg_cron`. Followed race: an email a week before its
  published closing date and the day before. Followed filters: races that newly match, and matching races
  closing within a week. `sent_alerts` makes sure each alert goes out once.

Mail goes through a Gmail app password (`GMAIL_USER`, `GMAIL_APP_PASSWORD` function secrets; 500 a day) until
the site has its own domain; set `RESEND_API_KEY` and `MAIL_FROM` then and Resend is used instead.
`SITE_URL` sets the site address used in links and for `races.json`.
