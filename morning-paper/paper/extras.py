"""The paper's miscellany and amusements:

- On This Day and the Picture of the Day (Wikipedia's featured feed),
- the Word of the Day (Wiktionary) and the Quote of the Day (Wikiquote),
  with a small built-in bank for days those can't be reached,
- the Plex Theatre: what's newly arrived and coming soon, from Sonarr and Radarr,
- the sun and moon for the Weather Almanac (worked out here, no service),
- the season or holiday for the masthead, and the EXTRA! test for big stories.
"""
import html
import json
import logging
import math
import random
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import feedparser
import requests

log = logging.getLogger("paper.extras")
BANK = Path(__file__).resolve().parent / "puzzle_data" / "miscellany.json"
WIKI = "https://en.wikipedia.org/api/rest_v1/feed"


def _get(url, cfg, **kw):
    resp = requests.get(url, headers={"User-Agent": cfg["user_agent"]}, timeout=15, **kw)
    resp.raise_for_status()
    return resp


def _text(fragment):
    """Plain text from a bit of HTML."""
    fragment = re.sub(r"<(script|style)\b.*?</\1>", " ", fragment or "", flags=re.S | re.I)
    fragment = re.sub(r"<sup\b.*?</sup>", "", fragment, flags=re.S | re.I)
    fragment = re.sub(r"<br\s*/?>|</p>|</li>|</div>|</tr>", "\n", fragment, flags=re.I)
    fragment = html.unescape(re.sub(r"<[^>]+>", " ", fragment))
    return re.sub(r"[ \t\r\f\v]+", " ", fragment).strip()


def _bank():
    try:
        return json.loads(BANK.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"words": [], "quotes": []}


# ---------------------------------------------------------------- Wikipedia

def _pick_events(events, n=5):
    """A handful of events spread across the centuries, oldest first."""
    good = []
    for ev in events or []:
        text = (ev.get("text") or "").strip()
        year = ev.get("year")
        if not text or not isinstance(year, int) or len(text) > 320:
            continue
        link = None
        for page in ev.get("pages") or []:
            link = ((page.get("content_urls") or {}).get("desktop") or {}).get("page")
            if link:
                break
        good.append({"year": year, "text": text, "link": link})
    good.sort(key=lambda e: e["year"])
    if len(good) <= n:
        return good
    step = (len(good) - 1) / (n - 1)
    return [good[round(i * step)] for i in range(n)]


def _picture(img):
    if not img:
        return None
    thumb = (img.get("thumbnail") or {}).get("source")
    full = (img.get("image") or {}).get("source")
    if not (thumb or full):
        return None
    desc = _text((img.get("description") or {}).get("html") or (img.get("description") or {}).get("text") or "")
    artist = _text((img.get("artist") or {}).get("html") or (img.get("artist") or {}).get("text") or "")
    lic = (img.get("license") or {}).get("type") or ""
    return {
        "src": thumb or full,
        "title": re.sub(r"^File:|\.\w+$", "", img.get("title") or "").replace("_", " "),
        "caption": desc[:400],
        "credit": ", ".join(x for x in (artist[:80], lic) if x),
        "link": img.get("file_page"),
        "source": "Wikimedia Commons",
    }


def featured(day, cfg):
    """(events, picture) for the date, from Wikipedia's featured-content feed."""
    events, picture = [], None
    try:
        data = _get(f"{WIKI}/featured/{day:%Y/%m/%d}", cfg).json()
        events = _pick_events(data.get("onthisday"))
        picture = _picture(data.get("image"))
    except Exception as exc:
        log.warning("Wikipedia featured feed failed: %s", exc)
    if not events:
        try:
            data = _get(f"{WIKI}/onthisday/selected/{day:%m/%d}", cfg).json()
            events = _pick_events(data.get("selected"))
        except Exception as exc:
            log.warning("Wikipedia On This Day failed: %s", exc)
    return events, picture


# ------------------------------------------------------- Word and quote

def _feed_entry(url, cfg, day):
    """The featured-feed entry for `day` (else the newest one)."""
    feed = feedparser.parse(_get(url, cfg).content)
    entries = feed.entries or []
    for e in entries:
        stamp = e.get("updated_parsed") or e.get("published_parsed")
        if stamp and date(stamp.tm_year, stamp.tm_mon, stamp.tm_mday) == day:
            return e
    return entries[-1] if entries else None


def _summary(entry):
    if entry is None:
        return ""
    if entry.get("content"):
        return entry["content"][0].get("value") or ""
    return entry.get("summary") or ""


def parse_word(raw):
    """Word, part of speech and first sense from Wiktionary's Word of the Day."""
    word = re.search(r'id="WOTD-rss-title"[^>]*>(.*?)</', raw, re.S)
    word = _text(word.group(1)) if word else ""
    if not word:
        m = re.search(r"<(b|strong)\b[^>]*>(.*?)</\1>", raw, re.S)
        word = _text(m.group(2)) if m else ""
    pos = re.search(r"<i\b[^>]*>(.*?)</i>", raw, re.S)
    pos = _text(pos.group(1)) if pos else ""
    sense = re.search(r'id="WOTD-rss-description"[^>]*>(.*?)</div>', raw, re.S)
    body = sense.group(1) if sense else raw
    li = re.search(r"<li\b[^>]*>(.*?)</li>", body, re.S)
    definition = _text(li.group(1) if li else body)
    definition = re.split(r"\n", definition.strip())[0].strip()
    if not (0 < len(word) <= 40 and 3 <= len(definition) <= 300):
        return None
    if len(pos) > 24 or pos.lower() == word.lower():
        pos = ""
    return {"word": word, "pos": pos, "definition": definition, "source": "Wiktionary"}


def parse_quote(raw):
    """Quote and author from Wikiquote's Quote of the Day ("text ~ Author ~")."""
    text = _text(raw)
    parts = [p.strip() for p in re.split(r"~", text) if p.strip()]
    if len(parts) < 2:
        return None
    quote = re.sub(r"\s+", " ", parts[0]).strip(" \"“”")
    author = re.sub(r"\s+", " ", parts[1]).strip()
    if not (8 <= len(quote) <= 420 and 2 <= len(author) <= 80):
        return None
    return {"text": quote, "author": author, "source": "Wikiquote"}


def word_and_quote(day, cfg):
    rng = random.Random("words-" + day.isoformat())
    bank = _bank()
    word = quote = None
    try:
        word = parse_word(_summary(_feed_entry(
            "https://en.wiktionary.org/w/api.php?action=featuredfeed&feed=wotd&feedformat=atom", cfg, day)))
    except Exception as exc:
        log.warning("Wiktionary word of the day failed: %s", exc)
    try:
        quote = parse_quote(_summary(_feed_entry(
            "https://en.wikiquote.org/w/api.php?action=featuredfeed&feed=qotd&feedformat=atom", cfg, day)))
    except Exception as exc:
        log.warning("Wikiquote quote of the day failed: %s", exc)
    if not word and bank["words"]:
        word = dict(rng.choice(bank["words"]), source="")
    if not quote and bank["quotes"]:
        quote = dict(rng.choice(bank["quotes"]), source="")
    return word, quote


def miscellany(day, cfg):
    events, picture = featured(day, cfg)
    word, quote = word_and_quote(day, cfg)
    return {"onthisday": events, "picture": picture, "word": word, "quote": quote}


# ------------------------------------------------------- The Plex Theatre

def _poster(item):
    for img in item.get("images") or []:
        if img.get("coverType") == "poster" and img.get("remoteUrl"):
            return img["remoteUrl"]
    return None


def _when(value, tz):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(tz)


def _arr(service, cfg, path, params):
    conf = cfg.get(service) or {}
    if not (conf.get("url") and conf.get("api_key")):
        return None
    resp = requests.get(conf["url"].rstrip("/") + path, params=params,
                        headers={"X-Api-Key": conf["api_key"], "User-Agent": cfg["user_agent"]}, timeout=15)
    resp.raise_for_status()
    return resp.json()


def theatre(cfg, now=None):
    """Newly arrived and coming-soon shows and films, or None when neither
    Sonarr nor Radarr is set up."""
    tz = cfg["tz"]
    now = now or datetime.now(tz)
    today = now.date()
    out = {"tv_new": [], "tv_soon": [], "film_new": [], "film_soon": [], "errors": []}
    configured = False

    try:
        eps = _arr("sonarr", cfg, "/api/v3/calendar", {
            "start": (today - timedelta(days=2)).isoformat(), "end": (today + timedelta(days=8)).isoformat(),
            "includeSeries": "true", "unmonitored": "false"})
        if eps is not None:
            configured = True
            seen = set()
            for ep in sorted(eps, key=lambda e: e.get("airDateUtc") or ""):
                series = ep.get("series") or {}
                aired = _when(ep.get("airDateUtc"), tz)
                if not series.get("title") or not aired:
                    continue
                row = {"show": series["title"], "network": series.get("network") or "",
                       "season": ep.get("seasonNumber"), "episode": ep.get("episodeNumber"),
                       "title": ep.get("title") or "", "when": aired.isoformat(), "poster": _poster(series),
                       "overview": (series.get("overview") or "")[:260]}
                if aired <= now and ep.get("hasFile"):
                    out["tv_new"].append(row)
                elif aired > now and (series["title"], aired.date()) not in seen:
                    seen.add((series["title"], aired.date()))
                    out["tv_soon"].append(row)
    except Exception as exc:
        log.warning("Sonarr calendar failed: %s", exc)
        out["errors"].append("Sonarr: %s" % exc)
        configured = True

    try:
        films = _arr("radarr", cfg, "/api/v3/calendar", {
            "start": (today - timedelta(days=7)).isoformat(), "end": (today + timedelta(days=30)).isoformat(),
            "unmonitored": "false"})
        if films is not None:
            configured = True
            for mv in films:
                release = min([d for d in (_when(mv.get("digitalRelease"), tz), _when(mv.get("physicalRelease"), tz)) if d]
                              or [None], key=lambda d: d or now)
                row = {"title": mv.get("title") or "", "year": mv.get("year"), "studio": mv.get("studio") or "",
                       "runtime": mv.get("runtime") or 0, "rating": mv.get("certification") or "",
                       "when": release.isoformat() if release else None, "poster": _poster(mv),
                       "overview": (mv.get("overview") or "")[:260]}
                if not row["title"]:
                    continue
                if mv.get("hasFile"):
                    out["film_new"].append(row)
                elif release and release.date() >= today:
                    out["film_soon"].append(row)
            out["film_soon"].sort(key=lambda r: r["when"] or "")
    except Exception as exc:
        log.warning("Radarr calendar failed: %s", exc)
        out["errors"].append("Radarr: %s" % exc)
        configured = True

    if not configured:
        return None
    out["tv_new"] = out["tv_new"][-6:][::-1]
    out["tv_soon"] = out["tv_soon"][:8]
    out["film_new"] = out["film_new"][:4]
    out["film_soon"] = out["film_soon"][:5]
    return out


# ------------------------------------------------------- Sun and moon

SYNODIC = 29.530588853
NEW_MOON = datetime(2000, 1, 6, 18, 14, tzinfo=timezone.utc)
PHASES = ((1.0, "New Moon"), (6.4, "Waxing Crescent"), (8.4, "First Quarter"), (13.8, "Waxing Gibbous"),
          (15.8, "Full Moon"), (21.1, "Waning Gibbous"), (23.1, "Last Quarter"), (28.5, "Waning Crescent"),
          (99.0, "New Moon"))


def moon(when):
    """Age in days, lit fraction, phase name and the next full and new moons."""
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    age = ((when - NEW_MOON).total_seconds() / 86400.0) % SYNODIC
    lit = (1 - math.cos(2 * math.pi * age / SYNODIC)) / 2
    name = next(n for limit, n in PHASES if age < limit)
    to_full = (SYNODIC / 2 - age) % SYNODIC
    to_new = (SYNODIC - age) % SYNODIC
    return {"age": round(age, 2), "lit": round(lit, 3), "name": name, "waxing": age < SYNODIC / 2,
            "next_full": (when + timedelta(days=to_full)).date().isoformat(),
            "next_new": (when + timedelta(days=to_new)).date().isoformat()}


def moon_svg(m, size=64):
    """An engraved moon: the lit part in paper, the dark part hatched."""
    r = size / 2 - 2
    c = size / 2
    # The terminator is an ellipse whose x radius runs r..0..r as the moon fills.
    k = math.cos(2 * math.pi * m["age"] / SYNODIC)   # 1 new, -1 full
    rx = abs(k) * r
    sweep_outer = 1 if m["waxing"] else 0
    # Lit limb: the right half when waxing, the left when waning.
    inner = (0 if k > 0 else 1) if m["waxing"] else (1 if k > 0 else 0)
    lit = (f'M{c:.1f} {c - r:.1f} A{r:.1f} {r:.1f} 0 0 {sweep_outer} {c:.1f} {c + r:.1f} '
           f'A{rx:.1f} {r:.1f} 0 0 {inner} {c:.1f} {c - r:.1f}Z')
    hatch = "".join(f'<path d="M{c - r:.1f} {y:.1f}H{c + r:.1f}"/>' for y in [c - r + 2.5 + 3 * i for i in range(int(2 * r / 3))])
    return (f'<svg class="moon" viewBox="0 0 {size} {size}" width="{size}" height="{size}" aria-hidden="true">'
            f'<defs><clipPath id="mc{size}"><circle cx="{c}" cy="{c}" r="{r:.1f}"/></clipPath></defs>'
            f'<g class="moon-dark" clip-path="url(#mc{size})">{hatch}</g>'
            f'<path class="moon-lit" d="{lit}"/>'
            f'<circle class="moon-rim" cx="{c}" cy="{c}" r="{r:.1f}"/></svg>')


# ------------------------------------------------------- Seasons, holidays

def _nth_weekday(year, month, weekday, n):
    d = date(year, month, 1)
    d += timedelta(days=(weekday - d.weekday()) % 7)
    return d + timedelta(weeks=n - 1)


def season(day):
    """The masthead's dress for the day: an ornament key and, on holidays, a greeting."""
    md = (day.month, day.day)
    holidays = {
        (1, 1): ("firework", "A Happy New Year to All Our Readers"),
        (2, 14): ("heart", "Happy Valentine’s Day"),
        (3, 17): ("shamrock", "Happy St. Patrick’s Day"),
        (7, 4): ("firework", "Happy Independence Day"),
        (10, 31): ("pumpkin", "A Happy Halloween to All"),
        (12, 24): ("holly", "Merry Christmas Eve"),
        (12, 25): ("holly", "A Merry Christmas to All Our Readers"),
        (12, 31): ("firework", "Farewell to the Old Year"),
    }
    if day == _nth_weekday(day.year, 11, 3, 4):
        return {"ornament": "leaf", "greeting": "A Happy Thanksgiving to All"}
    if md in holidays:
        orn, greeting = holidays[md]
        return {"ornament": orn, "greeting": greeting}
    if day.month == 12:
        return {"ornament": "holly" if day.day >= 18 else "snowflake", "greeting": None}
    if day.month == 10:
        return {"ornament": "pumpkin" if day.day >= 24 else "leaf", "greeting": None}
    if day.month in (1, 2):
        return {"ornament": "snowflake", "greeting": None}
    if day.month in (3, 4, 5):
        return {"ornament": "flower", "greeting": None}
    if day.month in (6, 7, 8):
        return {"ornament": "sun", "greeting": None}
    return {"ornament": "leaf", "greeting": None}


# ------------------------------------------------------- EXTRA!

STOP = set("a an the of to in on for and or but with at by from as is are was were be been it its that this "
           "after over into new says say said will would could may might up out about than more most how why what "
           "who amid us u.s. year years day news live".split())


def _words(title):
    return {w for w in re.findall(r"[a-z0-9']+", (title or "").lower()) if len(w) > 2 and w not in STOP}


def extra(lead, issue, need=4):
    """True when the lead story is being covered by `need` or more outlets."""
    if not lead:
        return False
    mine = _words(lead.get("title"))
    if len(mine) < 3:
        return False
    sources = {lead.get("source")}
    for sec in issue.get("sections") or []:
        for s in sec.get("stories") or []:
            if s is lead:
                continue
            theirs = _words(s.get("title"))
            if theirs and len(mine & theirs) / len(mine | theirs) >= 0.3:
                sources.add(s.get("source"))
    sources.update(a.get("source") for a in lead.get("also") or [])
    sources.discard(None)
    return len(sources) >= need
