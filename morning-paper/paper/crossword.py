"""The full-size daily crossword: a symmetric grid (like a newspaper's 15x15),
filled from about 35,000 clued words in puzzle_data/crossword_full.txt.

The grid is drawn at random with 180-degree symmetry, every word three letters
or longer and all white squares connected. The fill is a constraint search on
bit sets (one bit per word): each slot keeps the set of words that still fit,
and placing a word narrows every crossing slot in turn. A grid that doesn't
fill in a few seconds is dropped for a fresh one.
"""
import logging
import random
import time
from pathlib import Path

log = logging.getLogger(__name__)
WORDS = Path(__file__).parent / "puzzle_data" / "crossword_full.txt"


def load_words(path=WORDS):
    """{WORD: (score, clue)} from WORD|score|Clue lines."""
    words = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        word, score, clue = line.split("|", 2)
        words[word] = (float(score), clue)
    return words


# ---- grids ----
def _runs(line):
    out, start = [], None
    for i, block in enumerate(list(line) + [True]):
        if not block and start is None:
            start = i
        elif block and start is not None:
            out.append((start, i - start))
            start = None
    return out


def _cols(g):
    return [[row[c] for row in g] for c in range(len(g))]


def _connected(g):
    n = len(g)
    whites = [(r, c) for r in range(n) for c in range(n) if not g[r][c]]
    if not whites:
        return False
    seen, stack = {whites[0]}, [whites[0]]
    while stack:
        r, c = stack.pop()
        for rr, cc in ((r + 1, c), (r - 1, c), (r, c + 1), (r, c - 1)):
            if 0 <= rr < n and 0 <= cc < n and not g[rr][cc] and (rr, cc) not in seen:
                seen.add((rr, cc))
                stack.append((rr, cc))
    return len(seen) == len(whites)


def make_grid(n, rng, blocks, max_run, tries=500):
    """A pattern as a list of strings, "#" for black squares, or None."""
    for _ in range(tries):
        g = [[False] * n for _ in range(n)]
        target, count = rng.randint(*blocks), 0
        for _guard in range(3000):
            if count >= target:
                break
            r, c = rng.randrange(n), rng.randrange(n)
            rr, cc = n - 1 - r, n - 1 - c
            if g[r][c]:
                continue
            g[r][c] = g[rr][cc] = True
            lines = [g[r], g[rr], [x[c] for x in g], [x[cc] for x in g]]
            if any(length < 3 for line in lines for _s, length in _runs(line)):
                g[r][c] = g[rr][cc] = False
                continue
            count += 1 if (r, c) == (rr, cc) else 2
        lengths = [length for line in g + _cols(g) for _s, length in _runs(line)]
        if lengths and min(lengths) >= 3 and max(lengths) <= max_run and _connected(g):
            return ["".join("#" if b else "." for b in row) for row in g]
    return None


def slots(pattern):
    """(direction, row, col, length) for every across and down word."""
    g = [[ch == "#" for ch in row] for row in pattern]
    out = [("across", r, s, length) for r, row in enumerate(g) for s, length in _runs(row)]
    out += [("down", s, c, length) for c, col in enumerate(_cols(g)) for s, length in _runs(col)]
    return out


def cells(slot):
    d, r, c, length = slot
    return [(r, c + i) if d == "across" else (r + i, c) for i in range(length)]


# ---- fill ----
def _root(word):
    for end in ("ING", "IES", "ED", "ES", "S", "D"):
        if word.endswith(end) and len(word) - len(end) >= 3:
            return word[: -len(end)]
    return word


class Index:
    """Per word length: words best-first, and for each position and letter a
    bit mask of the words with that letter there."""

    def __init__(self, words):
        by_len = {}
        for w, (score, _clue) in words.items():
            by_len.setdefault(len(w), []).append((score, w))
        self.words, self.full, self.pos, self.roots = {}, {}, {}, {}
        for length, lst in by_len.items():
            lst.sort(key=lambda x: (-x[0], x[1]))
            ws = [w for _s, w in lst]
            self.words[length] = ws
            self.full[length] = (1 << len(ws)) - 1
            masks = [dict() for _ in range(length)]
            roots = {}
            for i, w in enumerate(ws):
                bit = 1 << i
                for p, ch in enumerate(w):
                    masks[p][ch] = masks[p].get(ch, 0) | bit
                r = _root(w)
                roots[r] = roots.get(r, 0) | bit
            self.pos[length] = masks
            self.roots[length] = roots


def fill(pattern, index, rng, deadline, top=40, branch=8):
    """{slot: WORD} or None if the grid can't be filled before the deadline."""
    sl = slots(pattern)
    if any(s[3] not in index.words for s in sl):
        return None
    n = len(sl)
    lengths = [s[3] for s in sl]
    pm = [index.pos[length] for length in lengths]
    at = {}
    for i, s in enumerate(sl):
        for p, cell in enumerate(cells(s)):
            at.setdefault(cell, []).append((i, p))
    cross = [[] for _ in range(n)]  # cross[i] = [(my position, other slot, its position)]
    for pair in at.values():
        if len(pair) == 2:
            (i, p), (j, q) = pair
            cross[i].append((p, j, q))
            cross[j].append((q, i, p))

    def narrow(dom, queue):
        """Shrink crossing slots until nothing changes; False if one runs dry."""
        while queue:
            i = queue.pop()
            d = dom[i]
            single = d & (d - 1) == 0
            for p, j, q in cross[i]:
                if single:
                    allow = pm[j][q].get(index.words[lengths[i]][d.bit_length() - 1][p], 0)
                else:
                    allow = 0
                    for ch, m in pm[i][p].items():
                        if d & m:
                            allow |= pm[j][q].get(ch, 0)
                nd = dom[j] & allow
                if nd != dom[j]:
                    if not nd:
                        return False
                    dom[j] = nd
                    queue.append(j)
        return True

    def solve(dom, done):
        if time.monotonic() > deadline:
            raise TimeoutError
        best, fewest = None, None
        for i in range(n):
            if i not in done:
                c = dom[i].bit_count()
                if fewest is None or c < fewest:
                    best, fewest = i, c
        if best is None:
            return dom
        words = index.words[lengths[best]]
        m, cands = dom[best], []
        while m and len(cands) < top:
            low = m & -m
            cands.append(low.bit_length() - 1)
            m ^= low

        def room(wi):  # fewest words left in any crossing slot (more is better)
            w = words[wi]
            return min([(dom[j] & pm[j][q].get(w[p], 0)).bit_count()
                        for p, j, q in cross[best] if j not in done] or [50])

        ranked = sorted(((min(room(wi), 50) * (0.7 + 0.6 * rng.random()), wi) for wi in cands), reverse=True)
        for score, wi in ranked[:branch]:
            if score <= 0:
                break
            nd = list(dom)
            nd[best] = 1 << wi
            ok, touched = True, [best]
            for j in range(n):  # one use per word, and not BITE beside BITES
                if j == best or j in done:
                    continue
                ban = index.roots[lengths[j]].get(_root(words[wi]), 0)
                if nd[j] & ban:
                    nd[j] &= ~ban
                    if not nd[j]:
                        ok = False
                        break
                    touched.append(j)
            if ok and narrow(nd, touched):
                res = solve(nd, done | {best})
                if res:
                    return res
        return None

    dom = [index.full[length] for length in lengths]
    try:
        if not narrow(dom, list(range(n))):
            return None
        res = solve(dom, frozenset())
    except TimeoutError:
        return None
    if not res:
        return None
    return {sl[i]: index.words[lengths[i]][res[i].bit_length() - 1] for i in range(n)}


# Grid shapes by size: (black squares, longest word). Denser grids with more
# short words fill far more reliably from this word list.
SHAPES = {15: ((42, 48), 8), 13: ((30, 36), 8), 11: ((20, 26), 7)}


def build(seed, size=15, budget=150.0, per_grid=3.0, words=None, index=None):
    """(pattern, {slot: WORD}) or None. Tries fresh grids until the budget runs out."""
    words = words or load_words()
    index = index or Index(words)
    rng = random.Random(seed)
    blocks, max_run = SHAPES[size]
    stop = time.monotonic() + budget
    grids = 0
    while time.monotonic() < stop:
        pattern = make_grid(size, rng, blocks, max_run)
        if not pattern:
            continue
        grids += 1
        res = fill(pattern, index, rng, min(stop, time.monotonic() + per_grid))
        if res:
            log.info("Crossword %dx%d filled on grid %d", size, size, grids)
            return pattern, res
    log.warning("No %dx%d crossword after %d grids", size, size, grids)
    return None

