import datetime
import importlib.machinery
import importlib.util
import os
import pathlib
import tempfile
import unittest
import urllib.parse

SCRIPT = pathlib.Path(__file__).resolve().parent / "resolve_artifact.py"
loader = importlib.machinery.SourceFileLoader("resolve_artifact", str(SCRIPT))
spec = importlib.util.spec_from_loader(loader.name, loader)
ra = importlib.util.module_from_spec(spec)
loader.exec_module(ra)

TODAY = datetime.date(2026, 12, 26)
PAGE = "<!doctype html><html><head><style>body{background:url('data:image/png;base64,AA')}</style></head><body><a href=\"https://example.com/\">x</a><svg xmlns=\"http://www.w3.org/2000/svg\"><use href=\"#a\"/></svg></body></html>"


def viewer(file_value: str, host: str = ra.VIEWER_HOST, path: str = "/") -> str:
    return f"https://{host}{path}?file={urllib.parse.quote(file_value, safe='')}"


class ResolveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name) / "artifacts"
        (self.root / "2026" / "12").mkdir(parents=True)
        (self.root / "2026" / "11").mkdir(parents=True)
        (self.root / "2026" / "06").mkdir(parents=True)
        self.write("43_資料.html")
        self.write("2026/12/38_評価.html")
        self.write("2026/11/10_先月.html")
        self.write("2026/06/01_昔.html")
        self.outside = pathlib.Path(self.tmp.name) / "secret.html"
        self.outside.write_text(PAGE, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel: str, text: str = PAGE) -> pathlib.Path:
        path = self.root / rel
        path.write_text(text, encoding="utf-8")
        return path

    def run_urls(self, *urls):
        return ra.resolve(list(urls), self.root, TODAY)

    def reason(self, url):
        result = self.run_urls(url)
        self.assertEqual(result["render"], [])
        return result["skipped"][0]["reason"]

    def test_top_level_and_archived(self):
        result = self.run_urls(viewer("43_資料.html"), viewer("2026/12/38_評価.html"))
        names = [r["fileName"] for r in result["render"]]
        self.assertEqual(names, ["43_資料.html", "38_評価.html"])
        self.assertEqual(result["skipped"], [])

    def test_archived_after_notice_found_in_recent_months(self):
        result = self.run_urls(viewer("10_先月.html"))
        self.assertEqual(result["render"][0]["fileName"], "10_先月.html")

    def test_old_archive_not_matched(self):
        self.assertEqual(self.reason(viewer("01_昔.html")), "not-found")

    def test_ambiguous_recent_match_skipped(self):
        self.write("2026/12/10_先月.html")
        self.assertEqual(self.reason(viewer("10_先月.html")), "not-found")

    def test_rejects_other_hosts_and_schemes(self):
        for url in [
            viewer("43_資料.html", host="evil.example"),
            viewer("43_資料.html", host=f"{ra.VIEWER_HOST}@evil.example"),
            viewer("43_資料.html", host=f"{ra.VIEWER_HOST}:8443"),
            viewer("43_資料.html").replace("https://", "http://"),
            viewer("43_資料.html", path="/api"),
            "file:///etc/hosts",
            str(self.root / "43_資料.html"),
        ]:
            with self.subTest(url=url):
                self.assertEqual(self.reason(url), "not-viewer-url")

    def test_rejects_traversal_and_odd_names(self):
        for value in ["../secret.html", "/etc/passwd.html", "2026/12/../../../secret.html",
                      "%2e%2e%2fsecret.html", ".hidden.html", "a\\b.html", "43_資料.txt",
                      "2026/13/x.html", "x/y.html", "a\nb.html"]:
            with self.subTest(value=value):
                self.assertEqual(self.reason(viewer(value)), "bad-file-param")

    def test_rejects_duplicate_or_missing_file_param(self):
        url = viewer("43_資料.html") + "&file=2026%2F12%2F38_%E8%A9%95%E4%BE%A1.html"
        self.assertEqual(self.reason(url), "bad-query")
        self.assertEqual(self.reason(f"https://{ra.VIEWER_HOST}/"), "bad-query")

    def test_rejects_symlink_out_of_root(self):
        os.symlink(self.outside, self.root / "99_link.html")
        self.assertEqual(self.reason(viewer("99_link.html")), "outside-artifacts")

    def test_rejects_symlinked_month_dir_out_of_root(self):
        target = pathlib.Path(self.tmp.name) / "elsewhere"
        target.mkdir()
        (target / "05_x.html").write_text(PAGE, encoding="utf-8")
        (self.root / "2026" / "10").symlink_to(target)
        self.assertEqual(self.reason(viewer("2026/10/05_x.html")), "outside-artifacts")

    def test_rejects_active_content(self):
        for body in ["<script>console.log(1)</script>", "<img src=x onerror=alert(1)>",
                     "<a href=\"javascript:alert(1)\">x</a>", "<iframe src=\"#\"></iframe>",
                     "<link rel=stylesheet href=\"https://cdn.example/a.css\">",
                     "<style>@import 'a.css';</style>", "<meta http-equiv=\"refresh\" content=\"0\">"]:
            with self.subTest(body=body):
                self.write("50_x.html", f"<html><body>{body}</body></html>")
                self.assertEqual(self.reason(viewer("50_x.html")), "active-content")

    def test_rejects_external_and_local_resources(self):
        for body in ["<img src=\"https://example.com/a.png\">", "<img src=\"/Users/me/a.png\">",
                     "<img src=\"file:///etc/a.png\">", "<img src=\"a.png\">",
                     "<svg><image href=\"/Users/me/a.png\"/></svg>",
                     "<div style=\"background:url(/Users/me/a.png)\"></div>"]:
            with self.subTest(body=body):
                self.write("51_x.html", f"<html><body>{body}</body></html>")
                self.assertEqual(self.reason(viewer("51_x.html")), "external-resource")

    def test_rejects_secrets(self):
        token = "gh" + "p_" + "A" * 36
        key = "-----BEGIN " + "PRIVATE KEY-----"
        for secret in [token, key]:
            with self.subTest(secret=secret[:6]):
                self.write("52_x.html", f"<html><body>{secret}</body></html>")
                self.assertEqual(self.reason(viewer("52_x.html")), "secret-detected")

    def test_no_false_secret_on_task_names(self):
        self.write("53_x.html", "<html><body>20261226-model-availability-preflight task-availability-preflight</body></html>")
        self.assertEqual(len(self.run_urls(viewer("53_x.html"))["render"]), 1)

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


if __name__ == "__main__":
    unittest.main()
