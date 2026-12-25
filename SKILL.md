---
name: facebook-browser
description: Use when scraping Facebook pages/posts with saved login.
tags: [facebook, playwright, scraping, browser-automation, session]
related_skills: []
---

# Facebook Browser Automation

Read-only Facebook scraping with Playwright using a **manual login + persistent
browser profile**. The user logs in once by hand; future runs reuse the saved
session without re-login. No posting, commenting, messaging, liking, or account
modification is ever performed. CAPTCHA / checkpoints are never bypassed.

## When to use

- The user gives a Facebook **Page/Profile URL** and wants posts, dates, text,
  URLs, comments/replies and public engagement metrics.
- The user gives a Facebook **Post URL** and wants the post + comments/replies.
- The user wants a page's **About / Contact info** (business email, phone,
  location, links) — see `references/page-contact-info.md`. The About tab often
  does not render and its Contact info section stays collapsed; the reliable
  source is the `/directory_contact_info` tab, with the page intro sometimes
  carrying a `For Commercial Purposes: <email>` line.
- The user wants to check, refresh, log out of, or delete the saved session.

Scope: the built-in commands cover timelines, posts and comments, plus
`fb about` for a page's public contact email. For phone numbers, location and
the full Contact info table, use `references/page-contact-info.md` (or fall
back to it when `fb about` finds nothing).

## Skill files

```
scripts/fb              CLI launcher (resolves the Playwright venv)
scripts/fb.py           CLI argument parsing + exit codes
scripts/fb_session.py   login / status / logout / delete-session, profile paths
scripts/fb_scrape.py    page + post scraping (scroll, expand comments, limits)
scripts/fb_extract_js.py  DOM extraction JavaScript (legacy + 2026 DOM)
scripts/fb_extract.py   normalisation / date parsing / comment trees
scripts/fb_export.py    JSON / CSV / Markdown writers
scripts/fb_about.py     About/contact email extraction
scripts/setup.sh        one-time venv + dependency install
tests/                  offline fixture tests + About-helper unit tests (no login needed)
requirements.txt        playwright==1.62.0
README.md               install, usage, verification, security notes
```

Runtime data (never committed): `~/.local/share/facebook-browser/`
- `profile/` persistent Chromium profile (cookies, localStorage) — mode 0700
- `session_state.json` storage-state backup — mode 0600
- `outputs/` exported JSON/CSV/MD files
- `venv/` Playwright venv created by `scripts/setup.sh`

Override the data dir with `FB_DATA_DIR=/path`.

Public repo (source of truth for this skill):
https://github.com/alienhasan/hermes-skill-facebook-browser — install with
`git clone <repo> ~/.hermes/skills/social-media/facebook-browser` then
`bash scripts/setup.sh`. `hermes skills install <raw SKILL.md URL>` only fetches
SKILL.md and would leave `scripts/` and `tests/` behind, so never recommend it
for this skill.

## Commands

All commands go through the launcher (absolute path):

```bash
FB=~/.hermes/skills/social-media/facebook-browser/scripts/fb
```

### 1. Login (manual, headed)

```bash
$FB login
```

Opens a visible Chromium window on facebook.com. Tell the user to log in by
hand and then **close the window**. The command detects the `c_user` cookie,
saves the session, and keeps the window open until the user closes it (it also
re-checks cookies on close, so a login completed inside the polling interval is
not lost). Before exiting it reopens a headless context from the profile and
navigates live to confirm Facebook actually accepts the session: exit code `0`
only when that check passes. If it reports "Cookies were saved, but Facebook
did not accept them", the login did not produce a usable session — log in
again rather than scraping. Never ask for the user's password or type
credentials.

If the profile is already validly signed in, the command skips the window and
reports `Already signed in; session verified.` — don't open a login window
pointlessly.

### 2. Session status

```bash
$FB status --json
```

Exit code `0` = valid session. `2` = no session / expired / rejected →
ask the user to run `$FB login`. `status: verification_required` = user must
complete a CAPTCHA/checkpoint manually via `$FB login`;
`status: profile_in_use` = another Chromium holds the profile (message lists
PIDs) — close it and retry.

`status` proves validity with a live navigation and reports `reason`
(`ok`, `login`, `checkpoint`, `captcha`, `cookies_rejected`, `not_loaded`,
`no_session`), plus `restored_from_backup` and `backup_discarded`. If the
backup was rejected and discarded, the saved session is dead: log in again
instead of re-running `status` in a loop. `session_present` is computed after
navigation, so it can no longer say "present" while `logged_in` is false.

### 3. Scrape a Page timeline

```bash
$FB page "https://www.facebook.com/<page>" \
  --max-posts 20 --max-comments 50 --max-scrolls 15 --format all
```

### 4. Scrape a single Post (comments + replies)

```bash
$FB post "https://www.facebook.com/<page>/posts/<id>" \
  --max-comments 200 --max-scrolls 20 --format all
```

Useful flags (both `page` and `post`):
- `--max-comments N` per post (page) / total (post), default 50
- `--max-replies N` cap replies per comment thread in exports (0 = all)
- `--max-scrolls N` scroll/expansion rounds, default 15
- `--workers N` parallel browsers for permalink enrichment in `page` scrapes
  (default 3; `1` = sequential). Each worker is a small non-persistent context
  that reuses the logged-in cookies, so the persistent profile is never locked.
- `--delay SECONDS` **upper bound** for adaptive DOM polls, with jitter,
  default 1.0 (it is no longer a fixed sleep between actions)
- `--format all|json,csv,md`
- `--out DIR` / `--name STEM` export location and filename
- `--headed` show the browser (default headless)
- `--no-expand-comments` skip clicking "view more comments/replies"
- `--json` machine-readable output only (always used for scrape summaries)

### 5. Extract Page contact information (About and other sections)

`fb page` and `fb post` read the timeline, not the About/Contact info tab.
Use `fb about` when the user wants a public Page's business contact details.

```bash
$FB about "https://www.facebook.com/<page>"
$FB about "https://www.facebook.com/<page>/about" --json
```

**What it does:** with a verified session, it opens up to three URLs — the page
root, `/about`, and `/directory_contact_info` — saves each rendered page to
`outputs/about_<slug>_<n>.txt`, and returns any email addresses found (with a
snippet and the source URL). Exit codes: `0` = at least one email, `2` = not
logged in (run `fb login`), `1` = other failure.

The command returns emails only. For phone numbers, websites and addresses,
read the saved text files using the patterns below — do not infer them.

#### Page sections and where contact details live

- **Intro / header** — page name, category, follower count, and often one
  business line such as `For Commercial Purposes: email@...`; sometimes the
  primary link or a "Message" button.
- **About tab** — Bio, Category, Details, Links, Work, and Contact info.
- **Details / Contact info** — the usual place for a street address, phone,
  website and opening hours; may be collapsed or require "See more".
- **Links** — the official website and social profiles (e.g. Instagram).
- **Page transparency** — publisher/owner metadata; not a contact method.
- **Photos / Reels / Followers / Reviews** — content, not contact details.

The About tab can be very short (a few hundred characters) while the main page
carries Details/Links. Check both; the command saves all three pages' text for
this reason.

#### Navigating and collecting

1. Run `fb about <url>` (root or `/about`); it tries all three candidates and
   writes a text file for each.
2. Read the text files. For anything the command does not return (phone,
   website, address), use the patterns below and keep the surrounding snippet.
3. If a section is collapsed, expand it read-only: "See more", "Contact info",
   "Details", "Links", "See all". Re-read after expanding. Do not click
   anything that posts, messages, or submits a form.
4. If the About tab is sparse or a field is missing, check the main page intro
   and Details; mobile and desktop layouts differ, and some Pages expose
   contact details only after expansion.
5. URL variants: `/<page>`, `/<page>/about`, `/<page>/directory_contact_info`,
   `?sk=about`, `profile.php?id=<id>`. The command already tries the first
   three; use the others manually if needed.
6. Wait for the page to hydrate (no skeleton text) before extracting. A short
   or unchanged page may still be loading.

#### Email addresses

- **Where:** the intro line ("For Commercial Purposes: ..."), Contact info,
  Bio, sometimes Details.
- **How:** the command returns them. To find more, scan the saved text with
  `[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}`, de-duplicate, and keep the
  order of first appearance.
- **Read them correctly:** a "For Commercial Purposes" address is the Page's
  business contact, not necessarily general support. Role addresses
  (info@, inquiries@) are still valid; personal addresses may belong to a
  representative. List every address with its snippet; do not guess
  first.last@domain or treat the site's domain as an email.

#### Phone numbers

- **Where:** Contact info / Details / About, occasionally the intro.
- **How:** look for labels `Phone`, `Mobile`, `Phone number`, `WhatsApp`,
  `Cell`. Accept international (+country code) and local forms. Keep the
  original and a normalized digit form (7-15 digits). Require a phone label or
  a leading `+`; do not pull numbers out of posts, post IDs, dates or follower
  counts. If no labelled number exists, report "not published" — do not infer
  from an area code or a website.

#### Website URLs

- **Where:** Links / Details / Contact info; often one official site plus
  social profiles.
- **How:** collect `http(s)://...`, `www....`, and bare domains with common
  TLDs (`.com`, `.org`, `.net`, `.edu`, `.gov`, `.io`, `.bd`, etc.). Exclude
  Facebook internal domains (`facebook.com`, `fbcdn.net`, `fbsbx.com`) and
  de-duplicate. Label the official website versus social profiles.
- **Watch for noise:** the main page includes post content, so a domain in a
  post headline (e.g. a news site) is not the Page's website. Verify against
  Links/Details before reporting.

#### Business addresses

- **Where:** Details / Contact info; sometimes a street address, often only
  city/country (e.g. `Dhaka, Bangladesh`), sometimes hours.
- **How:** read labelled `Address`, `Street address`, `Located in`,
  `Location`. If only city/country is shown, report it as a location, not a
  street address. Do not infer a street, zip or phone from the city, area code
  or page name. If nothing is shown, report "not published".
- Expansion may be required; if it does not render, say so rather than guessing.

#### Other relevant contact information

- Category (e.g. Artist), Work/Company, page name/verification, opening hours,
  and any explicitly listed links. "Message" is an action, not an address.
- Record only public, Page-level business information. Do not collect private
  individuals' details or anything that requires a login/agreement.

#### Handling missing information

- Distinguish three cases: **not published**, **not loaded / needs expansion**,
  and **wrong tab**. Only the first is a genuine "no".
- An empty command result means it found no email — not that the Page has no
  contact details. Confirm in the saved text and the other candidates.
- If a field is absent after checking the intro, About, Details, Links and all
  three saved pages, report "not published" and list where you looked.
- Never infer an email format, phone number, or address from the Page name,
  domain, handle, or city.
- If login/checkpoint/`profile_in_use` blocks the read (exit 2/3), fix the
  session first; a login wall is not evidence of missing contact info.

#### Reporting accurately

- Quote the snippet and name the section and source URL for every value.
- Label commercial vs general contact, and Page-stated vs inferred (prefer not
  inferred).
- Keep original values; show normalized phone forms alongside, not instead.
- Separate "not published" from "not shown because the page did not render".
- Include the text file paths for audit and list what you checked.
- Public Page business contact only; no private individuals' data.

Report template:

```
Page: Barsha — https://www.facebook.com/BarshaOnline
Sources: About (short), main page intro/Details, /directory_contact_info
Email: email@vmabd.com — "For Commercial Purposes: email@vmabd.com"
Phone: not published
Website: instagram.com — Links (social profile); no official website stated
Address: not published; Details lists location "Dhaka, Bangladesh" (city/country only, no street address)
Other: Category — Artist; 1.9M followers (page-stated)
Files: outputs/about_BarshaOnline_1.txt, ..._2.txt, ..._3.txt
Notes: phone/address absent after checking intro, About, Details and Links;
values read from rendered text, not inferred.
```

#### Troubleshooting

- Exit 2 / login wall: run `fb login`, close, verify, retry.
- `profile_in_use`: another Chromium holds the profile; close it and retry.
- Very short About text: normal for some Pages; use the main page/Details and
  the other saved files.
- Redirects to `/directory_contact_info`: expected; the command follows them.
- Tabs that stay empty: may need expansion or a different locale/desktop view;
  report what rendered rather than filling gaps.

### 6. Logout / delete session

```bash
$FB logout              # clear cookies, keep profile
$FB delete-session --yes # remove profile + saved state (exports kept)
```

## How scraping works (2026 Facebook DOM)

- Feed posts are not `role=article` any more. Cards are detected via
  `[data-ad-preview="message"]` / `div[data-virtualized="false"]`; comments are
  flat `div[role=article][aria-label="Comment by ... | Reply by ..."]`.
- Page scrape phase 1 discovers posts by scrolling **without clicking** (feed
  "See more"/"View more comments" open a modal/navigate, and the "Comment"
  action opens a dialog). Phase 2 enriches posts that need full text or more
  comments by opening their permalink in a second tab of the same session.
- Post scrape opens the permalink, clicks only inline comment/reply expanders
  scoped to the post container, and reads comments with authors/dates/depth.
- Replies ("Reply by X to Y's comment") are captured with `depth` and nested in
  JSON/MD exports when Facebook renders them.
- Known limits: post publication dates are often absent from the 2026 card DOM
  (comment dates and permalink-page dates do work); `/photo/` permalinks do not
  expose the comment panel (feed data is kept and a warning is emitted); hidden
  comments ("View hidden comments") may not all load.

## Speed (how the waits work)

Speed comes from three things, not from skipping content:

1. **Event-driven waits.** After every action (navigate, scroll, click an
   expander) the code polls a cheap DOM signal — card count, comment-node
   count, visible expander count, scroll height — and continues the moment it
   changes. `--delay` only caps those polls (default 1.0s) and adds jitter
   between rounds. There are no fixed "sleep 2s and hope" waits left.
2. **Lightweight pages.** Images, remote fonts and media autoplay are off at the
   Chromium engine level (`--blink-settings=imagesEnabled=false`,
   `--disable-remote-fonts`, autoplay gesture policy) in `fb_session`.
   Extraction is text/DOM only, so nothing needed is lost.
3. **Parallel permalink enrichment.** `page` scrapes fan posts that need full
   text / more comments across `--workers` browsers (default 3), each a
   non-persistent context seeded from `ctx.storage_state()`.

Reference timings on this machine (WSL, headless): page scrape of 12 posts with
8 permalink enrichments ≈ 40s; 2-post page scrape ≈ 15s; single post ≈ 8s;
`fb status` ≈ 4s. If a run is slower than that, Facebook is slow or the feed is
huge — raise `--max-scrolls`/`--max-posts` deliberately, don't add sleeps.

Tuning: `--workers 1` to serialize (gentlest on rate limits), `--delay 0.5` for
faster polling on a quick network, `--delay 2` if Facebook starts throttling.

## Workflow

1. Run `$FB status --json`. If it returns exit code 2 (or `status` != `valid`),
   **stop and ask the user to log in manually** with `$FB login`, then re-check.
   If `reason` is `cookies_rejected` or `backup_discarded` is true, the saved
   session was revoked — do not retry the check; log in once and verify.
2. Run `$FB page <url>` or `$FB post <url>` with the requested limits. Expect
   ~8s for one post and ~15-45s for a page. For anything bigger (many posts,
   high `--max-scrolls`) launch it with `terminal(background=true,
   notify=true)` instead of blocking the turn, and read the JSON summary file
   afterwards. Shell background wrappers (`nohup`, `&`) are rejected by the
   runtime, so use that flag form only.
   If a run was interrupted, check `ls -lt ~/.local/share/facebook-browser/outputs/`
   for the stem before re-running — a partial run may already have written files.
3. Parse the JSON summary printed to stdout: `posts`, `comments`, `files`
   (paths to JSON/CSV/Markdown), `warnings`, `preview`.
4. Read/share the exported files from `files` (JSON has nested comment trees;
   CSV has one row per post and one row per comment with `depth`).
5. Report counts and file paths; never dump cookies, tokens or session files.
   Say which posts/comments could not be retrieved (the `warnings` list) instead
   of silently dropping them.

## Exit codes

- `0` success
- `1` error (navigation failed, export failed, bad args)
- `2` login required / session expired → ask user to run `$FB login`
- `3` manual verification required (CAPTCHA / checkpoint) → ask user to run
  `$FB login` and complete it themselves

## Rules

- **Never** handle, request, print, log or store the user's Facebook password.
- **Never** print cookie values, `session_state.json` contents, or profile DB
  contents. Only cookie names/counts may appear in summaries.
- **Never** attempt to solve or bypass CAPTCHA, checkpoints, or access controls.
  Detect them and hand control back to the user.
- **Read-only**: do not post, comment, like, message, follow, or change account
  settings. Only scroll, expand "view more", and read DOM content.
- Do not collect unnecessary personal information; only post/comment content,
  timestamps, links and visible metrics requested by the user.
- Do not commit session/profile/output files to git.

## Pitfalls (learned in practice)

- **Nested reply text leaks into the parent comment** unless `div[dir="auto"]`
  leaf collection excludes elements whose nearest `div[role="article"]`
  ancestor is not the container being extracted. Apply the same owner-scoping
  to the post-text fallback, otherwise comment text can win the longest-text
  pick. See `references/facebook-dom-extraction.md`.
- **Playwright persistent profiles only persist cookies that have an `expires`
  value.** Session cookies (no expiry) vanish when the context closes, which
  silently breaks any seeded/test session. When seeding a test profile, set
  `expires` in the future — but a future expiry is not proof the Facebook
  session is alive; see `references/session-lifecycle.md`.
- **Cookie presence is not session validity.** Facebook can revoke `c_user`/`xs`
  server-side; they sit in the profile until the next navigation, then get
  cleared, and a future max-age is only an upper bound on liveness. Decide with
  `probe_session()` (live navigation), never a pre-navigation cookie check.
  When a restored backup is rejected, `status` reports `cookies_rejected` and
  discards it so it can't be re-injected; don't loop on the check.
- **A login window must never treat a restored backup cookie as a fresh
  login.** Snapshot a hashed fingerprint of `c_user`/`xs` at startup and count
  a login only when it changes; otherwise a revoked backup gets saved and
  "verified" as a login, and the next run dies in seconds.
- **While a login window is open, `fb status` returns `profile_in_use`** (the
  profile is held). To check whether a login registered, read the profile
  Cookies DB for `c_user`/`xs` rows — names and counts only, never values —
  then close the window so the login command can verify. Don't scrape while it
  is open.
- **A stale Chromium can hold the profile open.** `ensure_profile_free()` scans
  `/proc` for Chrome processes using the profile and fails with
  `status: profile_in_use` (or a login error) instead of writing into a
  contested profile. Close that window and retry.
- **`python3 -m venv` can fail on distro Pythons without `ensurepip`
  (`python3-venv` not installed).** Fall back to the `python3` on PATH that
  bundles pip (the Hermes-bundled interpreter works), then
  `pip install playwright==1.62.0`; Playwright reuses any Chromium already in
  `~/.cache/ms-playwright`. Run `scripts/setup.sh` to do this.
- **Page name is not the first `<h1>` and is not ready at first paint.**
  Facebook renders hidden panels (Notifications) before the header, and while
  the timeline hydrates `document.title` is the placeholder `"(N) Facebook"`.
  Use `_wait_page_identity()` (polls `PAGE_META_JS` until title/name is real)
  and then `_refine_page_name()` (falls back to the dominant post author) —
  never a fixed sleep, and never trust either signal raw. For post exports use
  the post's author name. See `references/facebook-dom-extraction.md`.
- **Keep `comment_id` when canonicalising comment links.** Comment permalinks live on profile URLs too (`/<user>?comment_id=…`); stripping the query collapses distinct comments into one dedupe key. Canonicalise post URLs separately (strip `comment_id`) and prefer the user-supplied permalink over a photo URL derived from comment anchors.
- **Extraction is best-effort by design.** When 0 posts or 0 comments come back,
  report the `warnings` field rather than retrying in a loop; Facebook markup
  changes and some content is not visible to the logged-in account.
- **Never trust the page identity on first paint** (see the page-name pitfall
  above). `_wait_page_identity()` / `_refine_page_name()` exist exactly for
  this; don't drop them when simplifying `scrape_page`.
- **A Page's Contact info is usually on the `/directory_contact_info` tab, not
  in `/about` body text.** The About page renders directory entries (Intro,
  Category, Personal details, Details, Links, Contact info, Privacy...) as
  collapsed sections, so the email/phone appear only when that specific
  directory page is opened — probe it directly instead of concluding there is
  no contact email.
- **Playwright's sync API is not thread-safe per instance.** Parallel
  enrichment gives each worker its own `sync_playwright()` + browser context
  built from `ctx.storage_state()`; never pass the persistent context or a page
  across threads (the persistent profile is single-owner and locks).
- **Don't reintroduce blind sleeps.** Waits are adaptive (`_wait_signal` on cheap
  DOM signals); a fixed `wait_for_timeout(2000+)` per action is what made runs
  take minutes. If a step needs longer, raise the poll budget (`delay`) or
  `--max-scrolls`, not a hardcoded sleep.
- **Images are disabled on purpose.** `--blink-settings=imagesEnabled=false` is
  what keeps page loads short; text/comment extraction never needs pixels. Only
  enable images for a screenshot/inspection task, not for scraping.
- **Never verify with a real scrape before login.** Offline fixture test + the
  planted-cookie `status` check cover extractor, exporter and wall detection
  without touching the user's account.

## Maintenance (public skill repo)

When changing this skill and pushing it: compile every script, run
`tests/test_extract_fixture.py`, `tests/test_new_dom_fixture.py` and
`tests/test_about_extract.py`, then run a live smoke (`$FB status --json` plus
a minimal `fb page` or `fb about`) if the change touches runtime behavior.
The repo is public: keep `profile/`, `session_state.json`, `outputs/` and
`__pycache__/` out of commits, and check the commit for cookie/token values
before pushing.

## References

- `references/facebook-dom-extraction.md` — selector map, extraction rules,
  and offline/live verification recipes.
- `references/session-lifecycle.md` — the two session stores, the live
  verification gate, status semantics, and the diagnosis recipe when a login
  doesn't stick.
- `references/page-contact-info.md` — manual recipe for a page's About/Contact
  info (email/phone/location) when the built-in commands don't cover it.

## Troubleshooting

- `no display` / headed browser fails: ensure WSLg/desktop is available
  (`/tmp/.X11-unix/X0` exists); the launcher sets `DISPLAY=:0` automatically.
- Session keeps expiring: run `$FB status --json` and read `reason`.
  `cookies_rejected` means the saved session (often the backup) is revoked —
  log in fresh and don't re-run the check. `profile_in_use` means another
  Chromium holds the profile — close it and retry. If `login` reports
  "cookies saved but not accepted", the session itself is being revoked: stop
  retrying and investigate before scraping.
- 0 posts extracted: Facebook changed markup or content is restricted; report
  the warning, do not loop forever.
- Markdown/CSV paths are printed as JSON fields in the command summary.

## Verification (no login needed)

```bash
cd ~/.hermes/skills/social-media/facebook-browser
V=~/.local/share/facebook-browser/venv/bin/python   # created by scripts/setup.sh
$V tests/test_extract_fixture.py
$V tests/test_new_dom_fixture.py
$V tests/test_about_extract.py
```

See `references/facebook-dom-extraction.md` for the selector map and how to
verify wall detection with a planted cookie in a throwaway `FB_DATA_DIR`.
