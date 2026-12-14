# India race crawler

Finds running races across India (5K to 100 miles, road and trail) on registration platforms,
organiser websites and race calendars, merges duplicates, and writes them in the calendar page's format.
Standard-library Python only.

## Run

```
python -m unittest discover -s tests -t .     # offline tests on saved pages
python -m crawler.run                          # full crawl, about 20 to 40 minutes at 2 s per request per site
python -m crawler.run --only zenmountain       # one source (zenmountain, district, bookmyrace, ultraracecalendar, capitaltrails, organisers)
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
| BookMyRace | events list and sitemap, then each event page (robots.txt welcomes AI crawlers) | dates, venue, distances, prices, registration deadline, link to the race's own sign-up page |
| Capital Trails | trail race calendar page, then each race page | name, date, place, distances with climb; a listing, not a place to register |
| Kheldwar | event pages linked from organiser sites; title and meta description | date range and place |
| Organiser pages without structured data | page text and meta tags (`crawler/adapters/pages.py`): a date counts only next to words like "race day", "is on", "will be held on", and a close date only after "registration closes on" or "deadline" | race date, confirmed close date, distances |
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

## Race score

`crawler/score.py` gives each race an interim score out of 100 from public signals, shown on the card and in
the race detail as "Race score, from public signals, not runner ratings". Once 10 finishers of an edition rate a
race, their rating will replace it.

| Group | Worth | From |
| --- | --- | --- |
| Track record | 30 | editions stated on the race's pages ("6th edition", "since 2019", "S5"); last year's edition date as announced vs as held, from our own weekly crawl history; results published |
| Finishers | 25 | finisher counts per edition from public results pages, size and trend |
| What runners said | 25 | Reddit posts and comments from the last 12 months that name the race, counted by tone and theme, linked, never quoted at length |
| Credentials | 20 | AIMS/AFI course certificate or ITRA/UTMB listing, chip timing partner, medical cover stated |

Evidence older than two editions is dropped. A group with no evidence is left out and the rest are scaled to 100;
a race needs two groups to get a score. Star ratings from other sites are never read or copied.

- Cache: `data/signals.json`, keyed by race name without year or season, so history carries over between editions.
  Race pages are re-read every 28 days; Reddit every run.
- Results: the Sportstimingsolutions results list is matched to races by name, giving the "results published"
  link. Finisher counts load in the page by script, so for now they come from `data/finishers.json`:
  `{"<race key>": {"2026": {"n": 731, "u": "<results page>"}}}` (race key = `crawler.score.key(name)`).
- Reddit: uses Reddit's Data API with an app-only token (Reddit blocks plain crawling). Create a "script" app at
  reddit.com/prefs/apps, then on the crawl machine save `~/.mynextrun/reddit.json`:
  `{"client_id": "...", "client_secret": "...", "user_agent": "script:mynextrun-crawler:0.1 (by /u/<you>)"}`.
  Without it the crawl skips Reddit and says so in `data/report.json` (`scores.redditConfigured`).
- Strava clubs are not used: club posts need a login, and Strava's API terms forbid showing other athletes' data.
- `--no-scores` turns the step off.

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
- `submit` (POST): the "Know a race we're missing?" form. Runners send just a race name and website (a tip);
  organisers can open "I'm the organiser" and send full details. Each one lands in the `race_submissions` table
  (status `pending`) for review, and is emailed to the review inbox (`REVIEW_EMAIL` secret, or `app_config`
  key `review_email`, else `GMAIL_USER`) once mail is set up. 10 an hour per visitor; a hidden field catches bots.
  Table: `supabase/migrations/20261213_race_submissions.sql`.
- `send-alerts`: called daily at 08:00 India time by `pg_cron`. Followed race: an email a week before its
  published closing date and the day before. Followed filters: races that newly match, and matching races
  closing within a week. `sent_alerts` makes sure each alert goes out once.

Mail goes through a Gmail app password (`GMAIL_USER`, `GMAIL_APP_PASSWORD` function secrets; 500 a day) until
the site has its own domain; set `RESEND_API_KEY` and `MAIL_FROM` then and Resend is used instead.
`SITE_URL` sets the site address used in links and for `races.json`.

## Not crawled, by their own rules

RunRadar (runradar.in) forbids bulk scraping in its terms, and IndiaRunning blocks AI crawlers by name, so neither
is crawled. Many city races register on IndiaRunning; the crawler reaches them through organiser sites and
BookMyRace, which link out to it. Races added by hand, after checking the race's own site or sign-up page, go
in `data/manual.json`.

## Expected editions (annual races with no date yet)

Most races from March to November open registration 2 to 6 months ahead, so later months look empty
in December. `crawler/expected.py` adds the next edition of every known annual race whose date isn't
listed yet: same weekday 52 weeks after the last edition, flagged `expected: true`, `regStatus: "not_open"`,
no deadline, and a `dateNote` such as "Usually late November; 2027 date not announced yet". A listed race
with the same name within about 8 months replaces it.

Known annual races: `data/annual.json` (seed list, Dec 2026, from public calendars; month-level hints)
plus `data/history.json`, which every crawl updates with the races it listed, so a race that has been
listed once is projected the next year by itself. `scripts/build_site.py` adds expected editions only
when `site/template.html` reads `e.expected` (so the page can show them as "usually <month>").
