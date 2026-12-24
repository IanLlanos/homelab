"""Small web server: the paper, story pages, EPUB, archive, health, and the
location endpoint for the iPhone Shortcut."""
import hmac
import json
import logging
import mimetypes
import re
import signal
import threading
import time
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

from . import auth, build, location, render, scheduler, shared
from .settings import PACKAGE_DIR, data_dir

log = logging.getLogger("paper.server")

ISSUE_RE = re.compile(r"^/issue/(\d{4}-\d{2}-\d{2})/(index\.html|story-\d{1,3}\.html|paper\.epub)?$")
STATIC_RE = re.compile(r"^/static/([a-z0-9][a-z0-9._-]*(?:/[a-z0-9][a-z0-9._-]*)?)$")
GRID_RE = re.compile(r"^/api/crossword/([A-Z]{4,12})/(\d{4}-\d{2}-\d{2})(/stream)?$")
MAX_BODY = 4096
TOKEN_RE = re.compile(r"([?&])token=[^&\s]*")
# Reachable without signing in, from anywhere.
OPEN_PATHS = ("/login", "/logout", "/health", "/favicon.ico")


class Handler(BaseHTTPRequestHandler):
    cfg = None
    server_version = "morning-paper"

    def log_message(self, fmt, *args):
        log.info("%s %s", self.address_string(), TOKEN_RE.sub(r"\1token=***", fmt % args))

    # ---- helpers ----
    def _send(self, code, body, ctype="text/html; charset=utf-8", cache="no-cache", extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        for cookie in getattr(self, "_cookies", []):
            self.send_header("Set-Cookie", cookie)
        if self._remote():
            self.send_header("Vary", "Cookie")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj), "application/json")

    def _file(self, path, cache="no-cache"):
        if not path.is_file():
            return self._send(404, "Not found", "text/plain")
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if ctype.startswith("text/"):
            ctype += "; charset=utf-8"
        extra = {}
        if path.suffix == ".epub":
            extra["Content-Disposition"] = f'attachment; filename="{path.parent.name}-paper.epub"'
        self._send(200, path.read_bytes(), ctype, cache, extra)

    # ---- sign-in for requests from outside (see auth.py) ----
    def _remote(self):
        return self.headers.get("X-Paper-Remote", "") == "1"

    def _client(self):
        if self._remote():
            fwd = self.headers.get("X-Forwarded-For", "")
            if fwd:
                return fwd.split(",")[0].strip()
        return self.client_address[0]

    def _session(self):
        try:
            jar = SimpleCookie(self.headers.get("Cookie", ""))
        except CookieError:
            return None
        morsel = jar.get(auth.COOKIE)
        return morsel.value if morsel else None

    def _redirect(self, where):
        self._send(303, "", "text/plain", extra={"Location": where})

    def _signed_in(self, url):
        """True when the request may go on. Otherwise it has been answered
        (sent to the sign-in page)."""
        self._cookies = []
        if not self._remote() or url.path in OPEN_PATHS or url.path.startswith("/static/"):
            return True
        if not auth.configured():
            self._send(503, "Sign-in isn't set up yet. Run: python -m paper password", "text/plain")
            return False
        age = auth.session_age(self._session())
        if age is None:
            if url.path.startswith("/api/"):  # asked by a script on the page, not a person
                self._json(401, {"error": "sign in first"})
                return False
            target = url.path + (("?" + url.query) if url.query else "")
            self._redirect("/login?next=" + quote(target, safe="/"))
            return False
        if age > auth.REFRESH_AFTER:
            self._cookies.append(auth.cookie_header(auth.new_session()))
        return True

    @staticmethod
    def _safe_next(value):
        value = value or "/"
        if not value.startswith("/") or value.startswith("//") or value.startswith("/\\") or "\r" in value or "\n" in value:
            return "/"
        return value

    def _login_page(self, code, nxt, error=None):
        env = render.make_env(self.cfg)
        self._send(code, env.get_template("login.html.j2").render(next=nxt, error=error))

    def _login(self, payload):
        nxt = self._safe_next(payload.get("next"))
        addr = self._client()
        if auth.throttled(addr):
            log.warning("Sign-in throttled for %s", addr)
            return self._login_page(429, nxt, "Too many wrong passwords. Try again in 15 minutes.")
        if auth.check_password(str(payload.get("password", ""))):
            self._cookies.append(auth.cookie_header(auth.new_session(), secure=self._remote()))
            log.info("Signed in a device from %s", addr)
            return self._redirect(nxt)
        auth.note_failure(addr)
        log.warning("Wrong sign-in password from %s", addr)
        time.sleep(1)
        return self._login_page(401, nxt, "That isn't the password.")

    def _authorized(self, query):
        token = self.cfg.get("token") or ""
        if not token:
            return False
        given = ""
        auth = self.headers.get("Authorization", "")
        if auth.lower().startswith("bearer "):
            given = auth[7:].strip()
        given = given or self.headers.get("X-Paper-Token", "") or query.get("token", [""])[0]
        return hmac.compare_digest(given.encode(), token.encode())

    def _read_chunked(self):
        """Bodies relayed by a proxy (Caddy over HTTP/2) can arrive chunked,
        without a Content-Length."""
        raw = b""
        while True:
            size = int(self.rfile.readline(64).split(b";")[0].strip() or b"0", 16)
            if size == 0:
                while self.rfile.readline(1024).strip():  # trailers
                    pass
                return raw
            raw += self.rfile.read(size)
            self.rfile.readline(8)  # CRLF after each chunk
            if len(raw) > MAX_BODY:
                raise ValueError("body too large")

    def _body(self):
        self._raw_len = 0
        if "chunked" in self.headers.get("Transfer-Encoding", "").lower():
            raw = self._read_chunked()
        else:
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                raise ValueError("body too large")
            raw = self.rfile.read(length) if length else b""
        self._raw_len = len(raw)
        ctype = self.headers.get("Content-Type", "")
        if "json" in ctype or raw.strip().startswith(b"{"):
            return json.loads(raw or b"{}")
        return {k: v[0] for k, v in parse_qs(raw.decode("utf-8", "replace")).items()}

    # ---- routes ----
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        url = urlparse(self.path)
        path = url.path
        if not self._signed_in(url):
            return
        if path == "/login":
            if self._remote() and auth.session_age(self._session()) is not None:
                return self._redirect(self._safe_next(parse_qs(url.query).get("next", ["/"])[0]))
            return self._login_page(200, self._safe_next(parse_qs(url.query).get("next", ["/"])[0]))
        if path == "/logout":
            self._cookies.append(auth.cookie_header("", secure=self._remote()))
            return self._redirect("/login")
        issues = build.issues_dir()
        if path in ("/", "/index.html"):
            dates = build.issue_dates()
            if not dates:
                env = render.make_env(self.cfg)
                return self._send(200, env.get_template("waiting.html.j2").render())
            return self._file(issues / dates[0].isoformat() / "index.html")
        if path in ("/today.epub", "/latest.epub"):
            dates = build.issue_dates()
            if not dates:
                return self._send(404, "No issue yet", "text/plain")
            return self._file(issues / dates[0].isoformat() / "paper.epub")
        if path == "/archive":
            return self._file(data_dir() / "archive.html")
        if path == "/health":
            return self._health()
        m = GRID_RE.match(path)
        if m and m.group(3):
            return self._grid_stream(m.group(1), m.group(2), parse_qs(url.query))
        m = ISSUE_RE.match(path)
        if m:
            day, name = m.group(1), m.group(2) or "index.html"
            return self._file(issues / day / name, cache="max-age=300")
        m = STATIC_RE.match(path)
        if m:
            target = (PACKAGE_DIR / "static" / m.group(1)).resolve()
            if (PACKAGE_DIR / "static") in target.parents:
                return self._file(target, cache="max-age=604800")
        if path == "/favicon.ico":
            return self._file(PACKAGE_DIR / "static" / "icon.png", cache="max-age=604800")
        self._send(404, "Not found", "text/plain")

    def _health(self):
        dates = build.issue_dates()
        expected = scheduler.expected_date(self.cfg)
        latest = dates[0] if dates else None
        ok = latest is not None and latest >= expected
        self._json(200 if ok else 503, {
            "status": "ok" if ok else "stale",
            "latest_issue": latest.isoformat() if latest else None,
            "expected_issue": expected.isoformat(),
        })

    # ---- the shared crossword (see shared.py) ----
    def _grid_stream(self, code, day, query):
        """Server-sent events: stays open and sends each change as it happens."""
        try:
            if not shared.room_exists(code):
                raise LookupError("no such code")
            events = shared.listen(code, day, query.get("who", [""])[0], query.get("tab", [""])[0])
        except LookupError as exc:
            return self._json(404, {"error": str(exc)})
        except ValueError as exc:
            return self._json(400, {"error": str(exc)})
        except OverflowError as exc:
            return self._json(503, {"error": str(exc)})
        try:
            self.close_connection = True
            self.connection.settimeout(20)  # a phone that left mid-send doesn't hold the thread
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            if self.command == "HEAD":
                return
            for event in events:
                self.wfile.write(("data: " + json.dumps(event, separators=(",", ":")) + "\n\n").encode())
        except OSError:
            pass  # the page was closed
        finally:
            events.close()

    def _crossword(self, url, payload, body_error):
        # JSON only: another site's page can't send that here without asking first.
        if "json" not in self.headers.get("Content-Type", "") or body_error or not isinstance(payload, dict):
            return self._json(400, {"error": "expected JSON"})
        if url.path == "/api/crossword/start":
            return self._json(200, {"code": shared.new_room()})
        if url.path == "/api/crossword/join":
            code = shared.clean_code(payload.get("code"))
            if not shared.room_exists(code):
                return self._json(404, {"error": "no such code"})
            return self._json(200, {"code": code})
        m = GRID_RE.match(url.path)
        if not m or m.group(3):
            return self._json(404, {"error": "not found"})
        try:
            got = shared.update(m.group(1), m.group(2), payload) if shared.room_exists(m.group(1)) else None
        except ValueError as exc:
            return self._json(400, {"error": str(exc)})
        return self._json(200, got) if got else self._json(404, {"error": "no such puzzle"})

    def do_POST(self):
        url = urlparse(self.path)
        query = parse_qs(url.query)
        # Read the whole body before answering, even for a refusal. Answering
        # and closing with body bytes still unread makes the socket send a
        # reset, which Caddy and the iPhone report as "connection lost".
        try:
            payload, body_error = self._body(), None
        except (ValueError, UnicodeDecodeError) as exc:
            payload, body_error = {}, exc
        self._cookies = []
        if url.path == "/login":
            return self._login(payload if isinstance(payload, dict) else {})
        if url.path.startswith("/api/crossword/"):
            return self._crossword(url, payload, body_error) if self._signed_in(url) else None
        if url.path not in ("/api/location", "/api/build"):
            return self._send(404, "Not found", "text/plain")
        if not self._authorized(query):
            return self._json(401, {"error": "bad or missing token"})
        if url.path == "/api/location":
            try:
                if body_error:
                    raise body_error
                lat, lon = location.parse_coords(payload)
            except (ValueError, TypeError, KeyError) as exc:
                # Describe what arrived (never the token or the coordinates).
                h = self.headers
                shape = {k: type(v).__name__ for k, v in payload.items()} if isinstance(payload, dict) else type(payload).__name__
                log.warning("Location refused: %s | Content-Type=%r Content-Length=%r Transfer-Encoding=%r "
                            "Expect=%r body_bytes=%s fields=%s", exc, h.get("Content-Type"), h.get("Content-Length"),
                            h.get("Transfer-Encoding"), h.get("Expect"), getattr(self, "_raw_len", "?"), shape)
                return self._json(400, {"error": f"need lat and lon: {exc}"})
            place = location.save(lat, lon, self.cfg)
            return self._json(200, {"saved": location.label(place)})
        # /api/build: rebuild today's issue in the background.
        force = query.get("force", ["1"])[0] != "0"
        threading.Thread(target=self._rebuild, args=(force,), daemon=True).start()
        return self._json(202, {"status": "building"})

    def _rebuild(self, force):
        try:
            build.build(self.cfg, force=force)
        except Exception:
            log.exception("Manual build failed")


def serve(cfg):
    Handler.cfg = cfg
    mimetypes.add_type("application/epub+zip", ".epub")
    mimetypes.add_type("font/woff2", ".woff2")
    httpd = ThreadingHTTPServer(("0.0.0.0", int(cfg["port"])), Handler)
    httpd.daemon_threads = True
    log.info("Serving on port %s", cfg["port"])
    # `docker restart` sends SIGTERM: save the shared crossword before going.
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=httpd.shutdown, daemon=True).start())
    httpd.serve_forever()
    shared.flush()

