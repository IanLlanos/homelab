"""Run from morning-paper/:  python -m unittest discover tests"""
import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="paper-test-"))
os.environ["PAPER_DATA"] = str(TMP / "data")
os.environ["PAPER_CONFIG"] = str(TMP / "config.json")
(TMP / "config.json").write_text(json.dumps({"token": "secret-token", "port": 18790}))

from paper import auth, build, extras, language, location, mailer, news, puzzles, render, scheduler, server, settings, shared, weather, weekend  # noqa: E402
from tests import fakes  # noqa: E402

MODULES = (news, weather, location, puzzles, extras, weekend)


class Base(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(settings.DATA_DIR, ignore_errors=True)
        self.cfg = settings.load()
        self._orig = [m.requests.get for m in MODULES]
        fakes.install(MODULES, fakes.make_get())
        # Google News link decoding needs the network; skip it in tests.
        self._dec = mock.patch.object(news, "_resolve_gnews", lambda urls: {})
        self._dec.start()
        puzzles.PAUSE = 0
        puzzles.FULL_SIZE, puzzles.FULL_BUDGET = 11, 60  # an 11x11 fills in about a second
        news.GOOGLE_GAP, news.RETRY_WAITS = 0, (0, 0)

    def tearDown(self):
        for m, g in zip(MODULES, self._orig):
            m.requests.get = g
        self._dec.stop()


class TestPieces(Base):
    def test_parse_coords(self):
        self.assertEqual(location.parse_coords({"lat": "32.7", "lon": "-96.8"}), (32.7, -96.8))
        self.assertEqual(location.parse_coords({"location": "41.88, -87.63"}), (41.88, -87.63))
        with self.assertRaises(ValueError):
            location.parse_coords({"lat": 200, "lon": 0})

    def test_location_near_home_and_away(self):
        place, near = location.current(self.cfg)
        self.assertTrue(near)
        location.save(41.88, -87.63, self.cfg)
        place, near = location.current(self.cfg)
        self.assertFalse(near)
        self.assertEqual(location.label(place), "Chicago, Illinois")

    def test_geocoder_fallback(self):
        fakes.install(MODULES, fakes.make_get(fail=("nominatim",)))
        place = location.save(30.27, -97.74, self.cfg)
        self.assertEqual(location.label(place), "Austin, Texas")

    def test_pick_round_robin_and_dedupe(self):
        words = ["harbor", "budget", "comet", "orchard", "tunnel", "glacier", "violin", "harvest", "museum", "ferry"]
        items = []
        for src in ("A", "B"):
            for i in range(5):
                w = words[i if src == "A" else i + 5]
                items.append({"section": "national", "source": src, "title": f"{w} {words[(i * 3 + 1) % 10]}s {src.lower()}xq{i} update",
                              "link": f"https://x/{src}{i}", "published": f"2026-11-20T0{i}:00:00+00:00"})
        items.append({"section": "national", "source": "C", "title": "tunnel harbors axq4 update",
                      "link": "https://x/dup", "published": "2026-11-20T09:00:00+00:00"})
        chosen = news.pick(items, ["national"], {"national": 4})["national"]
        self.assertEqual(len(chosen), 4)
        self.assertEqual({s["source"] for s in chosen[:2]}, {"A", "B"})
        self.assertNotIn("https://x/dup", [s["link"] for s in chosen])

    def test_full_text_uses_browser_headers_and_fallback(self):
        seen = {}
        page = "<html><body><article>" + "".join(f"<p>{p}</p>" for p in fakes.PARAS) + "</article></body></html>"

        def get(url, headers=None, **kw):
            seen["ua"] = (headers or {}).get("User-Agent", "")
            return fakes.Resp(page, ctype="text/html")

        calls = []
        real = news.trafilatura.extract

        def picky(doc, **kw):  # the strict mode throws the article away, as on PBS
            calls.append(kw)
            return None if kw.get("favor_precision") else real(doc, **kw)

        with mock.patch.object(news.requests, "get", get), mock.patch.object(news.trafilatura, "extract", picky):
            art = news._article({"link": "https://www.pbs.org/newshour/x"}, self.cfg)
        self.assertIn("Chrome", seen["ua"])
        self.assertGreaterEqual(len(art["paragraphs"]), 3)
        self.assertTrue(calls[0].get("favor_precision"))
        self.assertGreater(len(calls), 1)

    def test_skips_paywalls_and_videos(self):
        from datetime import timezone
        rss = ('<?xml version="1.0"?><rss version="2.0"><channel><title>g</title>'
               '<item><title>Story one - The New York Times</title><link>https://news.google.com/a</link>'
               '<source url="https://nytimes.com">The New York Times</source></item>'
               '<item><title>Story two - KERA News</title><link>https://news.google.com/b</link>'
               '<source url="https://kera.org">KERA News</source></item>'
               "</channel></rss>")
        clip = ('<?xml version="1.0"?><rss version="2.0"><channel><title>p</title>'
                '<item><title>A clip</title><link>https://www.politico.com/video/2026/11/20/x</link></item>'
                "</channel></rss>")
        with mock.patch.object(news.requests, "get", lambda *a, **k: fakes.Resp(rss)):
            gn = news.fetch_feed({"name": "Google News", "kind": "gnews", "section": "local", "url": "u"},
                                 self.cfg, datetime(2000, 1, 1, tzinfo=timezone.utc))
        with mock.patch.object(news.requests, "get", lambda *a, **k: fakes.Resp(clip)):
            pol = news.fetch_feed({"name": "Politico", "kind": "rss", "section": "politics", "url": "u"},
                                  self.cfg, datetime(2000, 1, 1, tzinfo=timezone.utc))
        self.assertEqual([i["source"] for i in gn], ["KERA News"])
        self.assertEqual(pol, [])

    def test_guardian_api_and_fallback(self):
        feed = {"section": "national", "name": "The Guardian", "kind": "guardian",
                "query": {"section": "us-news"}, "fallback": "https://news.google.com/rss/search?q=g"}
        body = "".join(f"<p>{p}</p>" for p in fakes.PARAS)
        api = {"response": {"results": [
            {"webTitle": "Full story", "webUrl": "https://www.theguardian.com/us-news/2026/nov/29/a",
             "webPublicationDate": "2099-01-01T05:00:00Z",
             "fields": {"trailText": "<strong>Teaser</strong>", "body": body, "thumbnail": "https://i.guim.co.uk/t.jpg"}},
            {"webTitle": "Old story", "webUrl": "https://www.theguardian.com/us-news/old",
             "webPublicationDate": "1999-01-01T05:00:00Z", "fields": {}},
        ]}}
        calls = []

        def get(url, params=None, headers=None, **kw):
            calls.append((url, params))
            if "guardianapis" in url:
                return fakes.Resp(json.dumps(api), ctype="application/json")
            return fakes.Resp('<?xml version="1.0"?><rss version="2.0"><channel><title>g</title>'
                              '<item><title>Via Google - The Guardian</title><link>https://news.google.com/x</link>'
                              '<source url="https://theguardian.com">The Guardian</source></item></channel></rss>')

        since = datetime(2000, 1, 1, tzinfo=timezone.utc)
        with mock.patch.object(news.requests, "get", get):
            items = news.fetch_feed(feed, {**self.cfg, "guardian_api_key": "k"}, since)
            self.assertEqual([i["title"] for i in items], ["Full story"])
            self.assertEqual(items[0]["summary"], "Teaser")
            self.assertGreaterEqual(len(items[0]["paragraphs"]), 3)
            self.assertEqual(calls[0][1]["section"], "us-news")
            self.assertEqual(calls[0][1]["api-key"], "k")
            calls.clear()
            items = news.fetch_feed(feed, {k: v for k, v in self.cfg.items() if k != "guardian_api_key"}, since)
        self.assertEqual(calls[0][0], feed["fallback"])
        self.assertEqual([i["title"] for i in items], ["Via Google"])

    def test_image_skips_tracking_pixels(self):
        pixel = '<img src="https://media.npr.org/include/images/tracking/npr-rss-pixel.png?story=1" />'
        tiny = '<img src="https://example.com/t.gif" width="1" height="1">'
        photo = '<img src="https://media.npr.org/assets/img/a.jpg?s=600&amp;c=85">'
        self.assertIsNone(news._image({"content": [{"value": "<p>x</p>" + pixel}], "summary": ""}))
        self.assertEqual(news._image({"content": [{"value": tiny + pixel + photo}]}),
                         "https://media.npr.org/assets/img/a.jpg?s=600&c=85")

    def test_junk_titles_boilerplate_and_encoding(self):
        for junk in ("Page 4", "TEST - FC Dallas Advances", "Untitled", "- AP News"):
            self.assertTrue(news.JUNK_TITLE_RE.search(junk), junk)
        for real in ("Test scores rise in Dallas ISD", "Homeless shelters expand", "Page turners for winter"):
            self.assertFalse(news.JUNK_TITLE_RE.search(real), real)
        banner = ("Audio By Carbonatix Wherever We're Needed. We're There. Help us raise $25,000 by "
                  "December 31 to keep independent local journalism going strong in 2027.")
        self.assertEqual(news.drop_boilerplate([banner, "The council voted 9-6."]), ["The council voted 9-6."])
        img = ["These medications can increase fertility, but the risk isn't well known.",
               "Image content: This image is available to view online.",
               "View image online (https://assets.clevelandclinic.org/transform/a23c6b88/holding-pregnancy-stick)"]
        self.assertEqual(news.drop_boilerplate(img), img[:1])
        page = mock.Mock(headers={"Content-Type": "text/html"}, content="Texas \u2014 Entering".encode(),
                         apparent_encoding="utf-8")
        self.assertEqual(news.decode_page(page), "Texas \u2014 Entering")

    def test_live_pages_menus_logos_and_event_links(self):
        self.assertTrue(news.LIVE_TITLE_RE.search("Boston Celtics @ Dallas Mavericks: Live game updates, stats, play-by-play"))
        self.assertTrue(news.LIVE_TITLE_RE.search("The top photos of the day by AP's photojournalists"))
        self.assertTrue(news.SKIP_LINK_RE.search("https://apnews.com/hub/india"))
        self.assertFalse(news.SKIP_LINK_RE.search("https://apnews.com/article/india-election-results-2026"))
        self.assertFalse(news.LIVE_TITLE_RE.search("Musicians who live in Deep Ellum"))
        for hub in ("2026 Maryland Midterm Election Results", "Texas Primary Election Results 2026: Live results",
                    "Live results: Dallas mayoral runoff", "Georgia Senate race calls and results map"):
            self.assertTrue(news.LIVE_TITLE_RE.search(hub), hub)
        for real in ("Election results show Democrats gaining in suburbs", "What the Maryland results mean for 2028"):
            self.assertFalse(news.LIVE_TITLE_RE.search(real), real)
        self.assertTrue(news.SKIP_LINK_RE.search("https://apnews.com/projects/election-results-2026/maryland/"))
        pitch = ["For 178 years, AP has been the steady voice America turns to on election night. We're not owned "
                 "by billionaires.", "DONATE", "The governor won a second term on Tuesday."]
        self.assertEqual(news.drop_boilerplate(pitch), pitch[2:])
        real = "The Dallas City Council voted on Wednesday to expand the program to every district in the city."
        self.assertEqual(news.lede(["Search Query", "for Search", "Search Home", real]), real)
        self.assertTrue(news.LOGO_IMG_RE.search("https://www.dallasobserver.com/images/logo-share.png"))
        self.assertFalse(news.LOGO_IMG_RE.search("https://media.npr.org/assets/img/2026/11/29/council.jpg"))
        chosen = {"local": [{"link": "https://news.google.com/a", "gnews": True, "paragraphs": ["x"], "summary": "s"},
                            {"link": "https://example.com/story", "gnews": False, "paragraphs": ["y"], "summary": "s"}]}
        with mock.patch.object(news, "_resolve_gnews", lambda urls: {"https://news.google.com/a":
                                                                    "https://www.dallasobserver.com/event/baseball-1"}):
            news.add_full_text(chosen, {**self.cfg, "full_text": False})
        self.assertEqual([s["link"] for s in chosen["local"]], ["https://example.com/story"])

    def test_structured_data_and_feed_body_fallbacks(self):
        body = " ".join(fakes.PARAS)
        page = ('<html><head><script type="application/ld+json">'
                + json.dumps({"@graph": [{"@type": "NewsArticle", "articleBody": body}]})
                + "</script></head><body><div id=app></div></body></html>")
        with mock.patch.object(news.trafilatura, "extract", lambda doc, **kw: None):
            self.assertEqual(news.extract_paragraphs(page, "https://www.pbs.org/x"), [body])
        entry = {"content": [{"value": "".join(f"<p>{p}</p>" for p in fakes.PARAS)}]}
        self.assertEqual(news._feed_body(entry), fakes.PARAS)
        self.assertEqual(news._feed_body({"content": [{"value": "<p>Teaser only.</p>"}]}), [])

    def test_hourly_weather(self):
        om = {"daily": {"time": ["2026-11-20"]}, "current": {"time": "2026-11-20T09:45"},
              "hourly": {"time": [f"2026-11-{d}T{h:02d}:00" for d in (20, 21) for h in range(24)],
                         "temperature_2m": [50.4] * 48, "apparent_temperature": [47.6] * 48,
                         "precipitation_probability": [None] * 48, "weather_code": [61] * 48,
                         "wind_speed_10m": [8.2] * 48}}
        hours = weather.hourly(om)
        self.assertEqual([h["hour"] for h in hours[:2]], ["9 AM", "10 AM"])
        self.assertEqual(hours[-1]["hour"], "11 PM")
        self.assertEqual(len(hours), 15)
        self.assertEqual((hours[0]["temp"], hours[0]["rain"], hours[0]["conditions"]), (50, 0, "Light rain"))
        om["current"]["time"] = "2026-11-20T05:10"
        self.assertEqual(weather.hourly(om)[0]["hour"], "6 AM")
        self.assertEqual(weather.hourly({"daily": {"time": ["2026-11-20"]}}), [])

    def test_shorten(self):
        text = "One two three. " * 30
        self.assertLess(len(news.shorten(text, 20).split()), 21)

    def test_expected_date(self):
        tz = self.cfg["tz"]
        before = datetime(2026, 11, 20, 5, 0, tzinfo=tz)
        after = datetime(2026, 11, 20, 7, 30, tzinfo=tz)
        self.assertEqual(scheduler.expected_date(self.cfg, before).isoformat(), "2026-11-19")
        self.assertEqual(scheduler.expected_date(self.cfg, after).isoformat(), "2026-11-20")


class TestBuild(Base):
    def test_full_build(self):
        result = build.build(self.cfg)
        self.assertEqual(result["status"], "built", result)
        day = result["date"]
        out = settings.DATA_DIR / "issues" / day
        html = (out / "index.html").read_text()
        self.assertIn(self.cfg["paper_name"], html)
        self.assertIn("National Politics", html)
        self.assertTrue((out / "paper.epub").stat().st_size > 1000)
        self.assertTrue((out / "story-1.html").exists())
        issue = json.loads((out / "issue.json").read_text())
        counts = {s["key"]: len(s["stories"]) for s in issue["sections"]}
        self.assertEqual(counts["politics"], 6)  # fewer unique samples than the limit
        self.assertGreater(counts["local"], 0)
        self.assertGreater(counts["books"], 0)
        self.assertIn("Literature", html)
        from paper.sources import local_feeds
        self.assertIn("CultureMap Dallas", [f["name"] for f in local_feeds({}, True)])
        self.assertEqual(build.build(self.cfg)["status"], "exists")

    def test_build_survives_feed_outages(self):
        fakes.install(MODULES, fakes.make_get(fail=("npr.org", "open-meteo")))
        result = build.build(self.cfg)
        self.assertEqual(result["status"], "built")
        self.assertTrue(any("NPR" in e for e in result["feed_errors"]))

    def test_away_adds_second_weather_box(self):
        location.save(41.88, -87.63, self.cfg)
        build.build(self.cfg)
        issue = json.loads(next((settings.DATA_DIR / "issues").glob("*/issue.json")).read_text())
        self.assertEqual([b["name"] for b in issue["weather"]], ["Dallas", "Chicago, Illinois"])


class TestFlakySources(Base):
    """Google News 429s, hnrss.org timeouts and the last-good-copy fallback."""
    SINCE = datetime(2000, 1, 1, tzinfo=timezone.utc)
    RSS = ('<?xml version="1.0"?><rss version="2.0"><channel><title>g</title>'
           '<item><title>Council votes on budget - KERA News</title><link>https://news.google.com/a</link>'
           '<source url="https://keranews.org">KERA News</source></item></channel></rss>')

    def test_google_429_is_retried(self):
        calls = []

        def get(url, **kw):
            calls.append(url)
            return fakes.Resp("slow down", 429) if len(calls) < 3 else fakes.Resp(self.RSS)

        feed = {"name": "KERA News", "kind": "gnews", "section": "local", "url": "https://news.google.com/rss/search?q=k"}
        with mock.patch.object(news.requests, "get", get):
            items = news.fetch_feed(feed, self.cfg, self.SINCE)
        self.assertEqual(len(calls), 3)
        self.assertEqual([i["title"] for i in items], ["Council votes on budget"])

    def test_gives_up_with_a_short_reason(self):
        feed = {"name": "AP", "kind": "gnews", "section": "politics",
                "url": "https://news.google.com/rss/search?q=site%3Aapnews.com+politics"}
        with mock.patch.object(news.requests, "get", lambda *a, **k: fakes.Resp("no", 429)):
            items, errors, stale = news.gather([feed], self.cfg, datetime.now(timezone.utc))
        self.assertEqual(errors, ["AP (politics): 429 after 3 tries"])
        self.assertEqual((items, stale), ([], []))

    def test_short_error(self):
        import requests
        resp = requests.Response()
        resp.status_code, resp.reason = 429, "Too Many Requests"
        err = requests.HTTPError("429 Client Error: Too Many Requests for url: https://news.google.com/rss/search?q=x",
                                 response=resp)
        self.assertEqual(news.short_error(err), "429 Too Many Requests")
        self.assertEqual(news.short_error(requests.ConnectTimeout("HTTPSConnectionPool(host='hnrss.org') ...")),
                         "timed out connecting")
        self.assertEqual(news.short_error(requests.ConnectionError("Max retries exceeded")), "couldn't connect")

    def test_hacker_news_backup(self):
        import time as _time
        from paper.sources import FEEDS
        hn = next(f for f in FEEDS if f["name"] == "Hacker News")
        now = int(_time.time())
        hits = {"hits": [
            {"title": "A tiny database in one file", "url": "https://example.org/db", "points": 420, "created_at_i": now - 3600, "objectID": "1"},
            {"title": "Ask HN: What are you reading?", "url": None, "points": 300, "created_at_i": now - 7200, "objectID": "2"},
            {"title": "Barely noticed", "url": "https://example.org/x", "points": 12, "created_at_i": now, "objectID": "3"},
        ]}

        def get(url, **kw):
            if "hnrss.org" in url:
                raise news.requests.ConnectTimeout("Connection to hnrss.org timed out")
            return fakes.Resp(json.dumps(hits), ctype="application/json")

        with mock.patch.object(news.requests, "get", get):
            items, errors, stale = news.gather([dict(hn)], self.cfg, datetime.now(timezone.utc))
        self.assertEqual(errors, [])
        self.assertEqual([i["title"] for i in items], ["A tiny database in one file", "Ask HN: What are you reading?"])
        self.assertEqual(items[1]["link"], "https://news.ycombinator.com/item?id=2")

    def test_last_good_copy(self):
        feed = {"name": "KERA News", "kind": "gnews", "section": "local", "url": "https://news.google.com/rss/search?q=k"}
        now = datetime.now(timezone.utc)
        with mock.patch.object(news.requests, "get", lambda *a, **k: fakes.Resp(self.RSS)):
            first, errors, _ = news.gather([feed], self.cfg, now)
        self.assertEqual((len(first), errors), (1, []))
        with mock.patch.object(news.requests, "get", lambda *a, **k: fakes.Resp("no", 429)):
            again, errors, stale = news.gather([feed], self.cfg, now)
        self.assertEqual([i["title"] for i in again], ["Council votes on budget"])
        self.assertEqual(errors, [])
        self.assertEqual(stale, ["KERA News (local): 429 after 3 tries"])
        # Too old to reuse: it's an error again.
        with mock.patch.object(news.requests, "get", lambda *a, **k: fakes.Resp("no", 429)):
            _, errors, _ = news.gather([feed], self.cfg, now + timedelta(hours=40))
        self.assertEqual(len(errors), 1)


class TestWeatherIcons(unittest.TestCase):
    def test_conditions_pick_a_picture(self):
        from paper.render import wx_icon
        cases = {"Sunny": "sun", "Clear": "sun", "Partly cloudy": "partly", "Mostly Sunny": "partly",
                 "Mostly Cloudy": "cloud", "Overcast": "cloud", "Light rain": "rain",
                 "Chance Rain Showers": "rain", "Slight Chance Showers And Thunderstorms": "storm",
                 "Snow likely": "snow", "Patchy Fog": "fog", "Breezy": "wind", "": "sun", None: "sun"}
        for text, key in cases.items():
            self.assertEqual(wx_icon(text), key, text)


class TestExtras(Base):
    def test_miscellany_from_the_feeds(self):
        from datetime import date
        m = extras.miscellany(date.today(), self.cfg)
        self.assertEqual([e["year"] for e in m["onthisday"]], [1792, 1901, 1936, 1946, 2001])
        self.assertTrue(m["picture"]["src"].endswith("national-1.jpg"))
        self.assertEqual(m["picture"]["title"], "Lighthouse at dusk")
        self.assertEqual(m["word"]["word"], "quidnunc")
        self.assertEqual(m["word"]["pos"], "noun")
        self.assertTrue(m["word"]["definition"].startswith("A person who always"))
        self.assertEqual(m["quote"]["author"], "Lord Northcliffe")
        self.assertTrue(m["quote"]["text"].startswith("News is what somebody"))

    def test_miscellany_falls_back_to_the_bank(self):
        from datetime import date
        fakes.install(MODULES, fakes.make_get(fail=("wikipedia", "wiktionary", "wikiquote")))
        m = extras.miscellany(date(2026, 12, 11), self.cfg)
        self.assertEqual(m["onthisday"], [])
        self.assertIsNone(m["picture"])
        self.assertTrue(m["word"]["word"] and m["word"]["definition"])
        self.assertTrue(m["quote"]["text"] and m["quote"]["author"])
        self.assertEqual(m, extras.miscellany(date(2026, 12, 11), self.cfg))  # same bank pick all day

    def test_parsers_reject_junk(self):
        self.assertIsNone(extras.parse_word(""))
        self.assertIsNone(extras.parse_quote("<p>No tildes here at all</p>"))

    def test_theatre_needs_keys(self):
        self.assertIsNone(extras.theatre(self.cfg))

    def test_theatre_listings(self):
        cfg = dict(self.cfg, sonarr=dict(self.cfg["sonarr"], api_key="k"), radarr=dict(self.cfg["radarr"], api_key="k"))
        t = extras.theatre(cfg)
        self.assertEqual(len(t["tv_new"]), 5)
        self.assertEqual(len(t["tv_soon"]), 5)
        self.assertEqual([f["title"] for f in t["film_new"]], ["The Silver Kite"])
        self.assertEqual([f["title"] for f in t["film_soon"]], ["A Winter's Errand", "Night Train to Galveston", "The Orchard"])
        self.assertTrue(t["tv_soon"][0]["poster"])
        fakes.install(MODULES, fakes.make_get(fail=("host.docker.internal",)))
        t = extras.theatre(cfg)
        self.assertEqual(len(t["errors"]), 2)
        self.assertFalse(t["tv_soon"] or t["film_soon"])

    def test_moon(self):
        full = extras.moon(datetime(2026, 12, 24, 1, 28, tzinfo=timezone.utc))
        self.assertEqual(full["name"], "Full Moon")
        self.assertGreater(full["lit"], .98)
        new = extras.moon(datetime(2026, 12, 9, 0, 52, tzinfo=timezone.utc))
        self.assertEqual(new["name"], "New Moon")
        self.assertLess(new["lit"], .02)
        self.assertIn("<svg", extras.moon_svg(full))

    def test_season_and_holidays(self):
        from datetime import date
        self.assertEqual(extras.season(date(2026, 12, 25))["ornament"], "holly")
        self.assertIn("Christmas", extras.season(date(2026, 12, 25))["greeting"])
        self.assertEqual(extras.season(date(2026, 11, 26))["greeting"], "A Happy Thanksgiving to All")
        self.assertIsNone(extras.season(date(2026, 11, 25))["greeting"])
        self.assertEqual(extras.season(date(2026, 4, 2))["ornament"], "flower")
        self.assertEqual(extras.season(date(2026, 7, 4))["ornament"], "firework")

    def test_extra_needs_many_outlets(self):
        lead = {"title": "Senate passes stopgap spending bill before shutdown deadline", "source": "NPR"}
        others = [{"title": "Senate passes stopgap bill ahead of shutdown deadline", "source": src}
                  for src in ("AP", "Politico", "Axios")]
        issue = {"sections": [{"stories": [lead] + others}]}
        self.assertTrue(extras.extra(lead, issue))
        issue = {"sections": [{"stories": [lead] + others[:2]}]}
        self.assertFalse(extras.extra(lead, issue))

    def test_issue_page_has_the_new_pages(self):
        cfg = dict(self.cfg, sonarr=dict(self.cfg["sonarr"], api_key="k"))
        build.build(cfg, force=True)
        day = build.issue_dates()[0].isoformat()
        page = (build.issues_dir() / day / "index.html").read_text(encoding="utf-8")
        for bit in ("Odds &amp; Ends", "From Our Archives", "quidnunc", "Lord Northcliffe", "The Plex Theatre",
                    "Coming This Week", "class=\"sunmoon\"", "orn-svg", "/static/turn.js"):
            self.assertIn(bit, page)
        self.assertNotIn("Coming Attractions", page)  # Radarr has no key



class TestRoundThree(Base):
    def item(self, title, source, section="national", **kw):
        return dict({"section": section, "source": source, "title": title, "summary": "x",
                     "link": f"https://example.org/{source}/{abs(hash(title)) % 9999}", "published": None,
                     "gnews": False, "paragraphs": [], "image": None}, **kw)

    def test_same_story_printed_once_with_other_outlets(self):
        items = [
            self.item("Senate passes stopgap spending bill hours before shutdown deadline", "NPR"),
            self.item("Senate approves stopgap funding bill, averting a government shutdown", "AP"),
            self.item("Senate passes stopgap spending bill hours before shutdown deadline", "PBS News",
                      section="politics"),
            self.item("Dallas police investigate shooting in Deep Ellum", "KERA News", section="local"),
            self.item("Dallas police investigate shooting in Oak Cliff", "Dallas Observer", section="local"),
            self.item("House Republicans unveil health care plan", "Politico", section="politics"),
            self.item("House Democrats unveil health care plan", "Axios", section="politics"),
            self.item("Supreme Court hears arguments over Texas immigration law", "NPR", section="politics"),
            self.item("Supreme Court weighs Texas law letting police arrest migrants", "The 19th", section="politics"),
        ]
        chosen = news.pick(items, ["national", "politics", "local"], {"national": 5, "politics": 5, "local": 5})
        self.assertEqual(len(chosen["national"]), 1)
        self.assertEqual([a["source"] for a in chosen["national"][0]["also"]], ["AP", "PBS News"])
        self.assertEqual(len(chosen["politics"]), 3)   # Republicans' and Democrats' plans stay apart
        self.assertEqual([a["source"] for a in chosen["politics"][-1]["also"]], ["The 19th"])
        self.assertEqual(len(chosen["local"]), 2)      # two different shootings stay apart
        self.assertEqual(chosen["local"][0]["also"], [])

    def test_issue_page_lists_other_outlets(self):
        build.build(self.cfg, force=True)
        day = build.issue_dates()[0].isoformat()
        folder = build.issues_dir() / day
        page = (folder / "index.html").read_text(encoding="utf-8")
        self.assertIn('class="also">Also reported by', page)
        issue = json.loads((folder / "issue.json").read_text(encoding="utf-8"))
        story = next(s for sec in issue["sections"] for s in sec["stories"] if s["also"])
        story_page = (folder / f"story-{story['id']}.html").read_text(encoding="utf-8")
        self.assertIn("Also Reported By", story_page)
        self.assertIn(story["also"][0]["link"], story_page)
        titles = [s["title"] for sec in issue["sections"] for s in sec["stories"]]
        self.assertEqual(len(titles), len(set(titles)))   # no repeats

    def test_podcasts_never_lead(self):
        pod = self.item("Consider This: Why holiday travel keeps getting harder", "NPR", image="p.jpg",
                        also=[{"source": "AP"}, {"source": "PBS"}])
        story = self.item("Winter storm brings heavy snow to the Great Lakes", "AP", image="s.jpg")
        issue = {"sections": [{"key": "national", "stories": [pod, story]}]}
        self.assertIs(render._lead(issue), story)
        self.assertTrue(news.is_audio(self.item("The NPR Politics Podcast: a week of votes", "NPR")))
        self.assertTrue(news.is_audio(self.item("Shutdown talks", "NPR", summary="On this episode, we ask why.")))
        self.assertFalse(news.is_audio(story))
        # With only audio left it still leads rather than leaving the front page empty.
        self.assertIs(render._lead({"sections": [{"key": "national", "stories": [pod]}]}), pod)

    def test_guide_parsers(self):
        cm = weekend.parse_guide(fakes.weekend_page("culturemap"), "https://dallas.culturemap.com/news/x")
        self.assertEqual(len(cm), 10)
        self.assertEqual(cm[0]["day"], "Thursday")
        self.assertEqual(cm[0]["link"], "https://dallas.culturemap.com/events/0")
        self.assertEqual(cm[2]["details"], "7:30 pm; tickets from $35.")
        obs = weekend.parse_guide(fakes.weekend_page("observer"), "https://www.dallasobserver.com/x")
        self.assertEqual([e["title"] for e in obs][:2], ["Dallas Symphony Orchestra: Home for the Holidays",
                                                          "Deep Ellum Holiday Art Market"])
        self.assertIsNone(obs[0]["day"])
        self.assertEqual(weekend.parse_guide("<html><body><p>Nothing here</p></body></html>", "x"), [])
        # Name and description in one paragraph, split by a line break.
        one = ("<html><body><div><p><strong>Friday, December 11</strong></p>" + "".join(
            f'<p><strong><a href="/e{i}">Event number {i}</a></strong><br>A description of event {i} that is long enough.</p>'
            for i in range(3)) + "</div></body></html>")
        got = weekend.parse_guide(one, "https://dallas.culturemap.com/x")
        self.assertEqual([(e["day"], e["title"], e["link"]) for e in got][0],
                         ("Friday", "Event number 0", "https://dallas.culturemap.com/e0"))
        self.assertTrue(got[2]["blurb"].startswith("A description of event 2"))

    def test_sports_left_out(self):
        game = self.item("Portland Trail Blazers 95 - Dallas Mavericks 129: Final score, recap", "Yahoo Sports",
                         section="local")
        bye = self.item("Big Picture: 5 Cowboys bye-week storylines", "Dallas Cowboys", section="local")
        rangers = self.item("Texas Rangers investigate death of inmate in county jail", "KERA News", section="local")
        for story in (game, bye):
            self.assertTrue(news.is_sports(story))
        self.assertFalse(news.is_sports(rangers))   # the state police, not the ball club
        self.assertFalse(news.is_sports(self.item("Dallas council approves DART airport plan", "KERA News")))

    def test_observer_entry_with_venue(self):
        doc = ('<html><body><div><p>Intro text for the week that is long enough to count here.</p>'
               '<h2>Friday, Dec. 11</h2>' + "".join(
                   f'<p><strong>\u201cShow {i}\u201d<br /></strong><em>The Kessler Theater, 1230 W. Davis St.<br /></em>'
                   f'A description of show {i} that runs long enough. <a href="https://tix.example/{i}">Tickets</a></p>'
                   for i in range(3)) +
               '<p><strong>Marathon<br /></strong><em>Convention Center<br /></em>Runners loop the lake all morning long.'
               ' <a href="https://res.cloudinary.com/x/image/upload/v1/run.jpg">photo</a></p></div></body></html>')
        got = weekend.parse_guide(doc, "https://www.dallasobserver.com/guide")
        self.assertEqual(got[0]["title"], "Show 0")
        self.assertEqual(got[0]["details"], "The Kessler Theater, 1230 W. Davis St.")
        self.assertTrue(got[0]["blurb"].startswith("A description of show 0"))
        self.assertEqual(got[0]["link"], "https://tix.example/0")
        self.assertEqual(got[3]["link"], "https://www.dallasobserver.com/guide")   # a photo isn't a link to the event

    def test_site_pages_are_not_stories(self):
        for title in ("Submit an Event", "Contact Us", "Newsletters", "Advertise With Us"):
            self.assertTrue(news.JUNK_TITLE_RE.search(title), title)
        self.assertFalse(news.JUNK_TITLE_RE.search("Dallas council submits budget for vote"))
        self.assertTrue(news.SKIP_LINK_RE.search("https://www.dallasobserver.com/submit-event/"))
        self.assertFalse(news.SKIP_LINK_RE.search("https://www.dallasobserver.com/news/about-the-race-12345"))

    def test_weekend_guide(self):
        now = datetime.now(self.cfg["tz"])
        g = weekend.guide(self.cfg, now)
        self.assertEqual([x["source"] for x in g["guides"]], ["CultureMap Dallas", "Dallas Observer"])
        self.assertNotIn("-old", g["guides"][0]["link"])   # last week's guide is skipped
        names = [e["title"] for e in g["events"]]
        self.assertEqual(len(names), len(set(names)))
        if now.weekday() <= 4:   # the shared Friday event is still ahead
            sym = next(e for e in g["events"] if e["title"].startswith("Dallas Symphony"))
            self.assertEqual(sym["also"], ["Dallas Observer"])
        ahead = [d for d in ("Thursday", "Friday", "Saturday", "Sunday") if weekend.DAYS.index(d) >= now.weekday()]
        self.assertEqual([d for d, _ in weekend.by_day(g["events"])], ahead)   # past days are dropped
        fakes.install(MODULES, fakes.make_get(fail=("culturemap", "dallasobserver")))
        down = weekend.guide(self.cfg, now)
        self.assertEqual((down["guides"], down["events"], len(down["errors"])), ([], [], 2))

    def test_weekend_only_thursday_to_sunday_at_home(self):
        from datetime import date
        self.assertTrue(weekend.wanted(self.cfg, date(2026, 12, 10), True))    # Thursday
        self.assertTrue(weekend.wanted(self.cfg, date(2026, 12, 13), True))    # Sunday
        self.assertFalse(weekend.wanted(self.cfg, date(2026, 12, 9), True))    # Wednesday
        self.assertFalse(weekend.wanted(self.cfg, date(2026, 12, 11), False))  # away from Dallas
        self.assertFalse(weekend.wanted(dict(self.cfg, weekend_guide=False), date(2026, 12, 11), True))

    def test_weekend_section_on_the_page_and_in_the_email(self):
        from datetime import date
        friday = date(2026, 12, 11)
        build.build(self.cfg, day=friday, force=True)
        folder = build.issues_dir() / friday.isoformat()
        page = (folder / "index.html").read_text(encoding="utf-8")
        for bit in ("This Weekend in Dallas", "wk-dayhead", "Dickens on Main",
                    "via CultureMap Dallas and Dallas Observer", "The full guides:"):
            self.assertIn(bit, page)
        issue = json.loads((folder / "issue.json").read_text(encoding="utf-8"))
        cfg = dict(self.cfg, email=dict(self.cfg.get("email") or {}, sender="paper@example.org", to=["a@example.org"]))
        msg = mailer.compose(issue, cfg)
        self.assertIn("Dickens on Main", msg.get_body(("html",)).get_content())
        # Wednesday's paper has no weekend section.
        wed = date(2026, 12, 9)
        build.build(self.cfg, day=wed, force=True)
        self.assertNotIn("This Weekend in", (build.issues_dir() / wed.isoformat() / "index.html").read_text(encoding="utf-8"))

class TestLanguage(Base):
    # Headlines AP's feed put in the paper in December 2026.
    SPANISH = [
        "¿Cómo ver la última superluna del año?",
        "Trump dice que EEUU e Israel no tienen “ningún plan inmediato” para otra acción militar contra Irán",
        "El Senado confirma a más de 100 nominados de Trump antes de perder la mayoría republicana",
        "Corte Suprema de Ohio ratifica veto a terapia hormonal y bloqueadores de pubertad para menores",
        "¿Por qué importa Nvidia? Es un pilar de la IA, de Wall Street y de la economía de EEUU",
        "Burnham planea abolir Cámara de los Lores dentro de plan de reformas a 10 años para el Reino Unido",
        "Rusia y Ucrania intercambian 502 prisioneros cada uno en un acuerdo supervisado por enviados de EEUU",
        "Corea del Sur dice que Corea del Norte lanzó un proyectil no identificado hacia el mar",
        "Falso testimonio y registros inventados: jueces de EEUU denuncian un patrón de engaño del ICE",
        "Policía de San Francisco muerte de una mujer a manos de un agente fronterizo fuera de servicio",
        "Zelenskyy advierte a sus socios que no readmitan a Rusia mientras Trump le pide \"hacer un trato\"",
        "Nueva ley en Japón prohíbe que la princesa sea emperatriz. Sus seguidores protestan en las calles",
        "JD Vance dice a líderes corporativos que Trump “ganó” el debate migratorio",
        "En conferencia de fin de año, Putin presume la posición rusa en Ucrania y su arsenal nuclear",
        "Thomas Markle se declara inocente en Los Ángeles de cargos por material de abuso sexual infantil",
        "Corte Suprema de EEUU parece poco dispuesta a impedir deportaciones a terceros países",
    ]
    ENGLISH = [
        "Los Angeles County DA Files Charges Over 30-Foot Mountain of Trash in the Mojave Desert",
        "Human rights experts urge Oman to call off deportation of Guantánamo Yemenis",
        "What drove 2026’s extraordinary heat and storms? El Niño is only part of the answer.",
        "Top Chef star cooks up 2 new concepts for Ritz-Carlton Las Colinas",
        "Secretary-General António Guterres bids farewell to the U.N. 'deeply troubled'",
        "This Is What Happens When Women Read by Julianna Glasse review – the evangelical who swapped the Bible for De Beauvoir",
        "El Niños can trigger disease outbreaks. Can surveillance get ahead of it?",
        "Liberals eye El-Sayed presidential bid",
        "Eat this: Bocados de Mar at Puerto Cocina, a 6-bite holiday treat, plus wine",
        "OpenAI: Smooth four-dimensional Poincaré conjecture disproved [pdf]",
        "Conservative and far-right parties win Spain’s national election, defeating Sánchez",
        "At this Dallas tamalada, community is as important as the cooking",
        "FC Dallas to Face Cruz Azul, Monterrey and Santos Laguna in 2027 Leagues Cup Phase One",
        "Granville Arts Center |",
        "Casa de la Luz reopens", "Dallas' Día de los Muertos parade returns",
    ]
    BODY = ["El Senado confirmó el viernes a más de cien nominados del presidente. La votación se celebró antes de "
            "que los republicanos perdieran la mayoría en la cámara alta."]

    def item(self, title, source="AP", **kw):
        return dict({"section": "national", "source": source, "title": title, "summary": "", "gnews": True,
                     "link": f"https://example.org/es/{abs(hash(title)) % 9999}", "paragraphs": [], "image": None,
                     "published": "2026-12-20T09:00:00+00:00"}, **kw)

    def setUp(self):
        super().setUp()
        self.since = datetime.now(timezone.utc) - timedelta(hours=36)

    def big(self, outlets, english=(), translation="The Senate confirms more than 100 Trump nominees before losing the Republican majority"):
        found = [self.item("Senate confirms over 100 Trump nominees as Republican majority nears its end", o) for o in outlets]
        items = [self.item(self.SPANISH[2])] + list(english)
        with mock.patch.object(language, "_translate_chunk", lambda text, code: translation), \
                mock.patch.object(news, "fetch_feed", lambda feed, cfg, since: found):
            return language.english_only(items, self.cfg, self.since)

    def test_real_headlines(self):
        for title in self.SPANISH:
            self.assertEqual(language.detect(title), "es", title)
        for title in self.ENGLISH + [t for lst in fakes.SAMPLE.values() for t in lst]:
            self.assertEqual(language.detect(title), "en", title)
        self.assertEqual(language.detect("Президент подписал новый закон"), "other")
        self.assertEqual(language.detect("Le président annonce une réforme des retraites dans les prochains mois"), "fr")

    def test_article_outweighs_the_headline(self):
        self.assertEqual(language.story_language(self.item("Cien años de soledad y el amor", paragraphs=fakes.PARAS)), "en")
        self.assertEqual(language.story_language(self.item("Senado confirma nominados", paragraphs=self.BODY)), "es")

    def test_small_story_is_left_out(self):
        self.assertEqual(self.big(["KXAN", "CNN"]), [])

    def test_big_story_uses_an_english_original(self):
        got = self.big(["CNN", "KXAN", "AP News"])
        self.assertEqual([(i["source"], i.get("translated")) for i in got], [("AP", None)])
        self.assertTrue(got[0]["title"].startswith("Senate confirms"))

    def test_big_story_already_in_the_paper(self):
        mine = self.item("Senate confirms 100 Trump nominees before Republican majority ends", "NPR")
        self.assertEqual(self.big(["CNN", "KXAN", "AP News"], [mine]), [mine])

    def test_big_story_is_translated(self):
        got = self.big(["CNN", "KXAN", "WFAA"])
        self.assertEqual(got[0]["translated"], "es")
        got[0]["paragraphs"] = self.BODY * 2
        with mock.patch.object(language, "_translate_chunk", lambda text, code: "The Senate confirmed them on Friday."):
            language.finish({"national": got})
        self.assertIn("The Senate confirmed", got[0]["paragraphs"][0])
        self.assertFalse(got[0]["translated_part"])
        result = build.build(self.cfg, force=True)
        issue = json.loads((build.issues_dir() / result["date"] / "issue.json").read_text())
        story = issue["sections"][1]["stories"][0]
        story.update(got[0])
        folder = build.issues_dir() / "again"
        folder.mkdir()
        render.write_issue(issue, self.cfg, folder)
        self.assertIn("Translated from Spanish", (folder / "index.html").read_text())
        self.assertIn("Original headline", (folder / f"story-{story['id']}.html").read_text())

    def test_service_down_leaves_it_out(self):
        with mock.patch.object(language, "_translate_chunk", side_effect=RuntimeError("used up")):
            self.assertEqual(language.english_only([self.item(self.SPANISH[0])], self.cfg, self.since), [])

    def test_disguised_story_dropped_after_full_text(self):
        chosen = {"national": [self.item("Senado confirma nominados", paragraphs=self.BODY), self.item("Kept", paragraphs=fakes.PARAS)]}
        language.finish(chosen)
        self.assertEqual([s["title"] for s in chosen["national"]], ["Kept"])


class TestPuzzles(Base):
    def test_crossword_is_full_and_consistent(self):
        words = puzzles.load_words()
        for day in ("2026-12-01", "2026-12-02", "2027-03-15"):
            cw = puzzles.crossword("ledger-" + day, words)
            self.assertEqual(cw, puzzles.crossword("ledger-" + day, words))  # same day, same puzzle
            grid = cw["cells"]
            for d, dr, dc in (("across", 0, 1), ("down", 1, 0)):
                for k in cw[d]:
                    self.assertIn(k["answer"], words)
                    self.assertEqual(words[k["answer"]], k["clue"])
                    got = "".join(grid[k["row"] + i * dr][k["col"] + i * dc]["letter"] for i in range(k["len"]))
                    self.assertEqual(got, k["answer"])
                    self.assertEqual(grid[k["row"]][k["col"]]["num"], k["num"])
            used = [k["answer"] for k in cw["across"] + cw["down"]]
            self.assertEqual(len(used), len(set(used)))
            self.assertTrue(all(c["letter"] for row in grid for c in row if not c["block"]))

    def test_full_size_crossword(self):
        from paper import crossword as full
        words = full.load_words()
        for day in ("2026-12-01", "2026-12-02"):
            cw = puzzles.daily_crossword("ledger-" + day, size=11, budget=60)
            n = cw["size"]
            self.assertEqual(n, 11)
            grid = cw["cells"]
            for r in range(n):  # symmetric, like a newspaper grid
                for c in range(n):
                    self.assertEqual(grid[r][c]["block"], grid[n - 1 - r][n - 1 - c]["block"])
            for d, dr, dc in (("across", 0, 1), ("down", 1, 0)):
                for k in cw[d]:
                    self.assertGreaterEqual(k["len"], 3)
                    self.assertEqual(words[k["answer"]][1], k["clue"])
                    got = "".join(grid[k["row"] + i * dr][k["col"] + i * dc]["letter"] for i in range(k["len"]))
                    self.assertEqual(got, k["answer"])
            used = [k["answer"] for k in cw["across"] + cw["down"]]
            self.assertEqual(len(used), len(set(used)))
            # every white square is in both an across and a down word
            for r in range(n):
                for c in range(n):
                    if not grid[r][c]["block"]:
                        self.assertTrue(any(k["row"] == r and k["col"] <= c < k["col"] + k["len"] for k in cw["across"]))
                        self.assertTrue(any(k["col"] == c and k["row"] <= r < k["row"] + k["len"] for k in cw["down"]))

    def test_full_size_falls_back_to_the_mini(self):
        with mock.patch.object(puzzles.full, "build", return_value=None):
            cw = puzzles.daily_crossword("ledger-2026-12-01", size=15, budget=1)
        self.assertEqual(cw["size"], 5)

    def test_clues_are_phrases(self):
        from paper import crossword as full
        words = full.load_words()
        self.assertGreater(len(words), 30000)
        one_word = [w for w, (_s, clue) in words.items() if " " not in clue]
        self.assertLess(len(one_word), len(words) // 100)

    def test_trivia_from_service_and_fallback(self):
        with mock.patch.object(puzzles.time, "sleep"):
            tvs = puzzles.trivia("x", self.cfg)
        self.assertEqual(len(tvs), 2)
        self.assertEqual({tv["source"] for tv in tvs}, {"Open Trivia Database"})
        self.assertIn('Which planet is known as the "Red Planet"?', [tv["question"] for tv in tvs + puzzles.trivia("y", self.cfg) + puzzles.trivia("z", self.cfg)])
        self.assertTrue(all(tv["answer"] in tv["choices"] for tv in tvs))
        self.assertNotIn("&quot;", json.dumps(tvs))
        fakes.install(MODULES, fakes.make_get(fail=("opentdb",)))
        with mock.patch.object(puzzles.time, "sleep"):
            tvs = puzzles.trivia("x", self.cfg)
        self.assertEqual(len(tvs), 2)
        self.assertEqual({tv["source"] for tv in tvs}, {"The Morning Ledger"})
        self.assertNotEqual(tvs[0]["question"], tvs[1]["question"])
        for tv in tvs:
            self.assertIn(tv["answer"], tv["choices"])
        self.assertEqual(puzzles.questions({"trivia": tvs[0]}), [tvs[0]])  # older one-question issues

    def test_trivia_rotates_category_and_skips_easy(self):
        calls = []

        def get(url, params=None, **kw):
            calls.append(dict(params))
            if len(calls) == 1:  # first category has nothing at this level
                return fakes.Resp(json.dumps({"response_code": 1, "results": []}), ctype="application/json")
            return fakes.Resp(json.dumps({"response_code": 0, "results": [{
                "category": "Entertainment: Film", "difficulty": params["difficulty"],
                "question": "Q%d?" % len(calls), "correct_answer": "A", "incorrect_answers": ["B", "C", "D"]}]}),
                ctype="application/json")

        with mock.patch.object(puzzles.requests, "get", get), mock.patch.object(puzzles.time, "sleep") as nap:
            tvs = puzzles.trivia("ledger-2026-12-05", self.cfg)
        self.assertEqual(len(calls), 3)  # one empty category, then two questions
        self.assertEqual(nap.call_count, 2)  # waits out the site's 5-second limit between requests
        self.assertEqual(len({c["category"] for c in calls}), 3)
        self.assertEqual([tv["question"] for tv in tvs], ["Q2?", "Q3?"])
        self.assertEqual(tvs[0]["category"], "Film")
        firsts = set()
        for d in range(1, 29):
            calls.clear()
            calls.append({})  # skip the empty first answer
            with mock.patch.object(puzzles.requests, "get", get), mock.patch.object(puzzles.time, "sleep"):
                tvs = puzzles.trivia("ledger-2026-12-%02d" % d, self.cfg)
            self.assertNotEqual(calls[1]["category"], calls[2]["category"])
            self.assertTrue(all(c["difficulty"] in ("medium", "hard") for c in calls[1:]))
            self.assertTrue(all(tv["difficulty"] in ("Medium", "Hard") for tv in tvs))
            firsts.add(calls[1]["category"])
        self.assertGreater(len(firsts), 10)  # categories vary from day to day

    def test_fallback_bank_is_sound(self):
        bank = json.loads((puzzles.DATA / "trivia_fallback.json").read_text())
        self.assertGreaterEqual(len(bank), 30)
        for q in bank:
            self.assertIn(q["answer"], q["choices"], q["question"])
            self.assertEqual(len(set(q["choices"])), len(q["choices"]))

    def test_build_prints_puzzles_and_keeps_them_on_rebuild(self):
        from datetime import date, timedelta
        today = datetime.now(self.cfg["tz"]).date()
        build.build(self.cfg, day=today - timedelta(days=1))
        build.build(self.cfg)
        out = settings.DATA_DIR / "issues" / today.isoformat()
        html = (out / "index.html").read_text()
        self.assertIn("Puzzles &amp; Pastimes", html)
        self.assertIn('class="cw-grid"', html)
        self.assertIn("Yesterday's Answers", html)
        self.assertIn("puzzles.js", html)
        first = json.loads((out / "issue.json").read_text())["puzzles"]
        fakes.install(MODULES, fakes.make_get(fail=("opentdb",)))
        build.build(self.cfg, force=True)
        again = json.loads((out / "issue.json").read_text())["puzzles"]
        self.assertEqual(first, again)
        import zipfile
        with zipfile.ZipFile(out / "paper.epub") as z:
            chapter = z.read("EPUB/puzzles.xhtml").decode()
        self.assertIn("The Daily Crossword", chapter)
        self.assertIn("Answers", chapter)


class TestEmail(Base):
    def _build_two_days(self):
        from datetime import timedelta
        today = datetime.now(self.cfg["tz"]).date()
        build.build(self.cfg, day=today - timedelta(days=1))
        build.build(self.cfg)
        return today

    def test_compose(self):
        today = self._build_two_days()
        cfg = {**self.cfg, "email": {**self.cfg["email"], "username": "me@example.com"}}
        msg = mailer.compose(mailer.load_issue(today), cfg, ["me@example.com"])
        self.assertTrue(msg["Subject"].startswith(self.cfg["paper_name"]))
        self.assertIn("me@example.com", msg["From"])
        html = msg.get_body(("html",)).get_content()
        text = msg.get_body(("plain",)).get_content()
        self.assertIn("https://twistflix.ddns.net:8443/issue/" + today.isoformat() + "/story-", html)
        for part in ("National Politics", "The Daily Crossword", "Trivia of the Day", "Yesterday's Answers"):
            self.assertIn(part, html)
        self.assertNotIn("<script", html)
        self.assertIn("Read it online", html)
        self.assertNotIn("data-a=", html)  # today's crossword answers stay out of the email
        self.assertLess(len(html.encode()), 100_000)  # Gmail clips messages over ~102 KB
        self.assertIn("NATIONAL POLITICS", text)

    def test_daily_send_once_and_only_when_set_up(self):
        today = self._build_two_days()
        sent = []

        class FakeSMTP:
            def __init__(self, host, port, timeout=None):
                self.host = host

            def starttls(self, context=None):
                pass

            def login(self, user, password):
                sent.append(("login", user, password))

            def send_message(self, msg, from_addr=None, to_addrs=None):
                sent.append(("send", msg["To"], tuple(to_addrs), msg["Bcc"]))

            def quit(self):
                pass

        self.assertIsNone(mailer.send_daily(self.cfg, today))  # not enabled
        cfg = {**self.cfg, "email": {**self.cfg["email"], "enabled": True, "username": "me@example.com",
                                     "password": "abcd efgh ijkl mnop", "to": ["a@example.com", "b@example.com"]}}
        with mock.patch.object(mailer.smtplib, "SMTP", FakeSMTP):
            self.assertEqual(mailer.send_daily(cfg, today)["status"], "sent")
            self.assertIsNone(mailer.send_daily(cfg, today))  # once a day
            scheduler._email(cfg, today, {})
        # Every address gets it, but the To line only shows the paper's own address.
        self.assertEqual(sent, [("login", "me@example.com", "abcdefghijklmnop"),
                                ("send", f"{self.cfg['paper_name']} <me@example.com>",
                                 ("a@example.com", "b@example.com"), None)])


class ServerBase(Base):
    @classmethod
    def setUpClass(cls):
        cfg = settings.load()
        server.Handler.cfg = cfg
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def req(self, path, data=None, headers=None):
        r = urllib.request.Request(self.base + path, data=data, headers=headers or {})
        try:
            with urllib.request.urlopen(r) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()


class TestServer(ServerBase):
    def test_routes(self):
        self.assertEqual(self.req("/")[0], 200)  # waiting page
        self.assertEqual(self.req("/health")[0], 503)
        build.build(self.cfg)
        code, body = self.req("/")
        self.assertEqual(code, 200)
        self.assertIn(b"National Politics", body)
        self.assertEqual(self.req("/static/paper.css")[0], 200)
        self.assertEqual(self.req("/static/../settings.py")[0], 404)
        self.assertEqual(self.req("/today.epub")[0], 200)
        self.assertEqual(self.req("/archive")[0], 200)

    def test_location_needs_token(self):
        body = json.dumps({"lat": 41.88, "lon": -87.63}).encode()
        self.assertEqual(self.req("/api/location", body, {"Content-Type": "application/json"})[0], 401)
        code, resp = self.req("/api/location", body, {"Content-Type": "application/json",
                                                      "Authorization": "Bearer secret-token"})
        self.assertEqual(code, 200, resp)
        self.assertEqual(json.loads(resp)["saved"], "Chicago, Illinois")
        code, _ = self.req("/api/location?token=secret-token", b"lat=32.7&lon=-96.8",
                           {"Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(code, 200)

    def test_location_chunked_body(self):
        import http.client
        host, port = self.httpd.server_address
        conn = http.client.HTTPConnection(host, port, timeout=5)
        body = json.dumps({"lat": 41.88, "lon": -87.63}).encode()
        conn.request("POST", "/api/location", body=iter([body[:10], body[10:]]), encode_chunked=True,
                     headers={"Content-Type": "application/json", "Authorization": "Bearer secret-token",
                              "Transfer-Encoding": "chunked"})
        resp = conn.getresponse()
        self.assertEqual(resp.status, 200)
        self.assertEqual(json.loads(resp.read())["saved"], "Chicago, Illinois")
        conn.close()

    def test_location_shortcut_style(self):
        """Header X-Paper-Token and capitalised field names, as the iPhone sends them."""
        import http.client
        host, port = self.httpd.server_address
        conn = http.client.HTTPConnection(host, port, timeout=5)
        body = json.dumps({"Lat": 41.88, "Lon": -87.63}).encode()
        conn.request("POST", "/api/location", body=iter([body]), encode_chunked=True,
                     headers={"Content-Type": "application/json", "X-Paper-Token": "secret-token",
                              "Transfer-Encoding": "chunked"})
        resp = conn.getresponse()
        self.assertEqual(resp.status, 200)
        self.assertEqual(json.loads(resp.read())["saved"], "Chicago, Illinois")
        conn.close()

    def test_refusal_reads_body_first(self):
        """A 401 must still consume the body, so the socket closes cleanly."""
        import socket
        host, port = self.httpd.server_address
        body = b'{"lat": 41.88, "lon": -87.63}'
        chunked = b"%x\r\n" % len(body) + body + b"\r\n0\r\n\r\n"
        req = (b"POST /api/location HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
               b"Authorization: Bearer wrong\r\nTransfer-Encoding: chunked\r\n\r\n" + chunked)
        with socket.create_connection((host, port), timeout=5) as sock:
            sock.sendall(req)
            data = b""
            while True:
                part = sock.recv(4096)
                if not part:
                    break
                data += part
        self.assertIn(b" 401 ", data.split(b"\r\n", 1)[0])


class TestSharedCrossword(ServerBase):
    def setUp(self):
        super().setUp()
        shared._games.clear()
        build.build(self.cfg)
        self.day = build.issue_dates()[0].isoformat()

    def post(self, path, body, headers=None):
        code, raw = self.req("/api/crossword/" + path, json.dumps(body).encode(),
                             {"Content-Type": "application/json", **(headers or {})})
        return code, json.loads(raw)

    def put(self, code, who, cells, **more):
        return self.post(f"{code}/{self.day}", {"who": who, "tab": who + "tab", "cells": cells, **more})

    def listen(self, code, who):
        resp = urllib.request.urlopen(
            f"{self.base}/api/crossword/{code}/{self.day}/stream?who={who}&tab={who}tab", timeout=10)
        self.addCleanup(resp.close)

        def until(kind):
            while True:
                line = resp.readline()
                self.assertTrue(line, "stream ended")
                if line.startswith(b"data: "):
                    event = json.loads(line[6:])
                    if event["type"] == kind:
                        return event
        return until

    def test_two_devices_share_a_grid_live(self):
        code = self.post("start", {})[1]["code"]
        self.assertRegex(code, r"^[A-Z]{4}$")
        self.assertEqual(self.post("join", {"code": " " + code.lower()}), (200, {"code": code}))
        self.assertEqual(self.post("join", {"code": "AAAA"})[0], 404)
        first = self.listen(code, "annie")
        self.assertEqual(first("grid")["cells"], [])
        self.assertEqual(self.put(code, "annie", [[0, "Q", 0]])[1]["cells"], [[0, "Q", "annie", 1]])
        self.assertEqual(first("cells")["cells"], [[0, "Q", "annie", 1]])
        second = self.listen(code, "bobby")
        self.assertEqual(second("grid")["cells"], [[0, "Q", "annie", 1]])
        self.put(code, "bobby", [[1, "Z", 0]], at=2, dir="down")
        self.assertEqual(first("cells")["cells"], [[1, "Z", "bobby", 2]])
        while True:
            spot = [(p["at"], p["dir"]) for p in first("here")["pages"] if p["who"] == "bobby"]
            if spot == [(2, "down")]:
                break
        # Another code is another grid.
        other = self.post("start", {})[1]["code"]
        self.assertEqual(self.listen(other, "carol")("grid")["cells"], [])

    def test_offline_letters_do_not_overwrite_newer_ones(self):
        code = self.post("start", {})[1]["code"]
        self.put(code, "annie", [[0, "A", 0]])
        # Bobby typed over square 0 before seeing Annie's letter, and filled an empty one.
        got = self.put(code, "bobby", [[0, "B", 0], [1, "C", 0]], late=True)[1]["cells"]
        self.assertEqual([c[:3] for c in got], [[0, "A", "annie"], [1, "C", "bobby"]])
        # While connected, the last letter typed wins.
        got = self.put(code, "bobby", [[0, "B", 0]])[1]["cells"]
        self.assertEqual(got[0][:3], [0, "B", "bobby"])

    def test_survives_a_restart_and_a_rebuild(self):
        code = self.post("start", {})[1]["code"]
        self.put(code, "annie", [[3, "K", 0]])
        shared.flush()
        shared._games.clear()
        build.build(self.cfg, force=True)
        self.assertEqual(self.listen(code, "annie")("grid")["cells"], [[3, "K", "annie", 1]])

    def test_page_that_leaves_is_signed_off(self):
        code = self.post("start", {})[1]["code"]
        events = shared.listen(code, self.day, "annie", "tab1", beat=0.01)
        game = shared._games[(code, self.day)]
        self.assertIn("tab1", game.pages)
        with mock.patch.object(shared, "QUIET", -1):
            self.assertNotIn("beat", [e["type"] for e in events])
        self.assertEqual(game.pages, {})
        shared.listen(code, self.day, "annie", "tab2").close()  # closed before anything was sent
        self.assertEqual(game.pages, {})

    def test_refusals(self):
        code = self.post("start", {})[1]["code"]
        for cells in ([[9999, "A", 0]], [[-1, "A", 0]], [[0, "AB", 0]], [[0, "<", 0]], [[0]], "x", [[True, "A", 0]]):
            self.assertEqual(self.put(code, "annie", cells)[0], 400, cells)
        self.assertEqual(self.put("ZZZZZ", "annie", [])[0], 404)
        self.assertEqual(self.post(f"{code}/2020-01-01", {"who": "annie", "tab": "tab1"})[0], 404)
        self.assertEqual(self.req("/api/crossword/start", b"{}", {"Content-Type": "text/plain"})[0], 400)
        # From outside, everything needs the sign-in.
        auth.set_password("correct horse")
        remote = {"X-Paper-Remote": "1"}
        self.assertEqual(self.post("start", {}, remote)[0], 401)
        self.assertEqual(self.req(f"/api/crossword/{code}/{self.day}/stream?who=annie&tab=tab1", headers=remote)[0], 401)
        cookie = {**remote, "Cookie": f"{auth.COOKIE}={auth.new_session()}"}
        self.assertEqual(self.post("join", {"code": code}, cookie)[0], 200)


if __name__ == "__main__":
    unittest.main()


class TestSignIn(ServerBase):
    def raw(self, method, path, body=None, headers=None):
        import http.client
        host, port = self.httpd.server_address
        c = http.client.HTTPConnection(host, port, timeout=10)
        c.request(method, path, body=body, headers=headers or {})
        r = c.getresponse()
        out = (r.status, r.getheader("Location"), r.headers.get_all("Set-Cookie") or [], r.read())
        c.close()
        return out

    def test_remote_needs_sign_in_and_device_is_remembered(self):
        build.build(server.Handler.cfg)
        remote = {"X-Paper-Remote": "1", "X-Forwarded-For": "203.0.113.9"}
        # The LAN port is open as before.
        self.assertEqual(self.raw("GET", "/")[0], 200)
        # From outside, before a password exists: refused.
        self.assertEqual(self.raw("GET", "/", headers=remote)[0], 503)
        auth.set_password("correct horse")
        status, where, _, _ = self.raw("GET", "/archive?x=1", headers=remote)
        self.assertEqual((status, where), (303, "/login?next=/archive%3Fx%3D1"))
        self.assertEqual(self.raw("GET", "/static/paper.css", headers=remote)[0], 200)
        self.assertIn(b"Password", self.raw("GET", "/login", headers=remote)[3])
        form = {**remote, "Content-Type": "application/x-www-form-urlencoded"}
        with mock.patch.object(server.time, "sleep"):
            status, _, cookies, body = self.raw("POST", "/login", "password=wrong&next=/archive", form)
        self.assertEqual(status, 401)
        self.assertFalse(cookies)
        status, where, cookies, _ = self.raw("POST", "/login", "password=correct+horse&next=//evil.example/", form)
        self.assertEqual((status, where), (303, "/"))  # no off-site redirects
        status, where, cookies, _ = self.raw("POST", "/login", "password=correct+horse&next=/archive", form)
        self.assertEqual((status, where), (303, "/archive"))
        cookie = cookies[0]
        for part in ("HttpOnly", "Secure", "SameSite=Lax", "Max-Age=34560000"):
            self.assertIn(part, cookie)
        session = cookie.split(";")[0]
        self.assertEqual(self.raw("GET", "/", headers={**remote, "Cookie": session})[0], 200)
        # An old cookie is renewed on the next visit, so it never runs out.
        old = auth.new_session(now=__import__("time").time() - 30 * 86400)
        _, _, renewed, _ = self.raw("GET", "/", headers={**remote, "Cookie": f"{auth.COOKIE}={old}"})
        self.assertTrue(renewed and renewed[0].startswith(auth.COOKIE + "="))
        # A forged or stale-secret cookie isn't accepted; a new password signs everyone out.
        self.assertEqual(self.raw("GET", "/", headers={**remote, "Cookie": f"{auth.COOKIE}=123.abc"})[0], 303)
        auth.set_password("another secret")
        self.assertEqual(self.raw("GET", "/", headers={**remote, "Cookie": session})[0], 303)
        # The location endpoint keeps using its token, not the cookie.
        self.assertEqual(self.raw("POST", "/api/location", '{"lat": 32.7, "lon": -96.8}',
                                  {**remote, "X-Paper-Token": "secret-token",
                                   "Content-Type": "application/json"})[0], 200)

    def test_wrong_passwords_are_throttled(self):
        auth.set_password("correct horse")
        auth._fails.clear()
        form = {"X-Paper-Remote": "1", "X-Forwarded-For": "198.51.100.7",
                "Content-Type": "application/x-www-form-urlencoded"}
        with mock.patch.object(server.time, "sleep"):
            for _ in range(auth.FAIL_LIMIT):
                self.assertEqual(self.raw("POST", "/login", "password=nope", form)[0], 401)
            self.assertEqual(self.raw("POST", "/login", "password=correct+horse", form)[0], 429)
        auth._fails.clear()

    def test_password_rules(self):
        with self.assertRaises(ValueError):
            auth.set_password("short")
        auth.set_password("long enough")
        self.assertTrue(auth.check_password("long enough"))
        self.assertFalse(auth.check_password("long enougH"))
        self.assertNotIn("long enough", (settings.DATA_DIR / "auth.json").read_text())
