"""Build word|clue lines for the full-size crossword (run offline, not in the container).

Run (outside the container, with nltk + its wordnet data, inflect and wordfreq):
  python tools/make_crossword_words.py core.txt paper/puzzle_data/crossword_words.txt paper/puzzle_data/crossword_full.txt
where core.txt is raw/core.txt from https://github.com/nzfeng/crossword-dataset.

Entries: the MsFit crossword dataset (curated American crossword fill) plus common
WordNet words of 3-5 letters. Clues: WordNet definitions (full phrases), or a
fill-in-the-blank from a WordNet example sentence. Hand-written clues win.
"""
import collections
import re
import sys
import zlib

import inflect
from nltk.corpus import wordnet as wn
from wordfreq import zipf_frequency

P = inflect.engine()
core_path, hand_path, out_path = sys.argv[1:4]

hand = {}
for line in open(hand_path, encoding="utf-8"):
    line = line.strip()
    if line and not line.startswith("#") and "|" in line:
        w, c = line.split("|", 1)
        hand[w.strip().upper()] = c.strip()

BAD = set("""sex sexy sexual nude naked kill killer murder rape drug drugs bomb gun guns
corpse dead death die died dies dying suicide nazi slave slavery cocaine heroin beer booze
""".split())

STOP = {"of", "that", "which", "who", "whose", "in", "for", "with", "used", "from", "to", "by",
        "on", "at", "as", "having", "where", "when", "especially", "than", "into", "about", "usually", "esp",
        "made", "consisting", "containing", "being", "is", "are", "like"}


def tidy(gloss):
    g = gloss.split(";")[0]
    g = re.sub(r"\s*\([^)]*\)", "", g).strip()
    g = re.sub(r"\s+", " ", g).strip(" ,:")
    g = re.sub(r"^(a|an|the|to) ", "", g, flags=re.I)
    return g


def stems(word):
    out = set()
    for part in re.split(r"[_ \-]", word.lower()):
        if len(part) >= 3:
            out.add(part[: max(4, len(part) - 2)] if len(part) > 4 else part)
    return out


def leaks(clue, word):
    low = clue.lower()
    for s in stems(word):
        if re.search(r"\b" + re.escape(s), low):
            return True
    return False


def plural_gloss(g):
    words = g.split(" ")
    head = len(words) - 1
    for i, w in enumerate(words):
        if i and (w.lower() in STOP or w.endswith(",") or (re.fullmatch(r"[a-z]+(ing|ed)", w) and i + 1 < len(words) and words[i + 1] in STOP)):
            head = i - 1
            while head > 0 and not wn.synsets(words[head].rstrip(","), wn.NOUN):
                head -= 1
            break
        if w.endswith(","):
            head = i
            break
    w = words[head].rstrip(",")
    if not w.isalpha() or (len(w) > 3 and P.singular_noun(w)) or words[0].lower().endswith("ing") or " ".join(words[:2]).lower() in ("act of", "the act"):
        return None
    special = {"someone": "people", "person": "people", "something": "things", "one": "ones"}
    words[head] = special.get(w.lower(), P.plural_noun(w)) + (words[head][len(w):])
    if head + 2 < len(words) and words[head + 1] in ("who", "that", "which"):
        v = words[head + 2]
        base = wn.morphy(v, wn.VERB)
        if base and v.endswith("s"):
            words[head + 2] = base
    return " ".join(words)


EXC = {}
for line in open(wn.root.join("verb.exc").path if hasattr(wn.root.join("verb.exc"), "path") else wn.root.join("verb.exc")):
    a, b = line.split()[:2]
    EXC.setdefault(b, []).append(a)


def verb_form(base, kind):
    if kind == "s":
        if base == "be":
            return "is"
        if base == "have":
            return "has"
        return P.plural_noun(base) if not base.endswith("y") or base[-2:-1] in "aeiou" else base[:-1] + "ies"
    if kind == "ing":
        for f in EXC.get(base, []):
            if f.endswith("ing"):
                return f
        if base.endswith("ie"):
            return base[:-2] + "ying"
        if base.endswith("e") and not base.endswith("ee"):
            return base[:-1] + "ing"
        return base + "ing"
    # past
    for f in EXC.get(base, []):
        if not f.endswith("ing") and not f.endswith("s"):
            return f
    if base.endswith("e"):
        return base + "d"
    if base.endswith("y") and base[-2:-1] not in "aeiou":
        return base[:-1] + "ied"
    return base + "ed"


def verb_gloss(g, kind):
    g = re.sub(r"^to ", "", g, flags=re.I)
    parts = g.split(" ")
    if not parts[0].isalpha():
        return None
    parts[0] = verb_form(parts[0].lower(), kind)
    for i in (1, 2):
        if i + 1 < len(parts) and parts[i] == "or" and parts[i + 1].isalpha() and wn.morphy(parts[i + 1], wn.VERB) == parts[i + 1]:
            parts[i + 1] = verb_form(parts[i + 1], kind)
            break
    # "give up or abandon": inflect the verb after "or" too
    return " ".join(parts)


def best_synset(lemma, pos=None):
    best, score = None, -1
    for i, s in enumerate(wn.synsets(lemma, pos=pos)):
        if lemma.lower() not in [l.name().lower() for l in s.lemmas()]:
            continue
        cnt = sum(l.count() for l in s.lemmas() if l.name().lower() == lemma.lower())
        sc = cnt * 10 - i
        if best is None or sc > score:
            best, score = s, sc
    return best


def blank_from_examples(s, entry):
    phrase = entry.replace("_", " ")
    for ex in s.examples():
        m = re.search(r"\b" + re.escape(phrase) + r"\b", ex, flags=re.I)
        if m and len(ex) <= 70 and not re.search(r"\s[A-Z][a-z]", ex[1:]) and not re.match(r"[A-Z][a-z]+ (?!(is|was|are|the)\b)[a-z]", ex) or (m and len(ex) <= 70 and re.match(r"(He|She|They|We|I|It|The|This|A|An|His|Her|Our|You|Their)\b", ex) and not re.search(r"\s[A-Z][a-z]", ex[1:])):
            text = ex[: m.start()] + "___" + ex[m.end():]
            if not leaks(text, entry):
                return text[0].upper() + text[1:].rstrip(".") if text[0] != "_" else text.rstrip(".")
    return None


def clue_for(entry):
    """entry is lower case with underscores. Returns (clue, kind) or None."""
    choices = []
    s = best_synset(entry)
    if s is not None:
        g = tidy(s.definition())
        choices.append(g)
        ex = blank_from_examples(s, entry)
        if ex:  # about a third of the clues are fill-in-the-blanks
            choices.insert(0 if zlib.crc32(entry.encode()) % 3 == 0 else 1, "\x00" + ex)
        # second sense as a backup when the first leaks the answer
        for s2 in wn.synsets(entry)[:4]:
            if s2 != s and entry in [l.name().lower() for l in s2.lemmas()]:
                choices.append(tidy(s2.definition()))
    else:
        for pos in (wn.NOUN, wn.VERB):
            base = wn.morphy(entry, pos)
            if not base or base == entry:
                continue
            s = best_synset(base, pos)
            if s is None:
                continue
            g = tidy(s.definition())
            for s2 in wn.synsets(base, pos)[:3]:
                ex = blank_from_examples(s2, entry)
                if ex:
                    choices.append("\x00" + ex)
                    break
            if pos == wn.NOUN:
                g = plural_gloss(g)
            else:
                if entry.endswith("ing"):
                    kind = "ing"
                elif entry.endswith("s") and not entry.endswith("ss"):
                    kind = "s"
                else:
                    kind = "ed"
                g = verb_gloss(g, kind)
            if g:
                choices.append(g)
                break
    fallback = None
    for c in choices:
        blank = c.startswith("\x00")
        c = c.lstrip("\x00")
        if not c or len(c) > 75 or len(c) < 4:
            continue
        if leaks(c, entry):
            continue
        if " " not in c:  # one-word hints only when there's nothing better
            fallback = fallback or (c[0].upper() + c[1:], blank)
            continue
        return c[0].upper() + c[1:], blank
    return fallback


def norm(entry):
    return re.sub(r"[^A-Za-z]", "", entry).upper()


entries = {}
for line in open(core_path, encoding="utf-8"):
    e = line.strip()
    if not e or not re.fullmatch(r"[A-Za-z_' \-]+", e) or e[0].isupper() and len(e) <= 4:
        continue  # skip abbreviations like ABC
    entries.setdefault(norm(e), e.lower().replace(" ", "_").replace("-", "_").replace("'", ""))

# Common words straight from WordNet (no names or places), with their common
# plurals and verb forms.
def common(word, floor):
    return zipf_frequency(word.replace("_", " "), "en") >= floor


for lemma in set(wn.all_lemma_names()):
    if not re.fullmatch(r"[a-z]{3,20}", lemma) or not common(lemma, 2.8):
        continue
    syns = wn.synsets(lemma)
    if all(s.instance_hypernyms() for s in syns):
        continue
    if not any(l.name() == lemma for s in syns for l in s.lemmas()):
        continue  # only capitalized uses (names)
    if re.fullmatch(r"[ivxlcdm]+", lemma) or any(
            l.name().lower().startswith(lemma) and len(l.name()) > len(lemma) + 1
            for s in syns for l in s.lemmas()):
        continue  # roman numerals and shortenings (dec, min, cul)
    if len(lemma) <= 4 and any(re.search(r"unit of money|cardinal number|letter of the|unit of", s.definition()) for s in syns[:1]):
        continue
    entries.setdefault(norm(lemma), lemma)
    if "_" in lemma or not common(lemma, 3.2):
        continue
    forms = []
    if wn.synsets(lemma, wn.NOUN):
        forms.append(P.plural_noun(lemma))
    if wn.synsets(lemma, wn.VERB):
        forms += [verb_form(lemma, k) for k in ("s", "ed", "ing")]
    for f in forms:
        if f and f.isalpha() and common(f, 2.6):
            entries.setdefault(norm(f), f)

out = []
stats = collections.Counter()
blanks_used = 0
for key, e in sorted(entries.items()):
    if len(key) < 3 or len(key) > 15 or any(p in BAD for p in e.split("_")):
        continue
    freq = zipf_frequency(e.replace("_", " "), "en")
    res = clue_for(e)
    if key in hand and (" " in hand[key] or not res or " " not in res[0]):
        out.append((key, hand[key], freq, e))
        stats["hand"] += 1
        continue
    if not res:
        stats["noclue"] += 1
        continue
    clue, blank = res
    nwords = e.count("_") + 1
    if nwords > 1:
        clue += f" ({nwords} words)"
    out.append((key, clue, freq, e))
    stats["blank" if blank else "def"] += 1

for key in hand:
    if key not in entries and 3 <= len(key) <= 15:
        out.append((key, hand[key], zipf_frequency(key.lower(), "en"), key.lower()))
        stats["hand-only"] += 1

with open(out_path, "w", encoding="utf-8") as f:
    f.write("# Full-size crossword words: WORD|score|Clue\n")
    f.write("# Entries: MsFit crossword dataset by Nicole Feng (GPL-3.0, github.com/nzfeng/crossword-dataset)\n")
    f.write("# and WordNet 3.0 (Princeton University, WordNet license). Clues from WordNet definitions\n")
    f.write("# and examples, plus the Ledger's own hand-written clues. Built by tools/make_crossword_words.py.\n")
    for key, clue, freq, e in sorted(out):
        f.write(f"{key}|{round(freq, 1)}|{clue}\n")
print(stats, len(out), file=sys.stderr)
