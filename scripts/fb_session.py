#!/usr/bin/env python3
"""Session management for the Facebook Browser skill.

A dedicated, persistent Chromium profile (Playwright user-data-dir) stores the
authenticated Facebook session.  Login is always manual: this module only opens
a visible browser, waits for the user to log in, and then persists the profile.

Security notes
--------------
* The profile and any saved state live in a 0700 directory; state files are 0600.
* Cookie values / tokens are NEVER printed or logged anywhere in this module.
* Nothing here attempts to bypass CAPTCHA, checkpoints or login walls.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/151.0.0.0 Safari/537.36"
)

# Minimal authenticity init script: a normal desktop Chrome does not expose
# navigator.webdriver.  This does NOT bypass CAPTCHA or any FB security check.
INIT_SCRIPT = r"""
(() => {
  try { Object.defineProperty(navigator, 'webdriver', { get: () => undefined }); } catch (e) {}
  try {
    if (!window.chrome) { window.chrome = {}; }
    if (!window.chrome.runtime) {
      window.chrome.runtime = { connect: () => {}, sendMessage: () => {}, id: undefined };
    }
  } catch (e) {}
  try { Object.defineProperty(navigator, 'languages', { get: () => ['en-US', 'en'] }); } catch (e) {}
})();
"""

LOGIN_URL = "https://www.facebook.com/"
HOME_URL = "https://www.facebook.com/"
LOGIN_COOKIE = "c_user"


# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------
def data_dir() -> Path:
    raw = os.environ.get("FB_DATA_DIR") or os.path.expanduser(
        "~/.local/share/facebook-browser"
    )
    p = Path(raw).expanduser().resolve()
    p.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(p, 0o700)
    except OSError:
        pass
    return p


def profile_dir() -> Path:
    p = data_dir() / "profile"
    return p


def state_file() -> Path:
    return data_dir() / "session_state.json"


def outputs_dir() -> Path:
    p = data_dir() / "outputs"
    p.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(p, 0o700)
    except OSError:
        pass
    return p


def ensure_private_dir(p: Path) -> Path:
    p.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(p, 0o700)
    except OSError:
        pass
    return p


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


# --------------------------------------------------------------------------
# Display / browser launch
# --------------------------------------------------------------------------
def ensure_display() -> None:
    """Headed Chromium needs an X/Wayland display. WSLg exposes :0 without
    always exporting DISPLAY into non-interactive shells."""
    if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        return
    for i in range(10):
        if os.path.exists(f"/tmp/.X11-unix/X{i}"):
            os.environ["DISPLAY"] = f":{i}"
            print(f"[fb] DISPLAY was not set - using WSLg X server ':{i}'.")
            return
    print(
        "[fb] WARNING: no display found (DISPLAY unset, no /tmp/.X11-unix/X*).\n"
        "     A headed browser needs a desktop/WSLg. For headless use omit --headed."
    )


def _browser_args() -> list[str]:
    """Launch args shared by the persistent and worker browsers.

    Images, remote fonts and media autoplay are switched off at the engine
    level: scraping reads text/DOM, so decoding photos and video adds load
    time and memory for no benefit. Doing it via Chromium flags (instead of a
    per-request Playwright route handler) adds no Python round-trip cost.
    """
    return [
        "--window-size=1366,768",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-blink-features=AutomationControlled",
        "--blink-settings=imagesEnabled=false",
        "--disable-remote-fonts",
        "--autoplay-policy=user-gesture-required",
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-default-apps",
        "--disable-sync",
        "--metrics-recording-only",
        "--mute-audio",
    ]


def _profile_holders() -> list[int]:
    """PIDs of Chromium processes using the skill profile (empty if none).

    A stale Chromium holding the profile makes the next launch write into a
    contested profile, which is one way a login silently doesn't stick.
    """
    target = str(profile_dir())
    pids: list[int] = []
    try:
        pids_dir = os.listdir("/proc")
    except OSError:
        return pids
    for pid in pids_dir:
        if not pid.isdigit():
            continue
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as fh:
                cmd = fh.read().replace(b"\0", b" ").decode(errors="ignore")
        except OSError:
            continue
        if target in cmd and "chrome" in cmd.lower():
            pids.append(int(pid))
    return pids


def ensure_profile_free() -> None:
    """Fail early if another Chromium still owns the profile."""
    holders = [p for p in _profile_holders() if p != os.getpid()]
    if holders:
        raise RuntimeError(
            "Another Chromium is using the skill profile (PID(s): "
            f"{holders}). Close that window/process, then run the command again."
        )


def launch_context(pw, headless: bool = True, slow_mo: int = 0):
    """Launch Chromium with the dedicated persistent profile."""
    ensure_private_dir(profile_dir())
    if not headless:
        ensure_display()
    ctx = pw.chromium.launch_persistent_context(
        user_data_dir=str(profile_dir()),
        headless=headless,
        user_agent=USER_AGENT,
        viewport={"width": 1366, "height": 768},
        args=_browser_args(),
        locale="en-US",
        slow_mo=slow_mo,
        timeout=60_000,
    )
    try:
        ctx.add_init_script(INIT_SCRIPT)
    except Exception:
        pass
    return ctx


def launch_browser_context(pw, storage_state: dict, headless: bool = True):
    """Launch a lightweight, non-persistent context reusing saved cookies.

    Used by parallel scrape workers so they never touch (or lock) the
    persistent profile directory. Returns (browser, context); closing the
    context does not close the browser, so callers close `browser`.
    """
    if not headless:
        ensure_display()
    browser = pw.chromium.launch(headless=headless, args=_browser_args(), timeout=60_000)
    ctx = browser.new_context(
        storage_state=storage_state,
        user_agent=USER_AGENT,
        viewport={"width": 1366, "height": 768},
        locale="en-US",
    )
    try:
        ctx.add_init_script(INIT_SCRIPT)
    except Exception:
        pass
    return browser, ctx


# --------------------------------------------------------------------------
# Session helpers
# --------------------------------------------------------------------------
def _cookie_list(ctx):
    try:
        return ctx.cookies()
    except Exception:
        return []


def has_login_cookie(ctx) -> bool:
    for c in _cookie_list(ctx):
        if c.get("name") == LOGIN_COOKIE and c.get("value"):
            return True
    return False


def cookie_name_summary(ctx) -> dict:
    """Non-sensitive summary (names only, never values)."""
    names = sorted({c.get("name", "") for c in _cookie_list(ctx)})
    return {
        "cookie_count": len(_cookie_list(ctx)),
        "has_login_cookie": LOGIN_COOKIE in names,
    }


def save_state(ctx) -> int:
    """Persist storage_state to a 0600 file (backup of the persistent profile)."""
    sf = state_file()
    state = ctx.storage_state()
    tmp = sf.with_name(sf.name + ".tmp")
    tmp.write_text(json.dumps(state))
    os.chmod(tmp, 0o600)
    os.replace(tmp, sf)
    try:
        os.chmod(sf, 0o600)
    except OSError:
        pass
    return len(state.get("cookies", []))


def load_saved_state() -> dict | None:
    sf = state_file()
    if not sf.exists():
        return None
    try:
        return json.loads(sf.read_text())
    except Exception:
        return None


def restore_state_if_needed(ctx) -> bool:
    """If the profile lost cookies but session_state.json still has the login
    cookie, re-inject them (e.g. profile DB was not flushed on a hard close)."""
    if has_login_cookie(ctx):
        return False
    state = load_saved_state()
    if not state:
        return False
    cookies = state.get("cookies") or []
    if not any(c.get("name") == LOGIN_COOKIE and c.get("value") for c in cookies):
        return False
    try:
        ctx.add_cookies(cookies)
        return has_login_cookie(ctx)
    except Exception:
        return False


def _fingerprint_from_cookies(cookies) -> tuple:
    """Hashed fingerprint of the auth cookies (values never leave this function)."""
    parts = []
    for c in cookies or []:
        if c.get("name") in (LOGIN_COOKIE, "xs") and c.get("value"):
            digest = hashlib.sha256(c["value"].encode()).hexdigest()[:16]
            parts.append((c["name"], digest))
    return tuple(sorted(parts))


def _auth_fingerprint(ctx) -> tuple:
    """Fingerprint of the context's auth cookies, to spot a NEW login.

    Lets `login` distinguish a fresh login from a cookie that was already in
    the profile (or restored from the backup) before the window opened.
    """
    try:
        return _fingerprint_from_cookies(ctx.cookies())
    except Exception:
        return ()


def login_wall_state(page):
    """Classify a login wall / security interstitial.

    Returns 'login' | 'checkpoint' | 'captcha' | None.
    """
    try:
        url = (page.url or "").lower()
        if any(
            k in url
            for k in (
                "/checkpoint",
                "/two_step_verification",
                "/login/device-based",
                "/recover",
                "/login.php",
            )
        ):
            return "checkpoint"
        if "/login" in url:
            return "login"
        if page.locator('input[name="email"], input#email, input[name="pass"]').count() > 0:
            return "login"
        if (
            page.locator(
                '#captcha, iframe[src*="captcha"], div[id*="captcha"], '
                'input[name="captcha_response"]'
            ).count()
            > 0
        ):
            return "captcha"
    except Exception:
        return None
    return None


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------
def login(timeout: int = 0, verbose: bool = True) -> dict:
    """Open a visible browser for manual Facebook login.

    Detects a successful login (c_user cookie), saves the session, and keeps the
    window open until the user closes it.  No credentials are ever handled here.
    """
    from playwright.sync_api import sync_playwright

    ensure_display()
    ensure_private_dir(profile_dir())

    try:
        ensure_profile_free()
    except RuntimeError as exc:
        return {
            "ok": False,
            "logged_in": False,
            "verified": False,
            "verify_reason": "profile_in_use",
            "window_closed_by_user": False,
            "profile_dir": str(profile_dir()),
            "state_file_written": False,
            "cookie_count": 0,
            "message": str(exc),
        }

    print("=" * 66)
    print("[fb] Opening a dedicated Facebook login window (persistent profile).")
    print("[fb] Log in manually in the window. Do not share your password with anyone.")
    print("[fb] Once logged in, the session is saved automatically.")
    print("[fb] Then simply CLOSE the browser window to finish.")
    print("=" * 66)

    logged_in = False
    closed_by_user = False
    saved_cookies = 0
    initial_fp = None

    with sync_playwright() as pw:
        ctx = launch_context(pw, headless=False)
        try:
            # Never restore the backup here: a restored cookie must not be
            # mistaken for a fresh login (that reported success without the
            # user ever logging in).
            initial_fp = _auth_fingerprint(ctx)
            if has_login_cookie(ctx) and probe_session(ctx)["logged_in"]:
                try:
                    saved_cookies = save_state(ctx)
                except Exception:
                    pass
                print("[fb] Already signed in to this profile; session verified.")
                return {
                    "ok": True,
                    "logged_in": True,
                    "verified": True,
                    "verify_reason": "ok",
                    "window_closed_by_user": False,
                    "profile_dir": str(profile_dir()),
                    "state_file_written": True,
                    "cookie_count": saved_cookies,
                    "message": "Already signed in; session verified. Nothing to do.",
                }
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            try:
                page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=60_000)
            except Exception as exc:  # keep window usable even if initial nav hiccups
                print(f"[fb] Warning: initial page load failed ({type(exc).__name__}). "
                      "You can navigate manually in the window.")

            deadline = time.time() + timeout if timeout else None
            while True:
                if deadline and time.time() > deadline:
                    print(f"[fb] Login window timed out after {timeout}s.")
                    break

                # Window closed by the user?
                try:
                    pages = list(ctx.pages)
                except Exception:
                    closed_by_user = True
                    break
                if not pages or all(p.is_closed() for p in pages):
                    closed_by_user = True
                    break

                try:
                    cookies = ctx.cookies()
                except Exception:
                    closed_by_user = True
                    break

                if (any(c.get("name") == LOGIN_COOKIE and c.get("value") for c in cookies)
                        and initial_fp is not None
                        and _fingerprint_from_cookies(cookies) != initial_fp):
                    if not logged_in:
                        logged_in = True
                        saved_cookies = save_state(ctx)
                        print(
                            "[fb] New login detected (auth cookies changed). "
                            "Session saved. You can close the browser window now."
                        )
                time.sleep(1.5)
        except KeyboardInterrupt:
            print("[fb] Interrupted - saving session if logged in.")
        finally:
            # The user may have closed the window inside the 1.5s poll after
            # logging in. Re-read the cookie store before the context closes so
            # a fast login/close isn't reported as "not completed" and lost.
            if not logged_in and initial_fp is not None:
                try:
                    cookies = ctx.storage_state().get("cookies", [])
                except Exception:
                    cookies = []
                if (any(c.get("name") == LOGIN_COOKIE and c.get("value") for c in cookies)
                        and _fingerprint_from_cookies(cookies) != initial_fp):
                    logged_in = True
                    print("[fb] New login detected at window close; saving session.")
            if logged_in:
                try:
                    saved_cookies = save_state(ctx)
                except Exception:
                    pass
            try:
                ctx.close()
            except Exception:
                pass

    # Verify the session the way a scrape will use it: a fresh headless
    # context on the profile, navigated live. Cookie presence alone is not
    # proof — Facebook can revoke a session seconds after it is written.
    verified = False
    verify_reason = None
    if logged_in:
        try:
            with sync_playwright() as pw:
                vctx = launch_context(pw, headless=True)
                try:
                    probe = probe_session(vctx)
                    verified = bool(probe["logged_in"])
                    verify_reason = probe["reason"]
                finally:
                    try:
                        vctx.close()
                    except Exception:
                        pass
        except Exception as exc:
            verify_reason = f"verification_error: {type(exc).__name__}"

    result = {
        "ok": bool(logged_in and verified),
        "logged_in": bool(logged_in),
        "verified": verified,
        "verify_reason": verify_reason,
        "window_closed_by_user": bool(closed_by_user),
        "profile_dir": str(profile_dir()),
        "state_file_written": bool(logged_in and saved_cookies > 0),
        "cookie_count": saved_cookies,
        "message": (
            "Login successful and verified. Session saved for future use."
            if logged_in and verified
            else "Login was not completed before the window closed. "
            "Run the login command again."
            if not logged_in
            else "Cookies were saved, but Facebook did not accept them "
                 f"(reason: {verify_reason}). Run the login command again."
        ),
    }
    print(f"[fb] {result['message']}")
    return result


def _wait_home_ready(page, timeout_ms: int = 2500) -> None:
    """Return as soon as the logged-in home chrome exists (adaptive settle)."""
    deadline = time.time() + timeout_ms / 1000
    while True:
        try:
            if page.locator('div[role="navigation"], div[role="main"], [aria-label="Facebook"]').count() > 0:
                page.wait_for_timeout(200)
                return
        except Exception:
            pass
        if time.time() >= deadline:
            return
        page.wait_for_timeout(200)


def probe_session(ctx, nav_timeout: int = 45000, settle_s: float = 8.0) -> dict:
    """Navigate to Facebook and classify whether it accepts this context's cookies.

    Returns a dict with ``logged_in`` and a machine-readable ``reason``:
    ok | login | checkpoint | captcha | cookies_rejected | not_loaded.

    This is the only place that decides "valid": cookie presence before the
    navigation is not evidence, because Facebook can revoke or clear cookies
    the moment it serves the page.
    """
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    result = {"logged_in": False, "reason": "not_loaded", "wall": None, "url": ""}
    try:
        page.goto(HOME_URL, wait_until="domcontentloaded", timeout=nav_timeout)
    except Exception:
        pass

    deadline = time.time() + settle_s
    while time.time() < deadline:
        wall = login_wall_state(page)
        if wall in ("login", "checkpoint", "captcha"):
            result.update(reason=wall, wall=wall, url=page.url)
            return result
        if page.locator('div[role="navigation"], div[role="main"]').count() > 0:
            break
        page.wait_for_timeout(250)

    result["wall"] = login_wall_state(page)
    if result["wall"]:
        result["reason"] = result["wall"]
        return result
    if has_login_cookie(ctx):
        result.update(logged_in=True, reason="ok", url=page.url)
    else:
        # Cookie was there (maybe restored from the backup) but Facebook dropped it.
        result.update(reason="cookies_rejected", url=page.url)
    return result


def status(live: bool = True, headless: bool = True) -> dict:
    """Check whether the saved session is present and still valid (live check)."""
    from playwright.sync_api import sync_playwright

    result = {
        "logged_in": False,
        "session_present": False,
        "session_valid": False,
        "wall": None,
        "reason": None,
        "restored_from_backup": False,
        "backup_discarded": False,
        "profile_exists": profile_dir().exists(),
        "state_file_exists": state_file().exists(),
        "data_dir": str(data_dir()),
        "checked_at": now_iso(),
    }

    if not result["profile_exists"] and not result["state_file_exists"]:
        result["status"] = "no_session"
        result["message"] = "No session found. Run the login command."
        return result

    try:
        ensure_profile_free()
    except RuntimeError as exc:
        result["status"] = "profile_in_use"
        result["message"] = str(exc)
        return result

    with sync_playwright() as pw:
        ctx = launch_context(pw, headless=headless)
        try:
            restored = restore_state_if_needed(ctx)
            result["restored_from_backup"] = restored

            if not has_login_cookie(ctx):
                result["status"] = "not_logged_in"
                result["message"] = "No session cookies in the profile or backup. Run the login command."
                return result

            if not live:
                result["session_present"] = True
                result["session_valid"] = True
                result["logged_in"] = True
                result["status"] = "valid"
                result["reason"] = "cookie_present"
                result["message"] = "Session cookie present (network check skipped)."
                return result

            probe = probe_session(ctx)
            result.update(probe)
            # Presence is now a post-navigation fact, not a pre-navigation guess.
            result["session_present"] = bool(probe["logged_in"] or has_login_cookie(ctx))
            result["logged_in"] = bool(probe["logged_in"])
            result["session_valid"] = bool(probe["logged_in"])
            result["status"] = "valid" if probe["logged_in"] else "expired"

            if probe["logged_in"]:
                # Keep the backup in sync so it can't rot behind the profile.
                try:
                    save_state(ctx)
                except Exception:
                    pass
                result["message"] = "Session is valid."
                return result

            if restored:
                # The backup was rejected: drop it and the injected cookies so the
                # next run doesn't re-inject a dead session.
                try:
                    ctx.clear_cookies()
                except Exception:
                    pass
                try:
                    if state_file().exists():
                        state_file().unlink()
                        result["backup_discarded"] = True
                except OSError:
                    pass
                result["message"] = (
                    "Saved session is revoked or rejected by Facebook "
                    "(cookies present but not accepted). Please log in again."
                )
            elif probe["reason"] in ("checkpoint", "captcha"):
                result["message"] = (
                    "Facebook requires manual verification (checkpoint/CAPTCHA). "
                    "Run the login command and complete it manually."
                )
            else:
                result["message"] = (
                    "Facebook shows a login/verification wall. Run the login command."
                )
        finally:
            try:
                ctx.close()
            except Exception:
                pass

    return result


def logout(headless: bool = True, verbose: bool = True) -> dict:
    """Clear cookies/storage from the persistent profile (keeps profile dir)."""
    from playwright.sync_api import sync_playwright

    result = {"ok": False, "cookies_cleared": False, "state_file_removed": False}

    if profile_dir().exists():
        with sync_playwright() as pw:
            ctx = launch_context(pw, headless=headless)
            try:
                ctx.clear_cookies()
                result["cookies_cleared"] = not has_login_cookie(ctx)
            except Exception:
                pass
            finally:
                try:
                    ctx.close()
                except Exception:
                    pass
    else:
        result["cookies_cleared"] = True

    sf = state_file()
    if sf.exists():
        try:
            sf.unlink()
            result["state_file_removed"] = True
        except OSError:
            pass

    result["ok"] = bool(result["cookies_cleared"])
    result["message"] = (
        "Logged out: session cookies cleared. Profile kept for future logins."
        if result["ok"]
        else "Could not clear cookies; try deleting the session."
    )
    if verbose:
        print(f"[fb] {result['message']}")
    return result


def delete_session(confirm: bool = False, verbose: bool = True) -> dict:
    """Delete the persistent profile and saved session state (outputs kept)."""
    if not confirm:
        return {
            "ok": False,
            "message": "Refusing to delete session without --yes confirmation.",
        }

    result = {
        "ok": True,
        "profile_removed": False,
        "state_file_removed": False,
        "profile_dir": str(profile_dir()),
    }
    sf = state_file()
    if sf.exists():
        try:
            sf.unlink()
            result["state_file_removed"] = True
        except OSError:
            result["ok"] = False

    if profile_dir().exists():
        for _ in range(5):
            try:
                shutil.rmtree(profile_dir())
                result["profile_removed"] = True
                break
            except OSError:
                time.sleep(0.5)
        result["profile_removed"] = not profile_dir().exists()
        result["ok"] = result["ok"] and result["profile_removed"]

    result["message"] = (
        "Session deleted (profile + saved state removed; exports untouched)."
        if result["ok"]
        else "Failed to fully delete the session profile."
    )
    if verbose:
        print(f"[fb] {result['message']}")
    return result
