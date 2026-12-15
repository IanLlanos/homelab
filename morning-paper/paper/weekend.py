"""This Weekend in Dallas: the week's things-to-do guides from CultureMap
Dallas and the Dallas Observer, boiled down to one list grouped by day.

Each outlet publishes a weekly "best things to do this weekend" article
(CultureMap on Thursdays). We find this week's through Google News, read the
article page and pick out each event: a bold or heading line with the event's
name, followed by a paragraph about it, under day headings ("Friday,
December 12") when the article has them.
"""
import logging
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin

import feedparser
import lxml.html
import requests

from . import news
from .sources import gnews

log = logging.getLogger("paper.weekend")

GUIDES = [
    {"name": "CultureMap Dallas",
     "url": gnews('site:dallas.culturemap.com "things to do" weekend when:7d'),
     "title": re.compile(r"things to do.*weekend|weekend event", re.I)},
    {"name": "Dallas Observer",
     "url": gnews('site:dallasobserver.com "things to do" weekend when:7d'),
     "title": re.compile(r"things to do.*(?:weekend|this week)", re.I)},
]
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
DAY_RE = re.compile(r"^\s*(mon|tues|wednes|thurs|fri|satur|sun)day\b[\s,.]*"
                    r"(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2}(?:st|nd|rd|th)?)?\s*$", re.I)
NUMBER_RE = re.compile(r"^\s*\d{1,2}[.)]\s+")
# Headings in these articles that aren't events.
NOT_EVENT_RE = re.compile(r"event planner|related|advertisement|newsletter|read more|subscribe|more from|"
                          r"sign up|share this|trending|most popular|recommended|^photo|^courtesy|^\W*$", re.I)
DETAIL_RE = re.compile(r"\d(?::\d\d)?\s*(?:a\.?m|p\.?m)\b|\$\d|\bfree\b|tickets|admission", re.I)
MAX_PER_GUIDE = 12   # per outlet, counting only today and the days ahead
MAX_EVENTS = 24


def _bold_text(el):
    return " ".join(_text(b) for b in el.iter("strong", "b"))


IMAGE_LINK_RE = re.compile(r"\.(?:jpe?g|png|gif|webp|avif)(?:[?#]|$)|/image/upload/", re.I)


def _event_link(el, url):
    """The first link in an entry that goes to a page (not a photo), else the article."""
    for a in el.iterfind(".//a[@href]"):
        href = a.get("href", "").strip()
        if href and not href.startswith(("#", "mailto:", "javascript:")) and not IMAGE_LINK_RE.search(href):
            return urljoin(url, href)
    return url


def _text(el):
    """An element's words, with line breaks counted as spaces ("Venue<br>Description")."""
    return re.sub(r"\s+", " ", "".join(_chunks(el))).strip()


def _chunks(el):
    if isinstance(el.tag, str) and el.text:
        yield el.text
    for child in el:
        if child.tag == "br":
            yield " "
        elif isinstance(child.tag, str):
            yield from _chunks(child)
        if child.tail:
            yield child.tail


def _lead_bold(el):
    """The bold words a paragraph opens with, if it opens with bold."""
    if (el.text or "").strip() or not len(el):
        return ""
    first = el[0]
    if first.tag in ("strong", "b") or (first.tag == "a" and first.find(".//strong") is not None
                                        or first.tag == "a" and first.find(".//b") is not None):
        bold = _text(first)
        return bold if 4 <= len(bold) <= 140 else ""
    return ""


def _body(root):
    """The element holding the article: the one with the most paragraphs of its own."""
    best, most = root, 0
    for el in root.iter("article", "div", "section", "main"):
        n = sum(1 for c in el if c.tag == "p")
        if n > most:
            best, most = el, n
    return best


def parse_guide(doc, url):
    """Events from a things-to-do article: [{day, title, link, blurb, details}]."""
    root = lxml.html.fromstring(doc)
    for bad in list(root.iter("script", "style", "aside", "nav", "footer", "header", "figure", "figcaption",
                              "form", "noscript")):
        if bad.getparent() is not None:
            bad.drop_tree()
    events, day, cur = [], None, None
    for el in _body(root).iter("h2", "h3", "h4", "p"):
        text = _text(el)
        if not text:
            continue
        bold = _bold_text(el)
        heading = el.tag in ("h2", "h3", "h4") or (len(text) < 140 and len(bold) >= 0.8 * len(text))
        if heading:
            m = DAY_RE.match(text)
            if m:
                day = next(d for d in DAYS if d.lower().startswith(m.group(1).lower()))
                cur = None
                continue
            if NOT_EVENT_RE.search(text) or len(text) < 4:
                cur = None
                continue
            cur = {"day": day, "title": NUMBER_RE.sub("", text).strip(" :–—-"),
                   "link": _event_link(el, url), "blurb": "", "details": ""}
            events.append(cur)
            continue
        lead = _lead_bold(el)
        if lead and len(text) - len(lead) >= 25 and not NOT_EVENT_RE.search(lead) and not DAY_RE.match(lead):
            # "<p><strong>Event name</strong><br><em>Venue</em><br>What it is...</p>" in one paragraph
            rest = text[len(lead):].strip()
            venue = _text(el[1]) if len(el) > 1 and el[1].tag in ("em", "i") and not (el[0].tail or "").strip() else ""
            if venue and rest.startswith(venue):
                rest = rest[len(venue):].strip()
            cur = {"day": day, "title": NUMBER_RE.sub("", lead).strip(" :–—-“”\""),
                   "link": _event_link(el, url), "blurb": news.shorten(rest.strip(" :–—-|"), 42),
                   "details": venue}
            events.append(cur)
            continue
        if cur is None or len(text) < 25 or news.BOILER_RE.search(text):
            continue
        if not cur["blurb"]:
            cur["blurb"] = news.shorten(text, 42)
        elif not cur["details"] and len(text) < 200 and DETAIL_RE.search(text):
            cur["details"] = text
    events = [e for e in events if e["blurb"]]
    return events if len(events) >= 3 else []


def _latest(guide, cfg, since):
    """This week's guide article from one outlet, or None."""
    resp = news.get(guide["url"], headers={"User-Agent": cfg["user_agent"]})  # Google News: paced, retried
    best = None
    for entry in feedparser.parse(resp.content).entries:
        title = news.clean_text(entry.get("title"))
        outlet = (entry.get("source") or {}).get("title")
        if outlet and title.endswith(" - " + outlet):
            title = title[: -len(outlet) - 3]
        published = news._published(entry)
        if not guide["title"].search(title) or (published and published < since):
            continue
        if best is None or (published and published > best["published"]):
            best = {"source": guide["name"], "title": title, "link": entry.get("link"),
                    "published": published or since}
    return best


def guide(cfg, now):
    """This weekend's events, or None when no guide is out yet."""
    monday = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    since = monday.astimezone(timezone.utc)
    found, errors = [], []
    for g in GUIDES:
        try:
            art = _latest(g, cfg, since)
        except Exception as exc:
            errors.append(f"{g['name']}: {news.short_error(exc)}"[:200])
            continue
        if art:
            found.append(art)
    if not found:
        return {"guides": [], "events": [], "errors": errors} if errors else None
    past = set(DAYS[:now.weekday()])
    mapping = news._resolve_gnews([a["link"] for a in found if "news.google.com" in a["link"]])
    events = []
    for art in found:
        art["link"] = mapping.get(art["link"], art["link"])
        art["published"] = art["published"].isoformat()
        art["count"] = 0
        if "news.google.com" in art["link"]:
            continue  # couldn't find the real article; it's still listed as a link
        try:
            resp = requests.get(art["link"], headers=news.BROWSER_HEADERS, timeout=20)
            resp.raise_for_status()
            got = parse_guide(news.decode_page(resp), art["link"])
        except Exception as exc:
            errors.append(f"{art['source']}: {exc}"[:200])
            continue
        if not got:
            errors.append(f"{art['source']}: no events found at {art['link']}"[:200])
        # The Observer's guide covers the whole week: keep today and the days ahead.
        got = [e for e in got if e.get("day") not in past][:MAX_PER_GUIDE]
        art["count"] = len(got)
        for e in got:
            e["source"] = art["source"]
            words = news._key_words(e["title"])
            twin = next((x for x in events if news.same_story(words, news._key_words(x["title"]))
                         or words == news._key_words(x["title"])), None)
            if twin:
                if twin["source"] != art["source"] and art["source"] not in twin.get("also", []):
                    twin.setdefault("also", []).append(art["source"])
                continue
            events.append(e)
    return {"guides": found, "events": events[:MAX_EVENTS], "errors": errors}


def by_day(events):
    """[(day label, events)] in weekend order; undated events come first as "All Weekend"."""
    groups = {}
    for e in events:
        groups.setdefault(e.get("day") or "All Weekend", []).append(e)
    order = ["All Weekend"] + DAYS[3:] + DAYS[:3]
    return [(d, groups[d]) for d in order if d in groups]


def wanted(cfg, day, near_home):
    """Run Thursday through Sunday while you're home in Dallas."""
    return bool(cfg.get("weekend_guide", True)) and near_home and day.weekday() >= 3
