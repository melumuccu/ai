#!/usr/bin/env python3
"""サブ窓口が描画してよいアーティファクトを決める。

知らせの **アーティファクト** の URL を引数で受け、描画してよい ~/artifacts 下の
実体パスと、描画しない URL と理由を JSON で返す。ファイルの中身は出力しない。

使い方: python3 -I resolve_artifact.py '<URL>' ['<URL>' ...]
"""

from __future__ import annotations

import datetime
import json
import pathlib
import re
import sys
import urllib.parse

VIEWER_HOST = "coding-ai-viewer.tailb3cfd6.ts.net"
VIEWER_PATHS = ("/", "/index.html")
MAX_RENDERS = 3
MAX_CHARS = 512_000

FILE_PATTERN = re.compile(r"^(?:(\d{4})/(0[1-9]|1[0-2])/)?([^/.][^/]*\.html)$")
CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")

# ページを開いただけで動くもの・外へ通信するもの・ほかのファイルを読み込むもの
ACTIVE_CONTENT = re.compile(
    r"<script|<iframe|<object|<embed|<base\b|<link\b|<form\b|<meta[^>]*http-equiv"
    r"|\son[a-z]+\s*=|javascript:|vbscript:|data:text/html|@import",
    re.IGNORECASE,
)
RESOURCE_REFS = re.compile(
    r"""(?:\s(?:src|srcset|xlink:href|poster|background)\s*=\s*["']?([^"'\s>]*))"""
    r"""|(?:<(?:image|use|feimage)\b[^>]*?\shref\s*=\s*["']?([^"'\s>]*))"""
    r"""|(?:url\(\s*["']?([^"')]*))""",
    re.IGNORECASE,
)
SECRET_PATTERNS = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|\bgh[pousr]_[A-Za-z0-9]{36}"
    r"|\bgithub_pat_[A-Za-z0-9_]{20,}"
    r"|\bya29\.[0-9A-Za-z_-]{20,}"
    r"|\bAKIA[0-9A-Z]{16}"
    r"|\bAIza[0-9A-Za-z_-]{35}"
    r"|\bsk-[A-Za-z0-9_-]{20,}"
    r"|\bxox[abprs]-[A-Za-z0-9-]{10,}"
    r"|\"private_key\"\s*:",
)


class Skip(Exception):
    pass


def decode_file_param(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.netloc != VIEWER_HOST:
        raise Skip("not-viewer-url")
    if parts.path not in VIEWER_PATHS:
        raise Skip("not-viewer-url")
    try:
        params = urllib.parse.parse_qs(parts.query, strict_parsing=True)
    except ValueError:
        raise Skip("bad-query") from None
    values = params.get("file", [])
    if len(values) != 1:
        raise Skip("bad-query")
    value = values[0]
    if "%" in value or "\\" in value or ".." in value or CONTROL_CHARS.search(value):
        raise Skip("bad-file-param")
    if not FILE_PATTERN.match(value):
        raise Skip("bad-file-param")
    return value


def recent_month_dirs(root: pathlib.Path, today: datetime.date) -> list[pathlib.Path]:
    first = today.replace(day=1)
    previous = (first - datetime.timedelta(days=1)).replace(day=1)
    return [root / f"{d.year:04d}" / f"{d.month:02d}" for d in (first, previous)]


def locate(root: pathlib.Path, value: str, today: datetime.date) -> pathlib.Path:
    candidate = root / value
    if candidate.exists():
        return candidate
    if "/" in value:
        raise Skip("not-found")
    matches = [d / value for d in recent_month_dirs(root, today) if (d / value).exists()]
    if len(matches) != 1:
        raise Skip("not-found")
    return matches[0]


def check_content(text: str) -> None:
    if SECRET_PATTERNS.search(text):
        raise Skip("secret-detected")
    if ACTIVE_CONTENT.search(text):
        raise Skip("active-content")
    for match in RESOURCE_REFS.finditer(text):
        ref = next((g for g in match.groups() if g is not None), "").strip()
        if ref.startswith("#") or ref.lower().startswith("data:image/"):
            continue
        raise Skip("external-resource")


def resolve_one(url: str, root: pathlib.Path, today: datetime.date) -> pathlib.Path:
    value = decode_file_param(url)
    try:
        path = locate(root, value, today).resolve(strict=True)
    except FileNotFoundError:
        raise Skip("not-found") from None
    if not path.is_relative_to(root) or not path.is_file() or path.suffix != ".html":
        raise Skip("outside-artifacts")
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise Skip("unreadable") from None
    if len(text) > MAX_CHARS:
        raise Skip("too-large")
    check_content(text)
    return path


def resolve(urls: list[str], root: pathlib.Path, today: datetime.date) -> dict:
    root = root.resolve()
    render: list[dict] = []
    skipped: list[dict] = []
    seen: set[pathlib.Path] = set()
    for url in urls:
        try:
            path = resolve_one(url, root, today)
        except Skip as skip:
            skipped.append({"url": url, "reason": str(skip)})
            continue
        if path in seen:
            continue
        if len(render) >= MAX_RENDERS:
            skipped.append({"url": url, "reason": "over-limit"})
            continue
        seen.add(path)
        render.append({"path": str(path), "fileName": path.name})
    return {"render": render, "skipped": skipped}


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: resolve_artifact.py '<URL>' ['<URL>' ...]", file=sys.stderr)
        return 2
    result = resolve(argv, pathlib.Path.home() / "artifacts", datetime.date.today())
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
