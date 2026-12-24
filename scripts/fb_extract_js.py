#!/usr/bin/env python3
"""Extraction JavaScript for the Facebook Browser skill (kept separate for clarity).

Supports both legacy Facebook markup (posts = top-level div[role="article"])
and the 2026 markup where:
  * posts are cards under div[data-virtualized="false"] (no role=article),
  * post text lives in [data-ad-preview="message"] / [data-ad-comet-preview="message"],
  * comments are flat div[role="article"][aria-label="Comment by ... | Reply by ..."],
  * engagement metrics live in aria-labels like
    "Comment on <page>'s post, 19 comments" / "Share <page>'s post, 13 shares"
    and the React button's number.
"""

EXTRACT_JS = r"""
() => {
  const clean = (t) => (t || '').replace(/\u00a0/g, ' ')
    .replace(/[ \t]+/g, ' ')
    .replace(/\n{2,}/g, '\n')
    .trim();
  const oneLine = (t) => clean(t).replace(/\s+/g, ' ');
  const abs = (u) => { try { return new URL(u, location.origin).href; } catch (e) { return u || ''; } };
  const hash = (s) => {
    let h = 2166136261;
    for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); }
    return (h >>> 0).toString(36);
  };
  const postLinkRe = /\/posts\/|\/permalink\/|story_fbid=|\/videos\/|\/reel\/|[?&]fbid=|\/photo\/?\?fbid=/i;
  const commentLinkRe = /comment_id=|\/comments\//i;
  const noiseText = /^(Like|Comment|Share|Reply|See more|See less|Send|Follow|Message|Join|Invite|Learn more|Most relevant|Top comments|Newest|All comments|Sponsored|·|Edited|Translate|Hide|Report|Author)$/i;

  const MONTHS = '(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)';
  const dateAbsoluteRe = new RegExp(
    MONTHS + '[a-z]*\\s+\\d{1,2}(?:,\\s*\\d{4})?(?:\\s+(?:at\\s+)?\\d{1,2}:\\d{2}\\s*(?:AM|PM)?)?', 'i');
  const dateOnlyRe = new RegExp(
    '^(?:(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*,\\s*)?(?:' +
    '\\d{1,2}\\s+' + MONTHS + '[a-z]*\\s+\\d{2,4}|' +
    '\\d{1,2}[\\/\\-]\\d{1,2}[\\/\\-]\\d{2,4}|' +
    MONTHS + '[a-z]*\\s+\\d{1,2}(?:,\\s*\\d{4})?(?:\\s+at\\s+\\d{1,2}:\\d{2}\\s*(?:AM|PM)?)?|' +
    '\\d+\\s*(?:s|m|h|d|w|y)|' +
    '\\d+\\s+(?:mins?|minutes?|hours?|days?|weeks?|months?|years?)\\s+ago|' +
    'an?\\s+(?:hour|minute|day|week|month|year)\\s+ago|' +
    'Yesterday|Just now|\\d{1,2}:\\d{2}\\s*(?:AM|PM)?' +
    ')$', 'i');
  const dateAnyRe = /(?:\b\d+\s*(?:s|m|h|d|w|y)\b|\b\d+\s+(?:mins?|minutes?|hours?|days?|weeks?|months?|years?)\s+ago\b|\ban?\s+(?:hour|minute|day|week|month|year)\s+ago\b|Yesterday|Just now|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2}(?:,\s*\d{4})?|\d{1,2}:\d{2}\s*(?:AM|PM))/i;

  const stripWeekday = (t) => (t || '').replace(/^(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*,\s*/i, '').trim();
  const stripSeeMore = (t) => clean(t).replace(/\s*(?:…|\.\.\.)?\s*See more\s*$/i, '').trim();

  const isCommentLabel = (el) => /^(Comment|Reply) by /i.test((el.getAttribute && el.getAttribute('aria-label')) || '');
  const isNested = (el, card) => {
    const art = el.closest && el.closest('div[role="article"]');
    return !!art && art !== card;
  };

  const parseCount = (s) => {
    if (!s) return null;
    const m = String(s).replace(/,/g, '').trim().match(/^([\d.]+)\s*([KkMmBb])?$/);
    if (!m) return null;
    let n = parseFloat(m[1]);
    if (m[2]) { const suf = m[2].toLowerCase(); n *= suf === 'k' ? 1e3 : suf === 'm' ? 1e6 : 1e9; }
    return Math.round(n);
  };

  // ------------------------------------------------------------------
  // Comment-specific helpers
  // ------------------------------------------------------------------
  const parseCommentLabel = (al) => {
    let author = '', parent = '', isReply = false;
    let m = al.match(/^Reply by\s+(.*?)\s+to\s+(.*?)'s comment/i);
    if (m) { author = m[1].trim(); parent = m[2].trim(); isReply = true; }
    else {
      m = al.match(/^Comment by\s+(.*)$/i);
      if (m) author = m[1].trim();
      else if ((m = al.match(/^Reply by\s+(.*)$/i))) { author = m[1].trim(); isReply = true; }
    }
    author = author.replace(
      /\s+(?:\d+\s*(?:s|m|h|d|w|y)|\d+\s+\w+\s+ago|an?\s+\w+\s+ago|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2}.*|Yesterday|Just now)\s*$/i,
      '').trim();
    return { author, parent, isReply };
  };

  const extractComment = (el, card) => {
    const al = oneLine(el.getAttribute('aria-label') || '');
    const parsed = parseCommentLabel(al);
    let author = parsed.author;

    if (!author) {
      const alink = Array.from(el.querySelectorAll('a[role="link"], a[href]')).find(a => {
        const t = oneLine(a.innerText);
        if (!t || dateOnlyRe.test(t)) return false;
        if (/^(Like|Reply|Share|See more|Edited)$/i.test(t)) return false;
        if (/\/posts\/|\/permalink\/|story_fbid=/.test(a.getAttribute('href') || '')) return false;
        return true;
      });
      if (alink) author = oneLine(alink.innerText);
    }

    const leaves = Array.from(el.querySelectorAll('div[dir="auto"], span[dir="auto"]')).filter(x => {
      if (x.querySelector('div[dir="auto"], span[dir="auto"]')) return false;
      if (x.closest('a[role="link"], a[href]')) return false;
      if (isNested(x, el)) return false;
      return true;
    });
    const parts = [];
    for (const x of leaves) {
      const t = oneLine(x.innerText);
      if (!t) continue;
      if (noiseText.test(t)) continue;
      if (t === author) continue;
      if (dateOnlyRe.test(t)) continue;
      if (/^[\d.,]+\s*[KkMm]?$/.test(t)) continue;
      if (parts.includes(t)) continue;
      parts.push(t);
    }
    const ctext = stripSeeMore(parts.join('\n'));

    // Date: prefer the absolute date Facebook renders in the header/tooltip
    let cdate = '';
    for (const d of Array.from(el.querySelectorAll('span, div, a, abbr, time'))) {
      if (isNested(d, el)) continue;
      const albl = oneLine(d.getAttribute('aria-label') || '');
      const ti = oneLine(d.getAttribute('title') || d.getAttribute('datetime') || '');
      const own = oneLine(d.innerText || '');
      const cands = [albl, ti, own.length <= 64 ? own : ''];
      for (const c of cands) {
        if (!c || /view comment|reaction|comments?\b|shares?\b/i.test(c)) continue;
        const mAbs = c.match(dateAbsoluteRe);
        if (mAbs) { cdate = stripWeekday(mAbs[0]); break; }
      }
      if (cdate) break;
    }
    if (!cdate) {
      // Relative timestamp anchor: aria-label "16h, 16 hours ago, view comment"
      const tAnchors = Array.from(el.querySelectorAll('a[href*="comment_id="]'));
      for (const a of tAnchors) {
        const lbl = oneLine(a.getAttribute('aria-label') || '');
        const tx = oneLine(a.innerText || '');
        const first = (lbl.split(',')[0] || '').trim();
        if (first && dateOnlyRe.test(first)) { cdate = first; break; }
        if (tx && dateOnlyRe.test(tx)) { cdate = tx; break; }
        if (lbl && dateAnyRe.test(lbl)) { const mm = lbl.match(dateAnyRe); if (mm) { cdate = mm[0]; break; } }
      }
    }
    if (!cdate) {
      for (const a of Array.from(el.querySelectorAll('abbr, time, span'))) {
        const t = oneLine(a.getAttribute('title') || a.innerText || '');
        if (t && t.length <= 40 && dateOnlyRe.test(t)) { cdate = stripWeekday(t); break; }
      }
    }

    let link = '';
    const cLinks = Array.from(el.querySelectorAll('a[href*="comment_id="]')).map(a => abs(a.getAttribute('href') || ''));
    link = cLinks.find(h => /\/posts\/|\/permalink\/|story_fbid=/.test(h)) || cLinks[0] || '';

    let reactions = null;
    for (const x of Array.from(el.querySelectorAll('[aria-label]'))) {
      if (isNested(x, el)) continue;
      const lab = oneLine(x.getAttribute('aria-label'));
      const rm = lab.match(/^([\d.,]+\s*[KkMm]?)\s*(?:reactions?|likes?)$/i);
      if (rm && reactions === null) reactions = parseCount(rm[1]);
    }

    let depth = 0;
    let p = el.parentElement;
    while (p) {
      if (p.matches && p.matches('div[role="article"]') && isCommentLabel(p)) depth++;
      p = p.parentElement;
    }
    if (parsed.isReply && depth === 0) depth = 1;

    if (!ctext && !author) return null;
    return {
      author: author,
      parent_author: parsed.parent,
      text: ctext,
      date_text: cdate,
      link: link,
      reactions: reactions,
      depth: depth,
    };
  };

  // ------------------------------------------------------------------
  // Post card detection
  // ------------------------------------------------------------------
  const cards = [];

  const allArticles = Array.from(document.querySelectorAll('div[role="article"]'));
  const oldPosts = allArticles.filter(a => {
    if (isCommentLabel(a)) return false;
    if (a.parentElement && a.parentElement.closest('div[role="article"]')) return false;
    return (a.innerText || '').trim().length > 20;
  });
  oldPosts.forEach(a => cards.push(a));

  const msgs = Array.from(document.querySelectorAll(
    '[data-ad-preview="message"], [data-ad-comet-preview="message"]'));
  for (const m of msgs) {
    if (m.closest('a[role="link"]')) continue;               // featured / link-wrapped card
    if (oldPosts.some(p => p.contains(m))) continue;
    let p = m, virt = null, action = null;
    while (p && p !== document.body) {
      if (!virt && p.getAttribute && p.getAttribute('data-virtualized') === 'false') virt = p;
      if (!action && p.querySelector && p.querySelector(
          '[aria-label^="React with "], [aria-label^="Comment on "], [aria-label^="Share "]')) action = p;
      if (virt && action) break;
      p = p.parentElement;
    }
    let card = null;
    if (virt && virt.querySelectorAll('[data-ad-preview="message"], [data-ad-comet-preview="message"]').length <= 1) {
      card = virt;
    }
    if (!card) card = action || m.closest('div[role="article"]');
    if (card) cards.push(card);
  }

  // Fallback: cards with action bars but no text message (photo/video-only posts)
  for (const v of Array.from(document.querySelectorAll('[data-virtualized="false"]'))) {
    if (!v.querySelector('[aria-label^="Comment on "], [aria-label^="React with "], [aria-label^="Share "]')) continue;
    if (v.querySelectorAll('[data-ad-preview="message"], [data-ad-comet-preview="message"]').length > 1) continue;
    cards.push(v);
  }

  let unique = Array.from(new Set(cards)).filter(c => c && c !== document.body);
  // keep innermost candidate for each overlapping pair
  unique = unique.filter(c => !unique.some(o => o !== c && c.contains(o)));
  unique.sort((a, b) => (a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING) ? -1 : 1);

  // ------------------------------------------------------------------
  // Post extraction
  // ------------------------------------------------------------------
  const extractPost = (card, index) => {
    const msg = card.querySelector('[data-ad-preview="message"], [data-ad-comet-preview="message"]');

    // --- Post text ---
    const rawMsgText = msg ? clean(msg.innerText) : '';
    const truncated = /(?:…|\.\.\.)?\s*See more\s*$/i.test(rawMsgText);
    let text = stripSeeMore(rawMsgText);
    if (!text) {
      const leaves = Array.from(card.querySelectorAll('div[dir="auto"], span[dir="auto"]')).filter(el => {
        if (isNested(el, card)) return false;
        if (el.closest('[aria-label^="Comment by "], [aria-label^="Reply by "]')) return false;
        if (el.querySelector('div[dir="auto"], span[dir="auto"]')) return false;
        return true;
      });
      const texts = Array.from(new Set(
        leaves.map(el => oneLine(el.innerText)).filter(t =>
          t.length > 1 && !noiseText.test(t) &&
          !dateOnlyRe.test(t) &&
          !/^\d[\d,.\s]*(reactions?|comments?|shares?|replies)?$/i.test(t) &&
          !/^[\d.,]+\s*[KkMm]$/.test(t)
        )
      ));
      texts.sort((x, y) => y.length - x.length);
      text = stripSeeMore(texts[0] || '');
    }

    const anchors = Array.from(card.querySelectorAll('a[href], a[role="link"]')).filter(a => !isNested(a, card));

    // --- Post URL / ID ---
    // Post permalinks may only be present on comment links (".../posts/<id>?comment_id=...")
    const cleanPostHref = (h) => {
      let u = h.replace(/([?&])comment_id=[^&#]*&?/, '$1').replace(/[?&]$/, '');
      u = u.replace(/([?&])__cft__\[?\d*\]?=[^&#]*&?/g, '$1')
           .replace(/([?&])__tn__=[^&#]*&?/g, '$1')
           .replace(/[?&]$/, '');
      return u;
    };
    const postHrefs = Array.from(card.querySelectorAll('a[href]'))
      .map(a => abs(a.getAttribute('href') || ''))
      .filter(h => postLinkRe.test(h))
      .map(cleanPostHref)
      .filter(h => /\/posts\/|\/permalink\/|\/videos\/|story_fbid=|[?&]fbid=/.test(h));
    const postUrl = postHrefs[0] || '';
    const freePostUrl = postHrefs.find(h => !commentLinkRe.test(h)) || postUrl;
    let postId = '';
    const idm = postUrl.match(/\/posts\/([^/?#]+)/) || postUrl.match(/[?&]story_fbid=([^&#]+)/) ||
                postUrl.match(/\/permalink\/([^/?#]+)/) || postUrl.match(/\/videos\/([^/?#]+)/) ||
                postUrl.match(/[?&]fbid=([^&#]+)/);
    if (idm) postId = idm[1];

    const isBeforeMsg = (el) => {
      if (!msg) return true;
      if (el === msg) return false;
      try { return !!(el.compareDocumentPosition(msg) & Node.DOCUMENT_POSITION_FOLLOWING); }
      catch (e) { return false; }
    };

    // --- Author ---
    let author = '';
    const authorCands = anchors.filter(a => {
      const h = abs(a.getAttribute('href') || '');
      if (commentLinkRe.test(h) || postLinkRe.test(h)) return false;
      const al = oneLine(a.getAttribute('aria-label') || '');
      if (/view comment|verified|react|comment on|share /i.test(al)) return false;
      const t = oneLine(a.innerText) || al;
      return !!t && t.length <= 80 && !noiseText.test(t) && !dateOnlyRe.test(t) && !/^[\d.,]+$/.test(t);
    });
    // also try classic header selectors (legacy markup)
    const classicAuthor = card.querySelector('h2 a, h3 a, h4 a, strong a, a strong, span[role="link"] strong');
    if (classicAuthor && !isNested(classicAuthor, card)) {
      const t = oneLine(classicAuthor.innerText);
      if (t && !noiseText.test(t)) author = t;
    }
    if (!author && authorCands.length) {
      authorCands.sort((a, b) => (isBeforeMsg(a) === isBeforeMsg(b)) ? 0 : (isBeforeMsg(a) ? -1 : 1));
      const a = authorCands[0];
      author = oneLine(a.innerText) || oneLine(a.getAttribute('aria-label') || '');
    }

    // --- Date (post header timestamp) ---
    let dateBetter = '', dateFallback = '';
    const dateEls = Array.from(card.querySelectorAll('span, a, abbr, time, div'));
    for (const el of dateEls) {
      if (el === card) continue;
      if (isNested(el, card)) continue;
      const al = oneLine(el.getAttribute('aria-label') || '');
      if (/view comment/i.test(al)) continue;
      const ti = oneLine(el.getAttribute('title') || el.getAttribute('datetime') || '');
      const own = oneLine(el.innerText || '');
      const cands = [al, ti, own.length <= 64 ? own : ''];
      let hitAbs = '', hitRel = '';
      for (const c of cands) {
        if (!c || /reaction|comments?\b|shares?\b|view comment/i.test(c)) continue;
        if (dateAbsoluteRe.test(c)) { const mm = c.match(dateAbsoluteRe); if (mm) hitAbs = stripWeekday(mm[0]); }
        else if (dateAnyRe.test(c)) { const mm = c.match(dateAnyRe); if (mm) hitRel = stripWeekday(mm[0]); }
        if (hitAbs) break;
      }
      if (hitAbs) { if (isBeforeMsg(el)) { dateBetter = hitAbs; break; } if (!dateBetter) dateBetter = hitAbs; }
      else if (hitRel && !dateFallback && isBeforeMsg(el)) dateFallback = hitRel;
    }
    let dateText = dateBetter || dateFallback || '';

    // --- Engagement metrics (best effort) ---
    const nums = {};
    const bump = (kind, val) => {
      if (nums[kind] !== undefined) return;
      const n = parseCount(val);
      if (n !== null) nums[kind] = n;
    };
    for (const el of Array.from(card.querySelectorAll('[aria-label]'))) {
      if (isNested(el, card)) continue;
      const al = oneLine(el.getAttribute('aria-label'));
      let mm;
      if ((mm = al.match(/^([\d.,]+\s*[KkMm]?)\s*(?:reactions?|likes?)$/i))) bump('reactions', mm[1]);
      if ((mm = al.match(/^([\d.,]+\s*[KkMm]?)\s*people reacted/i))) bump('reactions', mm[1]);
      if ((mm = al.match(/^([\d.,]+\s*[KkMm]?)\s*(?:comments?|repl(?:y|ies))$/i))) bump('comments', mm[1]);
      if ((mm = al.match(/^([\d.,]+\s*[KkMm]?)\s*shares?$/i))) bump('shares', mm[1]);
      if ((mm = al.match(/,\s*([\d.,]+\s*[KkMm]?)\s*comments?$/i))) bump('comments', mm[1]);
      if ((mm = al.match(/,\s*([\d.,]+\s*[KkMm]?)\s*shares?$/i))) bump('shares', mm[1]);
    }
    if (nums.reactions === undefined) {
      const reactBtn = Array.from(card.querySelectorAll('[aria-label]')).find(el =>
        !isNested(el, card) && /^React with .+ to .+ post$/i.test(oneLine(el.getAttribute('aria-label') || '')));
      if (reactBtn) {
        const mm = oneLine(reactBtn.innerText || '').match(/([\d.,]+\s*[KkMm]?)/);
        if (mm) bump('reactions', mm[1]);
      }
    }
    if (nums.reactions === undefined) {
      let sum = 0, found = false;
      for (const el of Array.from(card.querySelectorAll('[aria-label]'))) {
        if (isNested(el, card)) continue;
        const al = oneLine(el.getAttribute('aria-label'));
        const mm = al.match(/^(?:Like|Love|Haha|Wow|Sad|Angry|Care):\s*([\d.,]+\s*[KkMm]?)\s*people/i);
        if (mm) { const n = parseCount(mm[1]); if (n !== null) { sum += n; found = true; } }
      }
      if (found) nums.reactions = sum;
    }
    if (nums.comments === undefined || nums.reactions === undefined || nums.shares === undefined) {
      const textScan = oneLine(card.innerText);
      let mm2;
      if (nums.comments === undefined && (mm2 = textScan.match(/\b([\d.,]+\s*[KkMm]?)\s*comments?\b/i))) bump('comments', mm2[1]);
      if (nums.reactions === undefined && (mm2 = textScan.match(/\b([\d.,]+\s*[KkMm]?)\s*reactions?\b/i))) bump('reactions', mm2[1]);
      if (nums.shares === undefined && (mm2 = textScan.match(/\b([\d.,]+\s*[KkMm]?)\s*shares?\b/i))) bump('shares', mm2[1]);
    }

    // --- Comments ---
    const commentEls = Array.from(card.querySelectorAll('div[role="article"]')).filter(el => el !== card);
    const comments = [];
    for (const el of commentEls) {
      const c = extractComment(el, card);
      if (c) comments.push(c);
    }

    const key = postId || freePostUrl || postUrl || ('t' + hash(text.slice(0, 60) + '|' + oneLine(card.innerText).slice(0, 40)));
    try { card.setAttribute('data-fb-skill-key', key); } catch (e) {}

    return {
      key: key,
      index: index,
      post_id: postId,
      url: postUrl,
      author: author,
      text: text,
      truncated: truncated,
      date_text: dateText,
      reactions: nums.reactions !== undefined ? nums.reactions : null,
      comments_reported: nums.comments !== undefined ? nums.comments : null,
      shares: nums.shares !== undefined ? nums.shares : null,
      comments: comments,
    };
  };

  return unique.map((c, i) => extractPost(c, i));
}
"""

# Comments rendered outside any post card (possible on some permalink layouts).
ORPHAN_COMMENTS_JS = r"""
() => {
  const clean = (t) => (t || '').replace(/\u00a0/g, ' ').replace(/[ \t]+/g, ' ').trim();
  const oneLine = (t) => clean(t).replace(/\s+/g, ' ');
  const abs = (u) => { try { return new URL(u, location.origin).href; } catch (e) { return u || ''; } };
  const dateAbsoluteRe = /(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2}(?:,\s*\d{4})?(?:\s+(?:at\s+)?\d{1,2}:\d{2}\s*(?:AM|PM)?)?/i;
  const dateOnlyRe = /^(?:(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*,\s*)?(?:\d+\s*(?:s|m|h|d|w|y)|\d+\s+\w+\s+ago|an?\s+\w+\s+ago|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2}.*)$/i;

  const arts = Array.from(document.querySelectorAll('div[role="article"]')).filter(a =>
    /^(Comment|Reply) by /i.test(a.getAttribute('aria-label') || '') &&
    !(a.closest('[data-virtualized="false"]') && a.closest('[data-virtualized="false"]').querySelector('[data-ad-preview="message"], [data-ad-comet-preview="message"]')));
  const out = [];
  for (const el of arts) {
    const al = oneLine(el.getAttribute('aria-label') || '');
    let isReply = false, author = '';
    let m = al.match(/^Reply by\s+(.*?)\s+to\s+(.*?)'s comment/i);
    if (m) { isReply = true; author = m[1].trim(); }
    else if ((m = al.match(/^Comment by\s+(.*)$/i))) author = m[1].trim();
    else if ((m = al.match(/^Reply by\s+(.*)$/i))) { author = m[1].trim(); isReply = true; }
    author = author.replace(/\s+(?:\d+\s*(?:s|m|h|d|w|y)|\d+\s+\w+\s+ago|an?\s+\w+\s+ago|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2}.*|Yesterday|Just now)\s*$/i, '').trim();

    const leaves = Array.from(el.querySelectorAll('div[dir="auto"], span[dir="auto"]')).filter(x => {
      if (x.querySelector('div[dir="auto"], span[dir="auto"]')) return false;
      if (x.closest('a[role="link"], a[href]')) return false;
      const owner = x.closest('div[role="article"]');
      if (owner && owner !== el) return false;
      return true;
    });
    const parts = [];
    for (const x of leaves) {
      const t = oneLine(x.innerText);
      if (!t || t === author || dateOnlyRe.test(t)) continue;
      if (/^(Like|Reply|Share|See more|Edited|Author)$/i.test(t)) continue;
      if (/^[\d.,]+\s*[KkMm]?$/.test(t)) continue;
      if (!parts.includes(t)) parts.push(t);
    }
    const text = parts.join('\n').replace(/\s*(?:…|\.\.\.)?\s*See more\s*$/i, '').trim();

    let cdate = '';
    for (const d of Array.from(el.querySelectorAll('span, div, a, abbr, time'))) {
      const own = oneLine(d.innerText || '');
      if (own.length > 64) continue;
      for (const c of [oneLine(d.getAttribute('aria-label') || ''), oneLine(d.getAttribute('title') || ''), own]) {
        if (!c || /reaction|comments?\b|shares?\b|view comment/i.test(c)) continue;
        const mm = c.match(dateAbsoluteRe);
        if (mm) { cdate = mm[0].replace(/^(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*,\s*/i, '').trim(); break; }
      }
      if (cdate) break;
    }
    if (!cdate) {
      for (const a of Array.from(el.querySelectorAll('a[href*="comment_id="]'))) {
        const first = oneLine(a.getAttribute('aria-label') || '').split(',')[0].trim();
        const tx = oneLine(a.innerText || '');
        if (first && dateOnlyRe.test(first)) { cdate = first; break; }
        if (tx && dateOnlyRe.test(tx)) { cdate = tx; break; }
      }
    }
    const links = Array.from(el.querySelectorAll('a[href*="comment_id="]')).map(a => abs(a.getAttribute('href') || ''));
    const link = links.find(h => /\/posts\/|\/permalink\/|story_fbid=/.test(h)) || links[0] || '';
    if (!text && !author) continue;
    out.push({ author, text, date_text: cdate, link, reactions: null, depth: isReply ? 1 : 0 });
  }
  return out;
}
"""
