#!/usr/bin/env python3
"""Command-line interface for the Facebook Browser skill.

Commands
--------
  fb login                     Open a visible browser for manual login and save the session
  fb status                    Check whether the saved session exists / is still valid
  fb page URL                  Scrape a Facebook Page timeline (posts + comments)
  fb post URL                  Scrape a single Facebook post (comments + replies)
  fb about URL                 Extract a Page's About/contact info (emails)
  fb logout                    Clear session cookies from the persistent profile
  fb delete-session --yes      Delete the persistent profile and saved session

Exit codes: 0 ok | 1 error | 2 login required / session expired | 3 manual
verification required (CAPTCHA / checkpoint).
"""

from __future__ import annotations

import argparse
import json
import os
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import fb_about
import fb_export
import fb_scrape
import fb_session

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_LOGIN = 2
EXIT_SECURITY = 3


def _print_json(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def cmd_login(args) -> int:
    res = fb_session.login(timeout=args.timeout)
    if args.json:
        _print_json(res)
    return EXIT_OK if res.get("ok") else EXIT_LOGIN


def cmd_status(args) -> int:
    res = fb_session.status(live=not args.offline)
    if args.json:
        _print_json(res)
    else:
        print(f"status: {res.get('status')}")
        print(f"logged_in: {res.get('logged_in')}")
        print(f"message: {res.get('message')}")
        print(f"data_dir: {res.get('data_dir')}")
    return EXIT_OK if res.get("logged_in") else EXIT_LOGIN


def cmd_logout(args) -> int:
    res = fb_session.logout()
    if args.json:
        _print_json(res)
    return EXIT_OK if res.get("ok") else EXIT_ERROR


def cmd_delete(args) -> int:
    res = fb_session.delete_session(confirm=args.yes)
    if args.json:
        _print_json(res)
    elif not res.get("ok") and not args.yes:
        print(res.get("message"), file=sys.stderr)
    return EXIT_OK if res.get("ok") else EXIT_ERROR


def _add_common_scrape_args(p: argparse.ArgumentParser):
    p.add_argument("url", help="Facebook Page or Post URL")
    p.add_argument("--max-comments", type=int, default=50,
                   help="Max comments to collect per post (page) or total (post). Default 50.")
    p.add_argument("--max-replies", type=int, default=0,
                   help="Max replies kept per comment thread in exports (0 = all). Default 0.")
    p.add_argument("--max-scrolls", type=int, default=15,
                   help="Max scroll / expansion rounds. Default 15.")
    p.add_argument("--workers", type=int, default=3,
                   help="Parallel browsers for permalink enrichment (page scrape). "
                        "1 = sequential. Default 3.")
    p.add_argument("--format", default="all",
                   help="Output formats: all | json,csv,md (comma separated). Default all.")
    p.add_argument("--out", default=None, help="Output directory (default: data dir outputs/)")
    p.add_argument("--name", default=None, help="Output file stem (default: auto timestamped)")
    p.add_argument("--delay", type=float, default=1.0,
                   help="Max wait in seconds for adaptive DOM polls (jittered). Default 1.0.")
    p.add_argument("--headed", action="store_true",
                   help="Run with a visible browser (default: headless).")
    p.add_argument("--no-expand-comments", action="store_true",
                   help="Do not click 'view more comments/replies'.")
    p.add_argument("--quiet", action="store_true", help="Suppress progress logs.")
    p.add_argument("--json", action="store_true", help="Print only the JSON summary.")


def _run_scrape(args, kind: str) -> int:
    def log(msg):
        if not args.quiet:
            print(f"[fb] {msg}", file=sys.stderr, flush=True)

    headless = not args.headed
    try:
        if kind == "page":
            result = fb_scrape.scrape_page(
                args.url,
                max_posts=args.max_posts,
                max_comments=args.max_comments,
                max_replies=args.max_replies,
                max_scrolls=args.max_scrolls,
                headless=headless,
                delay=args.delay,
                expand_comments=not args.no_expand_comments,
                workers=args.workers,
                log=log,
            )
        else:
            result = fb_scrape.scrape_post(
                args.url,
                max_comments=args.max_comments,
                max_replies=args.max_replies,
                max_scrolls=args.max_scrolls,
                headless=headless,
                delay=args.delay,
                expand_comments=not args.no_expand_comments,
                log=log,
            )
    except fb_scrape.SessionExpired as exc:
        out = {"ok": False, "error": "session_expired", "message": str(exc)}
        _print_json(out) if args.json else print(f"[fb] ERROR: {exc}", file=sys.stderr)
        return EXIT_LOGIN
    except fb_scrape.SecurityCheck as exc:
        out = {"ok": False, "error": "manual_verification_required", "message": str(exc)}
        _print_json(out) if args.json else print(f"[fb] ERROR: {exc}", file=sys.stderr)
        return EXIT_SECURITY
    except Exception as exc:
        out = {"ok": False, "error": "scrape_failed", "message": f"{type(exc).__name__}: {exc}"}
        _print_json(out) if args.json else print(f"[fb] ERROR: {out['message']}", file=sys.stderr)
        return EXIT_ERROR

    try:
        export = fb_export.export_all(
            result,
            formats=[x.strip() for x in args.format.split(",")],
            out_dir=args.out,
            name=args.name,
            max_replies=args.max_replies,
        )
    except Exception as exc:
        out = {"ok": False, "error": "export_failed", "message": f"{type(exc).__name__}: {exc}"}
        _print_json(out) if args.json else print(f"[fb] ERROR: {out['message']}", file=sys.stderr)
        return EXIT_ERROR

    first = result["posts"][0] if result.get("posts") else {}
    summary = {
        "ok": True,
        "kind": result.get("kind"),
        "source_url": result.get("source_url"),
        "page": result.get("page", {}),
        "posts": len(result.get("posts", [])),
        "comments": export["counts"]["comments_including_replies"],
        "files": export["files"],
        "warnings": export["warnings"],
        "preview": {
            "post_url": first.get("url"),
            "date_text": first.get("date_text"),
            "text": (first.get("text") or "")[:200],
        },
    }
    _print_json(summary)
    return EXIT_OK


def cmd_page(args) -> int:
    return _run_scrape(args, "page")


def cmd_post(args) -> int:
    return _run_scrape(args, "post")


def cmd_about(args) -> int:
    res = fb_about.extract(args.url, log=lambda m: print(m, file=sys.stderr, flush=True))
    if args.json:
        _print_json(res)
    else:
        if res["ok"]:
            print(f"emails: {', '.join(res['emails'])}")
            for src in res["sources"]:
                print(f"source: {src['url']}")
                for snippet in src["snippets"]:
                    print(f"  {snippet}")
        else:
            print("[fb about] no contact email found.", file=sys.stderr)
        for warning in res["warnings"]:
            print(f"  - {warning}", file=sys.stderr)
        if res.get("text_file"):
            print(f"text: {res['text_file']}")
    if res["ok"]:
        return EXIT_OK
    if res.get("session", {}).get("logged_in") is False:
        return EXIT_LOGIN
    return EXIT_ERROR


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fb",
        description="Facebook browser automation (manual login, persistent session, read-only scraping).",
        epilog=(
            "Examples:\n"
            "  fb login\n"
            "  fb status\n"
            "  fb page https://www.facebook.com/SomePage --max-posts 10 --max-comments 20\n"
            "  fb post 'https://www.facebook.com/SomePage/posts/1234567890' --max-comments 100\n"
            "  fb logout\n"
            "  fb delete-session --yes\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("login", help="Open a browser window for manual Facebook login")
    p.add_argument("--timeout", type=int, default=0, help="Seconds to wait before closing (0 = no limit)")
    p.add_argument("--json", action="store_true", help="Also print JSON summary")
    p.set_defaults(func=cmd_login)

    p = sub.add_parser("status", help="Check session status")
    p.add_argument("--offline", action="store_true", help="Skip the live Facebook check (cookies only)")
    p.add_argument("--json", action="store_true", help="Print JSON")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("page", help="Scrape a Facebook Page timeline (posts + comments)")
    _add_common_scrape_args(p)
    p.add_argument("--max-posts", type=int, default=20, help="Max posts to collect. Default 20.")
    p.set_defaults(func=cmd_page)

    p = sub.add_parser("post", help="Scrape a single Facebook post (comments + replies)")
    _add_common_scrape_args(p)
    p.add_argument("--max-posts", type=int, default=1, help=argparse.SUPPRESS)
    p.set_defaults(func=cmd_post)

    p = sub.add_parser("about", help="Extract a Page's About/contact info, including email addresses")
    p.add_argument("url", help="Facebook Page URL")
    p.add_argument("--json", action="store_true", help="Print only the JSON summary")
    p.set_defaults(func=cmd_about)

    p = sub.add_parser("logout", help="Clear session cookies (keeps profile directory)")
    p.add_argument("--json", action="store_true", help="Print JSON")
    p.set_defaults(func=cmd_logout)

    p = sub.add_parser("delete-session", help="Delete the persistent profile and saved session")
    p.add_argument("--yes", action="store_true", help="Confirm deletion")
    p.add_argument("--json", action="store_true", help="Print JSON")
    p.set_defaults(func=cmd_delete)

    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
