#!/usr/bin/env python3
"""Offline verification of the Facebook Browser extractor + exporters.

Loads tests/fixture_page.html in headless Chromium (no Facebook network call),
runs the same EXTRACT_JS used on live pages, normalises the result, and writes
JSON/CSV/Markdown exports into a temporary directory to assert the pipeline.
"""

from __future__ import annotations

import json
import os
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


def main() -> int:
    fixture = (HERE / "fixture_page.html").resolve().as_uri()
    ref = datetime(2026, 12, 24, tzinfo=timezone.utc)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(fixture, wait_until="domcontentloaded")
        meta = page.evaluate(X.PAGE_META_JS)
        raw = page.evaluate(X.EXTRACT_JS)
        browser.close()

    assert len(raw) == 2, f"expected 2 posts, got {len(raw)}"
    posts = [X.normalize_post(r, ref, meta["name"]) for r in raw]

    p1, p2 = posts
    assert p1["post_id"] == "111111", p1["post_id"]
    assert p1["url"].endswith("/testpage/posts/111111"), p1["url"]
    assert "first post text" in p1["text"], p1["text"]
    assert p1["date_text"] == "December 20 at 3:15 PM", p1["date_text"]
    assert p1["date_iso"].startswith("2026-12-20T15:15"), p1["date_iso"]
    assert p1["reactions"] == 120, p1["reactions"]
    assert p1["comments_reported"] == 45, p1["comments_reported"]
    assert p1["shares"] == 12, p1["shares"]
    assert len(p1["comments"]) == 3, [c["text"] for c in p1["comments"]]
    assert p1["comments"][0]["author"] == "Alice", p1["comments"][0]
    assert p1["comments"][0]["text"] == "Great post!", p1["comments"][0]["text"]
    assert p1["comments"][0]["date_iso"] is not None and p1["comments"][0]["date_is_approx"]
    assert p1["comments"][1]["author"] == "Bob" and p1["comments"][1]["depth"] == 1, p1["comments"][1]
    assert p1["comments"][1]["text"] == "Agreed, thanks for sharing.", p1["comments"][1]["text"]
    assert p1["comments"][2]["author"] == "Carol" and p1["comments"][2]["depth"] == 0

    assert p2["post_id"] == "222222", p2["post_id"]
    assert "Second post" in p2["text"], p2["text"]
    assert p2["date_text"] == "2d", p2["date_text"]
    assert p2["reactions"] == 7, p2["reactions"]
    assert len(p2["comments"]) == 1 and p2["comments"][0]["author"] == "Dave"

    # Tree building
    tree = X.comments_to_tree(p1["comments"])
    assert len(tree) == 2, tree
    assert tree[0]["author"] == "Alice" and len(tree[0]["replies"]) == 1
    assert tree[0]["replies"][0]["author"] == "Bob"
    assert tree[1]["author"] == "Carol" and tree[1]["replies"] == []

    # Exports
    result = {
        "kind": "page",
        "source_url": "https://www.facebook.com/testpage",
        "page": {"name": meta["name"], "title": meta["title"], "final_url": "https://www.facebook.com/testpage"},
        "posts": posts,
        "warnings": [],
        "options": {"max_posts": 20, "max_comments": 50},
        "scraped_at": ref.isoformat(),
    }
    with tempfile.TemporaryDirectory() as td:
        export = fb_export.export_all(result, formats=["all"], out_dir=Path(td), name="fixture")
        files = export["files"]
        assert set(files) == {"json", "posts_csv", "comments_csv", "md"}, files
        payload = json.loads(Path(files["json"]).read_text())
        assert payload["meta"]["counts"] == {"posts": 2, "comments": 4, "comments_including_replies": 4}, payload["meta"]["counts"]
        # nested replies present in JSON
        assert payload["posts"][0]["comments"][0]["replies"][0]["author"] == "Bob"

        posts_csv = Path(files["posts_csv"]).read_text().strip().splitlines()
        comments_csv = Path(files["comments_csv"]).read_text().strip().splitlines()
        assert len(posts_csv) == 3, posts_csv
        assert len(comments_csv) == 5, comments_csv
        md = Path(files["md"]).read_text()
        assert "## Post 1 — December 20 at 3:15 PM" in md, md
        assert "**Alice**" in md and "  - **Bob**" in md, md

        print("FIXTURE TEST PASSED")
        print("posts_csv:", posts_csv[1][:140])
        print("comments_csv:", comments_csv[1][:140])
        print("md head:\n" + "\n".join(md.splitlines()[:18]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
