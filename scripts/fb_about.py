#!/usr/bin/env python3
"""Extract a Facebook Page's About / contact information, especially emails.

Read-only. Uses the logged-in persistent profile, opens the page (and its
/about tab when needed), and collects email addresses visible in the rendered
text. No credentials, cookies or token values are handled or logged.
"""

from __future__ import annotations

import re
import time
from urllib.parse import urlparse, urlunparse

from playwright.sync_api import sync_playwright

import fb_session as S

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
MAX_EMAILS = 10


def normalize_url(url: str) -> str:
    url = url.strip()
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    return url


def candidate_urls(url: str) -> list[str]:
    """Given URL, its /about tab, then the page root - de-duplicated."""
    url = normalize_url(url)
    parsed = urlparse(url)
    base = urlunparse((parsed.scheme, parsed.netloc, parsed.path.rstrip("/"), "", "", ""))
    if base.endswith("/about"):
        about, root = base, base[: -len("/about")]
    else:
        root, about = base, base + "/about"
    out = []
    for candidate in (base, about, root, root + "/directory_contact_info"):
        if candidate not in out:
            out.append(candidate)
    return out


def find_emails(text: str) -> list[str]:
    """Emails in order of first appearance, de-duplicated."""
    return list(dict.fromkeys(EMAIL_RE.findall(text)))


def _slug(url: str) -> str:
    path = urlparse(url).path.strip("/")
    slug = re.sub(r"[^A-Za-z0-9]+", "_", path).strip("_")
    return (slug or "page")[:60]


def _snippet(text: str, email: str, radius: int = 140) -> str:
    idx = text.find(email)
    if idx < 0:
        return ""
    return re.sub(r"\s+", " ", text[max(0, idx - radius): idx + len(email) + radius]).strip()


def _wait_body(page, timeout_s: float = 15.0) -> str:
    """Return body text once it stops changing (no fixed sleep)."""
    try:
        page.wait_for_load_state("domcontentloaded", timeout=15000)
    except Exception:
        pass
    try:
        page.wait_for_load_state("networkidle", timeout=10000)
    except Exception:
        pass

    deadline = time.time() + timeout_s
    last = -1
    stable = 0
    while time.time() < deadline:
        try:
            text = page.inner_text("body")
        except Exception:
            time.sleep(0.3)
            continue
        if len(text) == last:
            stable += 1
            if stable >= 5:  # ~1.5s without change -> hydrated
                return text
        else:
            last, stable = len(text), 0
        time.sleep(0.3)
    try:
        return page.inner_text("body")
    except Exception:
        return ""


def extract(url: str, headless: bool = True, log=print) -> dict:
    """Collect emails visible on a Page's own About/contact info.

    Returns a dict: ok, url, emails, sources[{url, emails, snippets}],
    warnings, text_file, session.
    """
    result = {
        "ok": False,
        "url": normalize_url(url),
        "emails": [],
        "sources": [],
        "warnings": [],
        "text_file": None,
        "text_files": [],
        "session": {},
    }

    try:
        S.ensure_profile_free()
    except RuntimeError as exc:
        result["warnings"].append(str(exc))
        return result

    with sync_playwright() as pw:
        ctx = S.launch_context(pw, headless=headless)
        try:
            probe = S.probe_session(ctx)
            result["session"] = {"logged_in": probe["logged_in"], "reason": probe["reason"]}
            if not probe["logged_in"]:
                result["warnings"].append(
                    f"not logged in ({probe['reason']}); run 'fb login' first"
                )
                return result

            for index, candidate in enumerate(candidate_urls(url), start=1):
                page = ctx.new_page()
                try:
                    log(f"[fb about] loading {candidate}")
                    try:
                        page.goto(candidate, wait_until="domcontentloaded", timeout=45000)
                    except Exception as exc:
                        result["warnings"].append(
                            f"{candidate}: navigation failed ({type(exc).__name__})"
                        )
                        continue

                    text = _wait_body(page)
                    emails = find_emails(text)[:MAX_EMAILS]
                    if not emails:
                        result["warnings"].append(f"no email found on {candidate}")
                        continue

                    for email in emails:
                        if email not in result["emails"]:
                            result["emails"].append(email)
                    result["sources"].append(
                        {
                            "url": page.url,
                            "emails": emails,
                            "snippets": [_snippet(text, e) for e in emails],
                        }
                    )
                    result["ok"] = True

                    out = S.outputs_dir() / f"about_{_slug(page.url)}_{index}.txt"
                    out.write_text(text, encoding="utf-8")
                    result["text_files"].append(str(out))
                    result["text_file"] = result["text_file"] or str(out)
                finally:
                    page.close()
        finally:
            try:
                ctx.close()
            except Exception:
                pass

    return result