"""Keep the paper in English.

AP publishes in Spanish on the same site as its English news, so its Google
News feed mixes the two. Stories in another language are left out, unless one
is big: several outlets are running it in English and the paper doesn't have it
yet. A big one is printed from an English original when one of the paper's own
outlets has it, and otherwise translated with MyMemory (free, no account).
"""
import logging
import re
import time

import requests

from .sources import gnews

log = logging.getLogger("paper.language")

NAMES = {"es": "Spanish", "pt": "Portuguese", "fr": "French", "it": "Italian", "de": "German"}
# Everyday words that don't double as English ones ("a", "no", "me", "as", "die").
FUNCTION_WORDS = {
    "es": "el la los las del de en para por que con una un se su sus al y sobre tras más como es son fue lo pero sin"
          " entre desde hasta ante contra le les ya muy qué cómo mientras cuando donde dice según"
          # Common headline words, for headlines short on the small ones above.
          " parece hacia países país año años gobierno guerra ley nuevo nueva muertos muere mueren pide piden anuncia"
          " está están tiene tienen dicen presidente estadounidense millones jueces juez policía",
    "pt": "o os da das do dos de em para por que com uma um se seu sua ao e não na nas nos mais como é são foi mas sem"
          " entre até pelo pela diz após sobre",
    "fr": "le la les des du de en pour par que qui avec une un se sa ses au aux et sur dans est sont mais sans"
          " entre après contre ce cette il elle ne pas plus selon",
    "it": "il lo la gli le dei del della di da per che con una un si su suo sua al e nel nella è sono ma senza"
          " tra dopo contro più non come",
    "de": "der das den dem des und für mit von zu im ein eine einen einer auf ist sind nicht auch nach bei aus"
          " über vor wie sich wird werden gegen als zum zur",
}
FUNCTION_WORDS = {k: frozenset(v.split()) for k, v in FUNCTION_WORDS.items()}
ENGLISH = frozenset("the of to in for and with is are at by from after that says how was were his her their its an on"
                    " will has have be over into about who what why when as not but or this it you your".split())
TOKEN_RE = re.compile(r"[^\W\d_]+(?:['\u2019][^\W\d_]+)?")
LETTER_RE = re.compile(r"[^\W\d_]")
# Greek, Cyrillic, Hebrew, Arabic, Indic, Thai, CJK and Korean letters.
OTHER_SCRIPT_RE = re.compile(r"[\u0370-\u03ff\u0400-\u052f\u0590-\u06ff\u0900-\u0e7f\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")


def _small_words(text):
    """Lowercase words, leaving out those inside a name ("Casa de la Luz")."""
    tokens = TOKEN_RE.findall(text)
    out = []
    for i, tok in enumerate(tokens):
        if not tok[0].islower():
            continue
        if len(tok) <= 3:
            before = next((t for t in reversed(tokens[:i]) if len(t) > 3 or t[0].isupper()), "")
            after = next((t for t in tokens[i + 1:] if len(t) > 3 or t[0].isupper()), "")
            if before[:1].isupper() and after[:1].isupper():
                continue
        out.append(tok)
    return out


def detect(text):
    """The language of a headline or article: a code from NAMES, "other" for
    another alphabet, or "en". Unsure means "en", so a story is kept."""
    text = text or ""
    letters = LETTER_RE.findall(text)
    if letters and len(OTHER_SCRIPT_RE.findall(text)) > 0.4 * len(letters):
        return "other"
    words = _small_words(text)
    english = sum(w in ENGLISH for w in words)
    code, hits = max(((c, sum(w in vocab for w in words)) for c, vocab in FUNCTION_WORDS.items()),
                     key=lambda pair: pair[1])
    if "¿" in text or "¡" in text:
        code, hits = "es", hits + 1
    return code if hits >= 2 and hits > 2 * english else "en"


def story_language(story):
    """Judge by the article or summary when there's enough of it, so an English
    review of a book with a Spanish title stays in."""
    body = " ".join((story.get("paragraphs") or [])[:8]) or story.get("summary") or ""
    return detect(body if len(body.split()) >= 20 else story.get("title"))


# --- Translation ------------------------------------------------------------
MYMEMORY = "https://api.mymemory.translated.net/get"
CHUNK_BYTES = 480            # MyMemory takes at most 500 bytes at a time
BODY_CHARS = 3000            # of a translated story; its free daily allowance is about 5,000
GAP = 2.0                    # seconds between requests; it answers 429 when asked faster
RETRY_WAIT = 20
SENTENCE_RE = re.compile(r"(?<=[.!?…”\"])\s+")


def _translate_chunk(text, code):
    params = {"q": text, "langpair": f"{code}|en"}
    time.sleep(GAP)
    resp = requests.get(MYMEMORY, params=params, timeout=20)
    if resp.status_code == 429:
        time.sleep(RETRY_WAIT)
        resp = requests.get(MYMEMORY, params=params, timeout=20)
    if not resp.ok:
        raise RuntimeError(f"MyMemory: {resp.status_code}")  # not the URL, which holds the whole text
    data = resp.json()
    out = ((data.get("responseData") or {}).get("translatedText") or "").strip()
    # Errors and a used-up allowance come back as text with another status.
    if str(data.get("responseStatus")) != "200" or not out or out.upper().startswith("MYMEMORY WARNING"):
        raise RuntimeError(f"MyMemory: {out[:80] or data.get('responseStatus')}")
    return out


def translate(text, code):
    """Translate into English, a few sentences at a time."""
    chunks = [""]
    for sentence in SENTENCE_RE.split(text.strip()):
        if len(sentence.encode()) > CHUNK_BYTES:
            raise RuntimeError("a sentence too long to translate")
        joined = f"{chunks[-1]} {sentence}".strip()
        if len(joined.encode()) <= CHUNK_BYTES:
            chunks[-1] = joined
        else:
            chunks.append(sentence)
    return " ".join(_translate_chunk(c, code) for c in chunks)


def translate_story(story):
    """Put a story's opening paragraphs into English. If that fails the
    headline is printed alone, with the link."""
    code = story["translated"]
    done, used = [], 0
    paras = story.get("paragraphs") or []
    try:
        for para in paras:
            if used + len(para) > BODY_CHARS:
                break
            done.append(translate(para, code))
            used += len(para)
    except Exception as exc:
        log.warning("Translation stopped after %d paragraphs: %s", len(done), exc)
    story["paragraphs"] = done
    story["translated_part"] = len(done) < len(paras)


# --- Big stories ------------------------------------------------------------
BIG_OUTLETS = 3              # English outlets that make a story big
MAX_CHECKS = 6               # headlines looked up per build
MAX_BIG = 2                  # big stories added per build
# The paper's own national outlets, by the names Google News gives them.
OWN_OUTLETS = {"AP News": "AP", "Associated Press": "AP", "The Associated Press": "AP", "NPR": "NPR", "PBS": "PBS News",
               "PBS News": "PBS News", "Reuters": "Reuters", "Politico": "Politico", "The Guardian": "The Guardian",
               "Axios": "Axios"}


def _alike(a, b):
    """Looser than news.same_story: a translated headline never uses quite the same words."""
    shared = a & b
    return len(shared) >= 3 and len(shared) >= 0.4 * min(len(a), len(b))


def _query(title, key_words):
    """The headline's most telling words: names first, then the longest."""
    words = [w for w in TOKEN_RE.findall(title) if key_words(w)]
    words = sorted(dict.fromkeys(words), key=lambda w: (not w[0].isupper(), -len(w)))[:5]
    return " ".join(words) + " when:2d"


def _big_story(story, code, english, cfg, since):
    from . import news  # news uses this module too
    title = translate(story["title"], code)
    words = news._key_words(title)
    if cfg.get("skip_sports", True) and news.is_sports({"title": title}):
        return None
    if any(_alike(words, news._key_words(i["title"])) for i in english):
        return None  # the paper already has it in English
    found = news.fetch_feed({"section": story["section"], "name": "Google News", "kind": "gnews",
                             "url": gnews(_query(title, news._key_words))}, cfg, since)
    found = [i for i in found if _alike(words, news._key_words(i["title"])) and story_language(i) == "en"]
    if len({i["source"] for i in found}) < BIG_OUTLETS:
        return None
    for item in found:
        if item["source"] in OWN_OUTLETS:
            return dict(item, source=OWN_OUTLETS[item["source"]])
    return dict(story, title=title, summary="", translated=code, original_title=story["title"])


def english_only(items, cfg, since):
    """Leave out stories in other languages, then add back the big ones in English."""
    english, foreign = [], []
    for item in items:
        code = story_language(item)
        if code == "en":
            english.append(item)
        else:
            foreign.append((item, code))
    if not foreign:
        return items
    log.info("Left out %d stories in other languages", len(foreign))
    if not cfg.get("translate_big_stories", True):
        return english
    newest = sorted((f for f in foreign if f[1] in NAMES), key=lambda f: f[0].get("published") or "", reverse=True)
    checked, added = set(), 0
    for item, code in newest:
        if len(checked) >= MAX_CHECKS or added >= MAX_BIG:
            break
        if item["title"] in checked:
            continue
        checked.add(item["title"])
        try:
            big = _big_story(item, code, english, cfg, since)
        except Exception as exc:
            log.warning("Couldn't check a %s story: %s", NAMES[code], str(exc)[:160])
            continue
        if big:
            log.info("Big %s story kept in English: %s", NAMES[code], big["title"])
            english.append(big)
            added += 1
    return english


def finish(chosen):
    """After the full text is in: translate what needs it, and drop any story
    whose headline passed for English but whose article isn't."""
    for key, stories in chosen.items():
        keep = []
        for story in stories:
            if story.get("translated"):
                translate_story(story)
            elif story_language(story) != "en":
                log.info("Left out a story whose article isn't in English: %s", story["title"])
                continue
            keep.append(story)
        chosen[key] = keep
