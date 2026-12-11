"""Fetch feeds, pick the day's stories, and pull full article text."""
import html
import json
import math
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
                          r"|gallery|galleries|photo-gallery|photos|projects)/|sponsored|[/?&]page[/=]\d+"
                          r"|/(?:submit|submit-[a-z-]+|contact|contact-us|advertise|advertising|newsletters?|subscribe"
                          r"|about|about-us|privacy|privacy-policy|terms|terms-of-use|careers|jobs)/?(?:[?#]|$)", re.I)
# Live blogs and game trackers have no article text to reprint.
LIVE_TITLE_RE = re.compile(r"\blive (?:game )?(?:updates|blog|coverage|scores?)\b|play-by-play|how to watch"
                           r"|photos of the (?:day|week)|^in photos\b|photo gallery"
                           r"|\b(?:election|primary|midterm|runoff|caucus)e?s? results?\s*$|\blive results\b"
                           r"|\bresults (?:map|tracker)\b|\brace calls\b", re.I)
# Site-wide default share images (an outlet's logo) aren't story photos.
LOGO_IMG_RE = re.compile(r"logo|placeholder|fallback|default[-_]?(?:image|share|og|thumb)|site[-_]?image", re.I)
# Not real stories: listing pages ("Page 4") and posts left in a CMS as tests.
JUNK_TITLE_RE = re.compile(r"^\s*(?i:page\s*\d+|untitled|home(?:page)?)\s*$|^\s*TEST\b|^\s*(?i:test)\s*[-\u2013\u2014:|]"
                           r"|^\s*[-\u2013\u2014|]"
                           # Site pages that Google News sometimes lists as stories.
                           r"|^\s*(?i:submit (?:an?|your) (?:event|tip|story|letter|photo)s?|contact us|advertise(?: with us)?"
                           r"|subscribe|newsletters?|about us|privacy policy|terms of (?:use|service)|events calendar"
                           r"|calendar|careers|jobs)\s*$")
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
        "with", "from", "after", "over", "says", "say", "new", "his", "her", "its", "be", "was",
        "amid", "into", "about", "than", "this", "that", "what", "how", "why", "who", "will", "could",
        "would", "more", "out", "up", "not", "has", "have", "had", "were", "they", "their", "it's", "you",
        "us", "we", "he", "it", "no", "so", "do", "go", "my", "me", "if", "vs", "into", "off", "but"}
HEAD_WORD_RE = re.compile(r"[a-z0-9](?:[a-z0-9.']*[a-z0-9])?")
# Headlines that differ only in these are different stories.
CONTRAST = [{"republican", "democrat"}, {"house", "senate"}, {"gop", "democrat"}]
# Podcast episodes and radio segments: fine in a section, but not as the lead.
AUDIO_RE = re.compile(
    r"\bpodcast\b|\bepisode\b|\blisten(?:ing)? (?:now|here|to (?:the|this|our|today))|\bon (?:today's|this) (?:show|episode)"
    r"|^(?:consider this|up first|throughline|fresh air|planet money|the indicator|short wave|code switch"
    r"|it's been a minute|wild card|embedded|pop culture happy hour|the npr politics podcast|axios today"
    r"|politico playbook (?:daily|deep dive)|today, explained|the daily)\b"
    r"|\b(?:npr|pbs)'s (?:morning edition|all things considered|weekend edition)\b", re.I)
AUDIO_LINK_RE = re.compile(r"/(?:podcast|podcasts|audio|radio|listen|programs)/|[?&]ft=nprml|/sections/(?:podcasts|programs)", re.I)
ALSO_MAX = 6
# Game coverage, by request: no Mavericks, Cowboys or other sports stories.
SPORTS_SOURCE_RE = re.compile(
    r"sports?\b|espn|\b(?:nba|nfl|mlb|nhl|mls|wnba)(?:\.com)?\b|moneyball|hoops journal|blogging the boys"
    r"|inside the star|lone star ball|defending big d|clutchpoints|fansided|bleacher report|the athletic"
    r"|247sports|\bon3\b|\brivals\b|pro football|dallas cowboys|dallas mavericks|dallas stars|texas rangers baseball", re.I)
SPORTS_TEXT_RE = re.compile(
    r"\b(?:mavericks|mavs|cowboys|dallas stars|fc dallas|dallas wings|texas rangers (?:pitcher|manager|baseball|game)"
    r"|nba|nfl|mlb|nhl|mls|wnba|super bowl|world series|stanley cup|march madness|college football playoff"
    r"|quarterback|touchdowns?|box score|final score|game recap|game summary|playoffs?|preseason|bye[- ]week"
    r"|head coach|(?:offensive|defensive) coordinator|trade deadline|free agen(?:t|cy)|spring training|bowl game"
    r"|horned frogs|longhorns|aggies|mustangs football|big 12|sec championship|innings?|home runs?|slam dunk"
    r"|point guard|wide receiver|running back|linebacker|power play)\b", re.I)
SPORTS_LINK_RE = re.compile(r"/(?:sports?|nba|nfl|mlb|nhl|mls|wnba|college-sports|high-school-sports)/", re.I)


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


def is_sports(story):
    """Game coverage: from a sports outlet, under a sports link, or about teams and games."""
    text = " ".join(filter(None, [story.get("title"), story.get("summary")]))
    return bool(SPORTS_SOURCE_RE.search(story.get("source") or "") or SPORTS_LINK_RE.search(story.get("link") or "")
                or SPORTS_TEXT_RE.search(text))


def is_audio(story):
    """A podcast episode or radio segment rather than a written story."""
    text = " ".join(filter(None, [story.get("title"), story.get("summary")]))
    return bool(AUDIO_RE.search(text) or AUDIO_LINK_RE.search(story.get("link") or ""))


def _stem(word):
    word = word.replace("\u2019", "'")
    if word.endswith("'s"):
        word = word[:-2]
    if word.endswith("ss"):
        return word
    for suffix in ("ing", "ies", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)] + ("y" if suffix == "ies" else "")
    return word


def _key_words(title):
    words = (_stem(w) for w in HEAD_WORD_RE.findall(html.unescape(title or "").lower().replace("\u2019", "'")))
    return {w for w in words if w not in STOP and len(w) > 1}


def _proper(title):
    """Capitalised words inside a sentence-case headline: the places and
    names that tell two similar headlines apart. Title Case headlines give none."""
    tokens = re.findall(r"[A-Za-z][A-Za-z.'\u2019]*", html.unescape(title or ""))[1:]
    caps = [t for t in tokens if t[0].isupper()]
    if not tokens or len(caps) > 0.6 * len(tokens):
        return frozenset()
    return frozenset(w for w in (_stem(t.lower().replace("\u2019", "'")) for t in caps) if w not in STOP)


def _weights(items):
    """Words in many different headlines (Trump, Texas, Dallas) say less about
    which story it is. A heavily covered story repeats its own words in
    maybe eight headlines, so only words past that count for less."""
    df = {}
    for item in items:
        for w in _key_words(item["title"]):
            df[w] = df.get(w, 0) + 1
    return lambda w: 1.0 if df.get(w, 0) <= 8 else max(0.25, (8 / df[w]) ** 0.5)


def same_story(a, b, weight=lambda w: 1.0, proper_a=frozenset(), proper_b=frozenset()):
    """Two headlines (as key-word sets) about the same event. Precision over
    recall: a miss just prints a near-repeat, a wrong match hides a story."""
    shared = a & b
    if len(shared) < 3:
        return False
    if (proper_a - b) and (proper_b - a):
        return False  # "...shooting in Deep Ellum" and "...shooting in Oak Cliff"
    for pair in CONTRAST:
        if (a - b) & pair and (b - a) & pair and not shared & pair:
            return False
    total = lambda words: sum(weight(w) for w in words)
    return total(shared) / min(total(a), total(b)) >= 0.5


def _match(words, proper, seen, weight):
    for other, other_proper, story in seen:
        if same_story(words, other, weight, proper, other_proper):
            return story
    return None


def _add_also(story, item):
    """Note that another outlet carried the same story."""
    also = story.setdefault("also", [])
    if item["source"] == story["source"] or any(a["source"] == item["source"] for a in also):
        return
    if len(also) < ALSO_MAX:
        also.append({"source": item["source"], "title": item["title"], "link": item["link"],
                     "gnews": item.get("gnews", False)})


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
    if cfg.get("skip_sports", True):
        items = [i for i in items if not is_sports(i)]
    return items, errors


def pick(items, section_order, limits):
    """Round-robin across outlets so no single source dominates a section,
    newest first within each outlet. A story other outlets also ran is printed
    once, with those outlets listed under it ("Also reported by")."""
    weight = _weights(items)
    seen, seen_links = [], set()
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
                if item["link"] in seen_links:
                    continue
                words, proper = _key_words(item["title"]), _proper(item["title"])
                twin = _match(words, proper, seen, weight)
                if twin is not None:
                    _add_also(twin, item)
                    continue
                seen_links.add(item["link"])
                seen.append((words, proper, item))
                picked.append(item)
                if len(picked) >= limits.get(section, 6):
                    break
        chosen[section] = picked
    # Outlets whose version didn't make the paper still get a mention.
    for item in items:
        if item["link"] not in seen_links:
            twin = _match(_key_words(item["title"]), _proper(item["title"]), seen, weight)
            if twin is not None and twin is not item:
                _add_also(twin, item)
    for lst in chosen.values():
        for story in lst:
            story.setdefault("also", [])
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
    also = [a for s in stories for a in s.get("also", [])]
    mapping = _resolve_gnews([s["link"] for s in stories if s["gnews"]]
                             + [a["link"] for a in also if a.get("gnews")])
    for s in stories + also:
        if s["link"] in mapping:
            s["link"] = mapping[s["link"]]
    for s in stories:
        s["also"] = [a for a in s.get("also", []) if not SKIP_LINK_RE.search(a["link"])]
    # Google News links only show their real address once resolved: drop
    # event listings, videos and the like found that way.
    for key, lst in chosen.items():
        chosen[key] = [s for s in lst if not SKIP_LINK_RE.search(s["link"])
                       and not (cfg.get("skip_sports", True) and SPORTS_LINK_RE.search(s["link"]))]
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
