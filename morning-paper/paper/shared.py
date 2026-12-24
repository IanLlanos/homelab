"""The shared crossword: two (or more) readers type the same code in the paper
and fill in one grid together, live.

A code names a room, and it's remembered on each device, so the pair stays
linked from one day's puzzle to the next. Each room keeps one small file per
day in the data volume. Squares are numbered in reading order, white squares
only, and every change gets the next revision number, so all devices agree on
which letter came last."""
import hashlib
import json
import logging
import queue
import re
import secrets
import shutil
import threading
import time
from datetime import date

from . import build
from .settings import data_dir

log = logging.getLogger("paper.shared")

ALPHABET = "BCDFGHJKLMNPQRSTVWXZ"  # no vowels, so no accidental words, and nothing that looks like a digit
CODE_LEN = 4
MAX_ROOMS = 50        # the room unused for longest makes way for a new one
MAX_STREAMS = 24      # open pages per room
SAVE_DELAY = 2.0      # seconds; typing is written to disk in batches
QUIET = 70            # drop a page that hasn't checked in for this long (they do every 25 s)

_lock = threading.RLock()
_games = {}           # (code, day) -> Game


def _dir():
    return data_dir() / "crossword"


def _write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)


def _read(path):
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


# ---- codes ----
def clean_code(text):
    return re.sub(r"[^A-Z]", "", str(text or "").upper())[:12]


def new_room():
    with _lock:
        rooms = _read(_dir() / "rooms.json")
        while len(rooms) >= MAX_ROOMS:
            del rooms[min(rooms, key=rooms.get)]
        code = None
        while code is None or code in rooms:
            code = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LEN))
        rooms[code] = date.today().isoformat()
        _write(_dir() / "rooms.json", rooms)
        return code


def room_exists(code):
    """Also notes the day, so rooms in use are never the ones to go."""
    with _lock:
        rooms = _read(_dir() / "rooms.json")
        if code not in rooms:
            return False
        today = date.today().isoformat()
        if rooms[code] != today:
            rooms[code] = today
            _write(_dir() / "rooms.json", rooms)
        return True


# ---- one room's grid for one day ----
def signature(cw):
    """Tells one day's grid from a reprint with different words."""
    letters = "".join(c["letter"] for row in cw["cells"] for c in row if not c["block"])
    return hashlib.sha256(letters.encode()).hexdigest()[:12], len(letters)


def _puzzle(day):
    """(signature, number of white squares), or None when there's no crossword."""
    issue = _read(build.issues_dir() / day / "issue.json")
    cw = (issue.get("puzzles") or {}).get("crossword")
    return signature(cw) if cw else None


class Game:
    def __init__(self, code, day, puzzle):
        self.path = _dir() / day / (code + ".json")
        self.puzzle, self.count = puzzle
        saved = _read(self.path)
        if saved.get("puzzle") != self.puzzle:  # new, or the day was reprinted with another grid
            saved = {}
        self.rev = saved.get("rev", 0)
        self.cells = {int(i): c for i, c in saved.get("cells", {}).items()}  # i -> [letter, who, rev]
        self.pages = {}  # tab -> {"q", "who", "seen", "at", "dir"}
        self.timer = None

    # All methods below run under _lock.
    def _send(self, event, skip=None):
        for tab, page in list(self.pages.items()):
            if tab == skip:
                continue
            try:
                page["q"].put_nowait(event)
            except queue.Full:
                self.drop(tab, page)

    def drop(self, tab, page):
        if self.pages.get(tab) is page:
            del self.pages[tab]
            try:
                page["q"].put_nowait(None)
            except queue.Full:
                page["closed"] = True
            self._send(self.presence())

    def presence(self):
        return {"type": "here", "pages": [{"tab": t, "who": p["who"], "at": p["at"], "dir": p["dir"]}
                                          for t, p in self.pages.items()]}

    def rows(self, which=None):
        return [[i] + self.cells[i] for i in (self.cells if which is None else which) if i in self.cells]

    def put(self, who, edits, late):
        """Apply [index, letter, revision the page last saw]. An edit made while
        a page was offline doesn't overwrite what someone else did since."""
        changed = []
        for i, letter, base in edits:
            old = self.cells.get(i, ["", "", 0])
            if late and old[2] > base and old[1] != who:
                continue
            if old[0] == letter and old[2]:
                continue
            self.rev += 1
            self.cells[i] = [letter, who, self.rev]
            changed.append(i)
        if changed:
            self._send({"type": "cells", "cells": self.rows(changed)})
            if self.timer is None:
                self.timer = threading.Timer(SAVE_DELAY, self.save)
                self.timer.daemon = True
                self.timer.start()

    def save(self):
        with _lock:
            if self.timer:
                self.timer.cancel()
                self.timer = None
            try:
                _write(self.path, {"puzzle": self.puzzle, "rev": self.rev, "cells": self.cells})
            except OSError:
                log.exception("Could not save the shared crossword")


def _game(code, day):
    """Call under _lock. None when that day has no crossword."""
    game = _games.get((code, day))
    if game is None:
        puzzle = _puzzle(day)
        if not puzzle:
            return None
        _prune()
        game = _games[(code, day)] = Game(code, day, puzzle)
    return game


def _prune():
    """Forget days whose paper is gone, and grids nobody has open."""
    for key, game in list(_games.items()):
        if not game.pages and game.timer is None:
            del _games[key]
    if _dir().is_dir():
        for p in _dir().iterdir():
            # A rebuild swaps the day's folder with its .tmp, so look for both.
            if p.is_dir() and not any((build.issues_dir() / n).exists() for n in (p.name + ".tmp", p.name)):
                shutil.rmtree(p, ignore_errors=True)


def reprinted(day):
    """After a rebuild: reload the grid if that day's puzzle is a different one."""
    with _lock:
        for (code, d), game in list(_games.items()):
            puzzle = _puzzle(day) if d == day else None
            if puzzle and puzzle[0] != game.puzzle:
                if game.timer:
                    game.timer.cancel()
                for tab, page in list(game.pages.items()):
                    game.drop(tab, page)
                del _games[(code, d)]


def flush():
    with _lock:
        for game in _games.values():
            if game.timer:
                game.save()


# ---- what the server calls ----
def _name(value):
    value = str(value or "")
    if not re.fullmatch(r"[A-Za-z0-9]{4,32}", value):
        raise ValueError("bad device id")
    return value


def _spot(game, body, page):
    at = body.get("at")
    at = at if type(at) is int and 0 <= at < game.count else None
    way = "down" if body.get("dir") == "down" else "across"
    changed = (page["at"], page["dir"]) != (at, way)
    page["at"], page["dir"] = at, way
    return changed


def update(code, day, body):
    """A page's edits and where its cursor is. Returns the squares it sent as
    they now stand, or None when there's no such puzzle."""
    who, tab = _name(body.get("who")), _name(body.get("tab"))
    raw = body.get("cells") or []
    if not isinstance(raw, list):
        raise ValueError("cells must be a list")
    with _lock:
        game = _game(code, day)
        if game is None:
            return None
        edits = []
        for item in raw:
            if not (isinstance(item, list) and len(item) == 3):
                raise ValueError("bad square")
            i, letter, base = item
            if type(i) is not int or not 0 <= i < game.count or type(base) is not int:
                raise ValueError("bad square")
            if not isinstance(letter, str) or not re.fullmatch(r"[A-Z]?", letter):
                raise ValueError("bad letter")
            edits.append((i, letter, base))
        game.put(who, edits, bool(body.get("late")))
        page = game.pages.get(tab)
        if page:
            page["seen"] = time.monotonic()
            if _spot(game, body, page):
                game._send(game.presence(), skip=tab)
        return {"cells": game.rows([e[0] for e in edits]), "open": page is not None}


def listen(code, day, who, tab, beat=15):
    """Events for one open page: the whole grid first, then changes as they
    happen, and a "beat" when there's nothing to say, so both ends notice a dead line.
    Raises LookupError when there's no such puzzle, OverflowError when full."""
    who, tab = _name(who), _name(tab)
    page = {"q": queue.Queue(maxsize=500), "who": who, "seen": time.monotonic(), "at": None, "dir": "across"}
    with _lock:
        game = _game(code, day)
        if game is None:
            raise LookupError("no crossword that day")
        if tab in game.pages:
            game.drop(tab, game.pages[tab])
        if len(game.pages) >= MAX_STREAMS:
            raise OverflowError("too many open pages")
        page["q"].put({"type": "grid", "puzzle": game.puzzle, "cells": game.rows()})
        game.pages[tab] = page
        game._send(game.presence())
    events = _events(game, tab, page, beat)
    next(events)  # from here on, closing it always signs the page off
    return events


def _events(game, tab, page, beat):
    try:
        yield None
        while not page.get("closed"):
            try:
                event = page["q"].get(timeout=beat)
                if event is None:
                    return
                yield event
            except queue.Empty:
                if time.monotonic() - page["seen"] > QUIET:
                    return
                yield {"type": "beat"}
    finally:
        with _lock:
            game.drop(tab, page)
