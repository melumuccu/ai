import base64
import datetime
import email.message
import http.server
import importlib.machinery
import importlib.util
import io
import json
import os
import pathlib
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
from typing import Any, Sequence

SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent


def load_module(name: str, path: pathlib.Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


gsec = load_module("gsec_module_wif_test", SCRIPTS_DIR / "gsec")
gsec_wif = gsec.gsec_wif


class FakeIO(gsec.RuntimeIO):
    def __init__(
        self,
        *,
        env: dict[str, str] | None = None,
        cwd: pathlib.Path | None = None,
        config_path: pathlib.Path,
        cmd_handler=None,
    ) -> None:
        super().__init__(
            env=env if env is not None else {},
            cwd=cwd,
            config_path=config_path,
        )
        self.cmd_handler = cmd_handler
        self.commands: list[tuple[list[str], bytes | None]] = []
        self.exec_calls: list[tuple[list[str], dict[str, str]]] = []
        self.stdout_lines: list[str] = []
        self.stderr_lines: list[str] = []

    def out(self, message: str) -> None:
        self.stdout_lines.append(message)

    def err(self, message: str) -> None:
        self.stderr_lines.append(message)

    def run_cmd(self, argv: Sequence[str], *, input_bytes: bytes | None = None):
        cmd_list = list(argv)
        self.commands.append((cmd_list, input_bytes))
        if self.cmd_handler is not None:
            return self.cmd_handler(cmd_list, input_bytes)
        return gsec.CommandResult(0, b"", b"")

    def exec_cmd(self, argv: Sequence[str], env: dict[str, str]) -> int:
        self.exec_calls.append((list(argv), dict(env)))
        return 0


class _FakeHttpResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self, amt: int | None = None) -> bytes:
        return self._body if amt is None else self._body[:amt]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _make_http_error(
    code: int,
    payload: dict[str, Any] | None = None,
    url: str = "https://example.invalid",
) -> urllib.error.HTTPError:
    raw = json.dumps(payload).encode("utf-8") if payload is not None else b""
    hdrs = email.message.Message()
    return urllib.error.HTTPError(url, code, "ERR", hdrs, io.BytesIO(raw))


def _sa_email_for(secret_name: str, project_id: str = "vault-proj") -> str:
    parsed = gsec.parse_secret_name(secret_name)
    sa_id = gsec_wif.derive_sa_name(parsed.app, parsed.module, parsed.env, parsed.purpose)
    return f"{sa_id}@{project_id}.iam.gserviceaccount.com"


def _create_reader_layout(
    base: pathlib.Path,
    *,
    app: str = "coding-ai",
    project_id: str = "vault-proj",
    secret_names: Sequence[str] | None = None,
    key_created_at: str = "2026-12-01T00:00:00Z",
) -> tuple[pathlib.Path, pathlib.Path, pathlib.Path, pathlib.Path]:
    config_root = base / "gsec"
    os.makedirs(config_root, mode=0o700, exist_ok=True)
    os.chmod(config_root, 0o700)
    gsec_wif.ensure_reader_dir_tree(config_root, app)

    signer_dir = base / "share"
    os.makedirs(signer_dir, mode=0o700, exist_ok=True)
    os.chmod(signer_dir, 0o700)
    signer = signer_dir / "se-signer"
    signer.write_bytes(b"#!/bin/sh\nexit 0\n")
    os.chmod(signer, 0o700)

    blob = gsec_wif.reader_blob_file(config_root, app)
    blob.write_bytes(b"fake-se-blob")
    os.chmod(blob, 0o600)

    names = list(secret_names or (f"{app}__mem0__prod__env", f"{app}__dashboard__prod__env"))
    secrets = {name: _sa_email_for(name, project_id) for name in names}

    cfg = gsec_wif.ReaderConfig(
        auth="wif",
        app=app,
        project_id=project_id,
        project_number="123456789012",
        pool=gsec_wif.derive_pool_name(app),
        provider=gsec_wif.derive_provider_name(app),
        issuer=gsec_wif.derive_default_issuer(app),
        subject=gsec_wif.derive_subject(app),
        signer=str(signer),
        blob=str(blob),
        secrets=secrets,
        key_created_at=key_created_at,
    )
    cfg_path = gsec_wif.reader_config_file(config_root, app)
    gsec_wif.write_reader_config(cfg_path, cfg)
    return config_root, cfg_path, signer, blob


class NamingAndConfigTests(unittest.TestCase):
    def test_derive_sa_name_prevents_boundary_collisions_and_respects_30_char_limit(self) -> None:
        sa1 = gsec_wif.derive_sa_name("coding-ai", "mem0", "prod", "env")
        sa2 = gsec_wif.derive_sa_name("coding", "ai-mem0", "prod", "env")
        self.assertNotEqual(sa1, sa2)
        self.assertLessEqual(len(sa1), 30)
        self.assertLessEqual(len(sa2), 30)

        sa_a = gsec_wif.derive_sa_name("a", "b-c", "prod", "env")
        sa_b = gsec_wif.derive_sa_name("a-b", "c", "prod", "env")
        self.assertNotEqual(sa_a, sa_b)

        dash = gsec_wif.derive_sa_name("coding-ai", "dashboard", "prod", "env")
        self.assertEqual(dash, "gsec-r-coding-ai-dashbo-125be1")
        self.assertEqual(len(dash), 30)

        sa_prod = gsec_wif.derive_sa_name("coding-ai", "dashboard", "prod", "env")
        sa_dev = gsec_wif.derive_sa_name("coding-ai", "dashboard", "dev", "env")
        self.assertNotEqual(sa_prod, sa_dev)

    def test_validators_reject_trailing_newlines_and_control_chars(self) -> None:
        with self.assertRaises(gsec.GsecError):
            gsec_wif.validate_app_name("coding-ai\n")
        with self.assertRaises(gsec.GsecError):
            gsec_wif.validate_project_id("vault-proj\n")
        with self.assertRaises(gsec.GsecError):
            gsec_wif.validate_issuer_url("https://gsec-reader.coding-ai.invalid\n")
        with self.assertRaises(gsec.GsecError):
            gsec_wif._toml_escape("bad\nvalue")
        with self.assertRaises(gsec.GsecError):
            gsec_wif._toml_escape("bad\x00value")

    def test_config_roundtrip_and_strict_derived_validation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            config_root, cfg_path, signer, _ = _create_reader_layout(pathlib.Path(td))
            loaded = gsec_wif.load_reader_config(
                cfg_path,
                expected_app="coding-ai",
                config_root=config_root,
                expected_signer=signer,
                parse_secret_fn=gsec.parse_secret_name,
            )
            self.assertEqual(loaded.pool, "gsec-mac-coding-ai")
            parsed_simple = gsec_wif._parse_simple_toml(cfg_path.read_text(encoding="utf-8"), cfg_path)
            self.assertEqual(parsed_simple["secrets"], loaded.secrets)

            # Tampered signer rejected
            with self.assertRaises(gsec.GsecError):
                gsec_wif.load_reader_config(
                    cfg_path,
                    expected_app="coding-ai",
                    config_root=config_root,
                    expected_signer=pathlib.Path("/tmp/other-signer"),
                    parse_secret_fn=gsec.parse_secret_name,
                )

            # Tampered pool rejected
            bad_text = cfg_path.read_text(encoding="utf-8").replace("gsec-mac-coding-ai", "other-pool")
            cfg_path.write_text(bad_text, encoding="utf-8")
            os.chmod(cfg_path, 0o600)
            with self.assertRaises(gsec.GsecError):
                gsec_wif.load_reader_config(
                    cfg_path,
                    expected_app="coding-ai",
                    config_root=config_root,
                    expected_signer=signer,
                    parse_secret_fn=gsec.parse_secret_name,
                )

    def test_permission_and_symlink_guards(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            config_root, cfg_path, _, _ = _create_reader_layout(base)

            os.chmod(cfg_path.parent, 0o755)
            with self.assertRaises(gsec.GsecError):
                gsec_wif.verify_reader_dir_tree(config_root, "coding-ai")
            os.chmod(cfg_path.parent, 0o700)

            os.chmod(cfg_path, 0o644)
            with self.assertRaises(gsec.GsecError):
                gsec_wif.load_reader_config(cfg_path)
            os.chmod(cfg_path, 0o600)

            link_path = base / "link.toml"
            os.symlink(cfg_path, link_path)
            with self.assertRaises(gsec.GsecError):
                gsec_wif.load_reader_config(link_path)


class WifReaderTests(unittest.TestCase):
    def _make_fake_signer(self, *, exit_code: int = 0, stderr: bytes = b""):
        def fake_subproc(cmd, *, input=b"", stdout=None, stderr_arg=None, check=False, timeout=None, **kwargs):
            if exit_code != 0:
                return subprocess.CompletedProcess(cmd, exit_code, b"", stderr)
            sub = cmd[1]
            if sub == "jwk":
                return subprocess.CompletedProcess(
                    cmd, 0, b'{"keys":[{"kid":"kid-1","kty":"EC","crv":"P-256","x":"a","y":"b"}]}', b""
                )
            if sub == "sign":
                return subprocess.CompletedProcess(cmd, 0, b"c2lnbmF0dXJl", b"")
            return subprocess.CompletedProcess(cmd, 2, b"", b"bad")

        return fake_subproc

    def test_wif_reader_access_caches_sts_and_borrows_per_secret_sa(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            _, cfg_path, _, _ = _create_reader_layout(pathlib.Path(td))
            cfg = gsec_wif.load_reader_config(cfg_path)
            calls: list[str] = []

            class FakeOpener:
                def open(self, req, timeout=None):
                    calls.append(req.full_url)
                    if req.full_url == gsec_wif.STS_URL:
                        return _FakeHttpResponse(json.dumps({"access_token": "ya29.fed-token"}).encode())
                    if "generateAccessToken" in req.full_url:
                        return _FakeHttpResponse(json.dumps({"accessToken": "ya29.sa-token"}).encode())
                    if "coding-ai__mem0__prod__env" in req.full_url:
                        data = base64.b64encode(b"API_KEY=secret123\n").decode()
                        return _FakeHttpResponse(json.dumps({"payload": {"data": data}}).encode())
                    raise AssertionError(f"unexpected url: {req.full_url}")

            reader = gsec_wif.WifReader(
                cfg,
                opener=FakeOpener(),  # type: ignore[arg-type]
                run_subprocess=self._make_fake_signer(),
                sleep_fn=lambda _: None,
            )
            self.assertEqual(reader.access_latest("coding-ai__mem0__prod__env"), "API_KEY=secret123\n")
            self.assertEqual(reader.access_latest("coding-ai__mem0__prod__env"), "API_KEY=secret123\n")
            self.assertEqual(sum(1 for u in calls if u == gsec_wif.STS_URL), 1)
            self.assertEqual(sum(1 for u in calls if "generateAccessToken" in u), 1)

    def test_empty_secret_handling_strictly_404_not_found_and_400_destroyed_only(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            _, cfg_path, _, _ = _create_reader_layout(pathlib.Path(td))
            cfg = gsec_wif.load_reader_config(cfg_path)

            def make_opener(secret_error: urllib.error.HTTPError):
                class FakeOpener:
                    def open(self, req, timeout=None):
                        if req.full_url == gsec_wif.STS_URL:
                            return _FakeHttpResponse(json.dumps({"access_token": "ya29.fed"}).encode())
                        if "generateAccessToken" in req.full_url:
                            return _FakeHttpResponse(json.dumps({"accessToken": "ya29.sa"}).encode())
                        raise secret_error

                return FakeOpener()

            r404 = gsec_wif.WifReader(
                cfg,
                opener=make_opener(_make_http_error(404, {"error": {"status": "NOT_FOUND", "message": "Secret has no versions"}})),  # type: ignore[arg-type]
                run_subprocess=self._make_fake_signer(),
                sleep_fn=lambda _: None,
            )
            self.assertEqual(r404.access_latest("coding-ai__dashboard__prod__env", allow_empty_initial=True), "")
            with self.assertRaises(gsec.GsecError):
                r404.access_latest("coding-ai__dashboard__prod__env", allow_empty_initial=False)

            # 404 with unparseable body (empty api_status) must NOT be treated as empty
            r404_raw = gsec_wif.WifReader(
                cfg,
                opener=make_opener(_make_http_error(404, None)),  # type: ignore[arg-type]
                run_subprocess=self._make_fake_signer(),
                sleep_fn=lambda _: None,
            )
            with self.assertRaises(gsec.GsecError):
                r404_raw.access_latest("coding-ai__dashboard__prod__env", allow_empty_initial=True)

            # 400 FAILED_PRECONDITION + DESTROYED -> ""
            r400 = gsec_wif.WifReader(
                cfg,
                opener=make_opener(_make_http_error(400, {"error": {"status": "FAILED_PRECONDITION", "message": "Secret Version is in DESTROYED state"}})),  # type: ignore[arg-type]
                run_subprocess=self._make_fake_signer(),
                sleep_fn=lambda _: None,
            )
            self.assertEqual(r400.access_latest("coding-ai__dashboard__prod__env", allow_empty_initial=True), "")

            # 403 PERMISSION_DENIED must ALWAYS fail
            r403 = gsec_wif.WifReader(
                cfg,
                opener=make_opener(_make_http_error(403, {"error": {"status": "PERMISSION_DENIED", "message": "denied"}})),  # type: ignore[arg-type]
                run_subprocess=self._make_fake_signer(),
                sleep_fn=lambda _: None,
            )
            with self.assertRaises(gsec.GsecError):
                r403.access_latest("coding-ai__dashboard__prod__env", allow_empty_initial=True)

    def test_real_no_redirect_handler_blocks_302_without_following(self) -> None:
        followed = False

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                nonlocal followed
                if self.path == "/start":
                    self.send_response(302)
                    self.send_header("Location", "/target")
                    self.end_headers()
                else:
                    followed = True
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"{}")

            def log_message(self, format, *args):  # noqa: A002
                return

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                _, cfg_path, _, _ = _create_reader_layout(pathlib.Path(td))
                cfg = gsec_wif.load_reader_config(cfg_path)
                reader = gsec_wif.WifReader(
                    cfg,
                    opener=gsec_wif._DEFAULT_OPENER,
                    run_subprocess=self._make_fake_signer(),
                    sleep_fn=lambda _: None,
                )
                with self.assertRaises(gsec_wif.WifHttpError) as ctx:
                    reader._call("redirect test", f"http://127.0.0.1:{port}/start", token="ya29.secret")
                self.assertEqual(ctx.exception.code, 302)
                self.assertFalse(followed)
        finally:
            server.shutdown()
            server.server_close()

    def test_5xx_retries_tls_no_retry_jwt_redaction_and_signer_exit_3(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            _, cfg_path, _, _ = _create_reader_layout(pathlib.Path(td))
            cfg = gsec_wif.load_reader_config(cfg_path)

            # 5xx retried twice then succeeds
            calls = 0

            class Flaky5xxOpener:
                def open(self, req, timeout=None):
                    nonlocal calls
                    calls += 1
                    if calls <= 2:
                        raise _make_http_error(503, {"error": {"status": "UNAVAILABLE", "message": "busy"}})
                    return _FakeHttpResponse(json.dumps({"ok": True}).encode())

            r5xx = gsec_wif.WifReader(
                cfg,
                opener=Flaky5xxOpener(),  # type: ignore[arg-type]
                run_subprocess=self._make_fake_signer(),
                sleep_fn=lambda _: None,
            )
            self.assertEqual(r5xx._call("flaky", "https://example.invalid"), {"ok": True})
            self.assertEqual(calls, 3)

            # SSLCertVerificationError not retried
            ssl_calls = 0

            class SslOpener:
                def open(self, req, timeout=None):
                    nonlocal ssl_calls
                    ssl_calls += 1
                    raise urllib.error.URLError(ssl.SSLCertVerificationError("bad cert"))

            r_ssl = gsec_wif.WifReader(
                cfg,
                opener=SslOpener(),  # type: ignore[arg-type]
                run_subprocess=self._make_fake_signer(),
                sleep_fn=lambda _: None,
            )
            with self.assertRaises(gsec.GsecError):
                r_ssl._call("ssl", "https://example.invalid")
            self.assertEqual(ssl_calls, 1)

            # JWT token-like strings redacted
            class JwtLeakOpener:
                def open(self, req, timeout=None):
                    raise _make_http_error(
                        400,
                        {"error": "invalid_grant", "error_description": "jwt eyJhbGciOiJFUzI1NiJ9.eyJzdWIiOiJ4In0.sig123"},
                    )

            r_jwt = gsec_wif.WifReader(
                cfg,
                opener=JwtLeakOpener(),  # type: ignore[arg-type]
                run_subprocess=self._make_fake_signer(),
                sleep_fn=lambda _: None,
            )
            with self.assertRaises(gsec.GsecError) as ctx:
                r_jwt._call("jwt", "https://example.invalid")
            self.assertNotIn("eyJhbGciOiJFUzI1NiJ9", str(ctx.exception))
            self.assertIn("<redacted>", str(ctx.exception))

            # Signer exit code 3 produces key recovery hint
            r_unusable = gsec_wif.WifReader(
                cfg,
                run_subprocess=self._make_fake_signer(exit_code=3, stderr=b"se-signer: key locked"),
                sleep_fn=lambda _: None,
            )
            with self.assertRaises(gsec.GsecError) as ctx3:
                r_unusable.access_latest("coding-ai__mem0__prod__env")
            self.assertIn("gsec reader rotate --app coding-ai", str(ctx3.exception))


class DispatchAndFailClosedTests(unittest.TestCase):
    def test_fail_closed_on_missing_dir_only_corrupt_toml_dangling_symlink_and_invalid_auth(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            config_root = base / "gsec"
            os.makedirs(config_root, mode=0o700)

            # GSEC_READ_AUTH=wif without config -> 125, no gcloud
            io = FakeIO(env={"GSEC_READ_AUTH": "wif"}, config_path=config_root / "config.toml")
            self.assertEqual(gsec.main(["run", "coding-ai__mem0__prod__env", "--", "true"], io=io), 125)
            self.assertEqual(io.commands, [])

            # Invalid GSEC_READ_AUTH
            io_bad = FakeIO(env={"GSEC_READ_AUTH": "bogus"}, config_path=config_root / "config.toml")
            self.assertEqual(gsec.main(["run", "coding-ai__mem0__prod__env", "--", "true"], io=io_bad), 125)

            # Directory readers/coding-ai exists without config.toml -> auto mode MUST fail-closed (no gcloud)
            gsec_wif.ensure_reader_dir_tree(config_root, "coding-ai")
            io_dir = FakeIO(env={"GSEC_PROJECT": "vault-proj"}, config_path=config_root / "config.toml")
            self.assertEqual(
                gsec.main(["run", "coding-ai__mem0__prod__env", "--", "true"], io=io_dir, gcloud_bin="gcloud"),
                125,
            )
            self.assertEqual(io_dir.commands, [])

            # GSEC_READ_AUTH=gcloud rejected when WIF markers exist
            io_gc = FakeIO(
                env={"GSEC_PROJECT": "vault-proj", "GSEC_READ_AUTH": "gcloud"},
                config_path=config_root / "config.toml",
            )
            self.assertEqual(
                gsec.main(["keys", "coding-ai__mem0__prod__env"], io=io_gc, gcloud_bin="gcloud"),
                1,
            )
            self.assertEqual(io_gc.commands, [])

            # Dangling symlink config.toml -> fail-closed
            cfg_path = gsec_wif.reader_config_file(config_root, "coding-ai")
            os.symlink(base / "does-not-exist", cfg_path)
            io_sym = FakeIO(env={"GSEC_PROJECT": "vault-proj"}, config_path=config_root / "config.toml")
            self.assertEqual(
                gsec.main(["keys", "coding-ai__mem0__prod__env"], io=io_sym, gcloud_bin="gcloud"),
                1,
            )
            self.assertEqual(io_sym.commands, [])

            # chmod 000 on gsec dir MUST fail-closed (never fall back to gcloud even on Python 3.15)
            os.chmod(config_root, 0o000)
            try:
                io_perm = FakeIO(env={"GSEC_PROJECT": "vault-proj"}, config_path=config_root / "config.toml")
                self.assertEqual(
                    gsec.main(["run", "coding-ai__mem0__prod__env", "--", "true"], io=io_perm, gcloud_bin="gcloud"),
                    125,
                )
                self.assertEqual(io_perm.commands, [])
            finally:
                os.chmod(config_root, 0o700)

    def test_auto_mode_uses_wif_for_configured_app_and_gcloud_for_other_apps(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            config_root, _, signer, _ = _create_reader_layout(pathlib.Path(td), app="coding-ai")
            called_wif: list[str] = []

            class StubWifReader:
                def __init__(self, cfg) -> None:
                    self.cfg = cfg

                def access_latest(self, secret_name: str, *, allow_empty_initial: bool = False) -> str:
                    called_wif.append(secret_name)
                    return "MEM0_API_KEY=ok\n"

            io_wif = FakeIO(env={}, config_path=config_root / "config.toml")
            rc = gsec.main(
                ["run", "--require", "MEM0_API_KEY", "coding-ai__mem0__prod__env", "--", "echo", "ok"],
                io=io_wif,
                gcloud_bin=None,
                signer_path=signer,
                wif_reader_factory=StubWifReader,
            )
            self.assertEqual(rc, 0)
            self.assertEqual(called_wif, ["coding-ai__mem0__prod__env"])
            self.assertEqual(io_wif.commands, [])

            io_other = FakeIO(
                env={"GSEC_PROJECT": "vault-proj"},
                config_path=config_root / "config.toml",
                cmd_handler=lambda cmd, inp: gsec.CommandResult(0, b"OTHER_KEY=val\n", b""),
            )
            rc2 = gsec.main(
                ["keys", "other-app__api__prod__env"],
                io=io_other,
                gcloud_bin="gcloud",
                signer_path=signer,
                wif_reader_factory=StubWifReader,
            )
            self.assertEqual(rc2, 0)
            self.assertEqual(io_other.stdout_lines, ["OTHER_KEY"])


class ReaderAdminTests(unittest.TestCase):
    def test_build_rejects_symlink_and_handles_swiftc_failure(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            src = base / "main.swift"
            src.write_text("print(1)\n", encoding="utf-8")
            share = base / "share"
            os.makedirs(share, mode=0o700)
            target = share / "se-signer"
            os.symlink(base / "elsewhere", target)
            io = FakeIO(config_path=base / "gsec" / "config.toml")
            with self.assertRaises(gsec.GsecError):
                gsec_wif.cmd_reader_build(io, source_path=src, signer_path=target, which_fn=lambda _: "/usr/bin/swiftc")

            os.unlink(target)
            io_fail = FakeIO(
                config_path=base / "gsec" / "config.toml",
                cmd_handler=lambda cmd, inp: gsec.CommandResult(1, b"", b"compile error"),
            )
            with self.assertRaises(gsec.GsecError):
                gsec_wif.cmd_reader_build(io_fail, source_path=src, signer_path=target, which_fn=lambda _: "/usr/bin/swiftc")
            self.assertFalse(target.exists())

    def test_init_replace_replaces_existing_blob_atomically_and_clears_next_blob(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            config_root, _, signer, blob = _create_reader_layout(base, app="coding-ai")
            stale_next = gsec_wif.reader_next_blob_file(config_root, "coding-ai")
            stale_next.write_bytes(b"stale-next-blob")
            os.chmod(stale_next, 0o600)

            def handler(cmd: list[str], inp: bytes | None):
                if cmd[1] == "init":
                    pathlib.Path(cmd[2]).write_bytes(b"new-blob-bytes")
                    os.chmod(cmd[2], 0o600)
                    return gsec.CommandResult(0, b"", b"")
                if cmd[1] == "jwk":
                    return gsec.CommandResult(0, b'{"keys":[{"kid":"new-kid"}]}', b"")
                return gsec.CommandResult(0, b"", b"")

            io = FakeIO(config_path=config_root / "config.toml", cmd_handler=handler)
            rc = gsec.main(["reader", "init", "--app", "coding-ai", "--replace"], io=io, signer_path=signer)
            self.assertEqual(rc, 0)
            self.assertEqual(blob.read_bytes(), b"new-blob-bytes")
            self.assertFalse(stale_next.exists())

    def test_setup_guard_revoked_fail_closed_and_reenable_paths(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            config_root, _, signer, _ = _create_reader_layout(
                base, app="coding-ai", secret_names=["coding-ai__mem0__prod__env"]
            )

            # Non-NOT_FOUND error on pool describe MUST fail-closed (not treated as absent)
            def err_handler(cmd: list[str], inp: bytes | None):
                if cmd[0] == str(signer) and cmd[1] == "jwk":
                    return gsec.CommandResult(0, b'{"keys":[{"kid":"k1"}]}', b"")
                if cmd[1:3] == ["projects", "describe"]:
                    return gsec.CommandResult(0, b"123456789012\n", b"")
                if cmd[1:4] == ["iam", "workload-identity-pools", "describe"]:
                    return gsec.CommandResult(1, b"", b"PERMISSION_DENIED: forbidden")
                return gsec.CommandResult(0, b"", b"")

            io_err = FakeIO(
                env={"GSEC_PROJECT": "vault-proj"},
                config_path=config_root / "config.toml",
                cmd_handler=err_handler,
            )
            rc_err = gsec.main(
                ["reader", "setup", "--app", "coding-ai", "--secret", "coding-ai__mem0__prod__env"],
                io=io_err,
                gcloud_bin="gcloud",
                signer_path=signer,
            )
            self.assertEqual(rc_err, 1)
            self.assertTrue(any("PERMISSION_DENIED" in line for line in io_err.stderr_lines))

            # --reenable with a NEW key succeeds and passes --no-disabled and --condition=None
            def reenable_handler(cmd: list[str], inp: bytes | None):
                if cmd[0] == str(signer) and cmd[1] == "jwk":
                    return gsec.CommandResult(0, b'{"keys":[{"kid":"brand-new-kid"}]}', b"")
                if cmd[1:3] == ["projects", "describe"]:
                    return gsec.CommandResult(0, b"123456789012\n", b"")
                if cmd[1:4] == ["iam", "workload-identity-pools", "describe"]:
                    return gsec.CommandResult(0, b"ACTIVE\n", b"")
                if cmd[1:5] == ["iam", "workload-identity-pools", "providers", "describe"]:
                    if "--format=json" in cmd:
                        return gsec.CommandResult(
                            0,
                            json.dumps(
                                {
                                    "state": "ACTIVE",
                                    "disabled": True,
                                    "oidc": {"jwksJson": json.dumps({"keys": [{"kid": "old-kid"}]})},
                                }
                            ).encode(),
                            b"",
                        )
                    return gsec.CommandResult(0, b"ACTIVE\n", b"")
                if cmd[1:4] == ["iam", "service-accounts", "describe"]:
                    return gsec.CommandResult(1, b"", b"NOT_FOUND")
                if cmd[1:3] == ["projects", "get-iam-policy"]:
                    return gsec.CommandResult(
                        0,
                        json.dumps(
                            {
                                "auditConfigs": [
                                    {
                                        "service": s,
                                        "auditLogConfigs": [{"logType": "ADMIN_READ"}, {"logType": "DATA_READ"}],
                                    }
                                    for s in gsec_wif.AUDIT_SERVICES
                                ]
                            }
                        ).encode(),
                        b"",
                    )
                return gsec.CommandResult(0, b"", b"")

            class OkReader:
                def __init__(self, cfg) -> None:
                    pass

                def access_latest(self, name: str, *, allow_empty_initial: bool = False) -> str:
                    return ""

            io_re = FakeIO(
                env={"GSEC_PROJECT": "vault-proj"},
                config_path=config_root / "config.toml",
                cmd_handler=reenable_handler,
            )
            rc_re = gsec.main(
                [
                    "reader",
                    "setup",
                    "--app",
                    "coding-ai",
                    "--secret",
                    "coding-ai__mem0__prod__env",
                    "--reenable",
                ],
                io=io_re,
                gcloud_bin="gcloud",
                signer_path=signer,
                wif_reader_factory=OkReader,
            )
            self.assertEqual(rc_re, 0)
            flat = [" ".join(c) for c, _ in io_re.commands]
            self.assertTrue(any("providers update-oidc" in c and "--no-disabled" in c for c in flat))
            self.assertTrue(any("secrets add-iam-policy-binding" in c and "--condition=None" in c for c in flat))
            self.assertFalse(any("projects add-iam-policy-binding" in c for c in flat))

    def test_setup_rejects_existing_sa_with_foreign_binding(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            config_root, _, signer, _ = _create_reader_layout(
                base, app="coding-ai", secret_names=["coding-ai__mem0__prod__env"]
            )
            sa_email = _sa_email_for("coding-ai__mem0__prod__env")

            def handler(cmd: list[str], inp: bytes | None):
                if cmd[0] == str(signer) and cmd[1] == "jwk":
                    return gsec.CommandResult(0, b'{"keys":[{"kid":"k1"}]}', b"")
                if cmd[1:3] == ["projects", "describe"]:
                    return gsec.CommandResult(0, b"123456789012\n", b"")
                if cmd[1:4] == ["iam", "workload-identity-pools", "describe"]:
                    return gsec.CommandResult(1, b"", b"NOT_FOUND")
                if cmd[1:5] == ["iam", "workload-identity-pools", "providers", "describe"]:
                    return gsec.CommandResult(1, b"", b"NOT_FOUND")
                if cmd[1:4] == ["iam", "service-accounts", "describe"]:
                    return gsec.CommandResult(0, f"{sa_email}\n".encode(), b"")
                if cmd[1:3] == ["secrets", "get-iam-policy"]:
                    return gsec.CommandResult(
                        0,
                        json.dumps(
                            {"bindings": [{"role": "roles/secretmanager.secretAccessor", "members": [f"serviceAccount:{sa_email}"]}]}
                        ).encode(),
                        b"",
                    )
                if cmd[1:4] == ["iam", "service-accounts", "get-iam-policy"]:
                    return gsec.CommandResult(
                        0,
                        json.dumps(
                            {"bindings": [{"role": "roles/iam.workloadIdentityUser", "members": ["principal://iam.googleapis.com/projects/123456789012/locations/global/workloadIdentityPools/gsec-mac-other/subject/other"]}]}
                        ).encode(),
                        b"",
                    )
                if cmd[1:3] == ["projects", "get-iam-policy"]:
                    return gsec.CommandResult(
                        0,
                        json.dumps(
                            {
                                "auditConfigs": [
                                    {"service": s, "auditLogConfigs": [{"logType": "ADMIN_READ"}, {"logType": "DATA_READ"}]}
                                    for s in gsec_wif.AUDIT_SERVICES
                                ]
                            }
                        ).encode(),
                        b"",
                    )
                return gsec.CommandResult(0, b"", b"")

            io = FakeIO(
                env={"GSEC_PROJECT": "vault-proj"},
                config_path=config_root / "config.toml",
                cmd_handler=handler,
            )
            rc = gsec.main(
                ["reader", "setup", "--app", "coding-ai", "--secret", "coding-ai__mem0__prod__env"],
                io=io,
                gcloud_bin="gcloud",
                signer_path=signer,
            )
            self.assertEqual(rc, 1)
            self.assertTrue(any("想定外のバインディング" in line for line in io.stderr_lines))

    def test_rotate_blocks_when_revoked_and_warns_when_old_key_removal_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            config_root, _, signer, _ = _create_reader_layout(
                base, app="coding-ai", secret_names=["coding-ai__mem0__prod__env"]
            )
            sa_email = _sa_email_for("coding-ai__mem0__prod__env")

            # Revoked provider blocks rotate
            def revoked_handler(cmd: list[str], inp: bytes | None):
                if cmd[1:4] == ["iam", "workload-identity-pools", "describe"]:
                    return gsec.CommandResult(0, b"ACTIVE\n", b"")
                if cmd[1:5] == ["iam", "workload-identity-pools", "providers", "describe"]:
                    return gsec.CommandResult(0, json.dumps({"state": "ACTIVE", "disabled": True}).encode(), b"")
                if cmd[1:4] == ["iam", "service-accounts", "describe"]:
                    return gsec.CommandResult(0, f"{sa_email}\n".encode(), b"")
                if cmd[1:3] == ["secrets", "get-iam-policy"]:
                    return gsec.CommandResult(
                        0,
                        json.dumps({"bindings": [{"role": "roles/secretmanager.secretAccessor", "members": [f"serviceAccount:{sa_email}"]}]}).encode(),
                        b"",
                    )
                return gsec.CommandResult(0, b"", b"")

            io_rev = FakeIO(
                env={"GSEC_PROJECT": "vault-proj"},
                config_path=config_root / "config.toml",
                cmd_handler=revoked_handler,
            )
            rc = gsec.main(["reader", "rotate", "--app", "coding-ai"], io=io_rev, gcloud_bin="gcloud", signer_path=signer)
            self.assertEqual(rc, 1)
            self.assertTrue(any("取り消し中のため rotate は実行できません" in line for line in io_rev.stderr_lines))

            # Failure during old-key removal emits strong warning
            upload_count = 0

            def fail_second_upload(cmd: list[str], inp: bytes | None):
                nonlocal upload_count
                if cmd[0] == str(signer) and cmd[1] == "init":
                    pathlib.Path(cmd[2]).write_bytes(b"next-blob")
                    os.chmod(cmd[2], 0o600)
                    return gsec.CommandResult(0, b"", b"")
                if cmd[0] == str(signer) and cmd[1] == "jwk":
                    return gsec.CommandResult(0, b'{"keys":[{"kid":"new-k"}]}', b"")
                if cmd[1:4] == ["iam", "workload-identity-pools", "describe"]:
                    return gsec.CommandResult(0, b"ACTIVE\n", b"")
                if cmd[1:5] == ["iam", "workload-identity-pools", "providers", "describe"]:
                    return gsec.CommandResult(
                        0,
                        json.dumps({"state": "ACTIVE", "disabled": False, "oidc": {"jwksJson": json.dumps({"keys": [{"kid": "old-k"}]})}}).encode(),
                        b"",
                    )
                if cmd[1:4] == ["iam", "service-accounts", "describe"]:
                    return gsec.CommandResult(0, f"{sa_email}\n".encode(), b"")
                if cmd[1:3] == ["secrets", "get-iam-policy"]:
                    return gsec.CommandResult(
                        0,
                        json.dumps({"bindings": [{"role": "roles/secretmanager.secretAccessor", "members": [f"serviceAccount:{sa_email}"]}]}).encode(),
                        b"",
                    )
                if cmd[1:5] == ["iam", "workload-identity-pools", "providers", "update-oidc"]:
                    upload_count += 1
                    if upload_count == 2:
                        return gsec.CommandResult(1, b"", b"network failure")
                    return gsec.CommandResult(0, b"", b"")
                return gsec.CommandResult(0, b"", b"")

            class OkReader:
                def __init__(self, cfg) -> None:
                    pass

                def access_latest(self, name: str, *, allow_empty_initial: bool = False) -> str:
                    return ""

            io_warn = FakeIO(
                env={"GSEC_PROJECT": "vault-proj"},
                config_path=config_root / "config.toml",
                cmd_handler=fail_second_upload,
            )
            rc_w = gsec.main(
                ["reader", "rotate", "--app", "coding-ai"],
                io=io_warn,
                gcloud_bin="gcloud",
                signer_path=signer,
                wif_reader_factory=OkReader,
            )
            self.assertEqual(rc_w, 1)
            self.assertTrue(any("旧鍵が残留しています" in line for line in io_warn.stderr_lines))

    def test_rotate_discards_next_blob_whose_kid_is_already_registered(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            config_root, _, signer, _ = _create_reader_layout(
                base, app="coding-ai", secret_names=["coding-ai__mem0__prod__env"]
            )
            sa_email = _sa_email_for("coding-ai__mem0__prod__env")
            stale_next = gsec_wif.reader_next_blob_file(config_root, "coding-ai")
            stale_next.write_bytes(b"already-registered-next")
            os.chmod(stale_next, 0o600)
            init_called = False

            def handler(cmd: list[str], inp: bytes | None):
                nonlocal init_called
                if cmd[0] == str(signer) and cmd[1] == "init":
                    init_called = True
                    pathlib.Path(cmd[2]).write_bytes(b"fresh-next")
                    os.chmod(cmd[2], 0o600)
                    return gsec.CommandResult(0, b"", b"")
                if cmd[0] == str(signer) and cmd[1] == "jwk":
                    kid = "fresh-kid" if init_called else "old-k"
                    return gsec.CommandResult(0, json.dumps({"keys": [{"kid": kid}]}).encode(), b"")
                if cmd[1:4] == ["iam", "workload-identity-pools", "describe"]:
                    return gsec.CommandResult(0, b"ACTIVE\n", b"")
                if cmd[1:5] == ["iam", "workload-identity-pools", "providers", "describe"]:
                    return gsec.CommandResult(
                        0,
                        json.dumps({"state": "ACTIVE", "disabled": False, "oidc": {"jwksJson": json.dumps({"keys": [{"kid": "old-k"}]})}}).encode(),
                        b"",
                    )
                if cmd[1:4] == ["iam", "service-accounts", "describe"]:
                    return gsec.CommandResult(0, f"{sa_email}\n".encode(), b"")
                if cmd[1:3] == ["secrets", "get-iam-policy"]:
                    return gsec.CommandResult(
                        0,
                        json.dumps({"bindings": [{"role": "roles/secretmanager.secretAccessor", "members": [f"serviceAccount:{sa_email}"]}]}).encode(),
                        b"",
                    )
                return gsec.CommandResult(0, b"", b"")

            class OkReader:
                def __init__(self, cfg) -> None:
                    pass

                def access_latest(self, name: str, *, allow_empty_initial: bool = False) -> str:
                    return ""

            io = FakeIO(
                env={"GSEC_PROJECT": "vault-proj"},
                config_path=config_root / "config.toml",
                cmd_handler=handler,
            )
            rc = gsec.main(
                ["reader", "rotate", "--app", "coding-ai"],
                io=io,
                gcloud_bin="gcloud",
                signer_path=signer,
                wif_reader_factory=OkReader,
            )
            self.assertEqual(rc, 0)
            self.assertTrue(init_called)

    def test_revoke_continues_stripping_bindings_when_local_config_is_invalid_utf8(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            config_root, cfg_path, signer, _ = _create_reader_layout(
                base, app="coding-ai", secret_names=["coding-ai__mem0__prod__env"]
            )
            cfg_path.write_bytes(b"\xff\xfe\x00invalid-utf8")
            os.chmod(cfg_path, 0o600)

            def handler(cmd: list[str], inp: bytes | None):
                if cmd[1:3] == ["projects", "describe"]:
                    return gsec.CommandResult(0, b"123456789012\n", b"")
                if cmd[1:3] == ["secrets", "list"]:
                    return gsec.CommandResult(
                        0,
                        json.dumps([{"name": "projects/p/secrets/coding-ai__mem0__prod__env"}]).encode(),
                        b"",
                    )
                return gsec.CommandResult(0, b"", b"")

            io = FakeIO(
                env={"GSEC_PROJECT": "vault-proj"},
                config_path=config_root / "config.toml",
                cmd_handler=handler,
            )
            rc = gsec.main(
                ["reader", "revoke", "--app", "coding-ai"],
                io=io,
                gcloud_bin="gcloud",
                signer_path=signer,
            )
            self.assertEqual(rc, 0)
            flat = [" ".join(c) for c, _ in io.commands]
            self.assertTrue(any("secrets remove-iam-policy-binding coding-ai__mem0__prod__env" in c for c in flat))
            self.assertTrue(any("iam service-accounts remove-iam-policy-binding" in c for c in flat))

    def test_revoke_disables_provider_first_without_local_config_and_fails_on_partial_error(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            config_root = base / "gsec"
            os.makedirs(config_root, mode=0o700)
            # No local config.toml at all!

            def handler(cmd: list[str], inp: bytes | None):
                if cmd[1:3] == ["projects", "describe"]:
                    return gsec.CommandResult(0, b"123456789012\n", b"")
                if cmd[1:3] == ["secrets", "list"]:
                    return gsec.CommandResult(
                        0,
                        json.dumps([{"name": "projects/p/secrets/coding-ai__mem0__prod__env"}]).encode(),
                        b"",
                    )
                if cmd[1:3] == ["secrets", "remove-iam-policy-binding"]:
                    return gsec.CommandResult(1, b"", b"PERMISSION_DENIED")
                return gsec.CommandResult(0, b"", b"")

            io = FakeIO(
                env={"GSEC_PROJECT": "vault-proj"},
                config_path=config_root / "config.toml",
                cmd_handler=handler,
            )
            rc = gsec.main(["reader", "revoke", "--app", "coding-ai"], io=io, gcloud_bin="gcloud")
            # Partial failure must return non-zero
            self.assertEqual(rc, 1)
            # First command MUST be provider disable
            first_cmd = " ".join(io.commands[0][0])
            self.assertIn("providers update-oidc mac-studio-coding-ai", first_cmd)
            self.assertIn("--disabled", first_cmd)
            self.assertTrue(any("最大 10 分間有効" in line for line in io.stdout_lines))
            self.assertTrue(any("gcloud auth revoke --all" in line for line in io.stdout_lines))

    def test_check_detects_foreign_secret_binding_extra_provider_and_continues_on_broken_config(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            config_root, cfg_path, signer, _ = _create_reader_layout(
                base,
                app="coding-ai",
                secret_names=["coding-ai__mem0__prod__env"],
                key_created_at="2024-01-01T00:00:00Z",
            )
            # Corrupt local config to verify check still inspects cloud resources
            cfg_path.write_text("not valid toml ====\n", encoding="utf-8")
            os.chmod(cfg_path, 0o600)

            sa_email = _sa_email_for("coding-ai__mem0__prod__env")
            principal = "principal://iam.googleapis.com/projects/123456789012/locations/global/workloadIdentityPools/gsec-mac-coding-ai/subject/mac-studio-coding-ai-reader"

            def handler(cmd: list[str], inp: bytes | None):
                if cmd[0] == str(signer) and cmd[1] == "jwk":
                    return gsec.CommandResult(0, b'{"keys":[{"kid":"local-kid"}]}', b"")
                if cmd[1:3] == ["projects", "describe"]:
                    return gsec.CommandResult(0, b"123456789012\n", b"")
                if cmd[1:3] == ["secrets", "list"]:
                    return gsec.CommandResult(
                        0, json.dumps([{"name": "projects/p/secrets/coding-ai__mem0__prod__env"}]).encode(), b""
                    )
                if cmd[1:3] == ["logging", "read"]:
                    return gsec.CommandResult(0, b"[]", b"")
                if cmd[1:3] == ["projects", "get-iam-policy"]:
                    return gsec.CommandResult(
                        0,
                        json.dumps(
                            {
                                "bindings": [],
                                "auditConfigs": [
                                    {
                                        "service": "secretmanager.googleapis.com",
                                        "auditLogConfigs": [
                                            {"logType": "ADMIN_READ", "exemptedMembers": ["user:bad@example.com"]},
                                            {"logType": "DATA_READ"},
                                        ],
                                    }
                                ],
                            }
                        ).encode(),
                        b"",
                    )
                if cmd[1:3] == ["secrets", "get-iam-policy"]:
                    return gsec.CommandResult(
                        0,
                        json.dumps(
                            {
                                "bindings": [
                                    {
                                        "role": "roles/secretmanager.secretAccessor",
                                        "members": [f"serviceAccount:{sa_email}", "serviceAccount:rogue@vault-proj.iam.gserviceaccount.com"],
                                    }
                                ]
                            }
                        ).encode(),
                        b"",
                    )
                if cmd[1:4] == ["iam", "service-accounts", "keys"]:
                    return gsec.CommandResult(0, b"projects/p/serviceAccounts/x/keys/1\n", b"")
                if cmd[1:4] == ["iam", "service-accounts", "get-iam-policy"]:
                    return gsec.CommandResult(
                        0,
                        json.dumps({"bindings": [{"role": "roles/iam.workloadIdentityUser", "members": [principal]}]}).encode(),
                        b"",
                    )
                if cmd[1:5] == ["iam", "workload-identity-pools", "providers", "list"]:
                    return gsec.CommandResult(
                        0,
                        json.dumps(
                            [
                                {"name": "projects/1/locations/global/workloadIdentityPools/gsec-mac-coding-ai/providers/mac-studio-coding-ai", "state": "ACTIVE"},
                                {"name": "projects/1/locations/global/workloadIdentityPools/gsec-mac-coding-ai/providers/rogue-provider", "state": "ACTIVE"},
                            ]
                        ).encode(),
                        b"",
                    )
                if cmd[1:5] == ["iam", "workload-identity-pools", "providers", "describe"]:
                    return gsec.CommandResult(
                        0,
                        json.dumps(
                            {
                                "disabled": False,
                                "attributeCondition": "assertion.sub == 'wrong'",
                                "oidc": {
                                    "issuerUri": "https://rogue.invalid",
                                    "jwksJson": json.dumps({"keys": [{"kid": "k1"}, {"kid": "k2"}, {"kid": "k3"}]}),
                                },
                            }
                        ).encode(),
                        b"",
                    )
                return gsec.CommandResult(0, b"", b"")

            io = FakeIO(
                env={"GSEC_PROJECT": "vault-proj"},
                config_path=config_root / "config.toml",
                cmd_handler=handler,
            )
            rc = gsec_wif.cmd_reader_check(
                io,
                app="coding-ai",
                project="vault-proj",
                gcloud_bin="gcloud",
                parse_secret_fn=gsec.parse_secret_name,
                config_root=config_root,
                signer_path=signer,
                now_utc=datetime.datetime(2026, 12, 16, 0, 0, 0, tzinfo=datetime.timezone.utc),
            )
            self.assertEqual(rc, 1)
            out = "\n".join(io.stdout_lines)
            self.assertIn("rogue@vault-proj.iam.gserviceaccount.com", out)
            self.assertIn("ユーザー管理鍵が 1 本存在", out)
            self.assertIn("exemptedMembers", out)
            self.assertIn("rogue-provider", out)
            self.assertIn("公開鍵が 3 個", out)
            self.assertIn("プロバイダ条件が期待と異なる", out)
            self.assertIn("プロバイダ発行元が期待と異なる", out)
            self.assertIn("ローカル鍵（kid=local-kid）がプロバイダの JWKS に登録されていない", out)


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("swiftc"), "macOS swiftc required")
class SeSignerBinaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.bin_path = pathlib.Path(cls._tmp.name) / "se-signer"
        src = SCRIPTS_DIR / "se-signer" / "main.swift"
        proc = subprocess.run(
            ["swiftc", "-O", "-o", str(cls.bin_path), str(src)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
        os.chmod(cls.bin_path, 0o700)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def _run(self, args: Sequence[str], *, stdin: bytes = b"") -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            [str(self.bin_path), *args],
            input=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )

    def _jwt_input(self, header: dict[str, Any], claims: dict[str, Any]) -> bytes:
        h = gsec_wif.b64url(json.dumps(header, separators=(",", ":")).encode())
        c = gsec_wif.b64url(json.dumps(claims, separators=(",", ":")).encode())
        return f"{h}.{c}".encode("ascii")

    def test_se_signer_rejects_bad_jwt_shapes_oversized_input_and_bad_blobs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = pathlib.Path(td) / "keys"
            os.makedirs(d, mode=0o700)
            os.chmod(d, 0o700)
            blob = d / "k.blob"
            blob.write_bytes(b"not-a-valid-se-blob")
            os.chmod(blob, 0o600)

            now = int(time.time())
            base_args = ["sign", str(blob), "https://iss.invalid", "sub-1", "https://aud.invalid"]

            # Wrong alg
            r = self._run(
                base_args,
                stdin=self._jwt_input({"alg": "RS256"}, {"iss": "https://iss.invalid", "sub": "sub-1", "aud": "https://aud.invalid", "iat": now, "exp": now + 60}),
            )
            self.assertEqual(r.returncode, 1)

            # Wrong iss
            r = self._run(
                base_args,
                stdin=self._jwt_input({"alg": "ES256"}, {"iss": "https://evil.invalid", "sub": "sub-1", "aud": "https://aud.invalid", "iat": now, "exp": now + 60}),
            )
            self.assertEqual(r.returncode, 1)

            # Lifetime > 120s
            r = self._run(
                base_args,
                stdin=self._jwt_input({"alg": "ES256"}, {"iss": "https://iss.invalid", "sub": "sub-1", "aud": "https://aud.invalid", "iat": now, "exp": now + 300}),
            )
            self.assertEqual(r.returncode, 1)

            # iat skew > 60s
            r = self._run(
                base_args,
                stdin=self._jwt_input({"alg": "ES256"}, {"iss": "https://iss.invalid", "sub": "sub-1", "aud": "https://aud.invalid", "iat": now + 300, "exp": now + 360}),
            )
            self.assertEqual(r.returncode, 1)

            # Oversized input > 8192 bytes
            r = self._run(base_args, stdin=b"a" * 8193)
            self.assertEqual(r.returncode, 1)

            # Existing blob refused by init
            self.assertEqual(self._run(["init", str(blob)]).returncode, 1)

            # Loose permission (0644) blob refused by jwk with exit 3
            os.chmod(blob, 0o644)
            self.assertEqual(self._run(["jwk", str(blob)]).returncode, 3)

            # Symlink blob refused by init and jwk
            link = d / "link.blob"
            os.symlink(blob, link)
            self.assertEqual(self._run(["init", str(link)]).returncode, 1)
            self.assertEqual(self._run(["jwk", str(link)]).returncode, 3)


if __name__ == "__main__":
    unittest.main()
