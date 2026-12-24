#!/usr/bin/env python3
"""Offline verification of the 2026 New-DOM extractor (no Facebook call).

Exercises: card detection via data-virtualized=false, metrics from new
aria-labels, post URL derived from comment links, header date, flat comment
articles and reply-label depth, plus JSON/CSV/Markdown export.
"""

from __future__ import annotations

import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

from playwright.sync_api import sync_playwright

import fb_export
import fb_extract as X
import fb_scrape


def main() -> int:
    fixture = (HERE / "fixture_new_dom.html").resolve().as_uri()
    ref = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(fixture, wait_until="domcontentloaded")
        meta = page.evaluate(X.PAGE_META_JS)
        raw = page.evaluate(X.EXTRACT_JS)
        browser.close()

    assert len(raw) == 1, f"expected 1 card, got {len(raw)}"
    p = X.normalize_post(raw[0], ref, fb_scrape._derive_page_name(meta, "https://www.facebook.com/testpage"))

    assert p["post_id"] == "555555", p["post_id"]
    assert p["url"].endswith("/testpage/posts/555555"), p["url"]
    assert "comment_id" not in p["url"], p["url"]
    assert p["author"] == "Test Page", p["author"]
    assert p["text"] == "New DOM post text here.", p["text"]
    assert p["truncated"] is False, p["truncated"]
    assert p["date_text"] == "December 24 at 8:00 AM", p["date_text"]
    assert p["date_iso"].startswith("2026-12-24T08:00"), p["date_iso"]
    assert p["reactions"] == 210, p["reactions"]
    assert p["comments_reported"] == 19, p["comments_reported"]
    assert p["shares"] == 13, p["shares"]

    cs = p["comments"]
    assert len(cs) == 2, [(c["author"], c["text"]) for c in cs]
    assert cs[0]["author"] == "Alice" and cs[0]["depth"] == 0, cs[0]
    assert cs[0]["text"] == "Great post!", cs[0]["text"]
    assert cs[0]["date_text"] == "December 24, 2026 at 9:00 AM", cs[0]["date_text"]
    assert cs[1]["author"] == "Bob" and cs[1]["depth"] == 1, cs[1]
    assert cs[1]["text"] == "Agreed!", cs[1]["text"]
    assert cs[1]["date_text"] == "December 24, 2026 at 10:00 AM", cs[1]["date_text"]

    tree = X.comments_to_tree(cs)
    assert len(tree) == 1 and tree[0]["author"] == "Alice", tree
    assert len(tree[0]["replies"]) == 1 and tree[0]["replies"][0]["author"] == "Bob", tree

    # Page name should not be the hidden "Notifications" heading
    name = fb_scrape._derive_page_name(meta, "https://www.facebook.com/testpage")
    assert name == "Test Page", name

    result = {
        "kind": "page",
        "source_url": "https://www.facebook.com/testpage",
        "page": {"name": name, "title": meta.get("title"), "final_url": "https://www.facebook.com/testpage"},
        "posts": [p],
        "warnings": [],
        "options": {},
        "scraped_at": ref.isoformat(),
    }
    with tempfile.TemporaryDirectory() as td:
        export = fb_export.export_all(result, formats=["all"], out_dir=Path(td), name="newdom")
        payload = json.loads(Path(export["files"]["json"]).read_text())
        assert payload["meta"]["counts"]["posts"] == 1
        assert payload["meta"]["counts"]["comments_including_replies"] == 2
        assert payload["posts"][0]["comments"][0]["replies"][0]["author"] == "Bob"
        rows = Path(export["files"]["comments_csv"]).read_text().strip().splitlines()
        assert len(rows) == 3, rows  # header + 2 comments
        md = Path(export["files"]["md"]).read_text()
        assert "  - **Bob**" in md, md

    print("NEW-DOM FIXTURE TEST PASSED")
    print("post:", p["author"], "|", p["date_text"], "| metrics", p["reactions"], p["comments_reported"], p["shares"])
    print("comments:", [(c["depth"], c["author"], c["date_text"]) for c in cs])
    return 0


if __name__ == "__main__":
    sys.exit(main())
