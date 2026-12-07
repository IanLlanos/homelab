"""Sign-in for the paper when it's reached from outside the house.

Caddy marks those requests with an "X-Paper-Remote: 1" header (it overwrites
whatever the visitor sent). They need a sign-in cookie; requests straight to
the LAN port don't. Signing in once sets a long-lived cookie, so each device
is remembered. The password is stored as a salted PBKDF2 hash in the data
volume, never in plain text; setting a new one signs every device out."""
import hashlib
import hmac
import json
import secrets
import threading
import time

from .settings import data_dir

COOKIE = "paper_session"
MAX_AGE = 400 * 24 * 3600   # browsers cap cookies at 400 days
REFRESH_AFTER = 7 * 24 * 3600  # re-issue the cookie on a visit after a week, so it never runs out
ITERATIONS = 310_000
FAIL_LIMIT = 10             # wrong passwords per address ...
FAIL_WINDOW = 15 * 60       # ... in this many seconds before it stops answering

_fails = {}
_lock = threading.Lock()


def _path():
    return data_dir() / "auth.json"


def _load():
    try:
        return json.loads(_path().read_text(encoding="utf-8"))
    except Exception:
        return {}


def configured():
    return bool(_load().get("hash"))


def set_password(password):
    if len(password) < 8:
        raise ValueError("Use at least 8 characters.")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
    data = {"hash": digest.hex(), "salt": salt.hex(), "iterations": ITERATIONS,
            "secret": secrets.token_hex(32)}  # a new secret signs every device out
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    tmp.replace(path)


def check_password(password):
    data = _load()
    if not data.get("hash"):
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(data["salt"]),
                                 int(data.get("iterations", ITERATIONS)))
    return hmac.compare_digest(digest.hex(), data["hash"])


def _sign(secret, issued):
    return hmac.new(bytes.fromhex(secret), str(issued).encode(), hashlib.sha256).hexdigest()


def new_session(now=None):
    """The cookie value for a fresh sign-in."""
    issued = int(now or time.time())
    return f"{issued}.{_sign(_load()['secret'], issued)}"


def session_age(value, now=None):
    """Seconds since the cookie was issued, or None if it isn't valid."""
    data = _load()
    if not value or not data.get("secret") or "." not in value:
        return None
    issued, sig = value.split(".", 1)
    if not issued.isdigit() or not hmac.compare_digest(sig, _sign(data["secret"], issued)):
        return None
    age = int(now or time.time()) - int(issued)
    return age if 0 <= age <= MAX_AGE else None


def cookie_header(value, secure=True):
    parts = [f"{COOKIE}={value}", "Path=/", "HttpOnly", "SameSite=Lax"]
    parts.append(f"Max-Age={MAX_AGE if value else 0}")
    if secure:
        parts.append("Secure")
    return "; ".join(parts)


def throttled(addr, now=None):
    now = now or time.time()
    with _lock:
        recent = [t for t in _fails.get(addr, []) if now - t < FAIL_WINDOW]
        _fails[addr] = recent
        return len(recent) >= FAIL_LIMIT


def note_failure(addr, now=None):
    with _lock:
        _fails.setdefault(addr, []).append(now or time.time())
