#!/usr/bin/env python3
"""DOM extraction JavaScript + normalisation for Facebook pages and posts.

Facebook's markup is heavily obfuscated and changes often, so extraction is
intentionally best-effort and resilient:

* Post containers: top-level ``div[role="article"]`` (plus a FeedUnit fallback).
* Post text: ``[data-ad-preview="message"]`` / ``[data-ad-comet-preview="message"]``
  with a longest-text fallback.
* Post URL / ID: anchors to /posts/, /permalink/, story_fbid=, /videos/.
* Dates: <abbr>/<time> and timestamp anchors (aria-label + inner text).
* Metrics: aria-labels and text like "123 reactions / 45 comments / 12 shares".
* Comments: nested ``div[role="article"]`` with aria-label "Comment by / Reply by".
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta, timezone

# ---------------------------------------------------------------------------
# JavaScript: extract every top-level post (and its comments) from the page
# ---------------------------------------------------------------------------
from fb_extract_js import ORPHAN_COMMENTS_JS, EXTRACT_JS  # noqa: E402,F401

# ---------------------------------------------------------------------------
# JavaScript: click "View more comments / replies" buttons
# ---------------------------------------------------------------------------
EXPAND_JS = r"""
(params) => {
  const p = params || {};
  const root = p.rootSelector ? document.querySelector(p.rootSelector) : document;
  if (!root) return 0;
  const re = new RegExp(p.pattern, 'i');
  const btns = Array.from(root.querySelectorAll('div[role="button"], span[role="button"], button'));
  let clicked = 0;
  for (const b of btns) {
    if (b.getAttribute('data-fb-skill-clicked') === '1') continue;
    const t = (b.innerText || '').replace(/\s+/g, ' ').trim();
    const al = (b.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim();
    const matchExpand = re.test(t) || re.test(al);
    const inComment = b.closest('[aria-label^="Comment by "], [aria-label^="Reply by "]') !== null;
    const matchCommentButton = p.includeCommentButton && !inComment &&
      (/^Comment$/i.test(t) || /^Comment$/i.test(al));
    if (!matchExpand && !matchCommentButton) continue;
    if (/see less|^hide$/i.test(t)) continue;
    b.setAttribute('data-fb-skill-clicked', '1');
    try { b.click(); clicked++; } catch (e) {}
    if (p.maxClicks && clicked >= p.maxClicks) break;
  }
  return clicked;
}
"""

# Click on the "Comment" action for a single post container
OPEN_COMMENTS_JS = r"""
(key) => {
  const root = document.querySelector('[data-fb-skill-key="' + key + '"]');
  if (!root) return 0;
  const btns = Array.from(root.querySelectorAll('div[role="button"], span[role="button"], button'));
  for (const b of btns) {
    if (b.getAttribute('data-fb-skill-comment-clicked') === '1') continue;
    const t = (b.innerText || '').replace(/\s+/g, ' ').trim();
    const al = (b.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim();
    if (!/^(Comment|Comment on .+ post.*)$/i.test(t) && !/^(Comment|Comment on .+ post.*)$/i.test(al)) continue;
    if (b.closest('[aria-label^="Comment by "], [aria-label^="Reply by "]')) continue;
    b.setAttribute('data-fb-skill-comment-clicked', '1');
    try { b.click(); return 1; } catch (e) { return 0; }
  }
  return 0;
}
"""

# Page metadata (title / page name)
PAGE_META_JS = r"""
() => {
  const oneLine = (t) => (t || '').replace(/\s+/g, ' ').trim();
  let name = '';
  const h1 = document.querySelector('h1');
  if (h1) name = oneLine(h1.innerText);
  if (!name) name = oneLine(document.title).replace(/\s*\|\s*Facebook\s*$/i, '');
  return { name: name, title: oneLine(document.title), url: location.href };
}
"""


# ---------------------------------------------------------------------------
# Python normalisation helpers
# ---------------------------------------------------------------------------
MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}

REL_RE = re.compile(r"^(\d+)\s*(s|m|h|d|w|y|min|mins|hr|hrs|hour|hours|day|days|week|weeks|year|years)$", re.I)


def clean_text(s: str | None) -> str:
    if not s:
        return ""
    s = s.replace("\u00a0", " ").replace("\r\n", "\n").replace("\r", "\n")
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n{2,}", "\n", s)
    return s.strip()


def canonical_url(u: str | None) -> str:
    if not u:
        return ""
    m = re.match(r"https?://[^/]+(/[^?#]*)?(?:\?([^#]*))?", u)
    if not m:
        return u
    base = re.match(r"https?://[^/]+", u).group(0)
    path = m.group(1) or "/"
    query = m.group(2) or ""
    keep = []
    for part in query.split("&"):
        if part.split("=")[0] in ("story_fbid", "id", "fbid", "v", "set", "comment_id"):
            keep.append(part)
    q = ("?" + "&".join(keep)) if keep else ""
    return base + path + q


def parse_date(date_text: str | None, reference: datetime | None = None) -> tuple[str | None, bool]:
    """Return (iso_string, is_approx). Relative FB times are converted to an
    approximate timestamp using the scrape time (is_approx=True)."""
    if not date_text:
        return None, False
    t = date_text.strip()
    ref = reference or datetime.now(timezone.utc)

    # Relative: "2h", "5 mins", "3 days", "Yesterday", "Just now"
    if re.search(r"just now", t, re.I):
        return ref.replace(microsecond=0).isoformat(), True
    if re.search(r"yesterday", t, re.I):
        return (ref - timedelta(days=1)).replace(microsecond=0).isoformat(), True
    m = REL_RE.match(t.replace(" ", ""))
    if m:
        n = int(m.group(1))
        unit = m.group(2).lower()
        if unit in ("s",):
            delta = timedelta(seconds=n)
        elif unit in ("m", "min", "mins"):
            delta = timedelta(minutes=n)
        elif unit in ("h", "hr", "hrs", "hour", "hours"):
            delta = timedelta(hours=n)
        elif unit in ("d", "day", "days"):
            delta = timedelta(days=n)
        elif unit in ("w", "week", "weeks"):
            delta = timedelta(weeks=n)
        else:
            delta = timedelta(days=365 * n)
        return (ref - delta).replace(microsecond=0).isoformat(), True

    # "December 20 at 3:15 PM", "December 20, 2025 at 3:15 PM"
    month_names = "jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec"
    m = re.search(rf"({month_names})[a-z]*\s+(\d{{1,2}})(?:,\s*(\d{{4}}))?(?:\s+at\s+(\d{{1,2}}):(\d{{2}})(?:\s*(AM|PM))?)?", t, re.I)
    if m:
        mon = MONTHS[m.group(1).lower()[:3]]
        day = int(m.group(2))
        year = int(m.group(3)) if m.group(3) else ref.year
        hour = int(m.group(4)) if m.group(4) else 0
        minute = int(m.group(5)) if m.group(5) else 0
        ampm = (m.group(6) or "").upper()
        if ampm == "PM" and hour < 12:
            hour += 12
        if ampm == "AM" and hour == 12:
            hour = 0
        try:
            dt = datetime(year, mon, day, hour, minute, tzinfo=timezone.utc)
            if not m.group(3) and dt > ref + timedelta(days=1):
                dt = dt.replace(year=year - 1)
            return dt.isoformat(), False
        except ValueError:
            return None, False

    # "20 December 2025" / "20 Dec"
    m = re.search(rf"(\d{{1,2}})\s+({month_names})[a-z]*\s*(\d{{4}})?", t, re.I)
    if m:
        day = int(m.group(1))
        mon = MONTHS[m.group(2).lower()[:3]]
        year = int(m.group(3)) if m.group(3) else ref.year
        try:
            dt = datetime(year, mon, day, tzinfo=timezone.utc)
            if not m.group(3) and dt > ref + timedelta(days=1):
                dt = dt.replace(year=year - 1)
            return dt.isoformat(), False
        except ValueError:
            return None, False

    # Numeric 12/20/2025 or 2025-12-20
    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", t)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), tzinfo=timezone.utc).isoformat(), False
        except ValueError:
            pass
    m = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b", t)
    if m:
        y = int(m.group(3))
        if y < 100:
            y += 2000
        try:
            return datetime(y, int(m.group(1)), int(m.group(2)), tzinfo=timezone.utc).isoformat(), False
        except ValueError:
            pass

    # Time-only values are not dates
    return None, False


def _comment_key(c: dict) -> str:
    link = canonical_url(c.get("link") or "")
    if link and "comment_id=" in link:
        return "l:" + link
    base = f"{c.get('author','')}|{c.get('text','')[:120]}|{c.get('date_text','')}|{c.get('depth',0)}"
    return "h:" + hashlib.sha1(base.encode("utf-8", "ignore")).hexdigest()[:16]


def normalize_comment(raw: dict, reference: datetime) -> dict:
    text = clean_text(raw.get("text"))
    author = clean_text(raw.get("author")) or "Unknown"
    date_text = clean_text(raw.get("date_text"))
    iso, approx = parse_date(date_text, reference)
    return {
        "author": author,
        "text": text,
        "date_text": date_text,
        "date_iso": iso,
        "date_is_approx": approx,
        "link": canonical_url(raw.get("link") or "") or None,
        "reactions": raw.get("reactions"),
        "depth": max(0, int(raw.get("depth") or 0)),
        "_key": _comment_key({"author": author, "text": text, "date_text": date_text,
                              "link": raw.get("link") or "", "depth": raw.get("depth") or 0}),
    }


def normalize_post(raw: dict, reference: datetime, page_name: str = "") -> dict:
    comments = []
    seen = set()
    for c in raw.get("comments") or []:
        nc = normalize_comment(c, reference)
        if nc["_key"] in seen:
            continue
        seen.add(nc["_key"])
        comments.append(nc)

    date_text = clean_text(raw.get("date_text"))
    iso, approx = parse_date(date_text, reference)

    return {
        "key": raw.get("key") or "",
        "post_id": raw.get("post_id") or "",
        "url": canonical_url(raw.get("url") or ""),
        "author": clean_text(raw.get("author")) or page_name,
        "text": clean_text(raw.get("text")),
        "truncated": bool(raw.get("truncated")),
        "date_text": date_text,
        "date_iso": iso,
        "date_is_approx": approx,
        "reactions": raw.get("reactions"),
        "comments_reported": raw.get("comments_reported"),
        "shares": raw.get("shares"),
        "comments": comments,
    }


def merge_post(existing: dict, incoming: dict) -> dict:
    """Merge a re-extracted post into an existing one (dedupe comments)."""
    by_key = {c["_key"]: c for c in existing.get("comments", [])}
    for c in incoming.get("comments", []):
        old = by_key.get(c["_key"])
        if old is None:
            by_key[c["_key"]] = c
        else:
            # keep the richer copy
            if len(c.get("text", "")) > len(old.get("text", "")):
                old["text"] = c["text"]
            if c.get("reactions") is not None and old.get("reactions") is None:
                old["reactions"] = c["reactions"]
    existing["comments"] = list(by_key.values())

    for field in ("text", "url", "date_text", "date_iso", "post_id"):
        if not existing.get(field) and incoming.get(field):
            existing[field] = incoming[field]
    for field in ("reactions", "comments_reported", "shares"):
        if incoming.get(field) is not None and existing.get(field) is None:
            existing[field] = incoming[field]
    if len(incoming.get("text", "")) > len(existing.get("text", "")):
        existing["text"] = incoming["text"]
    if "truncated" in incoming and not incoming.get("truncated"):
        existing["truncated"] = False
    return existing


def comments_to_tree(comments: list[dict], max_replies: int = 0) -> list[dict]:
    """Build a nested tree from DOM-ordered flat comments using depth."""
    roots: list[dict] = []
    stack: list[tuple[int, dict]] = []
    for c in comments:
        node = {k: v for k, v in c.items() if not k.startswith("_")}
        node["replies"] = []
        depth = max(0, int(c.get("depth") or 0))
        while stack and stack[-1][0] >= depth:
            stack.pop()
        if not stack:
            roots.append(node)
        else:
            stack[-1][1]["replies"].append(node)
        stack.append((depth, node))

    def trim(nodes: list[dict]) -> list[dict]:
        for n in nodes:
            if max_replies and len(n["replies"]) > max_replies:
                n["replies"] = n["replies"][:max_replies]
            trim(n["replies"])
        return nodes

    return trim(roots)


def flatten_for_export(post: dict) -> dict:
    """Strip internal keys for JSON output."""
    out = {k: v for k, v in post.items() if not k.startswith("_") and k != "key"}
    out["comments"] = [{k: v for k, v in c.items() if not k.startswith("_")} for c in post.get("comments", [])]
    return out
