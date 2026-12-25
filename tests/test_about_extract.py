#!/usr/bin/env python3
"""Offline tests for the About/contact extractor's pure helpers."""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

from fb_about import candidate_urls, find_emails, normalize_url


def test_find_emails_dedupes_and_keeps_order():
    text = "Write to a@b.com or c@d.org. Also a@b.com again."
    assert find_emails(text) == ["a@b.com", "c@d.org"]


def test_find_emails_none():
    assert find_emails("No contact details here.") == []


def test_normalize_url_adds_scheme():
    assert normalize_url("facebook.com/BarshaOnline").startswith("https://")


def test_candidates_root_then_about():
    assert candidate_urls("facebook.com/BarshaOnline") == [
        "https://facebook.com/BarshaOnline",
        "https://facebook.com/BarshaOnline/about",
        "https://facebook.com/BarshaOnline/directory_contact_info",
    ]


def test_candidates_about_then_root():
    assert candidate_urls("https://www.facebook.com/BarshaOnline/about") == [
        "https://www.facebook.com/BarshaOnline/about",
        "https://www.facebook.com/BarshaOnline",
        "https://www.facebook.com/BarshaOnline/directory_contact_info",
    ]


def test_candidates_dedupe_trailing_slash():
    assert candidate_urls("https://www.facebook.com/BarshaOnline/") == [
        "https://www.facebook.com/BarshaOnline",
        "https://www.facebook.com/BarshaOnline/about",
        "https://www.facebook.com/BarshaOnline/directory_contact_info",
    ]


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"PASS {name}")
    print("ABOUT TESTS PASSED")