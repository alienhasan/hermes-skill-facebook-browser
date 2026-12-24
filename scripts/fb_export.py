#!/usr/bin/env python3
"""Export scraped Facebook data to JSON, CSV and Markdown."""

from __future__ import annotations

import csv
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import fb_extract as X

POST_COLUMNS = [
    "index",
    "post_id",
    "url",
    "author",
    "date_text",
    "date_iso",
    "date_is_approx",
    "text",
    "reactions",
    "comments_reported",
    "shares",
    "comments_collected",
]

COMMENT_COLUMNS = [
    "post_index",
    "post_url",
    "comment_index",
    "depth",
    "author",
    "date_text",
    "date_iso",
    "text",
    "reactions",
    "link",
]


def _slug(text: str, max_len: int = 48) -> str:
    t = re.sub(r"^(https?://)?(www\.)?", "", text or "")
    t = re.sub(r"[^A-Za-z0-9]+", "-", t).strip("-").lower()
    return (t[:max_len].strip("-") or "facebook")


def _chmod600(path: Path):
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def build_payload(result: dict, max_replies: int = 0) -> dict:
    posts = result.get("posts", [])
    payload_posts = []
    for p in posts:
        flat = X.flatten_for_export(p)
        flat["comments"] = X.comments_to_tree(p.get("comments", []), max_replies=max_replies)
        payload_posts.append(flat)

    return {
        "meta": {
            "tool": "facebook-browser",
            "format_version": 1,
            "kind": result.get("kind"),
            "source_url": result.get("source_url"),
            "page": result.get("page", {}),
            "scraped_at": result.get("scraped_at"),
            "options": result.get("options", {}),
            "counts": {
                "posts": len(payload_posts),
                "comments": sum(len(p.get("comments", [])) for p in posts),
                "comments_including_replies": sum(
                    _count_tree(p.get("comments", [])) for p in posts
                ),
            },
            "warnings": result.get("warnings", []),
        },
        "posts": payload_posts,
    }


def _count_tree(comments: list[dict]) -> int:
    total = 0
    for c in comments:
        total += 1 + _count_tree(c.get("replies", []))
    return total


def _walk_nested(comments: list[dict], post_index: int, post_url: str, depth: int = 0, counter=None):
    if counter is None:
        counter = [0]
    for c in comments:
        idx = counter[0]
        counter[0] += 1
        yield {
            "post_index": post_index,
            "post_url": post_url,
            "comment_index": idx,
            "depth": depth,
            "author": c.get("author", ""),
            "date_text": c.get("date_text", ""),
            "date_iso": c.get("date_iso") or "",
            "text": c.get("text", ""),
            "reactions": "" if c.get("reactions") is None else c.get("reactions"),
            "link": c.get("link") or "",
        }
        yield from _walk_nested(c.get("replies", []), post_index, post_url, depth + 1, counter)


def write_json(payload: dict, path: Path):
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    _chmod600(path)


def write_csv(result: dict, payload: dict, stem: Path) -> dict:
    posts_path = stem.with_name(stem.name + "_posts.csv")
    comments_path = stem.with_name(stem.name + "_comments.csv")

    with posts_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=POST_COLUMNS, extrasaction="ignore")
        w.writeheader()
        for i, p in enumerate(payload["posts"], start=1):
            w.writerow(
                {
                    "index": i,
                    "post_id": p.get("post_id", ""),
                    "url": p.get("url", ""),
                    "author": p.get("author", ""),
                    "date_text": p.get("date_text", ""),
                    "date_iso": p.get("date_iso") or "",
                    "date_is_approx": "yes" if p.get("date_is_approx") else "no",
                    "text": p.get("text", ""),
                    "reactions": "" if p.get("reactions") is None else p.get("reactions"),
                    "comments_reported": ""
                    if p.get("comments_reported") is None
                    else p.get("comments_reported"),
                    "shares": "" if p.get("shares") is None else p.get("shares"),
                    "comments_collected": p.get("comments_collected", len(p.get("comments", []))),
                }
            )

    with comments_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COMMENT_COLUMNS, extrasaction="ignore")
        w.writeheader()
        for i, p in enumerate(payload["posts"], start=1):
            for row in _walk_nested(p.get("comments", []), i, p.get("url", "")):
                w.writerow(row)

    _chmod600(posts_path)
    _chmod600(comments_path)
    return {"posts_csv": str(posts_path), "comments_csv": str(comments_path)}


def write_markdown(result: dict, payload: dict, path: Path):
    meta = payload["meta"]
    lines: list[str] = []
    kind = meta.get("kind")
    title = "Facebook Post Export" if kind == "post" else "Facebook Page Export"
    page_name = (meta.get("page") or {}).get("name") or ""
    lines.append(f"# {title}" + (f" — {page_name}" if page_name else ""))
    lines.append("")
    lines.append(f"- Source: {meta.get('source_url')}")
    lines.append(f"- Scraped at: {meta.get('scraped_at')}")
    lines.append(f"- Posts collected: {meta['counts']['posts']}")
    lines.append(f"- Comments collected: {meta['counts']['comments_including_replies']}")
    if meta.get("warnings"):
        for w in meta["warnings"]:
            lines.append(f"- Warning: {w}")
    lines.append("")

    for i, p in enumerate(payload["posts"], start=1):
        lines.append(f"## Post {i}" + (f" — {p.get('date_text')}" if p.get("date_text") else ""))
        lines.append("")
        if p.get("author"):
            lines.append(f"**Author:** {p['author']}")
        if p.get("url"):
            lines.append(f"**URL:** {p['url']}")
        if p.get("post_id"):
            lines.append(f"**Post ID:** {p['post_id']}")
        if p.get("date_text"):
            approx = " (approximate)" if p.get("date_is_approx") else ""
            lines.append(f"**Published:** {p['date_text']}{approx}")
        metrics = []
        if p.get("reactions") is not None:
            metrics.append(f"reactions: {p['reactions']}")
        if p.get("comments_reported") is not None:
            metrics.append(f"comments: {p['comments_reported']}")
        if p.get("shares") is not None:
            metrics.append(f"shares: {p['shares']}")
        if metrics:
            lines.append(f"**Engagement:** {', '.join(metrics)}")
        lines.append("")
        lines.append(p.get("text") or "_No text extracted._")
        lines.append("")

        comments = p.get("comments") or []
        if comments:
            lines.append(f"### Comments ({meta['counts']['comments_including_replies']})")
            lines.append("")

            def emit(nodes, level=0):
                for c in nodes:
                    indent = "  " * level
                    date = f" — {c['date_text']}" if c.get("date_text") else ""
                    text = (c.get("text") or "").replace("\n", " ")
                    lines.append(f"{indent}- **{c.get('author') or 'Unknown'}**{date}: {text}")
                    if c.get("replies"):
                        emit(c["replies"], level + 1)

            emit(comments)
            lines.append("")
        else:
            lines.append("_No comments collected._")
            lines.append("")

    path.write_text("\n".join(lines), encoding="utf-8")
    _chmod600(path)


def export_all(result: dict, formats=("json", "csv", "md"), out_dir: Path | None = None,
               name: str | None = None, max_replies: int = 0) -> dict:
    """Write the requested formats; returns paths and counts."""
    out_dir = Path(out_dir) if out_dir else None
    if out_dir is None:
        env_out = os.environ.get("FB_OUT_DIR")
        if env_out:
            out_dir = Path(env_out)
        else:
            import fb_session as S

            out_dir = S.outputs_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(out_dir, 0o700)
    except OSError:
        pass

    ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    stem_name = name or f"{result.get('kind','fb')}_{_slug(result.get('source_url',''))}_{ts}"
    stem = out_dir / stem_name

    payload = build_payload(result, max_replies=max_replies)

    wanted = []
    for f in formats:
        f = f.strip().lower()
        if f == "all":
            wanted.extend(["json", "csv", "md"])
        elif f in ("json", "csv", "md", "markdown"):
            wanted.append("md" if f == "markdown" else f)
    wanted = list(dict.fromkeys(wanted)) or ["json"]

    files: dict[str, str] = {}
    if "json" in wanted:
        p = stem.with_name(stem.name + ".json")
        write_json(payload, p)
        files["json"] = str(p)
    if "csv" in wanted:
        files.update(write_csv(result, payload, stem))
    if "md" in wanted:
        p = stem.with_name(stem.name + ".md")
        write_markdown(result, payload, p)
        files["md"] = str(p)

    return {
        "files": files,
        "counts": payload["meta"]["counts"],
        "warnings": payload["meta"]["warnings"],
    }
