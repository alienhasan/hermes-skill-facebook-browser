# Facebook DOM extraction & offline verification

Depth notes for `scripts/fb_extract_js.py`, `scripts/fb_extract.py`,
`scripts/fb_scrape.py`, and how to prove the pipeline works.

Facebook ships two markup variants (legacy and the 2026 feed); both are handled.

## Selector map (best-effort, Facebook obfuscates classes)

| Target | Legacy markup | 2026 markup |
|---|---|---|
| Post container | top-level `div[role="article"]` (>20 chars text) | `div[data-virtualized="false"]` that contains a message element + action bar; message elements alone: `[data-ad-preview="message"]`, `[data-ad-comet-preview="message"]` (skip messages wrapped in `a[role="link"]` = featured cards) |
| Post text | `[data-ad-preview="message"]` / `[data-ad-comet-preview="message"]` | same |
| Post URL / ID | anchors to `/posts/`, `/permalink/`, `story_fbid=`, `/videos/`, `fbid=` | post permalink often exists only on comment links (`.../posts/<id>?comment_id=...`): strip `comment_id`/`__cft__`/`__tn__`, keep URLs containing `/posts/`, `/permalink/`, `/videos/`, `story_fbid=`, `fbid=` |
| Timestamp | `<abbr>`/`<time>` + timestamp-anchor aria-label/text | scan header elements outside comment articles; absolute date text or `aria-label`/`title`; often absent from feed cards (permalink pages expose it) |
| Metrics | `aria-label` like `N reactions/comments/shares` | `aria-label` like `Comment on X's post, 19 comments`, `Share X's post, 13 shares`; reactions from the `React with ... to ... post` button text or sum of `Like: N people` labels |
| Author | `h2/h3/h4 a`, `strong a`, `a strong` | first non-comment anchor before the message (`aria-label` or text), excluding `view comment`/metrics labels |
| Comments | nested `div[role="article"]` | flat `div[role="article"][aria-label="Comment by <name> <time>" | "Reply by <name> to <parent>'s comment <time>"]` |
| Comment depth | count of ancestor comment articles | `Reply by` → depth 1; ancestor count otherwise |
| Comment date | comment-link `aria-label`/text | hidden absolute date div (`Thursday, December 24, 2026 at 9:00 AM`) preferred, else relative link label (`2h, 2 hours ago, view comment` → `2h`) |
| Comment link | `a[href*="comment_id="]` | same, prefer `/posts/…?comment_id=…` |

## Extraction rules that matter

- **Scope leaf text to its owning article.** Skip any `div[dir="auto"]` leaf whose
  nearest `div[role="article"]` ancestor is not the container being extracted,
  otherwise a nested reply's text leaks into the parent comment or post text.
- **Leaf filter:** skip elements that contain another `dir="auto"` node, text
  inside anchors, standalone dates/counts, and UI noise (`Like`, `Comment`,
  `Share`, `Reply`, `See more`, `Most relevant`, `·`, `Author`).
- **Tree building** happens in Python from DOM-ordered flat comments + `depth`
  (stack pop while `stack[-1].depth >= depth`).
- **Dates:** store raw `date_text` + `date_iso`. Relative times (`2h`, `Yesterday`)
  become approximate timestamps (`date_is_approx: true`).
- **Metrics are best-effort:** leave `null` instead of guessing.
- **Never click in the feed.** In the 2026 markup, clicking "See more" or
  "View more comments" on a feed card opens a post modal/navigates, and clicking
  the post's `Comment` action opens a dialog. Page scraping therefore:
  1. discovers posts by scrolling only (no clicks),
  2. enriches posts that are truncated or have more reported comments by opening
     their permalink in a second tab of the same session and scraping there.
- **Permalink/post scraping** clicks only inline expanders (pattern in
  `EXPAND_PATTERN`: `view … comments/replies`, `more comments`, `N replies`,
  `view hidden comments`, `see more`), scoped to the post card via
  `[data-fb-skill-key="<key>"]`. Clicked elements get `data-fb-skill-clicked`
  so loops are idempotent; nothing is typed or submitted.
- **Replies:** when Facebook renders reply articles (`Reply by X to Y's
  comment`), they are collected with `depth: 1` and nested by the tree builder.
  Some feed-level "View N replies" controls are plain `div`s without
  `role="button"` and may not respond to scripted clicks; permalink pages are
  the reliable source for replies.
- **Page name:** never trust the first `<h1>` — Facebook renders hidden panels
  (Notifications, dialogs) ahead of the header — and never trust the first paint:
  while the timeline hydrates `document.title` is the placeholder `"(N) Facebook"`.
  `_wait_page_identity()` polls `PAGE_META_JS` until title/name is real, then
  `_refine_page_name()` falls back to the dominant post author when only the URL
  slug resolved. Skip route segments (`photo`, `posts`, `reel`, `watch`,
  `permalink.php`, `story.php`, `groups`); for a post scrape prefer the post's
  extracted author name.
- **Canonical links:** keep `comment_id` on comment links (profile-URL comment
  permalinks would otherwise collapse distinct comments into one dedupe key);
  strip `comment_id`, `__cft__`, `__tn__` only when deriving the post permalink.
  In `fb post`, overwrite the extracted URL with the user-supplied permalink when
  it contains `/posts/`, `/permalink/`, `story_fbid=`, `/videos/` or `/reel/`.
- **Known gaps:** `/photo/?fbid=…` permalinks do not expose the comment panel
  (feed data is kept and a warning is emitted); feed cards often have no post
  date; hidden comments ("View hidden comments") may not all load.

## Speed internals (why it is fast, and what to preserve)

| Mechanism | Where | Why it matters |
|---|---|---|
| Adaptive waits | `_wait_signal(page, JS, arg, baseline, timeout_ms)` in `fb_scrape.py`; signals `FEED_SIGNAL_JS` (scrollHeight + card count), `COMMENT_SIGNAL_JS` (comment/reply article count scoped to the card, falling back to document), `EXPANDER_COUNT_JS` (visible expanders matching `EXPAND_PATTERN`) | Actions resume as soon as the DOM reacts; `--delay` is only the poll budget, not a sleep |
| Navigation settle | `_goto()` → `_wait_for_posts()` (polls card selector, 300ms settle) instead of a 1.8–2.7s fixed sleep | Saves ~2s per page load |
| Page identity | `_wait_page_identity()` polls `PAGE_META_JS` until title/name is not `"(N) Facebook"`; `_refine_page_name()` falls back to the dominant post author over the URL slug | Prevents the `"(5) Facebook"` / bare-slug page-name bugs that show up once fixed sleeps are removed |
| Engine-level media block | `fb_session._browser_args()` (`imagesEnabled=false`, `--disable-remote-fonts`, autoplay gesture policy) | Faster, lighter page loads with zero per-request Python round-trips |
| Parallel enrichment | `_enrich_parallel()` + `_enrich_worker()`; each worker = own `sync_playwright()`, own non-persistent context seeded with `ctx.storage_state()` | Turns N sequential permalink opens into ceil(N/workers) batches; profile dir is never shared between threads |
| Aggressive stop conditions | phase-1 `stale >= 2`, comment loop `no_progress >= 2`, enrichment `max_scrolls = min(max_scrolls, 6)` | Avoids paying for rounds that add nothing |

Do **not** add `page.wait_for_timeout(2000)`-style waits back in; if a step is
flakey, extend the poll budget or the signal list. Timing sanity (this machine,
headless, WSL): `fb status` ≈ 4s, single `fb post` ≈ 8s, 2-post `fb page` ≈ 15s,
12-post page with 8 enrichments and `--workers 3` ≈ 40s.

## Verifying without a Facebook login

1. **Offline fixture tests** (extraction + normalisation + export):

   ```bash
   cd ~/.hermes/skills/social-media/facebook-browser
   V=~/.local/share/facebook-browser/venv/bin/python   # created by scripts/setup.sh
   $V tests/test_extract_fixture.py       # legacy markup
   $V tests/test_new_dom_fixture.py       # 2026 markup (virtualized card, aria metrics, reply)
   ```

   Expected: `FIXTURE TEST PASSED` and `NEW-DOM FIXTURE TEST PASSED`.

2. **Wall detection against live Facebook** (throwaway `FB_DATA_DIR`): inject a
   persistent fake `c_user` cookie (`expires` in the future — session cookies are
   not persisted by persistent profiles), then run `fb status --json`. Expected:
   `session_present: true`, `wall: "login"`, `status: "expired"`, exit 2. The
   invalid cookie is cleared by Facebook on navigation, so a later scrape reports
   `no_session` — both mean "run `fb login`".

3. **Login-window smoke test** (does not log in): `fb login --timeout 10 --json`
   opens a headed window, creates the profile dir (0700), exits 2 with
   `logged_in: false`.

4. **Live check with a real session:** `fb page <page> --max-posts 2 --max-comments 5`
   and `fb post <permalink> --max-comments 8`; confirm `posts`/`comments` counts,
   non-empty `files`, and sensible `warnings`.
