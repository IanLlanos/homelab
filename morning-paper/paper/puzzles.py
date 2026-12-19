"""The daily puzzles: a full-size crossword (see crossword.py; the 5x5 mini
from our own word list is the fallback), and trivia questions (Open Trivia
Database, with a small built-in fallback)."""
import html
import json
import logging
import random
import time
from pathlib import Path

import requests

from . import crossword as full

log = logging.getLogger(__name__)
DATA = Path(__file__).parent / "puzzle_data"

# Black squares are "#". These shapes fill reliably from our word list
# (dense corner-only shapes need a far bigger dictionary).
PATTERNS = [
    ["##...", "#....", ".....", "....#", "...##"],
    ["...##", "....#", ".....", "#....", "##..."],
]


def load_words(path=DATA / "crossword_words.txt"):
    words = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "|" not in line:
            continue
        word, clue = line.split("|", 1)
        word = word.strip().upper()
        if word.isalpha():
            words[word] = clue.strip()
    return words


def _slots(pattern):
    """Across and down runs of 3+ white squares: (direction, row, col, length)."""
    n = len(pattern)
    slots = []
    for r in range(n):
        c = 0
        while c < n:
            if pattern[r][c] == "#":
                c += 1
                continue
            start = c
            while c < n and pattern[r][c] != "#":
                c += 1
            if c - start >= 2:
                slots.append(("across", r, start, c - start))
    for c in range(n):
        r = 0
        while r < n:
            if pattern[r][c] == "#":
                r += 1
                continue
            start = r
            while r < n and pattern[r][c] != "#":
                r += 1
            if r - start >= 2:
                slots.append(("down", start, c, r - start))
    return slots


def _cells(slot):
    d, r, c, length = slot
    return [(r, c + i) if d == "across" else (r + i, c) for i in range(length)]


def _fill(pattern, words, rng, deadline):
    by_len = {}
    for w in words:
        by_len.setdefault(len(w), []).append(w)
    slots = _slots(pattern)
    if any(s[3] not in by_len or s[3] < 3 for s in slots):
        return None
    grid = {}
    used = set()
    assignment = {}

    def candidates(slot):
        cells = _cells(slot)
        fixed = [(i, grid[cell]) for i, cell in enumerate(cells) if cell in grid]
        return [w for w in by_len[slot[3]] if w not in used and all(w[i] == ch for i, ch in fixed)]

    def solve():
        if time.monotonic() > deadline:
            raise TimeoutError
        open_slots = [s for s in slots if s not in assignment]
        if not open_slots:
            return True
        best, best_c = None, None
        for s in open_slots:
            cands = candidates(s)
            if not cands:
                return False
            if best_c is None or len(cands) < len(best_c):
                best, best_c = s, cands
        rng.shuffle(best_c)
        for w in best_c[:60]:
            placed = []
            for cell, ch in zip(_cells(best), w):
                if cell not in grid:
                    grid[cell] = ch
                    placed.append(cell)
            assignment[best] = w
            used.add(w)
            if solve():
                return True
            used.discard(w)
            del assignment[best]
            for cell in placed:
                del grid[cell]
        return False

    try:
        if not solve():
            return None
    except TimeoutError:
        return None
    return assignment


FULL_SIZE = 15
FULL_BUDGET = 150.0  # seconds; a fresh grid is drawn every few seconds until one fills


def daily_crossword(seed, size=None, budget=None):
    """Today's full-size crossword, a 13x13 if the 15x15 won't fill in time,
    and the mini as the last resort."""
    size, budget = size or FULL_SIZE, budget or FULL_BUDGET
    try:
        words = full.load_words()
        index = full.Index(words)
        for n, secs in ((size, budget), (13, budget / 3)):
            if n > size:
                continue
            got = full.build(seed, n, secs, words=words, index=index)
            if got:
                pattern, assignment = got
                return _number(pattern, assignment, {w: c for w, (_s, c) in words.items()})
    except Exception:
        log.exception("Full-size crossword failed")
    return crossword(seed)


def crossword(seed, words=None, budget=6.0):
    """A filled, numbered mini crossword. Same seed, same puzzle."""
    words = words or load_words()
    rng = random.Random(seed)
    order = list(PATTERNS)
    rng.shuffle(order)
    deadline = time.monotonic() + budget
    for pattern in order:
        result = _fill(pattern, words, rng, min(deadline, time.monotonic() + budget / 2))
        if result:
            return _number(pattern, result, words)
    raise RuntimeError("could not fill a crossword")


def _number(pattern, assignment, words):
    n = len(pattern)
    starts = {}
    for (d, r, c, _length) in assignment:
        starts.setdefault((r, c), set()).add(d)
    numbers = {}
    k = 0
    for r in range(n):
        for c in range(n):
            if (r, c) in starts:
                k += 1
                numbers[(r, c)] = k
    letters = [["" if pattern[r][c] == "#" else None for c in range(n)] for r in range(n)]
    clues = {"across": [], "down": []}
    for slot, word in sorted(assignment.items(), key=lambda kv: numbers[(kv[0][1], kv[0][2])]):
        d, r, c, _length = slot
        for (rr, cc), ch in zip(_cells(slot), word):
            letters[rr][cc] = ch
        clues[d].append({"num": numbers[(r, c)], "clue": words[word], "answer": word,
                         "row": r, "col": c, "len": len(word)})
    cells = [[{"block": letters[r][c] == "", "letter": letters[r][c] or "",
               "num": numbers.get((r, c))} for c in range(n)] for r in range(n)]
    return {"size": n, "cells": cells, "across": clues["across"], "down": clues["down"]}


# ---- trivia ----
OTDB = "https://opentdb.com/api.php"


def _fallback_trivia(rng, count, skip=()):
    bank = json.loads((DATA / "trivia_fallback.json").read_text(encoding="utf-8"))
    rng.shuffle(bank)
    picked = [dict(q, source="The Morning Ledger") for q in bank if q["question"] not in skip]
    return picked[:count]


# Every Open Trivia DB category (9 General Knowledge ... 32 Cartoons & Animations).
CATEGORIES = list(range(9, 33))
DIFFICULTIES = ["medium", "hard"]
PAUSE = 5.5  # seconds between requests; the site allows one every 5


def _tidy_category(name):
    name = html.unescape(name or "")
    for prefix in ("Entertainment: ", "Science: "):
        if name.startswith(prefix):
            name = name[len(prefix):]
    return name.replace("General Knowledge", "General")


def trivia(seed, cfg, count=2):
    """`count` multiple-choice questions from Open Trivia Database (CC BY-SA 4.0).
    Each one draws its own random category (no repeats) and a medium or hard
    difficulty, seeded by the date. Small categories can run out of a difficulty,
    so it tries a couple of extra categories (the site allows one request every
    5 seconds) and fills any gap from the built-in bank."""
    rng = random.Random(seed)
    cats = rng.sample(CATEGORIES, len(CATEGORIES))
    out, last = [], "no answer"
    for attempt in range(count + 2):
        if len(out) == count:
            break
        level = rng.choice(DIFFICULTIES)
        if attempt:
            time.sleep(PAUSE)
        try:
            resp = requests.get(OTDB, params={"amount": 1, "type": "multiple", "category": cats[attempt],
                                              "difficulty": level},
                                headers={"User-Agent": cfg["user_agent"]}, timeout=15)
            resp.raise_for_status()
            data = resp.json()
            if data.get("response_code") != 0 or not data.get("results"):
                last = "category %s/%s: code %s" % (cats[attempt], level, data.get("response_code"))
                continue
            item = data["results"][0]
            answer = html.unescape(item["correct_answer"])
            choices = [html.unescape(x) for x in item["incorrect_answers"]] + [answer]
            rng.shuffle(choices)
            out.append({"question": html.unescape(item["question"]), "choices": choices, "answer": answer,
                        "category": _tidy_category(item.get("category")),
                        "difficulty": (item.get("difficulty") or level).title(),
                        "source": "Open Trivia Database"})
        except Exception as exc:
            last = str(exc)
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status != 429:  # only a rate limit is worth another try
                break
    if len(out) < count:
        log.warning("Trivia service short (%s); using the built-in bank", last)
        out += _fallback_trivia(rng, count - len(out), {q["question"] for q in out})
    return out


def questions(pz):
    """The trivia list, also for issues saved when there was a single question."""
    tv = (pz or {}).get("trivia") or []
    return [tv] if isinstance(tv, dict) else list(tv)


def make(day, cfg):
    seed = "ledger-" + day.isoformat()
    out = {}
    try:
        out["crossword"] = daily_crossword(seed)
    except Exception as exc:
        log.warning("No crossword today: %s", exc)
    out["trivia"] = trivia(seed, cfg)
    return out
