"""Offline stand-ins for the network, so the whole build can be tested
without reaching any news site. Headlines here are made-up samples."""
import json
from urllib.parse import parse_qs, urlparse

SAMPLE = {
    "politics": [
        "Senate passes stopgap spending bill hours before shutdown deadline",
        "House committee schedules hearing on election security funding",
        "Governors push Congress for disaster relief after winter storms",
        "Supreme Court agrees to hear case on federal agency power",
        "Voting rights groups sue over new mail ballot rules",
        "White House outlines plan to lower prescription drug prices",
    ],
    "national": [
        "Winter storm brings heavy snow to the Great Lakes ahead of the holiday",
        "Airlines brace for record Thanksgiving travel week",
        "Federal Reserve minutes show officials split on next rate move",
        "Wildfire crews gain ground as winds ease in Southern California",
        "New report finds teacher shortages easing in most states",
        "NASA sets new launch window for lunar cargo mission",
    ],
    "tech": [
        "Chipmakers race to build new factories as demand for AI hardware grows",
        "Open-source project ships a faster, smaller web browser engine",
        "Regulators open inquiry into app store payment rules",
        "Why your next laptop battery could last two days",
        "Researchers show a cheap fix for a common Wi-Fi router flaw",
    ],
    "investigations": [
        "How a little-known rule kept thousands of families from getting housing aid",
        "Inside the private prisons that billed states for empty beds",
    ],
    "books": [
        "A debut novel about three sisters and a failing orchard wins early praise",
        "The poet who spent a decade translating one book of letters",
        "Ten new story collections to read this winter",
        "A novelist returns to the Texas oil town that shaped her first book",
        "Libraries report record demand for audiobooks as budgets tighten",
        "Inside the small press that keeps out-of-print classics alive",
        "Why short novels are having a moment",
        "A memoir of grief, gardening and a mother's recipe box",
    ],
    "local": [
        "Dallas council approves plan to expand DART service to the airport",
        "Trinity River park project breaks ground after years of delays",
        "North Texas schools add counselors with new state grant",
        "Deep Ellum music venue reopens after renovation",
        "Bishop Arts bakery opens a second shop in Oak Cliff",
    ],
}

PARAS = [
    "The measure cleared its final hurdle late Thursday after a day of negotiations that stretched past midnight, according to officials familiar with the talks.",
    "Supporters said the change would take effect early next year, while critics warned that the timeline left little room for public comment.",
    "“We have been working on this for a long time, and today we finally have something to show for it,” one official said at a news conference.",
    "Analysts expect the decision to shape similar debates in other states over the coming months.",
    "The next step is a review period that is expected to last about six weeks.",
]


TRIVIA = [
    {"category": "General Knowledge", "question": "Which planet is known as the &quot;Red Planet&quot;?",
     "correct_answer": "Mars", "incorrect_answers": ["Venus", "Jupiter", "Mercury"]},
    {"category": "History", "question": "In which year did the Berlin Wall fall?",
     "correct_answer": "1989", "incorrect_answers": ["1987", "1991", "1985"]},
    {"category": "Science: Computers", "question": "What does &quot;HTTP&quot; stand for?",
     "correct_answer": "Hypertext Transfer Protocol", "incorrect_answers": [
         "High Transfer Text Protocol", "Hyperlink Text Transport Program", "Host Transfer Type Protocol"]},
]


class Resp:
    def __init__(self, body, status=200, ctype="application/xml"):
        self.content = body.encode() if isinstance(body, str) else body
        self.text = self.content.decode("utf-8", "replace")
        self.status_code = status
        self.ok = status < 400
        self.headers = {"Content-Type": ctype}

    def raise_for_status(self):
        if not self.ok:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return json.loads(self.text)


def rss(section, source, n_start, image_base):
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    items = []
    for i, title in enumerate(SAMPLE[section]):
        if (i + len(source)) % 3 == 0:
            continue  # each outlet runs most, not all, of the day's stories
        pub = (now - timedelta(hours=i * 2 + n_start)).strftime("%a, %d %b %Y %H:%M:%S +0000")
        img = f'<media:content url="{image_base}/{section}-{i % 4}.jpg" medium="image"/>' if i % 2 == 0 else ""
        items.append(
            f"<item><title>{title}</title><link>https://example.org/{section}/{source}/{i}</link>"
            f"<pubDate>{pub}</pubDate><description>{PARAS[i % len(PARAS)]} {PARAS[(i + 1) % len(PARAS)]}</description>{img}</item>")
    return ('<?xml version="1.0"?><rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/"><channel>'
            f"<title>{source}</title>{''.join(items)}</channel></rss>")


ONTHISDAY = [
    {"year": 1792, "text": "The trial of Louis XVI began before the National Convention in Paris.",
     "pages": [{"content_urls": {"desktop": {"page": "https://en.wikipedia.org/wiki/Louis_XVI"}}}]},
    {"year": 1816, "text": "Indiana was admitted as the 19th U.S. state.",
     "pages": [{"content_urls": {"desktop": {"page": "https://en.wikipedia.org/wiki/Indiana"}}}]},
    {"year": 1901, "text": "Guglielmo Marconi prepared to receive the first transatlantic radio signal.", "pages": []},
    {"year": 1936, "text": "Edward VIII's abdication took effect and his brother became King George VI.", "pages": []},
    {"year": 1946, "text": "UNICEF was established by the United Nations General Assembly.", "pages": []},
    {"year": 1972, "text": "Apollo 17 became the sixth and last Apollo mission to land on the Moon.", "pages": []},
    {"year": 2001, "text": "China joined the World Trade Organization.", "pages": []},
]

SHOWS = [("The Lighthouse Keepers", "HBO"), ("Midnight at the Diner", "FX"), ("Frontier Medicine", "PBS"),
         ("The Clockmaker's Daughter", "BBC One"), ("Harbor Patrol", "NBC")]


def atom(summary_html):
    from datetime import datetime, timezone
    from html import escape
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return ('<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><title>f</title>'
            '<entry><title>Yesterday</title><updated>2000-01-01T00:00:00Z</updated>'
            '<summary type="html">old</summary></entry>'
            f'<entry><title>Today</title><updated>{now}</updated><summary type="html">{escape(summary_html)}</summary></entry>'
            '</feed>')


def sonarr_calendar():
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    out = []
    for i, (show, net) in enumerate(SHOWS):
        for offset, has in ((-30 - i * 6, True), (26 + i * 21, False)):
            out.append({"seasonNumber": 2 + i % 3, "episodeNumber": 4 + i, "title": "Chapter %d" % (4 + i),
                        "airDateUtc": (now + timedelta(hours=offset)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "hasFile": has, "series": {"title": show, "network": net, "overview": "A serial.",
                                                   "images": [{"coverType": "poster",
                                                               "remoteUrl": "http://127.0.0.1:8799/img/books-%d.jpg" % (i % 4)}]}})
    return out


def radarr_calendar():
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    films = [("The Silver Kite", 2026, True, -3), ("A Winter's Errand", 2026, False, 4),
             ("Night Train to Galveston", 2025, False, 9), ("The Orchard", 2026, False, 18)]
    return [{"title": t, "year": y, "hasFile": has, "runtime": 104 + i * 7, "certification": "PG-13",
             "digitalRelease": (now + timedelta(days=d)).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "images": [{"coverType": "poster", "remoteUrl": "http://127.0.0.1:8799/img/tech-%d.jpg" % i}]}
            for i, (t, y, has, d) in enumerate(films)]


WEEKEND = {
    "Thursday": [("Hyena's presents David Koechner", "The actor and Second City alum brings his stand-up to Hyena's Comedy Nightclub for five shows through Saturday.", ""),
                 ("Broadway Dallas presents Buena Vista Social Club", "The Tony-winning musical about Cuba's legendary musicians plays the Music Hall at Fair Park through December 20.", "")],
    "Friday": [("Dallas Symphony Orchestra: Home for the Holidays", "Carols, a sing-along and a visit from Santa at the Meyerson Symphony Center.", "7:30 pm; tickets from $35."),
               ("Deep Ellum Holiday Art Market", "Forty local makers fill a warehouse on Elm Street with prints, ceramics and handmade gifts.", "Free admission."),
               ("Texas Ballet Theater's The Nutcracker", "The company's lavish staging returns to the Winspear Opera House for its 2026 run.", "")],
    "Saturday": [("Dickens on Main", "Carolers, roasted chestnuts and costumed characters take over downtown Grapevine for the afternoon.", "Noon to 6 pm."),
                 ("Lights at the Arboretum", "Half a million lights and a new tunnel of glowing trees along White Rock Lake.", ""),
                 ("Toadies at the Granada Theater", "The Fort Worth rock veterans play a hometown holiday show on Lower Greenville.", "8 pm; $45.")],
    "Sunday": [("Winter Farmers Market at the Dallas Farmers Market", "Citrus, pecans and pies from North Texas growers, plus a cocoa stand.", "9 am to 2 pm."),
               ("Holiday Pops at the Meyerson", "A matinee of seasonal favorites from the Dallas Winds.", "")],
}


def weekend_page(style):
    """A things-to-do article: CultureMap uses bold day and event lines;
    the Observer uses h3 headings with no day headings."""
    parts = ["<html><body><header><nav>Menu Events Food</nav></header><article>",
             "<h1>These are the best things to do in Dallas this weekend</h1>",
             "<p>Holiday cheer is everywhere this weekend, from ballet to bright lights and a few rock shows.</p>",
             "<h2>Weekend Event Planner</h2>"]
    for day, events in WEEKEND.items():
        if style == "observer" and day in ("Thursday", "Sunday"):
            continue
        if style == "culturemap":
            parts.append(f"<p><strong>{day}, December {9 + list(WEEKEND).index(day)}</strong></p>")
        for i, (name, blurb, details) in enumerate(events):
            if style == "observer" and i == 2:
                continue
            if style == "culturemap":
                parts.append(f'<p><strong><a href="/events/{i}">{name}</a></strong></p><p>{blurb}</p>')
            else:
                parts.append(f"<h3>{i + 1}. {name}</h3><p>{blurb}</p>")
            if details:
                parts.append(f"<p>{details}</p>")
    parts.append("<h3>Related</h3><p>Some other story you might like reading today.</p></article><footer>©</footer></body></html>")
    return "".join(parts)


def guide_rss(name, link):
    from datetime import datetime, timedelta, timezone
    pub = (datetime.now(timezone.utc) - timedelta(minutes=1)).strftime("%a, %d %b %Y %H:%M:%S +0000")
    old = (datetime.now(timezone.utc) - timedelta(days=9)).strftime("%a, %d %b %Y %H:%M:%S +0000")
    return ('<?xml version="1.0"?><rss version="2.0"><channel><title>g</title>'
            f'<item><title>Last week: 12 best things to do in Dallas this weekend - {name}</title>'
            f'<link>{link}-old</link><pubDate>{old}</pubDate><source url="x">{name}</source></item>'
            f'<item><title>Dallas restaurant opens - {name}</title><link>{link}-food</link><pubDate>{pub}</pubDate></item>'
            f'<item><title>These are the 14 best things to do in Dallas this weekend - {name}</title>'
            f'<link>{link}</link><pubDate>{pub}</pubDate><source url="x">{name}</source></item>'
            '</channel></rss>')


def make_get(image_base="http://127.0.0.1:8799/img", fail=()):
    """A fake requests.get. `fail` lists URL substrings that should error."""
    from paper.sources import FEEDS, DALLAS_LOCAL
    from paper.weekend import GUIDES
    lookup = {f.get("url") or f["fallback"]: f for f in FEEDS + DALLAS_LOCAL}
    guides = {g["url"]: g["name"] for g in GUIDES}

    def get(url, params=None, headers=None, timeout=None, **kw):
        for bad in fail:
            if bad in url:
                return Resp("down", 503)
        if url in guides:
            name = guides[url]
            link = ("https://dallas.culturemap.com/news/entertainment/weekend-events" if "Culture" in name
                    else "https://www.dallasobserver.com/arts/things-to-do-dallas-weekend")
            return Resp(guide_rss(name, link))
        if url.startswith("https://dallas.culturemap.com/news/entertainment/weekend-events"):
            return Resp(weekend_page("culturemap"), ctype="text/html; charset=utf-8")
        if url.startswith("https://www.dallasobserver.com/arts/things-to-do"):
            return Resp(weekend_page("observer"), ctype="text/html; charset=utf-8")
        if url in lookup:
            f = lookup[url]
            return Resp(rss(f["section"], f["name"].replace(" ", ""), len(f["name"]) % 3, image_base))
        host = urlparse(url).netloc
        if host == "opentdb.com":
            cat = int((params or {}).get("category", 9))
            q = TRIVIA[cat % len(TRIVIA)]
            return Resp(json.dumps({"response_code": 0, "results": [dict(
                q, type="multiple", difficulty=(params or {}).get("difficulty", "medium"))]}),
                ctype="application/json")
        if host == "api.open-meteo.com":
            days = ["2026-11-20", "2026-11-21", "2026-11-22", "2026-11-23"]
            return Resp(json.dumps({
                "current": {"temperature_2m": 51.2, "apparent_temperature": 48.0, "weather_code": 2,
                            "wind_speed_10m": 9.4, "relative_humidity_2m": 62},
                "daily": {"time": days, "weather_code": [2, 61, 3, 0],
                          "temperature_2m_max": [64.1, 58.0, 55.2, 61.7],
                          "temperature_2m_min": [44.3, 47.9, 41.0, 39.5],
                          "precipitation_probability_max": [10, 70, 20, 0],
                          "sunrise": [d + "T06:58" for d in days], "sunset": [d + "T17:23" for d in days]},
                "hourly": {
                    "time": [f"{d}T{h:02d}:00" for d in days[:2] for h in range(24)],
                    "temperature_2m": [44 + 20 * max(0, 1 - abs(h - 15) / 9) for _ in days[:2] for h in range(24)],
                    "apparent_temperature": [41 + 20 * max(0, 1 - abs(h - 15) / 9) for _ in days[:2] for h in range(24)],
                    "precipitation_probability": [min(80, max(0, (h - 14) * 12)) for _ in days[:2] for h in range(24)],
                    "weather_code": [(0 if h < 10 else 2 if h < 16 else 61) for _ in days[:2] for h in range(24)],
                    "wind_speed_10m": [6 + h % 7 for _ in days[:2] for h in range(24)],
                },
            }))
        if host == "api.weather.gov":
            if "/points/" in url:
                return Resp(json.dumps({"properties": {"forecast": "https://api.weather.gov/gridpoints/FWD/89,104/forecast"}}))
            if "/forecast" in url:
                return Resp(json.dumps({"properties": {"periods": [{"name": "Today", "detailedForecast":
                    "Partly sunny, with a high near 64. North wind 5 to 10 mph."}]}}))
            if "/alerts" in url:
                return Resp(json.dumps({"features": []}))
        if host == "nominatim.openstreetmap.org":
            lat = float((params or {}).get("lat", 0))
            city = ("Dallas", "Texas") if lat < 35 else ("Chicago", "Illinois")
            return Resp(json.dumps({"address": {"city": city[0], "state": city[1], "country_code": "us"}}))
        if host == "api.bigdatacloud.net":
            return Resp(json.dumps({"city": "Austin", "principalSubdivision": "Texas", "countryCode": "US"}))
        if host == "en.wikipedia.org" and "/feed/featured/" in url:
            return Resp(json.dumps({
                "image": {"title": "File:Lighthouse_at_dusk.jpg",
                          "thumbnail": {"source": image_base + "/national-1.jpg", "width": 900, "height": 600},
                          "image": {"source": image_base + "/national-1.jpg"},
                          "description": {"html": "A lighthouse keeps watch over a quiet harbor at dusk.", "text": "A lighthouse"},
                          "artist": {"html": "<a href='x'>A. Photographer</a>"}, "license": {"type": "CC BY-SA 4.0"},
                          "file_page": "https://commons.wikimedia.org/wiki/File:Lighthouse_at_dusk.jpg"},
                "onthisday": ONTHISDAY}), ctype="application/json")
        if host == "en.wikipedia.org" and "/onthisday/" in url:
            return Resp(json.dumps({"selected": ONTHISDAY}), ctype="application/json")
        if host == "en.wiktionary.org":
            return Resp(atom('<span id="WOTD-rss-title">quidnunc</span> <i>noun</i> '
                             '<div id="WOTD-rss-description"><ol><li>A person who always wants to know '
                             'the latest news or gossip; a busybody.</li></ol></div>'), ctype="application/atom+xml")
        if host == "en.wikiquote.org":
            return Resp(atom('<table><tr><td>News is what somebody somewhere wants to suppress; all the rest '
                             'is advertising.</td></tr><tr><td>~ <a href="x">Lord Northcliffe</a> ~</td></tr></table>'),
                        ctype="application/atom+xml")
        if host == "host.docker.internal:8989" and url.endswith("/api/v3/calendar"):
            return Resp(json.dumps(sonarr_calendar()), ctype="application/json")
        if host == "host.docker.internal:7878" and url.endswith("/api/v3/calendar"):
            return Resp(json.dumps(radarr_calendar()), ctype="application/json")
        if host == "example.org":
            body = "<html><head><title>x</title></head><body><article>" + "".join(
                f"<p>{p}</p>" for p in PARAS) + "</article></body></html>"
            return Resp(body, ctype="text/html")
        return Resp("not found", 404)

    return get


def install(monkey_modules, get):
    for mod in monkey_modules:
        mod.requests.get = get
