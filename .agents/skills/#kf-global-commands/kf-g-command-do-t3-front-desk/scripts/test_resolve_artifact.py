import contextlib
import datetime
import hashlib
import io
import importlib.machinery
import importlib.util
import os
import pathlib
import shutil
import sys
import tempfile
import time
import unicodedata
import unittest
import urllib.parse

sys.dont_write_bytecode = True
SCRIPT = pathlib.Path(__file__).resolve().parent / "resolve_artifact.py"
loader = importlib.machinery.SourceFileLoader("resolve_artifact", str(SCRIPT))
spec = importlib.util.spec_from_loader(loader.name, loader)
ra = importlib.util.module_from_spec(spec)
loader.exec_module(ra)

TODAY = datetime.date(2026, 12, 26)
HOST = "coding-ai-viewer.tailb3cfd6.ts.net"
PAGE = """<!doctype html><html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>資料 &amp; 比較</title><style>:root{--primary:#2563eb}body{background:url(#g);scroll-behavior:smooth;overscroll-behavior:contain}</style></head>
<body><!-- メモ --><h1 class="hero">見出し</h1><a href="https://example.com/" target="_blank">外部</a>
<img alt="図" src="data:image/png;base64,iVBORw0KGgo=">
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><defs><linearGradient id="g"><stop offset="0" stop-color="#fff"/></linearGradient></defs>
<rect width="10" height="10" fill="url(#g)" style="stroke:#000"/><use href="#g"/><text x="1" y="5">a &lt; b</text></svg></body></html>"""


def viewer(file_value: str) -> str:
    return f"https://{HOST}/?file={urllib.parse.quote(file_value, safe='')}"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = pathlib.Path(self.tmp.name)
        self.root = base / "artifacts"
        self.out = base / "out"
        self.out.mkdir()
        for month in ("2026/12", "2026/11", "2026/06"):
            (self.root / month).mkdir(parents=True)
        self.write("43_資料.html")
        self.write("2026/12/38_評価.html")
        self.write("2026/11/10_先月.html")
        self.write("2026/06/01_昔.html")
        self.outside = base / "secret.html"
        self.outside.write_text(PAGE, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel: str, text: str = PAGE) -> pathlib.Path:
        path = self.root / rel
        path.write_text(text, encoding="utf-8")
        return path

    def run_urls(self, *urls):
        return ra.resolve(list(urls), self.root, TODAY, self.out)

    def reason(self, url):
        result = self.run_urls(url)
        self.assertEqual(result["render"], [])
        return result["skipped"][0]["reason"]

    def body_reason(self, body):
        self.write("50_x.html", f"<html><body>{body}</body></html>")
        return self.reason(viewer("50_x.html"))


class ResolveTest(Base):
    def test_top_level_and_archived(self):
        result = self.run_urls(viewer("43_資料.html"), viewer("2026/12/38_評価.html"))
        self.assertEqual([r["title"] for r in result["render"]], ["43_資料.html", "38_評価.html"])
        self.assertEqual(result["skipped"], [])
        for item in result["render"]:
            self.assertTrue(pathlib.Path(item["path"]).is_relative_to(self.out))
            self.assertEqual(oct(os.stat(item["path"]).st_mode & 0o777), "0o600")
        self.assertEqual((self.root / "43_資料.html").read_text(encoding="utf-8"), PAGE)

    def test_archived_after_notice_found_in_recent_months(self):
        self.assertEqual(self.run_urls(viewer("10_先月.html"))["render"][0]["title"], "10_先月.html")

    def test_old_archive_not_matched(self):
        self.assertEqual(self.reason(viewer("01_昔.html")), "not-found")

    def test_ambiguous_recent_match_skipped(self):
        self.write("2026/12/10_先月.html")
        self.assertEqual(self.reason(viewer("10_先月.html")), "not-found")

    def test_rejects_non_viewer_urls(self):
        for url in [
            f"https://evil.example/?file=43.html",
            f"https://{HOST}@evil.example/?file=43.html",
            f"https://{HOST}:8443/?file=43.html",
            f"http://{HOST}/?file=43.html",
            f"https://{HOST}/api?file=43.html",
            f"https://{HOST}/index.html?file=43.html",
            viewer("43_資料.html") + "&x=1",
            viewer("43_資料.html") + "#top",
            f"https://{HOST}/?file=43_資料.html",
            f"https://{HOST}/?file=a'$(id).html",
            f"https://{HOST}/?file=a\\",
            "file:///etc/hosts",
            str(self.root / "43_資料.html"),
        ]:
            with self.subTest(url=url):
                self.assertEqual(self.reason(url), "not-viewer-url")

    def test_rejects_traversal_and_odd_names(self):
        for value in ["../secret.html", "/etc/passwd.html", "2026/12/../../../secret.html",
                      "%2e%2e%2fsecret.html", ".hidden.html", "a\\b.html", "43_資料.txt",
                      "2026/13/x.html", "x/y.html", "a\nb.html", "a" * 200 + ".html"]:
            with self.subTest(value=value[:30]):
                self.assertEqual(self.reason(viewer(value)), "bad-file-param")

    def test_rejects_symlink_out_of_root(self):
        os.symlink(self.outside, self.root / "99_link.html")
        self.assertEqual(self.reason(viewer("99_link.html")), "outside-artifacts")

    def test_rejects_symlinked_month_dir_out_of_root(self):
        target = pathlib.Path(self.tmp.name) / "elsewhere"
        target.mkdir()
        (target / "05_x.html").write_text(PAGE, encoding="utf-8")
        (self.root / "2026" / "10").symlink_to(target)
        self.assertEqual(self.reason(viewer("2026/10/05_x.html")), "outside-artifacts")

    def test_symlink_loop_is_skipped(self):
        os.symlink(self.root / "97_loop.html", self.root / "98_loop.html")
        os.symlink(self.root / "98_loop.html", self.root / "97_loop.html")
        self.assertIn(self.reason(viewer("98_loop.html")), {"unreadable", "not-found"})

    def test_too_large(self):
        self.write("54_x.html", "<html>" + "a" * ra.MAX_CHARS + "</html>")
        self.assertEqual(self.reason(viewer("54_x.html")), "too-large")

    def test_dedupe_and_limit(self):
        for i in range(55, 59):
            self.write(f"{i}_x.html")
        urls = [viewer("43_資料.html"), viewer("43_資料.html")] + [viewer(f"{i}_x.html") for i in range(55, 59)]
        result = self.run_urls(*urls)
        self.assertEqual(len(result["render"]), ra.MAX_RENDERS)
        self.assertEqual([s["reason"] for s in result["skipped"]], ["over-limit", "over-limit"])


class DigestTest(Base):
    def digest(self, url, out=None):
        result = ra.resolve([url], self.root, TODAY, out or self.out)
        self.assertEqual(result["skipped"], [])
        return result["render"][0]

    def fresh_out(self):
        out = pathlib.Path(tempfile.mkdtemp(dir=self.tmp.name))
        return out

    def test_digest_is_sha256_of_written_copy(self):
        item = self.digest(viewer("43_資料.html"))
        self.assertRegex(item["digest"], r"^[0-9a-f]{64}$")
        self.assertEqual(item["digest"], hashlib.sha256(pathlib.Path(item["path"]).read_bytes()).hexdigest())

    def test_digest_is_deterministic_across_calls(self):
        first = self.digest(viewer("43_資料.html"))
        second = self.digest(viewer("43_資料.html"), self.fresh_out())
        self.assertNotEqual(first["path"], second["path"])
        self.assertEqual(first["digest"], second["digest"])

    def test_digest_survives_archive_move(self):
        before = self.digest(viewer("43_資料.html"))
        shutil.move(str(self.root / "43_資料.html"), str(self.root / "2026/12/43_資料.html"))
        moved = self.digest(viewer("2026/12/43_資料.html"), self.fresh_out())
        bare = self.digest(viewer("43_資料.html"), self.fresh_out())
        self.assertEqual(before["digest"], moved["digest"])
        self.assertEqual(before["digest"], bare["digest"])

    def test_digest_changes_with_content(self):
        before = self.digest(viewer("43_資料.html"))
        self.write("43_資料.html", PAGE.replace("見出し", "新しい見出し"))
        after = self.digest(viewer("43_資料.html"), self.fresh_out())
        self.assertNotEqual(before["digest"], after["digest"])


class SkippedTitleTest(Base):
    def skipped(self, *urls):
        return self.run_urls(*urls)["skipped"]

    def test_title_on_skips_after_real_file_found(self):
        self.write("50_x.html", "<html><body><script>x</script></body></html>")
        self.write("54_x.html", "<html>" + "a" * ra.MAX_CHARS + "</html>")
        (self.root / "56_bin.html").write_bytes(b"\xff\xfe")
        self.write("2026/12/57_x.html", "<html><body><iframe></iframe></body></html>")
        self.write("59_x.html", "<p>" + "gh" + "p_" + "A" * 36 + "</p>")
        for rel, reason in [("50_x.html", "active-content"), ("54_x.html", "too-large"),
                            ("56_bin.html", "unreadable"), ("2026/12/57_x.html", "active-content"),
                            ("57_x.html", "active-content"), ("59_x.html", "secret-detected")]:
            with self.subTest(rel=rel):
                name = rel.rsplit("/", 1)[-1]
                self.assertEqual(self.skipped(viewer(rel)), [{"url": viewer(rel), "reason": reason, "title": name}])

    def test_title_on_over_limit(self):
        for i in range(55, 59):
            self.write(f"{i}_x.html")
        result = self.run_urls(*[viewer(f"{i}_x.html") for i in range(55, 59)])
        self.assertEqual(result["skipped"], [{"url": viewer("58_x.html"), "reason": "over-limit", "title": "58_x.html"}])

    def test_no_title_before_real_file_found(self):
        os.symlink(self.outside, self.root / "99_link.html")
        (self.root / "96_dir.html").mkdir()
        (self.root / "notes.design.md").write_text("x", encoding="utf-8")
        os.symlink(self.root / "notes.design.md", self.root / "95_md.html")
        for url in [viewer("01_昔.html"), viewer("99_link.html"), viewer("../secret.html"),
                    "https://evil.example/?file=43.html", viewer("96_dir.html"), viewer("95_md.html")]:
            with self.subTest(url=url):
                self.assertNotIn("title", self.skipped(url)[0])
        self.assertEqual(self.skipped(viewer("96_dir.html"))[0]["reason"], "outside-artifacts")

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root can read mode 000")
    def test_no_title_when_open_fails(self):
        locked = self.write("94_locked.html")
        locked.chmod(0)
        try:
            self.assertEqual(self.skipped(viewer("94_locked.html")),
                             [{"url": viewer("94_locked.html"), "reason": "unreadable"}])
        finally:
            locked.chmod(0o600)

    def test_rejects_control_and_format_chars_in_file_param(self):
        self.write("43_資\u202e料.html")
        for value in ["43_\t資料.html", "43_資料\r.html", "43_資\u202e料.html", "43_資料\x85.html",
                      "43_資料\u2028.html", "43_資料\u2029.html"]:
            url = viewer(value)
            with self.subTest(value=ascii(value)):
                self.assertEqual(self.skipped(url), [{"url": url, "reason": "bad-file-param"}])


class RebuildTest(Base):
    def test_rebuilt_page_keeps_layout_and_drops_meta_and_comments(self):
        out = ra.rebuild(PAGE)
        self.assertTrue(out.startswith('<!doctype html>\n<meta charset="utf-8">'))
        self.assertEqual(out.count("<meta"), 1)
        self.assertNotIn("メモ", out)
        for kept in ['<h1 class="hero">', 'fill="url(#g)"', '<use href="#g" />', "a &lt; b",
                     "資料 &amp; 比較", 'href="https://example.com/"', "scroll-behavior:smooth"]:
            self.assertIn(kept, out)

    def test_rejects_active_content(self):
        for body in [
            "<script>console.log(1)</script>", "<img src=x onerror=alert(1)>",
            '<svg/onload="fetch(1)">', '<details open=""ontoggle="x()">', "<SCRIPT>x</SCRIPT>",
            '<iframe srcdoc="x"></iframe>', '<link rel=stylesheet href="https://cdn.example/a.css">',
            "<form><button>x</button></form>", "<svg><foreignObject></foreignObject></svg>",
            '<svg><animate attributeName="href" to="javascript:alert(1)"/></svg>',
            "<svg><set attributeName=x to=y /></svg>", "<template><img></template>",
            "<?xml-stylesheet href='x'?>", "<![CDATA[x]]>", "<noscript>x</noscript>",
        ]:
            with self.subTest(body=body):
                self.assertEqual(self.body_reason(body), "active-content")

    def test_rejects_unsafe_links_and_resources(self):
        cases = {
            '<a href="&#106;avascript:alert(1)">x</a>': "unsafe-link",
            '<a href=" javascript:alert(1)">x</a>': "unsafe-link",
            '<a href="data:text/html,x">x</a>': "unsafe-link",
            '<svg><image href="https://evil.example/a.png"/></svg>': None,
            '<svg><use href="https://evil.example/a.svg#x"/></svg>': "unsafe-link",
            '<svg><use xlink:href="/Users/me/a.svg#x"/></svg>': "unsafe-link",
            '<img alt=""src="/Users/me/secret.png">': "external-resource",
            '<img src="https://evil.example/a.png">': "external-resource",
            '<img src="file:///etc/a.png">': "external-resource",
            '<img src="a.png">': "external-resource",
            '<img src="data:image/svg+xml;base64,PHN2Zz4=">': "external-resource",
        }
        for body, reason in cases.items():
            with self.subTest(body=body):
                if reason is None:
                    self.write("50_x.html", f"<html><body>{body}</body></html>")
                    out = self.run_urls(viewer("50_x.html"))["render"]
                    text = pathlib.Path(out[0]["path"]).read_text(encoding="utf-8")
                    self.assertNotIn("evil", text)
                else:
                    self.assertEqual(self.body_reason(body), reason)

    def test_dropped_attributes_never_reach_output(self):
        body = ('<img src="data:image/png;base64,AA==" srcset="data:image/gif;base64,R0= 1x, https://evil.example/x.png 2x">'
                '<div formaction="https://evil.example" ping="https://evil.example" background="https://evil.example/a.png">x</div>'
                '<meta title=">" http-equiv="refresh" content="0;url=https://evil.example/">')
        self.write("50_x.html", f"<html><body>{body}</body></html>")
        out = self.run_urls(viewer("50_x.html"))["render"]
        text = pathlib.Path(out[0]["path"]).read_text(encoding="utf-8")
        self.assertNotIn("evil", text)
        self.assertNotIn("refresh", text)

    def test_rejects_unsafe_css(self):
        for body in [
            '<div style="background:&#117;rl(\'https://evil.example/a.png\')">x</div>',
            '<style>body{background:\\75\\72\\6c("https://evil.example/a.png")}</style>',
            '<style>@\\69mport "https://evil.example/a.css";</style>',
            '<style>@import "https://evil.example/a.css";</style>',
            '<style>body{background-image:image-set("https://evil.example/a.png" 1x)}</style>',
            '<style>body{background:url(https://evil.example/a.png)}</style>',
            '<style>body{background:url(/Users/me/a.png)}</style>',
            '<svg><style>a{background:&#117;rl(https://evil.example/x)}</style></svg>',
            '<style>@font-face{font-family:x;src:url("https://evil.example/f.woff")}</style>',
            '<style>a{b:c} /* open',
            '<style>a{}</style',
            '<svg><rect fill="url(https://evil.example/x)"/></svg>',
        ]:
            with self.subTest(body=body):
                self.assertEqual(self.body_reason(body), "unsafe-css")

    def test_rejects_control_chars_and_other_charsets(self):
        self.assertEqual(self.body_reason('<meta charset="iso-2022-jp"><\x1b(Bscript>x</script>'), "control-chars")

    def test_rejects_secrets_including_entities(self):
        token = "gh" + "p_" + "A" * 36
        entity_token = "&#103;h" + "p_" + "A" * 36
        key = "-----BEGIN " + "PRIVATE KEY-----"
        tskey = "tskey-" + "auth-" + "k" * 20
        for secret in [token, entity_token, key, tskey]:
            with self.subTest(secret=secret[:8]):
                self.assertEqual(self.body_reason(secret), "secret-detected")

    def test_rejects_secret_joined_after_rebuild(self):
        token = "gh<!-- x -->p_" + "A" * 36
        self.assertEqual(self.body_reason(token), "secret-detected")
        self.assertEqual(self.body_reason("gh<meta name=x>p_" + "A" * 36), "secret-detected")

    def test_no_false_secret_on_task_names(self):
        self.write("53_x.html", "<html><body>20261226-model-availability-preflight task-availability-preflight</body></html>")
        self.assertEqual(len(self.run_urls(viewer("53_x.html"))["render"]), 1)

    def test_text_with_url_word_is_not_css(self):
        self.write("53_x.html", "<html><body><p>実在しない URL(<code>https://x.invalid</code>)</p></body></html>")
        self.assertEqual(len(self.run_urls(viewer("53_x.html"))["render"]), 1)

    def test_self_closing_style_is_still_checked(self):
        for body in [
            '<style/>body{background:url(https://evil.example/a.png)}</style>',
            '<style />@import "https://evil.example/a.css";</style>',
            '<svg><style/>a{background:url(https://evil.example/x)}</style></svg>',
            '<style/>a{}',
        ]:
            with self.subTest(body=body):
                self.assertEqual(self.body_reason(body), "unsafe-css")

    def test_self_closing_style_with_safe_css_is_kept_as_start_tag(self):
        out = ra.rebuild("<html><head><style/>body{color:red}</style></head><body>x</body></html>")
        self.assertIn("<style>body{color:red}</style>", out)
        self.assertNotIn("/>", out)

    def test_html_elements_never_written_self_closing(self):
        out = ra.rebuild('<div/><br/><span class="a"/><svg><rect width="1" height="1"/></svg>')
        self.assertIn("<div>", out)
        self.assertIn("<br>", out)
        self.assertIn('<span class="a">', out)
        self.assertIn('<rect width="1" height="1" />', out)
        self.assertNotIn("<div />", out)
        self.assertNotIn("<br />", out)

    def test_style_split_across_chunks_is_checked_whole(self):
        parser = ra.Rebuilder()
        parser.feed("<style>body{background:ur")
        with self.assertRaises(ra.Skip):
            parser.feed("l(https://evil.example/a.png)}</style>")

    def test_svg_presentation_attrs_checked_as_css(self):
        for body in [
            '<svg><rect fill="u\\72l(https://evil.example/x)"/></svg>',
            '<svg><rect mask="image-set(\'https://evil.example/x\' 1x)"/></svg>',
            '<svg><text font-family="a;@import x">t</text></svg>',
            '<svg><rect clip-path="url(https://evil.example/x)"/></svg>',
        ]:
            with self.subTest(body=body):
                self.assertEqual(self.body_reason(body), "unsafe-css")

    def test_href_checked_before_css_url(self):
        self.assertEqual(self.body_reason('<a href="data:text/html;base64,PHA+url(#a)">x</a>'), "unsafe-link")

    def test_links_get_noopener(self):
        out = ra.rebuild('<a href="https://example.com/" rel="opener" target="_blank">x</a>')
        self.assertIn('rel="noopener noreferrer"', out)
        self.assertNotIn('rel="opener"', out)
        self.assertEqual(out.count("rel="), 1)

    def test_output_rechecked_for_control_chars(self):
        self.assertNotRegex(ra.rebuild("<p>a&#1;b&#x7f;c&#27;</p>"), ra.CONTROL_CHARS)
        original = ra.Rebuilder.handle_data
        ra.Rebuilder.handle_data = lambda parser, data: parser.out.append("\x1b")
        try:
            with self.assertRaises(ra.Skip) as caught:
                ra.rebuild("<p>x</p>")
        finally:
            ra.Rebuilder.handle_data = original
        self.assertEqual(str(caught.exception), "control-chars")

    def test_empty_out_dir_removed_when_nothing_rendered(self):
        made = []
        real = ra.tempfile.mkdtemp
        def fake(**kwargs):
            made.append(pathlib.Path(real(dir=self.tmp.name, **kwargs)))
            return str(made[-1])
        ra.tempfile.mkdtemp = fake
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                ra.main(["https://evil.example/?file=x.html"])
        finally:
            ra.tempfile.mkdtemp = real
        self.assertFalse(made[0].exists())


NFC_NAME = "60_サブ窓口.html"
NFD_NAME = unicodedata.normalize("NFD", NFC_NAME)


class HeroCodeFallbackTest(Base):
    BROKEN = ".hero{background:#0f172a;color:#fff}code{background:var(--surface-subtle);padding:1px}"
    BODY = '<header class="top hero"><h1>題 <code>notice</code></h1></header>'

    def has_fallback(self, css, body=BODY):
        rebuilt = ra.rebuild(f"<html><head><style>{css}</style></head><body>{body}</body></html>")
        self.assertIn(rebuilt.count(ra.HERO_CODE_FALLBACK), (0, 1))
        return ra.HERO_CODE_FALLBACK in rebuilt

    def test_added_when_hero_code_inherits_white(self):
        for css in [self.BROKEN, "@media (min-width:1px){" + self.BROKEN + "}",
                    "code,.mono{background-color:#f1f5f9}", "code,pre{font-size:12px}code{background:#eee}",
                    self.BROKEN + ".hero h1,.note code{margin:0}", self.BROKEN + "pre code{color:inherit}",
                    '@charset "utf-8";@layer base;code{background:#eee}',
                    self.BROKEN + "/* .hero code{color:#fff} */",
                    self.BROKEN + "</style><style>p{margin:0}"]:
            with self.subTest(css=css):
                self.assertTrue(self.has_fallback(css))

    def test_not_added_when_page_defines_colors(self):
        for css in [self.BROKEN + ".hero code{background:rgba(255,255,255,.14)}",
                    self.BROKEN + "header.hero p > code{color:#fff}",
                    "code{background:#eee;color:#000}", "code{background:#eee}code{color:#000}",
                    "code{font-size:12px}", "code{background:none}", "code{background:transparent}",
                    "code{background:inherit}", "code{background:#eee}code{background:none !important}",
                    self.BROKEN + "</style><style>.hero code{color:#fff}",
                    ".code{background:#eee}", ""]:
            with self.subTest(css=css):
                self.assertFalse(self.has_fallback(css))

    def test_only_for_code_inside_hero(self):
        for body, expected in [
            ('<div class="hero"><div>a</div><code>x</code></div>', True),
            ('<div class="hero"><div>a</div></div><div><code>x</code></div>', False),
            ('<header class="hero">a</header><p><code>x</code></p>', False),
            ('<div class="hero">a</div><div class="hero"><code>x</code></div>', True),
            ('<div class="hero-pill"><code>x</code></div>', False),
            ("<p><code>x</code></p>", False),
        ]:
            with self.subTest(body=body):
                self.assertEqual(self.has_fallback(self.BROKEN, body), expected)

    def test_only_a_fixed_prefix_is_added(self):
        text = f"<html><head><style>{self.BROKEN}</style></head><body>{self.BODY}</body></html>"
        prefix = '<!doctype html>\n<meta charset="utf-8">\n'
        self.assertEqual(ra.rebuild(text), prefix + ra.HERO_CODE_FALLBACK + text)
        fixed = ra.HERO_CODE_FALLBACK.removeprefix("<style>").removesuffix("</style>\n")
        self.assertEqual(ra.check_css(fixed), fixed)

    def test_unsafe_css_still_rejected(self):
        with self.assertRaisesRegex(ra.Skip, "unsafe-css"):
            ra.rebuild(f"<style>{self.BROKEN}a{{background:url(https://e.example/x)}}</style>{self.BODY}")

    def test_scan_stays_linear_on_hostile_css(self):
        for css in ["a" * 400_000, ".hero " * 80_000, "{" * 400_000, "code," * 80_000]:
            with self.subTest(css=css[:6]):
                started = time.monotonic()
                ra.lacks_hero_code_color(css)
                self.assertLess(time.monotonic() - started, 2)


class NameVariantTest(Base):
    """APFS などで、URL の NFC/NFD・大文字小文字の違いが同じ実体を開く場合。"""

    def setUp(self):
        super().setUp()
        self.write(NFC_NAME)
        self.write("61_Plan.html")
        if not (self.root / NFD_NAME).exists() or not (self.root / "61_plan.html").exists():
            self.skipTest("normalization/case-insensitive filesystem only")

    def test_title_uses_name_on_disk(self):
        for url, name in [(viewer(NFD_NAME), NFC_NAME), (viewer("61_plan.html"), "61_Plan.html")]:
            with self.subTest(name=name):
                out = pathlib.Path(tempfile.mkdtemp(dir=self.tmp.name))
                self.assertEqual(ra.resolve([url], self.root, TODAY, out)["render"][0]["title"], name)

    def test_skipped_title_uses_name_on_disk(self):
        self.write(NFC_NAME, "<script>x</script>")
        self.assertEqual(self.run_urls(viewer(NFD_NAME))["skipped"][0]["title"], NFC_NAME)
        self.write("61_Plan.html", "a" * (ra.MAX_CHARS * 4 + 1))
        self.assertEqual(self.run_urls(viewer("61_plan.html"))["skipped"],
                         [{"url": viewer("61_plan.html"), "reason": "too-large", "title": "61_Plan.html"}])

    def test_variants_deduped_as_one_file(self):
        result = self.run_urls(viewer(NFC_NAME), viewer(NFD_NAME), viewer("61_Plan.html"), viewer("61_PLAN.html"))
        self.assertEqual([r["title"] for r in result["render"]], [NFC_NAME, "61_Plan.html"])
        self.assertEqual(result["skipped"], [])

    def test_hard_link_name_not_used(self):
        os.link(self.root / NFC_NAME, self.root / "62_other.html")
        self.assertEqual(self.run_urls(viewer("62_other.html"))["render"][0]["title"], "62_other.html")


if __name__ == "__main__":
    unittest.main()
