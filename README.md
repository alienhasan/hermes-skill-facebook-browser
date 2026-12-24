# Facebook Browser — Hermes Agent Skill

Manual-login Facebook browser automation for Hermes Agent. Log in to Facebook
once by hand in a dedicated persistent Chromium profile, then reuse the saved
session to scrape Page timelines and Post comment threads into JSON, CSV and
Markdown.

**Read-only:** no posting, commenting, messaging, liking, or account changes.
**No bypassing:** CAPTCHA, checkpoints and login walls are detected and handed
back to you, never bypassed.

## Structure

```
facebook-browser/
├── SKILL.md                 Agent instructions (loaded by Hermes)
├── README.md                This file
├── requirements.txt         playwright==1.62.0
├── .gitignore               Ignores session/profile/output data
├── scripts/
│   ├── fb                   Bash launcher (finds the Playwright venv)
│   ├── fb.py                CLI: login/status/page/post/logout/delete-session
│   ├── fb_session.py        Persistent profile, login, session checks
│   ├── fb_scrape.py         Page & post scraping, scrolling, comment expansion
│   ├── fb_extract_js.py     Extraction JavaScript (legacy + 2026 Facebook DOM)
│   ├── fb_extract.py        Normalisation, date parsing, comment trees
│   ├── fb_export.py         JSON / CSV / Markdown export
│   └── setup.sh             One-time venv + dependency install
├── references/
│   └── facebook-dom-extraction.md  Selector map, rules, verification notes
└── tests/
    ├── fixture_page.html          Legacy Facebook-like feed markup
    ├── test_extract_fixture.py    Offline extractor/exporter test (legacy)
    ├── fixture_new_dom.html       2026-style card markup (aria metrics, reply)
    └── test_new_dom_fixture.py    Offline extractor/exporter test (2026)
```

Runtime data stays outside the skill (never committed):
`~/.local/share/facebook-browser/` — `profile/` (0700), `session_state.json`
(0600), `outputs/` (0700). Override with `FB_DATA_DIR`.

## Installation

Requirements: Linux/Ubuntu (works on WSL2 with WSLg), Python 3.9+, network.

Install the skill into your Hermes skills directory with git (recommended, so
the `scripts/` and `tests/` folders come along — `hermes skills install <url>`
only fetches `SKILL.md`):

```bash
git clone https://github.com/alienhasan/hermes-skill-facebook-browser.git \
  ~/.hermes/skills/social-media/facebook-browser
```

Then create the Playwright venv and download Chromium:

```bash
cd ~/.hermes/skills/social-media/facebook-browser
bash scripts/setup.sh
```

This creates `~/.local/share/facebook-browser/venv`, installs
`playwright==1.62.0`, and downloads Chromium if not already cached.

Manual equivalent:

```bash
python3 -m venv ~/.local/share/facebook-browser/venv
~/.local/share/facebook-browser/venv/bin/pip install -r requirements.txt
~/.local/share/facebook-browser/venv/bin/python -m playwright install chromium
```

The launcher auto-detects the venv (or `FB_PYTHON`, `FB_VENV`, `FB_DATA_DIR`).

The skill is then picked up automatically by Hermes Agent — the agent loads
`SKILL.md` when a task involves Facebook pages, posts or comments. Verify it is
listed:

```bash
hermes skills list | grep -i facebook
```

## Usage

Set a shortcut:

```bash
FB=~/.hermes/skills/social-media/facebook-browser/scripts/fb
```

### 1. Log in (manual, once)

```bash
$FB login
```

A visible Chromium window opens on facebook.com with a dedicated persistent
profile. Log in by hand. When the session cookie appears the session is saved
automatically; **close the browser window** to finish. The window has no time
limit (use `--timeout 300` to auto-close after 5 minutes).

### How scraping works (2026 Facebook DOM)

- Feed posts no longer use `role="article"`; cards are found via
  `[data-ad-preview="message"]` inside `div[data-virtualized="false"]`, while
  comments are flat `div[role=article]` elements with `Comment by …` /
  `Reply by …` labels.
- A **page** scrape first discovers posts by scrolling (no clicks, because
  "See more" / "View more comments" open a modal or navigate), then enriches
  posts that need full text or more comments by opening their permalink in a
  second tab of the same session.
- A **post** scrape opens the permalink, clicks only inline comment/reply
  expanders scoped to the post, and reads comments, authors, dates and depth.
- Replies (`Reply by X to Y's comment`) are exported with `depth` and nested in
  JSON/Markdown when Facebook renders them.

Known limitations (best-effort extraction):
- Post publication dates are often absent from feed cards (comments and
  permalink pages do expose dates).
- `/photo/?fbid=…` permalinks do not show the comment panel; feed data is kept
  and the summary lists a warning.
- Hidden comments ("View hidden comments") may not all load.

### Speed

Waits are event-driven: after each action the scraper polls a cheap DOM signal
(card count, comment-node count, visible expanders, scroll height) and continues
as soon as it changes, so `--delay` is only an upper bound for those polls.
Images, remote fonts and media autoplay are disabled at the Chromium engine
level, and page scrapes enrich permalinks in parallel (`--workers`, default 3).
Typical headless timings on a laptop: `status` ~4s, one post ~8s, a 2-post page
~15s, a 12-post page with 8 permalink enrichments ~40s.

### 2. Check session

```bash
$FB status          # human summary
$FB status --json   # JSON; exit 0 = valid, 2 = login needed
```

### 3. Scrape a Page

```bash
$FB page "https://www.facebook.com/nasa" \
  --max-posts 20 --max-comments 50 --max-scrolls 15 --format all
```

Outputs (paths echoed in the JSON summary):
- `<stem>.json` — posts with nested comment/reply trees + metadata
- `<stem>_posts.csv` — one row per post
- `<stem>_comments.csv` — one row per comment/reply with `depth`
- `<stem>.md` — human-readable report

### 4. Scrape a single Post

```bash
$FB post "https://www.facebook.com/nasa/posts/1234567890" \
  --max-comments 200 --max-scrolls 20 --format all
```

### 5. Logout / delete session

```bash
$FB logout                # clear cookies, keep profile directory
$FB delete-session --yes  # remove profile + saved state (exports kept)
```

### All flags

| Flag | Default | Meaning |
|---|---|---|
| `--max-posts N` | 20 (page) | Max posts to collect |
| `--max-comments N` | 50 | Max comments per post (page) or total (post) |
| `--max-replies N` | 0 (all) | Max replies kept per comment thread in exports |
| `--max-scrolls N` | 15 | Max scroll / expansion rounds |
| `--workers N` | 3 | Parallel browsers for permalink enrichment (`1` = sequential) |
| `--delay SECONDS` | 1.0 | Upper bound for adaptive DOM polls, jittered (not a fixed sleep) |
| `--format LIST` | all | `all` or comma list of `json,csv,md` |
| `--out DIR` | data `outputs/` | Export directory |
| `--name STEM` | auto timestamp | Export file stem |
| `--headed` | off | Show the browser (default headless) |
| `--no-expand-comments` | off | Do not click "view more comments/replies" |
| `--json` | off (status/login) | Machine-readable output |

### Exit codes

- `0` success
- `1` error (navigation/export failure)
- `2` login required / session expired
- `3` manual verification required (CAPTCHA / checkpoint)

## Verification procedure

1. **Offline extractor/exporter tests** (no Facebook login required):

   ```bash
   cd ~/.hermes/skills/social-media/facebook-browser
   V=~/.local/share/facebook-browser/venv/bin/python
   $V tests/test_extract_fixture.py
   $V tests/test_new_dom_fixture.py
   ```

   Expected: `FIXTURE TEST PASSED` and `NEW-DOM FIXTURE TEST PASSED` — verifies
   legacy + 2026 markup: post text/URL/date/metrics, comments, nested replies,
   and JSON/CSV/Markdown export counts.

2. **CLI sanity:**

   ```bash
   FB=~/.hermes/skills/social-media/facebook-browser/scripts/fb
   $FB --help
   $FB status --json   # before login: status "no_session", exit 2
   ```

3. **Login test:** `$FB login` → log in manually → close window → expect
   `Login successful. Session saved`. Then `$FB status --json` → `status: valid`.

4. **Live scrape test:** `$FB page "https://www.facebook.com/<page>" --max-posts 3 --max-comments 5 --format all`
   → JSON summary with counts and file paths; inspect the Markdown file.

5. **Expiry test:** `$FB logout` then `$FB status --json` → exit 2 with
   `Run the login command.` Scraping in this state exits 2 and asks for login.

## Security notes

- Session lives in a dedicated Chromium profile (dir 0700); the backup storage
  state file is 0600. Cookie values and tokens are never printed or logged.
- Never share your password with the agent or paste it into chat; enter it only
  in the browser window opened by `$FB login`.
- Do not commit `profile/`, `session_state.json`, `outputs/` or `.venv/`
  (already covered by `.gitignore`).
- Only publicly visible content that your logged-in account is authorized to
  view is collected. Captchas/checkpoints are never bypassed.

## Troubleshooting

- **Headed browser fails on WSL:** ensure WSLg is enabled
  (`ls /tmp/.X11-unix`); the launcher sets `DISPLAY=:0` automatically.
- **`session_expired` at scrape time:** run `$FB login` again.
- **`manual_verification_required`:** run `$FB login`, complete the CAPTCHA or
  checkpoint yourself, then retry.
- **0 posts extracted:** Facebook markup may have changed or content is not
  visible to this account; check the `warnings` field.
- **Metrics missing:** engagement counts are best-effort from visible DOM
  text/aria-labels; not every post exposes them.
