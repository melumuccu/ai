#!/usr/bin/env python3
"""サブ窓口が描画するアーティファクトの安全な写しを作る。

知らせの **アーティファクト** のビューワー URL を引数で受け、~/artifacts 下の実体を読み、
許可したタグ・属性・CSS だけで組み立て直した写しを一時ディレクトリへ書く。
描画するのはこの写しで、元のファイルは変えない。ファイルの中身は出力しない。
ダーク背景の .hero の中で code の文字が読めなくなる資料には、文字色を補う固定の CSS を写しの先頭に足す。

使い方: python3 -I resolve_artifact.py '<URL>' ['<URL>' ...]
出力: {"render": [{"url", "path", "source", "title", "digest"}], "skipped": [{"url", "reason", "title"?}]}
digest は写しの bytes の SHA-256（16 進 64 文字）。同じ元ファイルからは移動後も同じ値になる。
skipped の title は ~/artifacts 下の実体を確かめたあとに外れたものだけに付く。
"""

from __future__ import annotations

import datetime
import fcntl
import hashlib
import html
import html.parser
import json
import os
import pathlib
import re
import stat
import sys
import tempfile
import unicodedata
import urllib.parse

VIEWER_URL = re.compile(r"^https://coding-ai-viewer\.tailb3cfd6\.ts\.net/\?file=([A-Za-z0-9%._~-]+)$")
FILE_PATTERN = re.compile(r"^(?:(\d{4})/(0[1-9]|1[0-2])/)?([^/.][^/]{0,150}\.html)$")
MAX_RENDERS = 3
MAX_CHARS = 512_000
TITLE_MAX = 200

CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
SECRET_PATTERNS = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|\bgh[pousr]_[A-Za-z0-9]{36}"
    r"|\bgithub_pat_[A-Za-z0-9_]{20,}"
    r"|\bya29\.[0-9A-Za-z_-]{20,}"
    r"|\bA[KS]IA[0-9A-Z]{16}"
    r"|\bAIza[0-9A-Za-z_-]{35}"
    r"|\bsk-[A-Za-z0-9_-]{20,}"
    r"|\bxox[abprs]-[A-Za-z0-9-]{10,}"
    r"|\btskey-[a-z]+-[A-Za-z0-9-]{10,}"
    r"|\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
    r"|\"private_key\"\s*:",
)

# 動くもの・ほかを読み込むもの・入力欄。1 つでもあれば描画しない。
# meta などそのほかの許可外のタグは書き出さずに落とす（文字コードは写しの先頭で utf-8 に固定する）。
DANGEROUS_TAGS = {
    "script", "iframe", "frame", "frameset", "object", "embed", "applet", "base", "link",
    "form", "input", "button", "textarea", "select", "portal", "fencedframe", "noscript",
    "template", "xmp", "noembed", "noframes", "plaintext", "foreignobject", "animate", "set",
    "animatemotion", "animatetransform", "math", "audio", "video", "source", "track",
    "canvas", "dialog", "slot",
}
VOID_TAGS = {"br", "hr", "img", "col", "wbr"}
HTML_TAGS = {
    "html", "head", "body", "title", "style", "div", "span", "p", "br", "hr", "wbr",
    "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "dl", "dt", "dd",
    "table", "thead", "tbody", "tfoot", "tr", "th", "td", "caption", "colgroup", "col",
    "strong", "b", "em", "i", "u", "s", "small", "sub", "sup", "code", "pre", "kbd", "samp",
    "blockquote", "q", "cite", "a", "img", "figure", "figcaption", "section", "article",
    "header", "footer", "nav", "main", "aside", "details", "summary", "mark", "abbr", "time",
    "del", "ins", "label", "center", "font",
}
SVG_TAGS = {
    "svg", "g", "defs", "symbol", "use", "path", "rect", "circle", "ellipse", "line",
    "polyline", "polygon", "text", "tspan", "marker", "lineargradient", "radialgradient",
    "stop", "clippath", "mask", "pattern", "desc",
}
ALLOWED_TAGS = HTML_TAGS | SVG_TAGS

GLOBAL_ATTRS = {"class", "id", "title", "lang", "dir", "role", "style", "hidden", "tabindex"}
HTML_ATTRS = {
    "colspan", "rowspan", "scope", "headers", "width", "height", "align", "valign", "alt",
    "open", "start", "reversed", "type", "datetime", "cellpadding", "cellspacing", "border",
    "span", "target", "rel", "href", "src", "loading", "color", "size", "face", "value",
}
SVG_ATTRS = {
    "viewbox", "xmlns", "xmlns:xlink", "version", "preserveaspectratio", "x", "y", "x1", "y1",
    "x2", "y2", "cx", "cy", "r", "rx", "ry", "d", "points", "fill", "fill-opacity", "fill-rule",
    "stroke", "stroke-width", "stroke-dasharray", "stroke-dashoffset", "stroke-linecap",
    "stroke-linejoin", "stroke-opacity", "stroke-miterlimit", "opacity", "transform",
    "text-anchor", "dominant-baseline", "alignment-baseline", "font-size", "font-family",
    "font-weight", "font-style", "letter-spacing", "word-spacing", "dx", "dy", "rotate",
    "offset", "stop-color", "stop-opacity", "gradientunits", "gradienttransform",
    "markerwidth", "markerheight", "markerunits", "refx", "refy", "orient", "clip-path",
    "clippathunits", "clip-rule", "mask", "marker-start", "marker-mid", "marker-end",
    "xlink:href", "patternunits", "patterncontentunits", "patterntransform", "vector-effect",
    "shape-rendering", "visibility", "display", "textlength", "lengthadjust", "spreadmethod",
    "fx", "fy", "fr", "paint-order", "text-decoration", "baseline-shift", "maskunits",
    "maskcontentunits",
}
ALLOWED_ATTRS = GLOBAL_ATTRS | HTML_ATTRS | SVG_ATTRS
# SVG ではこれらの値を CSS として読むことがあるため、値をいつも CSS として検査する。
CSS_VALUE_ATTRS = (SVG_ATTRS | {"width", "height"}) - {"xlink:href", "xmlns", "xmlns:xlink", "version"}
LINK_REL = "noopener noreferrer"
ATTR_NAME = re.compile(r"^(?:aria-[a-z-]+|data-[a-z0-9-]+)$")

RASTER_DATA_URI = re.compile(r"^data:image/(?:png|jpeg|jpg|gif|webp|avif);base64,[A-Za-z0-9+/=]+$")
LINK_HREF = re.compile(r"^(?:https?://|mailto:|#)", re.IGNORECASE)
FRAGMENT_REF = re.compile(r"^#[A-Za-z0-9_-]+$")
CSS_URL = re.compile(r"url\(", re.IGNORECASE)
CSS_FRAGMENT_URL = re.compile(r"url\(\s*(['\"]?)#[A-Za-z0-9_-]+\1\s*\)", re.IGNORECASE)
CSS_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
CSS_FORBIDDEN = re.compile(
    r"\\|<|&|@import|@namespace|expression\s*\(|javascript:|(?<![-\w])behavior\s*:|-moz-binding"
    r"|(?:-webkit-)?(?:image-set|image|cross-fade|element|paint)\s*\(|src\s*\(",
    re.IGNORECASE,
)

HERO_SELECTOR = re.compile(r"\.hero(?![\w-])")
CODE_SELECTOR = re.compile(r"(?<![\w.#-])code(?![\w-])")
NO_BACKGROUND = {"none", "transparent", "inherit", "initial", "unset", "revert"}
# 資料の内容を混ぜない固定の文字列。:where() で優先度を 0 にし、資料側の指定が 1 つでもあればそちらを勝たせる。
HERO_CODE_FALLBACK = (
    '<style>:where(.hero code:not(pre *, [style*="background"])){color:var(--text,#0f172a)}</style>\n'
)


class Skip(Exception):
    def __init__(self, reason: str, title: str | None = None) -> None:
        super().__init__(reason)
        self.title = title


def check_css(css: str) -> str:
    if "/*" in CSS_COMMENT.sub("", css):
        raise Skip("unsafe-css")
    css = CSS_COMMENT.sub("", css)
    if CSS_FORBIDDEN.search(css):
        raise Skip("unsafe-css")
    if len(CSS_URL.findall(css)) != len(CSS_FRAGMENT_URL.findall(css)):
        raise Skip("unsafe-css")
    return css


def lacks_hero_code_color(css: str) -> bool:
    """code に背景色だけを指定し、文字色も .hero code の指定も無いか（.hero の白文字を継承して読めなくなる）。"""
    background = color = False
    for rule in css.split("}"):
        head, _, body = rule.rpartition("{")
        # `@charset "utf-8";` のような 1 文の at-rule が前に残るため、最後の `;` より後ろをセレクタとして読む。
        prelude = head.rpartition("{")[2].rpartition(";")[2]
        selectors = [selector.strip().lower() for selector in prelude.split(",")]
        for selector in selectors:
            hero = HERO_SELECTOR.search(selector)
            if hero and CODE_SELECTOR.search(selector, hero.end()):
                return False
        if "code" not in selectors:
            continue
        for declaration in body.split(";"):
            name, _, value = declaration.partition(":")
            name = name.strip().lower()
            if name in ("background", "background-color"):
                background = value.lower().replace("!important", "").strip() not in NO_BACKGROUND
            elif name == "color":
                color = True
    return background and not color


def check_attr(tag: str, name: str, value: str) -> str:
    if name.startswith("on"):
        raise Skip("active-content")
    if name in ("href", "xlink:href"):
        if re.search(r"[\x00-\x20\x7f]", value):
            raise Skip("unsafe-link")
        if tag == "a" and LINK_HREF.match(value):
            return value
        if tag != "a" and FRAGMENT_REF.match(value):
            return value
        raise Skip("unsafe-link")
    if name == "src":
        if tag == "img" and RASTER_DATA_URI.match(value):
            return value
        raise Skip("external-resource")
    if name == "style" or name in CSS_VALUE_ATTRS or CSS_URL.search(value):
        value = check_css(value)
    if re.search(r"\b(?:javascript|vbscript|data|file)\s*:", value, re.IGNORECASE):
        raise Skip("unsafe-link")
    return value


class Rebuilder(html.parser.HTMLParser):
    """許可したものだけを、エスケープし直して書き出す。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.in_style = False
        self.style_text: list[str] = []
        self.css: list[str] = []
        self.hero_tag: str | None = None
        self.hero_depth = 0
        self.code_in_hero = False

    def track_hero(self, tag: str, attrs) -> None:
        if tag == self.hero_tag:
            self.hero_depth += 1
        elif self.hero_tag is None and any(n == "class" and "hero" in (v or "").split() for n, v in attrs):
            self.hero_tag, self.hero_depth = tag, 1
        elif tag == "code" and self.hero_tag is not None:
            self.code_in_hero = True

    def emit_tag(self, tag: str, attrs, closing: bool) -> None:
        if tag in DANGEROUS_TAGS:
            raise Skip("active-content")
        for name, _ in attrs:
            if name.startswith("on"):
                raise Skip("active-content")
        if self.in_style:
            raise Skip("unsafe-css")
        if tag not in ALLOWED_TAGS:
            return
        parts = [tag]
        for name, value in attrs:
            if name not in ALLOWED_ATTRS and not ATTR_NAME.match(name):
                continue
            if tag == "a" and name == "rel":
                continue
            value = check_attr(tag, name, value or "")
            parts.append(f'{name}="{html.escape(value, quote=True)}"')
        if tag == "a":
            parts.append(f'rel="{LINK_REL}"')
        # HTML の要素で `/>` が閉じるのは SVG の中だけ。HTML の要素はブラウザと同じく開始タグとして書き出す。
        self_closing = closing and tag in SVG_TAGS
        self.out.append("<" + " ".join(parts) + (" />" if self_closing else ">"))
        if tag not in VOID_TAGS and not self_closing:
            self.track_hero(tag, attrs)
        if tag == "style":
            self.in_style = True
            if closing:
                # `<style />` のあとも、ブラウザは `</style>` までを CSS として読む。
                self.set_cdata_mode("style")

    def handle_starttag(self, tag, attrs):
        self.emit_tag(tag, attrs, closing=False)

    def handle_startendtag(self, tag, attrs):
        self.emit_tag(tag, attrs, closing=True)

    def handle_endtag(self, tag):
        if tag in DANGEROUS_TAGS:
            raise Skip("active-content")
        if tag == "style" and self.in_style:
            css = check_css("".join(self.style_text))
            self.out.append(css)
            self.css.append(css)
            self.style_text = []
            self.in_style = False
        elif self.in_style:
            raise Skip("unsafe-css")
        if tag in ALLOWED_TAGS and tag not in VOID_TAGS:
            self.out.append(f"</{tag}>")
            if tag == self.hero_tag:
                self.hero_depth -= 1
                if self.hero_depth == 0:
                    self.hero_tag = None

    def handle_data(self, data):
        if self.in_style:
            self.style_text.append(data)
        else:
            self.out.append(html.escape(data, quote=False))

    def handle_pi(self, data):
        raise Skip("active-content")

    def unknown_decl(self, data):
        raise Skip("active-content")


def rebuild(text: str) -> str:
    if CONTROL_CHARS.search(text):
        raise Skip("control-chars")
    if SECRET_PATTERNS.search(text) or SECRET_PATTERNS.search(html.unescape(text)):
        raise Skip("secret-detected")
    parser = Rebuilder()
    parser.feed(text)
    parser.close()
    if parser.in_style:
        raise Skip("unsafe-css")
    fallback = HERO_CODE_FALLBACK if parser.code_in_hero and lacks_hero_code_color("\n".join(parser.css)) else ""
    result = '<!doctype html>\n<meta charset="utf-8">\n' + fallback + "".join(parser.out)
    if CONTROL_CHARS.search(result):
        raise Skip("control-chars")
    if SECRET_PATTERNS.search(result) or SECRET_PATTERNS.search(html.unescape(result)):
        raise Skip("secret-detected")
    if len(result) > MAX_CHARS:
        raise Skip("too-large")
    return result


def decode_file_param(url: str) -> str:
    match = VIEWER_URL.match(url)
    if not match:
        raise Skip("not-viewer-url")
    try:
        value = urllib.parse.unquote(match.group(1), errors="strict")
    except UnicodeDecodeError:
        raise Skip("bad-file-param") from None
    if "%" in value or "\\" in value or ".." in value:
        raise Skip("bad-file-param")
    if any(unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") for ch in value):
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


def opened_path(fd: int) -> pathlib.Path | None:
    if not hasattr(fcntl, "F_GETPATH"):
        return None
    raw = fcntl.fcntl(fd, fcntl.F_GETPATH, b"\0" * 1024)
    return pathlib.Path(os.fsdecode(raw.split(b"\0", 1)[0]))


def disk_name(path: pathlib.Path, info: os.stat_result) -> str:
    """APFS は名前の NFC/NFD・大文字小文字を区別せずに開くため、ディスク上の実際の名前を返す。

    URL の表記が揺れても同じファイルなら同じ title になるようにする。表記の揺れ以外で名前が違う
    エントリ（ハードリンクなど）は使わない。
    """
    def fold(name: str) -> str:
        return unicodedata.normalize("NFC", name).casefold()

    requested = unicodedata.normalize("NFC", path.name)
    try:
        with os.scandir(path.parent) as entries:
            for entry in entries:
                if fold(entry.name) != fold(requested) or entry.inode() != info.st_ino:
                    continue
                if entry.stat(follow_symlinks=False).st_dev == info.st_dev:
                    return unicodedata.normalize("NFC", entry.name)
    except OSError:
        pass
    return requested


def read_source(path: pathlib.Path, root: pathlib.Path) -> tuple[str, str, tuple[int, int]]:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        # 通常ファイルの実体を確かめられていないため title を付けない。
        raise Skip("unreadable") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            # ディレクトリは fdopen で開けないため、先に確かめる。
            raise Skip("outside-artifacts")
        handle = os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise
    with handle:
        real = opened_path(handle.fileno())
        if real is not None and not real.resolve().is_relative_to(root):
            raise Skip("outside-artifacts")
        name = disk_name(path, info)
        if info.st_size > MAX_CHARS * 4:
            raise Skip("too-large", name[:TITLE_MAX])
        data = handle.read(MAX_CHARS * 4 + 1)
    identity = (info.st_dev, info.st_ino)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise Skip("unreadable", name[:TITLE_MAX]) from None
    if len(text) > MAX_CHARS:
        raise Skip("too-large", name[:TITLE_MAX])
    return text, name, identity


def resolve_one(url: str, root: pathlib.Path, today: datetime.date) -> tuple[pathlib.Path, str, tuple[int, int], str]:
    value = decode_file_param(url)
    try:
        path = locate(root, value, today).resolve(strict=True)
    except FileNotFoundError:
        raise Skip("not-found") from None
    except (OSError, RuntimeError):
        raise Skip("unreadable") from None
    if not path.is_relative_to(root) or path.suffix != ".html":
        raise Skip("outside-artifacts")
    text, name, identity = read_source(path, root)
    try:
        return path, name[:TITLE_MAX], identity, rebuild(text)
    except Skip as skip:
        raise Skip(str(skip), name[:TITLE_MAX]) from None


def resolve(urls: list[str], root: pathlib.Path, today: datetime.date, out_dir: pathlib.Path) -> dict:
    root = root.resolve()
    render: list[dict] = []
    skipped: list[dict] = []
    seen: set[tuple[int, int]] = set()
    for url in urls:
        try:
            source, title, identity, rebuilt = resolve_one(url, root, today)
        except Skip as skip:
            item = {"url": url, "reason": str(skip)}
            if skip.title is not None:
                item["title"] = skip.title
            skipped.append(item)
            continue
        if identity in seen:
            continue
        if len(render) >= MAX_RENDERS:
            skipped.append({"url": url, "reason": "over-limit", "title": title})
            continue
        seen.add(identity)
        data = rebuilt.encode("utf-8")
        copy = out_dir / f"{len(render) + 1}.html"
        fd = os.open(copy, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        render.append({
            "url": url, "path": str(copy), "source": str(source), "title": title,
            "digest": hashlib.sha256(data).hexdigest(),
        })
    return {"render": render, "skipped": skipped}


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: resolve_artifact.py '<URL>' ['<URL>' ...]", file=sys.stderr)
        return 2
    out_dir = pathlib.Path(tempfile.mkdtemp(prefix="kf-artifact-render-"))
    result = resolve(argv, pathlib.Path.home() / "artifacts", datetime.date.today(), out_dir)
    if not result["render"]:
        out_dir.rmdir()
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
