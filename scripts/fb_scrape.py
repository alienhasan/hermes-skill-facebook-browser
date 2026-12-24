#!/usr/bin/env python3
"""Facebook page / post scraping using the authenticated persistent session.

Read-only by design: this module never types into fields, never clicks Like /
Comment / Share / Send, and never attempts to bypass CAPTCHA or login walls.
It only scrolls, expands "view more comments/replies" / "see more" controls
inside a post container, and reads publicly visible DOM content that the
logged-in account can see.

Current Facebook behaviour handled here:
* Feed posts lazy-load on scroll and their "See more" / "View more comments"
  links open a post modal (or navigate) rather than expanding inline.
* Therefore a page scrape first discovers posts by scrolling without clicking,
  then enriches each post that needs full text / more comments by opening its
  permalink in a separate tab (same authenticated context).

Speed notes (see references/facebook-dom-extraction.md):
* Waits are event-driven: after an action the code polls a cheap DOM signal
  (card count, comment-node count, expander count, scroll height) and continues
  as soon as it changes, instead of sleeping a fixed delay. `delay` is now only
  an upper bound for those polls plus a small jitter between rounds.
* Images / remote fonts / media autoplay are disabled at the browser-engine
  level (no per-request Python round-trip), which cuts page load time a lot.
* Phase 2 (permalink enrichment) runs in parallel worker browsers that reuse
  the logged-in cookies from the persistent context.
"""

from __future__ import annotations

import random
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from playwright.sync_api import sync_playwright

import fb_extract as X
import fb_session as S

# Inline expanders only (never the post's "Comment" action button).
EXPAND_PATTERN = (
    r"^(?:view\b.*\b(?:comments?|repl(?:y|ies))"
    r"|.*\bmore\b.*\b(?:comments?|repl(?:y|ies))\b.*"
    r"|.*\b\d+\s+repl(?:y|ies)\b.*"
    r"|see more|see more comments|more comments|more replies|view hidden comments?)$"
)

# Any element that signals "a post card has rendered".
CARD_SELECTOR = (
    'div[role="article"], div[data-virtualized="false"], '
    '[data-ad-preview="message"], [data-ad-comet-preview="message"]'
)

# Cheap DOM signals used for adaptive waiting (no full extraction per poll).
FEED_SIGNAL_JS = """(sel) => {
  const d = document.scrollingElement || document.documentElement;
  return [d ? d.scrollHeight : 0, document.querySelectorAll(sel).length];
}"""

COMMENT_SIGNAL_JS = """(sel) => {
  const count = (root) => root ? root.querySelectorAll(
    'div[role="article"][aria-label^="Comment by"], div[role="article"][aria-label^="Reply by "]').length : 0;
  const root = sel ? document.querySelector(sel) : null;
  const r = count(root);
  return r || count(document);
}"""

EXPANDER_COUNT_JS = """(args) => {
  const re = new RegExp(args.pattern, 'i');
  let n = 0;
  const els = document.querySelectorAll(
    'div[role="button"], span[role="button"], div[tabindex], span[tabindex], a[role="link"]');
  for (const el of els) {
    const cands = [el.getAttribute('aria-label') || '', el.innerText || ''];
    const hit = cands.some(c => {
      const t = c.trim().slice(0, 120);
      return !!t && re.test(t);
    });
    if (!hit) continue;
    const r = el.getBoundingClientRect();
    if (r.width === 0 && r.height === 0) continue;
    n++;
  }
  return n;
}"""


class SessionExpired(RuntimeError):
    """No valid Facebook session - user must log in manually."""


class SecurityCheck(RuntimeError):
    """Facebook is asking for a CAPTCHA / checkpoint that only a human may solve."""


class ScrapeError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def _log_silent(*args, **kwargs):
    pass


def _jitter(ms: int = 250) -> int:
    return random.randint(0, max(0, ms))


def _wait_signal(page, js: str, arg, baseline, *, timeout_ms: int = 2000,
                 poll_ms: int = 200):
    """Wait until the DOM signal differs from `baseline` (or timeout).

    Polling a cheap DOM signal is far faster than a fixed sleep and never
    wastes time when Facebook responds instantly.
    """
    deadline = time.time() + max(0.08, timeout_ms / 1000)
    while True:
        try:
            cur = page.evaluate(js, arg)
        except Exception:
            cur = baseline
        if cur != baseline:
            return cur
        if time.time() >= deadline:
            return cur
        page.wait_for_timeout(poll_ms)


def _goto(page, url: str, timeout_ms: int = 45_000, retries: int = 2,
          log=_log_silent, wait_cards_ms: int = 8000):
    last_exc = None
    for attempt in range(retries + 1):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            _check_wall(page)
            # Adaptive settle: return as soon as a card renders instead of
            # sleeping a fixed 2-3s.
            _wait_for_posts(page, timeout_ms=wait_cards_ms)
            page.wait_for_timeout(_jitter(150))
            return
        except (SessionExpired, SecurityCheck):
            raise
        except Exception as exc:
            last_exc = exc
            log(f"Navigation attempt {attempt + 1} failed: {type(exc).__name__}")
            if attempt < retries:
                time.sleep(1 + attempt * 2)
    raise ScrapeError(f"Could not load {url}: {last_exc}")


def _check_wall(page):
    wall = S.login_wall_state(page)
    if wall == "login":
        raise SessionExpired(
            "Facebook requires login (session missing or expired). "
            "Run `fb login` and log in manually, then retry."
        )
    if wall in ("checkpoint", "captcha"):
        raise SecurityCheck(
            "Facebook requires manual verification (checkpoint/CAPTCHA). "
            "Run `fb login`, complete the verification yourself, then retry."
        )


def _wait_for_posts(page, timeout_ms: int = 8000, settle_ms: int = 300):
    """Wait for feed/post cards to render; tolerant of slow responses."""
    deadline = time.time() + timeout_ms / 1000
    while True:
        try:
            n = int(page.evaluate("(sel) => document.querySelectorAll(sel).length", CARD_SELECTOR))
        except Exception:
            n = 0
        if n > 0:
            page.wait_for_timeout(settle_ms)
            return n
        if time.time() >= deadline:
            return n
        page.wait_for_timeout(150)


def _wait_page_identity(page, timeout_ms: int = 3000, poll_ms: int = 200) -> dict:
    """Wait until the SPA has filled a meaningful page name/title, returning meta.

    While the timeline is still hydrating, document.title is the placeholder
    "(N) Facebook" and the header node can hold the same text. Reading meta at
    that instant yields a wrong page name, so poll until either signal is real.
    """
    placeholder = re.compile(r"^\(\d+\+?\)\s*Facebook$")
    deadline = time.time() + timeout_ms / 1000
    meta: dict = {}
    while True:
        try:
            meta = page.evaluate(X.PAGE_META_JS) or {}
        except Exception:
            meta = {}
        name = X.clean_text(meta.get("name") or "")
        title = X.clean_text(meta.get("title") or "")
        name_ok = bool(name) and not placeholder.match(name) and name.lower() not in (
            "notifications", "facebook")
        title_ok = bool(title) and not placeholder.match(title) and title.lower() != "facebook"
        if name_ok or title_ok:
            return meta
        if time.time() >= deadline:
            return meta
        page.wait_for_timeout(poll_ms)


def _feed_signal(page):
    try:
        return page.evaluate(FEED_SIGNAL_JS, CARD_SELECTOR)
    except Exception:
        return [0, 0]


def _comment_signal(page, root_selector=None) -> int:
    try:
        return int(page.evaluate(COMMENT_SIGNAL_JS, root_selector))
    except Exception:
        return 0


def _expander_count(page) -> int:
    try:
        return int(page.evaluate(EXPANDER_COUNT_JS, {"pattern": EXPAND_PATTERN}))
    except Exception:
        return 0


def _expand(page, root_selector=None, rounds: int = 3, include_comment_button: bool = False,
            delay: float = 1.0, log=_log_silent) -> int:
    total = 0
    budget_ms = int(700 + delay * 500)
    for _ in range(rounds):
        before = _expander_count(page)
        try:
            clicked = page.evaluate(
                X.EXPAND_JS,
                {
                    "rootSelector": root_selector,
                    "pattern": EXPAND_PATTERN,
                    "maxClicks": 15,
                    "includeCommentButton": include_comment_button,
                },
            )
        except Exception:
            clicked = 0
        total += int(clicked or 0)
        if not clicked:
            break
        # Continue as soon as the clicked expanders collapse/disappear.
        _wait_signal(page, EXPANDER_COUNT_JS, {"pattern": EXPAND_PATTERN}, before,
                     timeout_ms=budget_ms)
    return total


def _scroll_bottom(page):
    try:
        page.evaluate(
            "() => { const d = document.scrollingElement || document.documentElement; "
            "if (d) { window.scrollTo(0, d.scrollHeight); d.scrollTop = d.scrollHeight; } }"
        )
    except Exception:
        pass


def _scroll_state(page) -> int:
    try:
        return int(page.evaluate(
            "() => (document.scrollingElement || document.documentElement).scrollHeight"))
    except Exception:
        return 0


def _new_page(ctx):
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.set_default_timeout(25_000)
    try:
        page.bring_to_front()
    except Exception:
        pass
    return page


def _cap_comments(post: dict, max_comments: int):
    if max_comments and max_comments > 0:
        if len(post.get("comments", [])) > max_comments:
            post["comments"] = post["comments"][:max_comments]


def _key_selector(key: str) -> str:
    safe = (key or "").replace('"', "").replace("\\", "")
    return f'[data-fb-skill-key="{safe}"]'


def _derive_page_name(meta: dict, url: str = "") -> str:
    """Best-effort page name. The page <h1> is often 'Notifications' because
    Facebook renders hidden panels first; prefer the cleaned document title or
    the URL slug in that case."""
    h1 = X.clean_text(meta.get("name") or "")
    title = X.clean_text(meta.get("title") or "")
    t = re.sub(r"^\(\d+\+?\)\s*", "", title)
    t = re.sub(r"\s*\|\s*Facebook\s*$", "", t).strip()
    if not h1 or h1.lower() in ("notifications", "facebook"):
        h1 = t if t and t.lower() != "facebook" else ""
    if not h1:
        m = re.search(r"facebook\.com/([^/?#]+)", url or meta.get("url") or "")
        if m and m.group(1).lower() not in (
            "photo", "posts", "permalink.php", "watch", "reel", "story.php", "groups",
        ):
            h1 = m.group(1)
    return h1


def _refine_page_name(page_name: str, url: str, order: list[str], posts: dict) -> str:
    """If the header/title never resolved, use the dominant post author.

    Some page timelines keep the placeholder "(N) Facebook" title, leaving only
    the URL slug. Post cards carry the real page name much more reliably.
    """
    m = re.search(r"facebook\.com/([^/?#]+)", url or "")
    slug = (m.group(1) if m else "").lower()
    if page_name and page_name.lower() != slug:
        return page_name
    counts: dict[str, int] = {}
    for key in order:
        author = X.clean_text(posts[key].get("author") or "")
        if author:
            counts[author] = counts.get(author, 0) + 1
    if counts:
        best = max(counts.items(), key=lambda kv: kv[1])[0]
        if best:
            return best
    return page_name


def _merge_enrichment(p: dict, sub: dict):
    """Fold a permalink-page extraction into the feed card data."""
    if len(sub.get("text", "")) > len(p.get("text", "")):
        p["text"] = sub["text"]
        p["truncated"] = False
    if sub.get("date_text") and not p.get("date_text"):
        p["date_text"] = sub["date_text"]
        p["date_iso"] = sub["date_iso"]
        p["date_is_approx"] = sub["date_is_approx"]
    if not p.get("url") and sub.get("url"):
        p["url"] = sub["url"]
    if not p.get("post_id") and sub.get("post_id"):
        p["post_id"] = sub["post_id"]
    for field in ("reactions", "comments_reported", "shares"):
        if sub.get(field) is not None and p.get(field) is None:
            p[field] = sub[field]
    X.merge_post(p, sub)


def _needs_enrichment(p: dict, max_comments: int) -> bool:
    if not p.get("url"):
        return False
    reported = p.get("comments_reported")
    return bool(
        p.get("truncated")
        or (reported is not None and reported > len(p.get("comments", [])))
        or (reported is None and bool(p.get("url")))
    )


def _enrich_post_on_page(page, p: dict, ref: datetime, *, max_comments: int,
                         max_scrolls: int, delay: float, log=_log_silent) -> list[str]:
    """Enrich one post dict in place using an already-open page. Returns warnings."""
    warns: list[str] = []
    try:
        _goto(page, p["url"], log=log)
        sub, _sub_meta = _collect_post_from_page(
            page,
            ref,
            _target_post_id(p["url"]) or p.get("post_id") or "",
            max_comments=max_comments,
            max_scrolls=max_scrolls,
            delay=delay,
            expand_comments=True,
            log=log,
        )
        if sub:
            _merge_enrichment(p, sub)
        else:
            warns.append(
                f"Could not extract permalink content for post {p.get('url')} "
                "(kept feed data)."
            )
    except (SessionExpired, SecurityCheck):
        raise
    except Exception as exc:
        warns.append(f"Could not enrich post {p.get('url')}: {type(exc).__name__}")
    return warns


def _enrich_worker(items, state, headless, ref, max_comments, max_scrolls, delay, log):
    """Worker: own browser context reusing the logged-in cookies."""
    warns: list[str] = []
    with sync_playwright() as pw:
        browser, bctx = S.launch_browser_context(pw, state, headless=headless)
        try:
            page = bctx.pages[0] if bctx.pages else bctx.new_page()
            page.set_default_timeout(25_000)
            for p in items:
                warns.extend(_enrich_post_on_page(
                    page, p, ref, max_comments=max_comments,
                    max_scrolls=max_scrolls, delay=delay, log=log))
        finally:
            try:
                browser.close()
            except Exception:
                pass
    return warns


def _enrich_parallel(ctx, items, state, *, headless, ref, max_comments,
                     max_scrolls, delay, workers, log) -> list[str]:
    """Run permalink enrichment across parallel worker browsers."""
    n = max(1, min(int(workers), len(items)))
    # Interleave so each worker gets a fair mix of posts.
    chunks = [items[i::n] for i in range(n)]
    warns: list[str] = []
    with ThreadPoolExecutor(max_workers=n) as ex:
        futures = [
            ex.submit(_enrich_worker, chunk, state, headless, ref, max_comments,
                      max_scrolls, delay, log)
            for chunk in chunks if chunk
        ]
        for fut in futures:
            warns.extend(fut.result())
    return warns


def _enrich_sequential(ctx, items, ref, *, max_comments, max_scrolls,
                       delay, log) -> list[str]:
    warns: list[str] = []
    for p in items:
        log(f"Enriching post {p.get('post_id') or (p.get('url') or '')[-40:]}")
        tab = None
        try:
            tab = ctx.new_page()
            tab.set_default_timeout(25_000)
            warns.extend(_enrich_post_on_page(
                tab, p, ref, max_comments=max_comments,
                max_scrolls=max_scrolls, delay=delay, log=log))
        finally:
            if tab is not None:
                try:
                    tab.close()
                except Exception:
                    pass
    return warns


# ---------------------------------------------------------------------------
# Public API: page
# ---------------------------------------------------------------------------
def scrape_page(
    url: str,
    *,
    max_posts: int = 20,
    max_comments: int = 50,
    max_replies: int = 0,
    max_scrolls: int = 15,
    headless: bool = True,
    delay: float = 1.0,
    expand_comments: bool = True,
    workers: int = 3,
    log=_log_silent,
) -> dict:
    """Collect posts (+ comments) from a Facebook Page / profile timeline URL."""
    ref = datetime.now(timezone.utc)
    warnings: list[str] = []

    with sync_playwright() as pw:
        ctx = S.launch_context(pw, headless=headless)
        try:
            if not S.has_login_cookie(ctx):
                S.restore_state_if_needed(ctx)
            if not S.has_login_cookie(ctx):
                raise SessionExpired(
                    "No authenticated Facebook session found. Run `fb login` first."
                )

            page = _new_page(ctx)
            _goto(page, url, log=log)
            meta = _wait_page_identity(page)

            page_name = _derive_page_name(meta, url)

            posts: dict[str, dict] = {}
            order: list[str] = []
            stale = 0

            # --- Phase 1: discover posts by scrolling only (no clicks in the feed) ---
            poll_ms = int(600 + delay * 400)
            for step in range(max_scrolls + 1):
                raw = page.evaluate(X.EXTRACT_JS) or []
                new_count = 0
                for r in raw:
                    if len(order) >= max_posts:
                        break
                    p = X.normalize_post(r, ref, page_name)
                    if not p["key"]:
                        continue
                    if p["key"] in posts:
                        X.merge_post(posts[p["key"]], p)
                    else:
                        if not p["text"] and not p["url"]:
                            continue
                        posts[p["key"]] = p
                        order.append(p["key"])
                        new_count += 1
                log(f"Scroll {step + 1}/{max_scrolls + 1}: {len(order)} posts, {new_count} new")

                if len(order) >= max_posts:
                    break

                before = _feed_signal(page)
                _scroll_bottom(page)
                after = _wait_signal(page, FEED_SIGNAL_JS, CARD_SELECTOR, before,
                                     timeout_ms=poll_ms)
                page.wait_for_timeout(_jitter(200))
                height = after[0] if isinstance(after, list) and len(after) > 0 else 0
                if height == (before[0] if isinstance(before, list) and before else 0) and new_count == 0:
                    stale += 1
                    if stale >= 2:
                        log("Reached end of feed (no new posts).")
                        break
                else:
                    stale = 0

            # --- Phase 2: enrich posts that need full text / more comments ---
            page_name = _refine_page_name(page_name, url, order, posts)
            if expand_comments and max_comments > 0:
                targets = [posts[k] for k in order if _needs_enrichment(posts[k], max_comments)]
                enrich_scrolls = min(max_scrolls, 6)

                if not targets:
                    log("No posts need permalink enrichment.")
                elif workers and int(workers) > 1 and len(targets) > 1:
                    log(f"Enriching {len(targets)} posts with "
                        f"{min(int(workers), len(targets))} workers")
                    done = False
                    try:
                        state = ctx.storage_state()
                        warnings.extend(_enrich_parallel(
                            ctx, targets, state, headless=headless, ref=ref,
                            max_comments=max_comments, max_scrolls=enrich_scrolls,
                            delay=delay, workers=workers, log=log))
                        done = True
                    except (SessionExpired, SecurityCheck):
                        raise
                    except Exception as exc:
                        warnings.append(
                            f"Parallel enrichment failed ({type(exc).__name__}); "
                            "falling back to sequential enrichment."
                        )
                    if not done:
                        warnings.extend(_enrich_sequential(
                            ctx, targets, ref, max_comments=max_comments,
                            max_scrolls=enrich_scrolls, delay=delay, log=log))
                else:
                    warnings.extend(_enrich_sequential(
                        ctx, targets, ref, max_comments=max_comments,
                        max_scrolls=enrich_scrolls, delay=delay, log=log))

            posts_list = []
            for key in order:
                p = posts[key]
                _cap_comments(p, max_comments)
                p["comments_collected"] = len(p["comments"])
                posts_list.append(p)

            if not posts_list:
                warnings.append(
                    "No posts were extracted; markup may have changed or content is unavailable."
                )

            return {
                "kind": "page",
                "source_url": url,
                "page": {
                    "name": page_name,
                    "title": X.clean_text(meta.get("title") or ""),
                    "final_url": X.canonical_url(meta.get("url") or url),
                },
                "posts": posts_list,
                "warnings": warnings,
                "options": {
                    "max_posts": max_posts,
                    "max_comments": max_comments,
                    "max_replies": max_replies,
                    "max_scrolls": max_scrolls,
                    "headless": headless,
                    "workers": workers,
                },
                "scraped_at": ref.replace(microsecond=0).isoformat(),
            }
        finally:
            try:
                ctx.close()
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Public API: single post
# ---------------------------------------------------------------------------
def _target_post_id(url: str) -> str:
    for pat in (
        r"/posts/([^/?#]+)",
        r"[?&]story_fbid=([^&#]+)",
        r"/permalink/([^/?#]+)",
        r"/videos/([^/?#]+)",
        r"[?&]fbid=([^&#]+)",
    ):
        m = re.search(pat, url)
        if m:
            return m.group(1)
    return ""


def _pick_target(raw_posts: list[dict], target_id: str) -> dict | None:
    if not raw_posts:
        return None
    if target_id:
        for r in raw_posts:
            if r.get("post_id") == target_id:
                return r
        for r in raw_posts:
            if target_id in (r.get("url") or ""):
                return r
    with_text = [r for r in raw_posts if (r.get("text") or "").strip()]
    pool = with_text or raw_posts
    return max(pool, key=lambda r: (len(r.get("comments") or []), -raw_posts.index(r)))


def _collect_post_from_page(
    page,
    ref: datetime,
    target_id: str,
    *,
    max_comments: int,
    max_scrolls: int,
    delay: float,
    expand_comments: bool,
    log=_log_silent,
) -> tuple[dict | None, dict]:
    """Extract one post + its comments from an already-open post page."""
    meta = {}
    try:
        meta = page.evaluate(X.PAGE_META_JS) or {}
    except Exception:
        pass
    page_name = _derive_page_name(meta, page.url)

    best: dict | None = None
    target_key = ""
    last_count = -1
    no_progress = 0
    poll_ms = int(600 + delay * 450)

    for step in range(max_scrolls + 1):
        raw = page.evaluate(X.EXTRACT_JS) or []
        chosen = _pick_target(raw, target_id)
        if chosen:
            p = X.normalize_post(chosen, ref, page_name)
            if best is None:
                best = p
            else:
                X.merge_post(best, p)
                if len(p.get("text", "")) > len(best.get("text", "")):
                    best["text"] = p["text"]
                    best["truncated"] = p.get("truncated", False)
            target_key = chosen.get("key") or target_key

        count = len(best["comments"]) if best else 0
        log(f"Comment round {step + 1}/{max_scrolls + 1}: {count} comments")
        if max_comments and count >= max_comments:
            break

        clicked = 0
        if expand_comments and target_key:
            sel = _key_selector(target_key)
            sig_before = _comment_signal(page, sel)
            clicked = _expand(page, root_selector=sel, rounds=2, delay=delay, log=log)
            if clicked:
                _wait_signal(page, COMMENT_SIGNAL_JS, sel, sig_before, timeout_ms=poll_ms)
                raw2 = page.evaluate(X.EXTRACT_JS) or []
                chosen2 = _pick_target(raw2, target_id)
                if chosen2:
                    p2 = X.normalize_post(chosen2, ref, page_name)
                    if best is None:
                        best = p2
                    else:
                        X.merge_post(best, p2)
                count = len(best["comments"]) if best else 0

        if count == last_count and clicked == 0:
            no_progress += 1
        else:
            no_progress = 0
        last_count = count

        if no_progress >= 2:
            break
        if max_comments and count >= max_comments:
            break

        sel = _key_selector(target_key) if target_key else None
        sig_before = _comment_signal(page, sel) if sel else 0
        _scroll_bottom(page)
        if sel:
            _wait_signal(page, COMMENT_SIGNAL_JS, sel, sig_before, timeout_ms=poll_ms)
        else:
            page.wait_for_timeout(_jitter(poll_ms))

    return best, meta


def scrape_post(
    url: str,
    *,
    max_comments: int = 200,
    max_replies: int = 0,
    max_scrolls: int = 20,
    headless: bool = True,
    delay: float = 1.0,
    expand_comments: bool = True,
    log=_log_silent,
) -> dict:
    """Collect one Facebook post with its comments and nested replies."""
    ref = datetime.now(timezone.utc)
    warnings: list[str] = []
    target_id = _target_post_id(url)

    with sync_playwright() as pw:
        ctx = S.launch_context(pw, headless=headless)
        try:
            if not S.has_login_cookie(ctx):
                S.restore_state_if_needed(ctx)
            if not S.has_login_cookie(ctx):
                raise SessionExpired(
                    "No authenticated Facebook session found. Run `fb login` first."
                )

            page = _new_page(ctx)
            _goto(page, url, log=log)

            best, meta = _collect_post_from_page(
                page,
                ref,
                target_id,
                max_comments=max_comments,
                max_scrolls=max_scrolls,
                delay=delay,
                expand_comments=expand_comments,
                log=log,
            )

            page_name = _derive_page_name(meta, url)
            post_author = X.clean_text((best or {}).get("author") or "")

            if best is None:
                warnings.append("No post content could be extracted from this URL.")
                best = {
                    "key": "",
                    "post_id": target_id,
                    "url": X.canonical_url(url),
                    "author": page_name,
                    "text": "",
                    "truncated": False,
                    "date_text": "",
                    "date_iso": None,
                    "date_is_approx": False,
                    "reactions": None,
                    "comments_reported": None,
                    "shares": None,
                    "comments": [],
                }

            # Prefer the user-supplied permalink when it clearly points at a post,
            # rather than a photo URL derived from a comment anchor.
            if best is not None and target_id and re.search(
                r"/posts/|/permalink/|story_fbid=|/videos/|/reel/", url or ""
            ):
                best["url"] = X.canonical_url(url)

            _cap_comments(best, max_comments)
            best["comments_collected"] = len(best["comments"])

            return {
                "kind": "post",
                "source_url": url,
                "page": {
                    "name": post_author or page_name,
                    "title": X.clean_text(meta.get("title") or ""),
                    "final_url": X.canonical_url(meta.get("url") or url),
                },
                "posts": [best],
                "warnings": warnings,
                "options": {
                    "max_comments": max_comments,
                    "max_replies": max_replies,
                    "max_scrolls": max_scrolls,
                    "headless": headless,
                },
                "scraped_at": ref.replace(microsecond=0).isoformat(),
            }
        finally:
            try:
                ctx.close()
            except Exception:
                pass
