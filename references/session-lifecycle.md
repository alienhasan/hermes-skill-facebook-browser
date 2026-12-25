# Facebook session lifecycle and verification

## The two stores

- `profile/` — persistent Chromium user-data-dir. Scrapers launch this
  (`launch_context`); cookies live in Chromium's cookie DB and are flushed on a
  clean shutdown.
- `session_state.json` — `storage_state` backup, written at login and never
  refreshed by scrapes. Used only when the profile has no `c_user`
  (`restore_state_if_needed`).
- They can diverge: the profile rotates cookies, the backup does not. A backup
  older than the profile can hold a revoked `xs`.

## Rule: cookie presence is not validity

Facebook can revoke `c_user`/`xs` server-side at any time. They stay in the
profile until the next navigation, then get cleared. A future max-age is an
upper bound on liveness, not proof of a live session.

Every validity decision must come from a live navigation (`probe_session`):
launch, go to facebook.com, wait for either a login/checkpoint wall or the home
chrome, then require the login cookie still present. A pre-navigation cookie
check is a diagnostic, not a verdict.

## Login gate

- After the user closes the window, reopen a headless context on the profile and
  probe. Exit 0 only if Facebook accepts it; otherwise report "cookies saved
  but not accepted" and require a fresh login.
- Re-read cookies on close before saving: a login completed inside the polling
  interval would otherwise be missed and reported as "not completed".
- Never save or claim success from the login window's in-memory cookie alone.

## Status semantics

- `reason`: `ok | login | checkpoint | captcha | cookies_rejected | not_loaded`.
- `cookies_rejected` with `restored_from_backup` means the backup is dead:
  clear the injected cookies and delete the backup so it isn't re-injected.
  Don't loop on the check.
- `session_present` is computed after navigation.
- `profile_in_use` means another Chromium owns the profile; close it and retry.
  Don't write into a contested profile.

## Diagnosis recipe (when a login doesn't stick)

Run these in order; stop at the first conclusive result.

1. Compare the stores, metadata only — never print values or file contents:
   - profile Cookies DB: rows for `c_user`/`xs` (name, host, `expires_utc`,
     `is_persistent`, `has_expires`);
   - `session_state.json`: entries with name/domain/expires.
   - Profile has no `c_user`/`xs` but the JSON does → the login didn't land in
     the profile; the restore path is the only thing keeping the session
     "alive".
2. Test the backup rather than assuming it. Load `session_state.json` into a
   throwaway non-persistent context (`new_context(storage_state=state)`),
   navigate to facebook.com, and check whether `c_user`/`xs` survive and
   whether a password field appears. Gone on arrival → the backup is revoked
   server-side; discard it and log in fresh. This is the decisive test and
   takes seconds.
3. Check for a holder: Chrome processes with `--user-data-dir=<profile>`, or a
   stale `SingletonLock`. If one owns the profile, a new launch writes into a
   contested profile and the login may not stick. Close/kill it and retry.
4. Only if the profile holds a fresh, accepted cookie but scrapes still fail,
   compare headed vs headless using the mode the scrapers actually use. A
   difference there is a real finding; don't switch modes blind.

## Pitfalls

- A revoked backup restored as a fallback looks like a login that "expires
  after a few seconds". Never restore without probing; discard on rejection.
- Don't clear the profile when the profile itself held a good session and the
  probe failed for an unrelated reason (e.g. page not loaded). Discard only
  when a restored backup was rejected.
- Never print cookie values, `session_state.json` contents, or profile DB
  contents — names, counts and expiry metadata only.
