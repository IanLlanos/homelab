"""Fetch feeds, pick the day's stories, and pull full article text."""
import html
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import feedparser
import requests
import trafilatura

TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")
IMG_RE = re.compile(r"""<img[^>]+src=["']([^"']+)["']""", re.I)
IMG_TAG_RE = re.compile(r"<img\b[^>]*>", re.I)
TINY_RE = re.compile(r"""\b(width|height)=["']?[0-3]["'\s/>]""", re.I)
# Feeds hide 1x1 tracking pixels in their HTML (NPR adds one to every story).
TRACKER_RE = re.compile(r"pixel|tracking|tracker|beacon|1x1|spacer|feedburner|doubleclick|/count\b", re.I)
WORD_RE = re.compile(r"[a-z0-9']+")
# Article pages are fetched with ordinary browser headers. Several outlets (AP,
# Politico, KERA, the Marshall Project) answer 403 to anything that looks like a bot.
BROWSER_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}
# Hard paywalls: Google News local results from these never have readable text.
PAYWALLED = {"The New York Times", "The Washington Post", "The Wall Street Journal",
             "The Dallas Morning News", "Bloomberg", "Bloomberg.com", "Financial Times"}
SKIP_LINK_RE = re.compile(r"/(video|videos|podcast|podcasts|live|event|events|calendar|tickets|hub|topic|topics|tag|tags"
                          r"|gallery|galleries|photo-gallery|photos|projects)/|sponsored|[/?&]page[/=]\d+", re.I)
# Live blogs and game trackers have no article text to reprint.
LIVE_TITLE_RE = re.compile(r"\blive (?:game )?(?:updates|blog|coverage|scores?)\b|play-by-play|how to watch"
                           r"|photos of the (?:day|week)|^in photos\b|photo gallery"
                           r"|\b(?:election|primary|midterm|runoff|caucus)e?s? results?\s*$|\blive results\b"
                           r"|\bresults (?:map|tracker)\b|\brace calls\b", re.I)
# Site-wide default share images (an outlet's logo) aren't story photos.
LOGO_IMG_RE = re.compile(r"logo|placeholder|fallback|default[-_]?(?:image|share|og|thumb)|site[-_]?image", re.I)
# Not real stories: listing pages ("Page 4") and posts left in a CMS as tests.
JUNK_TITLE_RE = re.compile(r"^\s*(?i:page\s*\d+|untitled|home(?:page)?)\s*$|^\s*TEST\b|^\s*(?i:test)\s*[-\u2013\u2014:|]"
                           r"|^\s*[-\u2013\u2014|]")
# Donation banners, newsletter pitches and audio-player labels that article
# extraction sometimes keeps as the first paragraph.
BOILER_RE = re.compile(
    r"help us raise|audio by carbonatix|wherever we.re needed|support (?:our|independent|local) (?:local )?journalism"
    r"|donate (?:today|now)|become a (?:member|subscriber)|sign up for (?:our|the) .{0,40}newsletter"
    r"|subscribe to (?:our|the) .{0,40}newsletter|this (?:article|story) (?:first|originally) appeared"
    r"|^\s*donate\s*$|not owned by billionaires|steady voice america turns to"
    r"|^image content:|^view image online|this image is available to view online|^(?:photo|image) credit:", re.I)
URL_RE = re.compile(r"\(?https?://\S+\)?")
MIN_TEXT = 400  # characters; anything shorter is a teaser or a failed extraction
PARA_SPLIT_RE = re.compile(r"</p\s*>|<br\s*/?>\s*<br\s*/?>|</h[1-6]>|</li>", re.I)
LDJSON_RE = re.compile(r"<script[^>]+application/ld\+json[^>]*>(.*?)</script>", re.I | re.S)
P_RE = re.compile(r"<p[\s>].*?</p\s*>", re.I | re.S)
STOP = {"the", "a", "an", "of", "to", "in", "on", "for", "and", "or", "is", "are", "at", "as", "by",
        "with", "from", "after", "over", "says", "say", "new", "his", "her", "its", "be", "was"}


def clean_text(raw):
    text = html.unescape(TAG_RE.sub(" ", raw or ""))
    return WS_RE.sub(" ", text).strip()


def html_paragraphs(raw):
    """Split an HTML fragment into clean paragraphs."""
    paras = [clean_text(part) for part in PARA_SPLIT_RE.split(raw or "")]
    return [p for p in paras if len(p) > 1]


def drop_boilerplate(paras):
    """Remove donation banners and similar non-story paragraphs."""
    keep = []
    for p in paras:
        if len(p) < 600 and BOILER_RE.search(p):
            continue
        if "http" in p and len(URL_RE.sub("", p).strip()) < len(p) * 0.5:
            continue  # mostly a bare link ("View image online (https://...)")
        keep.append(p)
    return keep


def decode_page(resp):
    """Page text in the right encoding. requests falls back to Latin-1 when the
    server names no charset, which turns UTF-8 dashes and quotes into junk."""
    if "charset=" in resp.headers.get("Content-Type", "").lower():
        return resp.text
    try:
        return resp.content.decode("utf-8")
    except UnicodeDecodeError:
        return resp.content.decode(resp.apparent_encoding or "latin-1", "replace")


def _feed_body(entry):
    """Some feeds (Axios, WordPress sites) carry the whole article. Use it when they do."""
    for content in entry.get("content") or []:
        paras = drop_boilerplate(html_paragraphs(content.get("value", "")))
        if sum(len(p) for p in paras) >= MIN_TEXT:
            return paras
    return []


def lede(paras):
    """A summary from the first real sentences, skipping short menu or caption
    lines ("Search Query", "Search Home") that extraction sometimes keeps."""
    good = [p for p in paras if len(p.split()) >= 12]
    return shorten(" ".join(good[:3]))


def shorten(text, words=55):
    parts = text.split()
    if len(parts) <= words:
        return text
    cut = " ".join(parts[:words])
    # Prefer ending on a sentence.
    end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
    if end > len(cut) * 0.5:
        return cut[: end + 1]
    return cut.rstrip(",;:") + "…"


def _published(entry):
    for key in ("published_parsed", "updated_parsed"):
        val = entry.get(key)
        if val:
            return datetime(*val[:6], tzinfo=timezone.utc)
    return None


def _image(entry):
    for key in ("media_content", "media_thumbnail"):
        for media in entry.get(key) or []:
            url = media.get("url")
            if url and not TRACKER_RE.search(url) and (
                    media.get("medium", "image") == "image" or "image" in media.get("type", "image")):
                return url
    for enc in entry.get("enclosures") or []:
        if "image" in (enc.get("type") or "") and enc.get("href"):
            return enc["href"]
    for html_text in [c.get("value", "") for c in entry.get("content") or []] + [entry.get("summary", "")]:
        url = _first_photo(html_text)
        if url:
            return url
    return None


def _first_photo(html_text):
    """The first real picture in an HTML fragment, skipping tracking pixels."""
    for tag in IMG_TAG_RE.findall(html_text or ""):
        m = IMG_RE.search(tag)
        if m and not TRACKER_RE.search(m.group(1)) and not TINY_RE.search(tag):
            return html.unescape(m.group(1))
    return None


GUARDIAN_API = "https://content.guardianapis.com/search"


def fetch_guardian(feed, cfg, since):
    """Stories from the Guardian's Content API, with the full text included."""
    key = cfg.get("guardian_api_key")
    if not key:
        return fetch_feed({**feed, "kind": "gnews", "url": feed["fallback"]}, cfg, since)
    params = {"api-key": key, "type": "article", "order-by": "newest", "page-size": 20,
              "from-date": since.date().isoformat(), "show-fields": "trailText,body,thumbnail",
              **feed.get("query", {})}
    resp = requests.get(GUARDIAN_API, params=params, headers={"User-Agent": cfg["user_agent"]}, timeout=20)
    resp.raise_for_status()
    items = []
    for res in resp.json().get("response", {}).get("results", []):
        fields = res.get("fields") or {}
        title, link = clean_text(res.get("webTitle")), res.get("webUrl")
        if (not title or not link or SKIP_LINK_RE.search(link) or JUNK_TITLE_RE.search(title)
                or LIVE_TITLE_RE.search(title)):
            continue
        try:
            published = datetime.fromisoformat(res["webPublicationDate"].replace("Z", "+00:00"))
        except (KeyError, ValueError):
            published = None
        if published and published < since:
            continue
        body = html_paragraphs(fields.get("body"))
        summary = clean_text(fields.get("trailText")) or lede(body)
        items.append({
            "section": feed["section"], "source": feed["name"], "title": title, "link": link,
            "paragraphs": body if len(" ".join(body)) >= MIN_TEXT else [],
            "gnews": False, "summary": shorten(summary),
            "published": published.isoformat() if published else None,
            "image": fields.get("thumbnail"),
        })
    return items


def fetch_feed(feed, cfg, since):
    if feed["kind"] == "guardian":
        return fetch_guardian(feed, cfg, since)
    resp = requests.get(feed["url"], headers={"User-Agent": cfg["user_agent"]}, timeout=20)
    resp.raise_for_status()
    parsed = feedparser.parse(resp.content)
    items = []
    for entry in parsed.entries:
        title = clean_text(entry.get("title"))
        link = entry.get("link")
        if not title or not link:
            continue
        source = feed["name"]
        if feed["kind"] == "gnews":
            # Google News titles end with " - Outlet".
            outlet = (entry.get("source") or {}).get("title")
            if outlet and title.endswith(" - " + outlet):
                title = title[: -len(outlet) - 3]
            if outlet and title.strip(" -\u2013\u2014|") in ("", outlet):
                continue  # an outlet's home or topic page ("- AP News"), not a story
            if feed["name"] == "Google News" and outlet:
                source = outlet
            if outlet in PAYWALLED:
                continue
        if SKIP_LINK_RE.search(link) or JUNK_TITLE_RE.search(title) or LIVE_TITLE_RE.search(title):
            continue  # videos, podcasts, live blogs, ads, listing pages and test posts
        published = _published(entry)
        if published and published < since:
            continue
        summary = "" if feed.get("no_summary") else clean_text(entry.get("summary"))
        if feed["kind"] == "gnews":
            summary = ""  # Google News summaries just repeat the headline.
        match = feed.get("match")
        if match:
            hay = (title + " " + summary).lower()
            if not any(word in hay for word in match):
                continue
        body = [] if feed["kind"] == "gnews" else _feed_body(entry)
        if body and not summary:
            summary = lede(body)
        items.append({
            "section": feed["section"], "source": source, "title": title, "link": link, "paragraphs": body,
            "gnews": feed["kind"] == "gnews", "summary": shorten(summary),
            "published": published.isoformat() if published else None,
            "image": None if feed["kind"] == "gnews" else _image(entry),
        })
    return items


def _key_words(title):
    return {w for w in WORD_RE.findall(title.lower()) if w not in STOP and len(w) > 2}


def _is_dup(title, seen):
    words = _key_words(title)
    if not words:
        return False
    for other in seen:
        inter = len(words & other)
        if inter >= 3 and inter / len(words | other) >= 0.5:
            return True
    return False


def gather(feeds, cfg, now):
    """Fetch all feeds in parallel. Returns (items, errors)."""
    since = now - timedelta(hours=36)
    items, errors = [], []
    with ThreadPoolExecutor(max_workers=cfg["fetch_workers"]) as pool:
        futures = {pool.submit(fetch_feed, f, cfg, since): f for f in feeds}
        for fut, feed in futures.items():
            try:
                items.extend(fut.result())
            except Exception as exc:
                errors.append(f"{feed['name']} ({feed['section']}): {exc}"[:240])
    return items, errors


def pick(items, section_order, limits):
    """Round-robin across outlets so no single source dominates a section,
    newest first within each outlet, and drop near-duplicate headlines across
    the whole paper."""
    seen_words, seen_links = [], set()
    chosen = {}
    for section in section_order:
        by_source = {}
        for item in items:
            if item["section"] == section:
                by_source.setdefault(item["source"], []).append(item)
        for lst in by_source.values():
            lst.sort(key=lambda i: i["published"] or "", reverse=True)
        queues = list(by_source.values())
        picked = []
        while queues and len(picked) < limits.get(section, 6):
            for queue in list(queues):
                if not queue:
                    queues.remove(queue)
                    continue
                item = queue.pop(0)
                if item["link"] in seen_links or _is_dup(item["title"], seen_words):
                    continue
                seen_links.add(item["link"])
                seen_words.append(_key_words(item["title"]))
                picked.append(item)
                if len(picked) >= limits.get(section, 6):
                    break
        chosen[section] = picked
    return chosen


def _resolve_gnews(urls):
    """Turn news.google.com links into the publisher's own links."""
    if not urls:
        return {}
    try:
        from googlenewsdecoder import gnewsdecoder
    except ImportError:
        return {}
    out = {}
    todo = list(urls)
    # Google answers 429 when asked too fast; one slower second pass picks up
    # the links that were refused the first time.
    for pause in (1, 5):
        for i in range(0, len(todo), 10):
            batch = todo[i:i + 10]
            try:
                results = gnewsdecoder(batch, timeout=15)
            except Exception:
                continue
            for url, res in zip(batch, results):
                if res.get("success") and res.get("decoded_url"):
                    out[url] = res["decoded_url"]
            time.sleep(pause)
        todo = [u for u in urls if u not in out]
        if not todo:
            break
    return out


def extract_paragraphs(doc, url):
    """Strict extraction first; if that throws the article away (PBS pages do),
    retry in the default and then the lenient mode."""
    for mode in ({"favor_precision": True}, {}, {"favor_recall": True}):
        text = trafilatura.extract(doc, include_comments=False, include_tables=False, url=url, **mode)
        if text and len(text) >= MIN_TEXT:
            return [p.strip() for p in text.split("\n") if len(p.strip()) > 1]
    # Many news sites put the whole story in their structured data.
    for block in LDJSON_RE.findall(doc):
        try:
            data = json.loads(block.strip())
        except ValueError:
            continue
        stack = [data]
        while stack:
            node = stack.pop()
            if isinstance(node, list):
                stack.extend(node)
            elif isinstance(node, dict):
                body = node.get("articleBody")
                if isinstance(body, str) and len(body) >= MIN_TEXT:
                    paras = html_paragraphs(body) if "<" in body else [
                        p.strip() for p in re.split(r"\n+", body) if p.strip()]
                    return paras
                stack.extend(v for v in node.values() if isinstance(v, (dict, list)))
    # Last resort: the page's own paragraphs, keeping only sentence-length ones.
    paras = [clean_text(p) for p in P_RE.findall(doc)]
    paras = [p for p in paras if len(p) >= 80]
    if sum(len(p) for p in paras) >= MIN_TEXT * 2:
        return paras
    return []


def _article(item, cfg):
    resp = requests.get(item["link"], headers=BROWSER_HEADERS, timeout=20)
    resp.raise_for_status()
    if resp.status_code == 202:  # AWS WAF answers bots with a script-only challenge page
        raise RuntimeError(f"bot check page (HTTP 202) for url: {item['link']}")
    doc = decode_page(resp)
    paras = drop_boilerplate(extract_paragraphs(doc, item["link"]))
    meta = trafilatura.extract_metadata(doc, default_url=item["link"])
    return {
        "paragraphs": paras,
        "author": getattr(meta, "author", None) if meta else None,
        "image": getattr(meta, "image", None) if meta else None,
    }


def add_full_text(chosen, cfg):
    stories = [s for lst in chosen.values() for s in lst]
    mapping = _resolve_gnews([s["link"] for s in stories if s["gnews"]])
    for s in stories:
        if s["link"] in mapping:
            s["link"] = mapping[s["link"]]
    # Google News links only show their real address once resolved: drop
    # event listings, videos and the like found that way.
    for key, lst in chosen.items():
        chosen[key] = [s for s in lst if not SKIP_LINK_RE.search(s["link"])]
    stories = [s for lst in chosen.values() for s in lst]
    if not cfg["full_text"]:
        return []
    errors = []

    def work(story):
        if story.get("paragraphs"):
            return  # the feed already carried the whole article
        if "news.google.com" in story["link"]:
            return
        if SKIP_LINK_RE.search(story["link"]):
            return
        try:
            art = _article(story, cfg)
        except Exception as exc:
            errors.append(f"text {story['source']}: {exc}"[:200])
            return
        if not art["paragraphs"]:
            errors.append(f"text {story['source']}: no article text found at {story['link']}"[:200])
        story["paragraphs"] = art["paragraphs"]
        story["author"] = art["author"]
        if (not story.get("image") and art["image"] and art["image"].startswith("http")
                and not LOGO_IMG_RE.search(art["image"])):
            story["image"] = art["image"]
        if not story["summary"] and art["paragraphs"]:
            story["summary"] = lede(art["paragraphs"])

    with ThreadPoolExecutor(max_workers=cfg["fetch_workers"]) as pool:
        list(pool.map(work, stories))
    # A two-word "headline" with nothing behind it ("India") is a topic page.
    for key, lst in chosen.items():
        chosen[key] = [s for s in lst if s.get("summary") or s.get("paragraphs") or len(s["title"].split()) > 3]
    return errors
