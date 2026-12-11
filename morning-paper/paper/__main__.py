"""python -m paper [serve | build [--force] [--date YYYY-MM-DD] | email [--date] [--to ADDR] [--save FILE] | password | location LAT LON | extras | health]"""
import argparse
import json
import logging
import sys
from datetime import date, datetime

from . import auth, build, extras, location, mailer, scheduler, server, settings


def main(argv=None):
    parser = argparse.ArgumentParser(prog="paper", description="Personal morning newspaper")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("serve", help="web server + daily schedule (default)")
    b = sub.add_parser("build", help="build an issue now")
    b.add_argument("--force", action="store_true", help="rebuild even if the issue exists")
    b.add_argument("--date", help="issue date, default today")
    loc = sub.add_parser("location", help="set the current location by hand")
    loc.add_argument("lat", type=float)
    loc.add_argument("lon", type=float)
    sub.add_parser("health", help="exit 0 when the expected issue exists")
    sub.add_parser("extras", help="fetch and print today's Odds & Ends and Plex Theatre listings (a test)")
    m = sub.add_parser("email", help="send the email edition now (a test send)")
    m.add_argument("--date", help="issue date, default today")
    m.add_argument("--to", action="append", help="send only to this address (repeatable)")
    m.add_argument("--save", help="write the email's HTML to this file instead of sending")
    sub.add_parser("password", help="set the sign-in password for outside access (reads it from stdin; "
                                    "signs out every remembered device)")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = settings.load()
    cmd = args.cmd or "serve"

    if cmd == "serve":
        scheduler.start(cfg)
        server.serve(cfg)
    elif cmd == "build":
        day = date.fromisoformat(args.date) if args.date else None
        result = build.build(cfg, day, force=args.force)
        print(json.dumps(result, indent=2))
    elif cmd == "email":
        day = date.fromisoformat(args.date) if args.date else datetime.now(cfg["tz"]).date()
        if args.save:
            msg = mailer.compose(mailer.load_issue(day), cfg, args.to or mailer.settings(cfg)["to"] or ["you@example.com"])
            html = msg.get_body(("html",)).get_content()
            with open(args.save, "w", encoding="utf-8") as fh:
                fh.write(html)
            print(json.dumps({"status": "saved", "file": args.save, "subject": msg["Subject"], "bytes": len(html)}))
        else:
            print(json.dumps(mailer.send(cfg, day, args.to), indent=2))
    elif cmd == "password":
        if sys.stdin.isatty():
            import getpass
            pw = getpass.getpass("New password: ")
            if getpass.getpass("Again: ") != pw:
                print("They didn't match. Nothing changed.")
                return 1
        else:
            pw = sys.stdin.readline().rstrip("\r\n")
        try:
            auth.set_password(pw)
        except ValueError as exc:
            print(f"{exc} Nothing changed.")
            return 1
        print("Password set. Every device will need to sign in once.")
    elif cmd == "location":
        place = location.save(args.lat, args.lon, cfg)
        print(json.dumps(place, indent=2))
    elif cmd == "extras":
        now = datetime.now(cfg["tz"])
        out = {"miscellany": extras.miscellany(now.date(), cfg), "theatre": extras.theatre(cfg, now)}
        print(json.dumps(out, indent=2, ensure_ascii=False))
    elif cmd == "health":
        dates = build.issue_dates()
        ok = bool(dates) and dates[0] >= scheduler.expected_date(cfg)
        print("ok" if ok else "stale")
        return 0 if ok else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
