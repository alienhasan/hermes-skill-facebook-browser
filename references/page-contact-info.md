# Page About / Contact info

Use when the user wants a public Facebook page's business contact details
(email, phone, location, links) rather than timeline posts. Prefer the built-in
`fb about <url>` command, which tries the page URL, `/about`, the root, then
`/directory_contact_info` and returns emails with snippets. Use this manual
recipe when `fb about` finds nothing, when you need phone/location/link fields,
or when the About tab does not render.

## Procedure

1. Confirm a verified session first: `$FB status --json` must be `valid` /
   `reason: ok`. While a login window is open, status returns
   `profile_in_use`; close it and wait for the login command's verification.
2. Open the page's About URL in a headless context on the skill profile (the
   same profile scrapers use):
   `https://www.facebook.com/<page>/about`
3. Wait for the body to hydrate (network idle, then poll for content; no fixed
   long sleeps).
4. Read `inner_text("body")` and extract:
   - emails with a standard regex;
   - phone numbers and labelled fields (`Email`, `Phone`, `Website`,
     `Category`, `About`).
5. If the About tab returns almost no text (a few hundred characters), go
   directly to `https://www.facebook.com/<page>/directory_contact_info` — that
   tab holds the labelled Email/Phone/Website/Messenger fields. The page root
   sometimes carries a `For Commercial Purposes: <email>` line, but it is not a
   reliable fallback. When speed matters, skip the intermediate pages: the
   built-in chain pays one page load per empty candidate (~20s vs ~9s direct
   on this machine).

## What you will usually find

- The intro often carries one business contact line:
  `For Commercial Purposes: <email>`. That is the page's public business
  contact, not necessarily a support or general contact address.
- The full About/Contact info table lives on the `/directory_contact_info` tab
  and may render only after opening that tab; if it stays empty, report what is
  visible instead of guessing.
- The directory page lists labelled fields (`Email`, `Phone`/`Mobile`,
  `Website`, `Messenger`, social links) with little or no prose; read the label
  next to each value.
- If no email or phone is present, say so. Do not infer an address from the
  page name, a website domain, or a username.

## Rules

- Read-only: no posting, messaging, or account changes.
- Never print cookie values or session files; only page text and extracted
  contact fields.
- Report the exact label next to the value ("For Commercial Purposes") so the
  user knows what kind of contact it is.
