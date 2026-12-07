"""The email edition: today's paper as an email, sent once after the morning
build. Settings live under "email" in config.json; the password is a Gmail
app password (or any SMTP password) and is never logged."""
import json
import logging
import smtplib
import ssl
from datetime import date
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from . import build, render
from .settings import data_dir

log = logging.getLogger("paper.mailer")

FULL_STORIES = 3  # stories per section shown with a summary; the rest are headlines


def settings(cfg):
    em = dict(cfg.get("email") or {})
    em.setdefault("enabled", False)
    em.setdefault("smtp_host", "smtp.gmail.com")
    em.setdefault("smtp_port", 587)
    to = em.get("to") or []
    em["to"] = [to] if isinstance(to, str) else list(to)
    em["from"] = em.get("from") or em.get("username") or ""
    return em


def ready(cfg):
    em = settings(cfg)
    return bool(em["enabled"] and em["to"] and em.get("username") and em.get("password"))


def load_issue(day):
    path = build.issues_dir() / day.isoformat() / "issue.json"
    return json.loads(path.read_text(encoding="utf-8"))


def compose(issue, cfg, to=None):
    """Returns an EmailMessage with an HTML part and a plain-text part."""
    em = settings(cfg)
    env = render.make_env(cfg)
    lead = render._lead(issue)
    sections = [{**sec, "stories": [s for s in sec["stories"] if s is not lead]} for sec in issue["sections"]]
    heads = [s["title"] for sec in sections for s in sec["stories"][:1]]
    preheader = " · ".join(([lead["title"]] if lead else []) + heads)[:180]
    html_body = env.get_template("email.html.j2").render(
        issue=issue, lead=lead, sections=sections, url=cfg["public_url"], full=FULL_STORIES,
        preheader=preheader)

    msg = EmailMessage()
    nice_day = date.fromisoformat(issue["date"]).strftime("%A, %B %-d")
    msg["Subject"] = f"{cfg['paper_name']} · {nice_day}" + (f": {lead['title']}" if lead else "")
    msg["From"] = f"{cfg['paper_name']} <{em['from']}>"
    # Recipients go in the envelope only (like Bcc), so nobody sees the others.
    msg["To"] = f"{cfg['paper_name']} <{em['from']}>" if em["from"] else "undisclosed-recipients:;"
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain="morning-paper.local")
    msg.set_content(plain_text(issue, lead, sections, cfg))
    msg.add_alternative(html_body, subtype="html")
    return msg


def plain_text(issue, lead, sections, cfg):
    base = cfg["public_url"].rstrip("/") + f"/issue/{issue['date']}/"
    out = [f"{cfg['paper_name'].upper()}", date.fromisoformat(issue["date"]).strftime("%A, %B %-d, %Y"), ""]
    for box in issue["weather"]:
        if box.get("ok") and box.get("high") is not None:
            out.append(f"Weather, {box['name']}: {box.get('today', '')}, high {box['high']}°, low {box['low']}°, "
                       f"{box.get('rain', 0)}% rain.")
    if lead:
        out += ["", lead["title"], f"  {base}story-{lead['id']}.html"]
    for sec in sections:
        if sec["stories"]:
            out += ["", sec["title"].upper()]
            out += [f"- {s['title']} ({s['source']})\n  {base}story-{s['id']}.html" for s in sec["stories"]]
    out += ["", f"Puzzles, trivia and the full paper: {base}"]
    return "\n".join(out) + "\n"


def send(cfg, day, to=None):
    """Send one day's email edition now. Raises on failure."""
    em = settings(cfg)
    if not (em.get("username") and em.get("password")):
        raise RuntimeError('Email needs "username" and "password" under "email" in config.json')
    recipients = to or em["to"]
    if not recipients:
        raise RuntimeError('Email needs a "to" address under "email" in config.json')
    msg = compose(load_issue(day), cfg, recipients)
    port = int(em["smtp_port"])
    context = ssl.create_default_context()
    if port == 465:
        server = smtplib.SMTP_SSL(em["smtp_host"], port, context=context, timeout=60)
    else:
        server = smtplib.SMTP(em["smtp_host"], port, timeout=60)
        server.starttls(context=context)
    try:
        # Google shows app passwords in groups of four; the spaces aren't part of it.
        server.login(em["username"], str(em["password"]).replace(" ", ""))
        server.send_message(msg, from_addr=em["from"], to_addrs=list(recipients))
    finally:
        try:
            server.quit()
        except Exception:
            pass
    log.info("Emailed the %s edition to %d address(es)", day, len(recipients))
    return {"status": "sent", "date": day.isoformat(), "to": len(recipients)}


def _sent_path():
    return data_dir() / "emailed.json"


def already_sent(day):
    try:
        return day.isoformat() in json.loads(_sent_path().read_text(encoding="utf-8"))
    except Exception:
        return False


def mark_sent(day):
    try:
        days = json.loads(_sent_path().read_text(encoding="utf-8"))
    except Exception:
        days = []
    days = (days + [day.isoformat()])[-60:]
    _sent_path().write_text(json.dumps(days), encoding="utf-8")


def send_daily(cfg, day):
    """The scheduler's call: send once per day, after that day's issue exists."""
    if not ready(cfg) or already_sent(day):
        return None
    if not (build.issues_dir() / day.isoformat() / "issue.json").exists():
        return None
    result = send(cfg, day)
    mark_sent(day)
    return result
