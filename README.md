# Facebook Browser — Hermes Agent Skill

Manual-login Facebook browser automation for Hermes Agent. Log in to Facebook
once by hand in a dedicated persistent Chromium profile, then reuse the saved
session to scrape Page timelines and Post comment threads into JSON, CSV and
Markdown.

**Read-only:** no posting, commenting, messaging, liking, or account changes.
**No bypassing:** CAPTCHA, checkpoints and login walls are detected and handed
back to you, never bypassed.

## How it works

The skill is a small Python CLI (`scripts/fb`) on top of Playwright. The agent
runs it, reads the JSON summary it prints, and hands you the exported files.
The only browser actions it ever performs are scrolling and clicking Facebook's
own "view more comments / replies" expanders.

### 1. Login and session (manual, once)

- `fb login` opens a **visible** Chromium window using a dedicated persistent
  profile at `~/.local/share/facebook-browser/profile` (mode 0700). You type
  your password in that window; the agent never sees, asks for or stores it.
- When Facebook sets the `c_user` cookie, the storage state is written to
  `session_state.json` (0600). That file plus the profile *are* the session —
  cookie values are never printed or logged.
- Later runs launch headless on the same profile, so no re-login is needed. If
  the profile lost its cookies (e.g. hard shutdown), `restore_state_if_needed()`
  re-injects the saved state.
- Every navigation is checked for a login wall, checkpoint or CAPTCHA. On a
  wall the command exits `2` (login needed) or `3` (manual verification needed)
  and tells you to run `fb login`; it never tries to get past the wall.

### 2. Scrape pipeline

**`fb page URL`** works in two phases:

1. **Discover** — load the timeline, scroll to the bottom, and after each
   scroll run the extraction JavaScript over the whole feed. Posts are merged
   by key (`post_id`, else permalink, else a text hash), so the same card seen
   in several rounds dedupes. The loop stops at `--max-posts`, or when two
   consecutive scrolls add nothing.
2. **Enrich** — feed cards truncate long text ("… See more") and only show a
   few comments, and clicking in the feed opens modals instead of expanding.
   So every post that is truncated or reports more comments than were collected
   is re-opened at its permalink, where the full text and the comment panel
   exist, and scraped there. These are merged back into the feed record.
   Enrichment dominates runtime, so it is fanned out over `--workers` parallel
   browser contexts (default 3), each seeded with the logged-in cookies.

**`fb post URL`** opens the permalink and runs only the enrichment step, with a
higher default comment limit.

### 3. Extracting comments and replies

- Facebook's 2026 markup renders each comment/reply as a flat
  `div[role="article"]` whose `aria-label` is `Comment by <name> …` or
  `Reply by <name> to <parent>'s comment …`. `fb_extract_js.py` reads author,
  text, date, reactions and the comment permalink from each one; legacy markup
  with nested `role="article"` posts is handled too.
- Text collection is scoped to the owning article: a leaf is skipped if its
  nearest comment article isn't the one being read, so a nested reply's text
  can't leak into its parent (or into the post text).
- Date strings (`2h`, `Yesterday`, `December 24, 2026 at 8:39 AM`) are parsed
  to `date_iso`; relative ones are flagged `date_is_approx: true`.
- `fb_extract.py` dedupes comments and rebuilds the thread: the DOM lists
  comments in order with a `depth`, and the tree builder nests replies under
  their parent. JSON keeps the nested `replies`; CSV/Markdown flatten it with
  `depth`.

### 4. Adaptive waiting (why it is fast)

After each action (navigate, scroll, click) the scraper polls a cheap DOM
signal — number of cards, number of comment nodes, number of visible
expanders, scroll height — and continues the moment it changes. `--delay` is
the upper bound for those polls, not a fixed sleep. Images, remote fonts and
media autoplay are disabled at the Chromium engine level (extraction is
text-only), and permalink enrichment runs in parallel. Typical headless timings
on a laptop: `fb status` ~4s, one post ~8s, a 2-post page ~15s, a 12-post page
with 8 permalink enrichments ~40s. Tuning: `--workers 1` to serialize,
`--delay 2` if Facebook starts throttling.

### 5. Exports

Each run writes a JSON/CSV/Markdown set (paths echoed in the summary):

- `<stem>.json` — `meta` (source, page, options, counts, warnings) plus each
  post with nested `comments[].replies`
- `<stem>_posts.csv` — one row per post: id, URL, author, date, text,
  reactions/comments/shares, `comments_collected`
- `<stem>_comments.csv` — one row per comment/reply with `depth`, author,
  date, text, reactions and comment permalink
- `<stem>.md` — readable report, one section per post

### 6. What can go wrong (and is reported, not hidden)

Facebook changes its DOM and not everything is visible to every account, so
extraction is best-effort. The summary's `warnings` list says what failed, e.g.
`/photo/?fbid=…` permalinks don't expose a comment panel (feed data is kept),
or a post's text was only available truncated. A zero-post run reports a
warning instead of retrying forever. Because the account's own view is what's
scraped, content hidden from that account (private groups, restricted
comments) is not retrievable.

## Structure

```
facebook-browser/
├── SKILL.md                 Agent instructions (loaded by Hermes)
├── README.md                This file
├── requirements.txt         playwright==1.62.0
├── .gitignore               Ignores session/profile/output data
├── scripts/
│   ├── fb                   Bash launcher (finds the Playwright venv)
│   ├── fb.py                CLI: login/status/page/post/about/logout/delete-session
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

### Known limitations

Extraction is best-effort (mechanics are in [How it works](#how-it-works)):

- Post publication dates are often absent from feed cards (comments and
  permalink pages do expose dates).
- `/photo/?fbid=…` permalinks do not show the comment panel; feed data is kept
  and the summary lists a warning.
- Hidden comments ("View hidden comments") may not all load.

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

### 5. Extract About / contact info

```bash
$FB about "https://www.facebook.com/<page>"
```

Prints the page's email(s) with a short snippet around each and writes the
rendered text to `outputs/about_<page>.txt`. Requires a valid login (exit 2
otherwise).

### 6. Logout / delete session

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
