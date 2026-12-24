"""Settings: built-in defaults, overridden by config.json."""
import json
import os
from pathlib import Path
from zoneinfo import ZoneInfo

CONFIG_PATH = Path(os.environ.get("PAPER_CONFIG", "/app/config.json"))
DATA_DIR = Path(os.environ.get("PAPER_DATA", "/data"))
PACKAGE_DIR = Path(__file__).resolve().parent

DEFAULTS = {
    "paper_name": "The Morning Ledger",
    "motto": "All the news that fits before coffee",
    "timezone": "America/Chicago",
    "build_time": "06:00",
    "retry_minutes": 15,
    "port": 8790,
    # Dallas is always in the weather and is the fallback location.
    "home": {"name": "Dallas", "state": "Texas", "lat": 32.7767, "lon": -96.7970},
    # Within this distance of home, the "current location" is treated as home.
    "home_radius_km": 60,
    # Shared secret for POST /api/location and POST /api/build.
    "token": "",
    "discord_webhook_url": "",
    # Free key from https://open-platform.theguardian.com/access/ (Guardian
    # stories with full text). Without it they come via Google News.
    "guardian_api_key": "",
    # Feed errors in one build before Discord gets a warning.
    "feed_error_warn": 4,
    "retention_days": 30,
    "user_agent": "Mozilla/5.0 (compatible; morning-paper/1.0; personal homelab newspaper)",
    # Grayscale photos for the old-newspaper look. Set false for color.
    "grayscale_photos": True,
    "stories": {"politics": 14, "national": 14, "local": 12, "tech": 14, "investigations": 7, "books": 8},
    # Fetch the full article text for each story (story pages + EPUB).
    "full_text": True,
    "fetch_workers": 6,
    # Extra feeds to add, same shape as paper/sources.py entries.
    "extra_feeds": [],
    # Built-in feed names to leave out, e.g. ["Hacker News"].
    "disabled_feeds": [],
    # Odds & Ends: On This Day, Picture of the Day, Word and Quote of the Day.
    "miscellany": True,
    # This Weekend in Dallas (Thursday to Sunday, when you're home): events from
    # the CultureMap Dallas and Dallas Observer things-to-do guides.
    "weekend_guide": True,
    # Leave out sports stories (game coverage, teams, sports outlets).
    "skip_sports": True,
    # Leave out stories in other languages (AP's feed mixes in its Spanish ones).
    "english_only": True,
    # Print a big one anyway, in English: from an English original, or translated.
    "translate_big_stories": True,
    # The Plex Theatre listings. Each needs its API key (Settings > General in
    # Sonarr and Radarr). Leave a key empty to leave that half out.
    "sonarr": {"url": "http://host.docker.internal:8989", "api_key": ""},
    "radarr": {"url": "http://host.docker.internal:7878", "api_key": ""},
    # Where links in the email edition point.
    "public_url": "https://twistflix.ddns.net:8443",
    # The email edition, sent after the morning build. For Gmail, "password"
    # is a 16-character app password (Google Account > Security > App passwords).
    "email": {"enabled": False, "smtp_host": "smtp.gmail.com", "smtp_port": 587,
              "username": "", "password": "", "from": "", "to": []},
}


def _merge(base, extra):
    out = dict(base)
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def load():
    cfg = dict(DEFAULTS)
    if CONFIG_PATH.exists():
        with CONFIG_PATH.open(encoding="utf-8-sig") as fh:
            cfg = _merge(cfg, json.load(fh))
    cfg["tz"] = ZoneInfo(cfg["timezone"])
    hh, mm = (int(x) for x in str(cfg["build_time"]).split(":"))
    cfg["build_hour"], cfg["build_minute"] = hh, mm
    return cfg


def data_dir():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return DATA_DIR
