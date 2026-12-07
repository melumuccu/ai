import importlib.machinery
import importlib.util
import io
import json
import os
import pathlib
import pty
import stat
import sys
import tempfile
import unittest
from typing import Any, Sequence
from unittest import mock

SCRIPT_PATH = pathlib.Path(__file__).resolve().parent / "gsec"


def load_gsec():
    loader = importlib.machinery.SourceFileLoader("gsec_module", str(SCRIPT_PATH))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


gsec = load_gsec()


class FakeIO(gsec.RuntimeIO):
    def __init__(
        self,
        *,
        env: dict[str, str] | None = None,
        cwd: pathlib.Path | None = None,
        config_path: pathlib.Path | None = None,
        clipboard_value: str = "",
        prompt_value: str = "",
        stdin_value: str = "",
        confirm_answers: list[bool] | None = None,
        git_repo: bool = True,
        git_ignored: bool = True,
        cmd_handler=None,
    ) -> None:
        super().__init__(
            env=env if env is not None else {"GSEC_PROJECT": "vault-proj"},
            cwd=cwd,
            config_path=config_path or pathlib.Path("/nonexistent/config.toml"),
        )
        self.clipboard_value = clipboard_value
        self.clipboard_cleared = False
        self.prompt_value = prompt_value
        self.stdin_value = stdin_value
        self.confirm_answers = list(confirm_answers if confirm_answers is not None else [True])
        self.git_repo = git_repo
        self.git_ignored = git_ignored
        self.cmd_handler = cmd_handler
        self.commands: list[tuple[list[str], bytes | None]] = []
        self.exec_calls: list[tuple[list[str], dict[str, str]]] = []
        self.exec_return_code: int = 0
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
        return self.exec_return_code

    def read_clipboard(self) -> str:
        return self.clipboard_value

    def clear_clipboard(self) -> None:
        self.clipboard_cleared = True
        self.clipboard_value = ""

    def prompt_secret(self, prompt: str) -> str:
        return self.prompt_value

    def read_stdin(self) -> str:
        return self.stdin_value

    def confirm(self, prompt: str) -> bool:
        if not self.confirm_answers:
            return False
        return self.confirm_answers.pop(0)

    def is_git_repo(self, path: pathlib.Path) -> bool:
        return self.git_repo

    def is_git_ignored(self, path: pathlib.Path) -> bool:
        return self.git_ignored


class NamingAndValidationTests(unittest.TestCase):
    def test_parse_valid_secret_names(self) -> None:
        parsed = gsec.parse_secret_name("my-shop__api__prod__env")
        self.assertEqual(parsed.app, "my-shop")
        self.assertEqual(parsed.module, "api")
        self.assertEqual(parsed.env, "prod")
        self.assertEqual(parsed.purpose, "env")
        self.assertTrue(parsed.is_env_bundle)
        self.assertEqual(parsed.labels_arg(), "app=my-shop,module=api,env=prod")

        token = gsec.parse_secret_name("shared__common__common__cf-deploy-token")
        self.assertFalse(token.is_env_bundle)

    def test_parse_invalid_secret_names(self) -> None:
        for bad in (
            "only__three__parts",
            "MyApp__root__prod__env",
            "app__root__production__env",
            "app__bad_mod__dev__env",
            "app__root__dev__-leading",
            "app__root__dev__double--hyphen",
        ):
            with self.assertRaises(gsec.GsecError, msg=bad):
                gsec.parse_secret_name(bad)

    def test_validate_env_key(self) -> None:
        self.assertEqual(gsec.validate_env_key("API_KEY_2"), "API_KEY_2")
        for bad in ("api_key", "2_KEY", "API-KEY", ""):
            with self.assertRaises(gsec.GsecError, msg=bad):
                gsec.validate_env_key(bad)


class EnvMergeAndMaskTests(unittest.TestCase):
    def test_format_env_value(self) -> None:
        self.assertEqual(gsec.format_env_value("simple-val_1.2:3/a@b+c"), "simple-val_1.2:3/a@b+c")
        self.assertEqual(gsec.format_env_value("has space"), "'has space'")
        self.assertEqual(gsec.format_env_value("$dollar#hash"), "'$dollar#hash'")
        self.assertEqual(gsec.format_env_value("it's $100"), '"it\'s \\$100"')
        self.assertEqual(gsec.format_env_value("line1\nline2"), '"line1\\nline2"')
        self.assertEqual(gsec.format_env_value(""), "''")

    def test_merge_replace_append_comments_and_duplicates(self) -> None:
        initial = "# header comment\nFOO=old\nBAR='keep'\nFOO=dup\n"
        updated, existed, dups = gsec.merge_env_key(initial, "FOO", "new $val")
        self.assertTrue(existed)
        self.assertEqual(dups, 1)
        self.assertEqual(updated, "# header comment\nFOO='new $val'\nBAR='keep'\n")

        appended, existed2, dups2 = gsec.merge_env_key(updated, "NEW_KEY", "abc123")
        self.assertFalse(existed2)
        self.assertEqual(dups2, 0)
        self.assertEqual(appended, "# header comment\nFOO='new $val'\nBAR='keep'\nNEW_KEY=abc123\n")

    def test_merge_and_remove_multiline_entry(self) -> None:
        initial = 'CERT="line1\nline2\nline3"\nOTHER=ok\n'
        updated, existed, _ = gsec.merge_env_key(initial, "CERT", "replaced")
        self.assertTrue(existed)
        self.assertEqual(updated, "CERT=replaced\nOTHER=ok\n")

        removed_text, removed = gsec.remove_env_key(initial, "CERT")
        self.assertTrue(removed)
        self.assertEqual(removed_text, "OTHER=ok\n")

    def test_extract_env_keys(self) -> None:
        doc = "# comment\n\nFIRST=1\nexport SECOND='2'\nFIRST=dup\n"
        self.assertEqual(gsec.extract_env_keys(doc), ["FIRST", "SECOND"])

    def test_payload_size_limit(self) -> None:
        gsec.validate_payload_size(b"a" * 65536)
        with self.assertRaises(gsec.GsecError):
            gsec.validate_payload_size(b"a" * 65537)

    def test_mask_value(self) -> None:
        self.assertEqual(gsec.mask_value("12345678"), "**** (8文字)")
        self.assertEqual(gsec.mask_value("1234567890"), "12...90 (10文字)")
        self.assertEqual(gsec.mask_value("dummy_token_value_9a2f"), "dumm...9a2f (22文字)")
        self.assertEqual(gsec.mask_value("abc\ndef"), "**** (複数行, 7文字)")
        self.assertEqual(gsec.mask_value("line1\nline2\nline3\nend"), "line...↵end (複数行, 21文字)")


class ProjectAndVersionTests(unittest.TestCase):
    def test_project_resolution_priority_and_no_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = pathlib.Path(td) / "config.toml"
            cfg.write_text('default_project = "from-config"\n', encoding="utf-8")

            self.assertEqual(
                gsec.resolve_project("from-cli", {"GSEC_PROJECT": "from-env"}, cfg),
                "from-cli",
            )
            self.assertEqual(
                gsec.resolve_project(None, {"GSEC_PROJECT": "from-env"}, cfg),
                "from-env",
            )
            self.assertEqual(
                gsec.resolve_project(None, {}, cfg),
                "from-config",
            )
            with self.assertRaises(gsec.GsecError):
                gsec.resolve_project(None, {}, pathlib.Path(td) / "missing.toml")

    def test_select_old_versions(self) -> None:
        versions = [
            {"name": "projects/p/secrets/s/versions/1", "state": "DESTROYED"},
            {"name": "projects/p/secrets/s/versions/2", "state": "DISABLED"},
            {"name": "projects/p/secrets/s/versions/3", "state": "ENABLED"},
            {"name": "projects/p/secrets/s/versions/4", "state": "ENABLED"},
        ]
        latest, old = gsec.select_old_versions(versions)
        assert latest is not None
        self.assertTrue(latest["name"].endswith("/4"))
        self.assertEqual([v["name"].rsplit("/", 1)[-1] for v in old], ["3", "2"])


class SubcommandFlowTests(unittest.TestCase):
    def test_create_enforces_automatic_and_labels(self) -> None:
        io = FakeIO()
        rc = gsec.main(["create", "blog__root__dev__env"], io=io, gcloud_bin="gcloud")
        self.assertEqual(rc, 0)
        cmd, _ = io.commands[0]
        self.assertEqual(
            cmd,
            [
                "gcloud",
                "secrets",
                "create",
                "blog__root__dev__env",
                "--replication-policy=automatic",
                "--labels=app=blog,module=root,env=dev",
                "--project=vault-proj",
            ],
        )

    def test_set_merges_clears_clipboard_and_reminds_destroy(self) -> None:
        def handler(cmd: list[str], inp: bytes | None):
            if cmd[1:4] == ["secrets", "versions", "access"]:
                return gsec.CommandResult(0, b"EXISTING=1\n", b"")
            if cmd[1:4] == ["secrets", "versions", "add"]:
                return gsec.CommandResult(0, json.dumps({"name": "projects/p/secrets/s/versions/2"}).encode(), b"")
            return gsec.CommandResult(0, b"", b"")

        io = FakeIO(clipboard_value="dummy_secret_value_1234\n", cmd_handler=handler)
        rc = gsec.main(["set", "blog__root__prod__env", "NEW_TOKEN"], io=io, gcloud_bin="gcloud")
        self.assertEqual(rc, 0)
        self.assertTrue(io.clipboard_cleared)

        add_calls = [(c, b) for c, b in io.commands if c[1:4] == ["secrets", "versions", "add"]]
        self.assertEqual(len(add_calls), 1)
        self.assertEqual(add_calls[0][1], b"EXISTING=1\nNEW_TOKEN=dummy_secret_value_1234\n")
        joined_out = "\n".join(io.stdout_lines)
        self.assertIn("dumm...1234 (23文字)", joined_out)
        self.assertNotIn("dummy_secret_value_1234", joined_out)
        self.assertIn("gsec destroy-old blog__root__prod__env", joined_out)

    def test_set_blocks_non_env_and_set_raw_blocks_env(self) -> None:
        io1 = FakeIO(clipboard_value="val")
        rc1 = gsec.main(["set", "shared__common__common__cf-token", "KEY"], io=io1, gcloud_bin="gcloud")
        self.assertEqual(rc1, 1)
        self.assertEqual(io1.commands, [])

        io2 = FakeIO(clipboard_value="val")
        rc2 = gsec.main(["set-raw", "blog__root__prod__env"], io=io2, gcloud_bin="gcloud")
        self.assertEqual(rc2, 1)
        self.assertEqual(io2.commands, [])

    def test_set_raw_with_prompt_does_not_clear_clipboard(self) -> None:
        def handler(cmd: list[str], inp: bytes | None):
            return gsec.CommandResult(0, json.dumps({"name": "projects/p/secrets/s/versions/1"}).encode(), b"")

        io = FakeIO(prompt_value="raw_token_0123456789\n", cmd_handler=handler)
        rc = gsec.main(["set-raw", "shared__common__common__cf-token", "-p"], io=io, gcloud_bin="gcloud")
        self.assertEqual(rc, 0)
        self.assertFalse(io.clipboard_cleared)
        self.assertEqual(io.commands[0][1], b"raw_token_0123456789")

    def test_unset_removes_key_and_shows_target_reminder(self) -> None:
        def handler(cmd: list[str], inp: bytes | None):
            if cmd[1:4] == ["secrets", "versions", "access"]:
                return gsec.CommandResult(0, b"KEEP=1\nLEGACY_KEY=old\n", b"")
            return gsec.CommandResult(0, json.dumps({"name": "projects/p/secrets/s/versions/3"}).encode(), b"")

        io = FakeIO(cmd_handler=handler)
        rc = gsec.main(["unset", "blog__root__prod__env", "LEGACY_KEY"], io=io, gcloud_bin="gcloud")
        self.assertEqual(rc, 0)
        add_calls = [(c, b) for c, b in io.commands if c[1:4] == ["secrets", "versions", "add"]]
        self.assertEqual(add_calls[0][1], b"KEEP=1\n")
        joined_out = "\n".join(io.stdout_lines)
        self.assertIn("Cloudflare", joined_out)
        self.assertIn("LEGACY_KEY", joined_out)

    def test_pull_dev_detects_wrangler_and_sets_mode_600(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cwd = pathlib.Path(td)
            (cwd / "wrangler.toml").write_text('name = "demo"\n', encoding="utf-8")

            def handler(cmd: list[str], inp: bytes | None):
                return gsec.CommandResult(0, b"DEV_KEY=hello\n", b"")

            io = FakeIO(cwd=cwd, cmd_handler=handler)
            rc = gsec.main(["pull", "blog__root__dev__env"], io=io, gcloud_bin="gcloud")
            self.assertEqual(rc, 0)
            target = cwd / ".dev.vars"
            self.assertTrue(target.is_file())
            self.assertEqual(target.read_text(encoding="utf-8"), "DEV_KEY=hello\n")
            mode = stat.S_IMODE(os.stat(target).st_mode)
            self.assertEqual(mode, 0o600)

    def test_pull_blocks_prod_without_flag(self) -> None:
        io = FakeIO()
        rc = gsec.main(["pull", "blog__root__prod__env"], io=io, gcloud_bin="gcloud")
        self.assertEqual(rc, 1)
        self.assertIn("--allow-non-dev", "\n".join(io.stderr_lines))

    def test_destroy_old_destroys_only_non_latest(self) -> None:
        versions = [
            {"name": "projects/p/secrets/s/versions/1", "state": "DESTROYED", "createTime": "t1"},
            {"name": "projects/p/secrets/s/versions/2", "state": "DISABLED", "createTime": "t2"},
            {"name": "projects/p/secrets/s/versions/3", "state": "ENABLED", "createTime": "t3"},
            {"name": "projects/p/secrets/s/versions/4", "state": "ENABLED", "createTime": "t4"},
        ]

        def handler(cmd: list[str], inp: bytes | None):
            if cmd[1:4] == ["secrets", "versions", "list"]:
                return gsec.CommandResult(0, json.dumps(versions).encode(), b"")
            return gsec.CommandResult(0, b"", b"")

        io = FakeIO(cmd_handler=handler)
        rc = gsec.main(["destroy-old", "blog__root__dev__env"], io=io, gcloud_bin="gcloud")
        self.assertEqual(rc, 0)
        destroy_cmds = [c for c, _ in io.commands if c[1:4] == ["secrets", "versions", "destroy"]]
        self.assertEqual([c[4] for c in destroy_cmds], ["3", "2"])

    def test_list_and_keys_never_leak_values(self) -> None:
        secrets_json = [
            {
                "name": "projects/p/secrets/blog__root__dev__env",
                "labels": {"app": "blog", "module": "root", "env": "dev"},
            }
        ]

        def handler(cmd: list[str], inp: bytes | None):
            if cmd[1:3] == ["secrets", "list"]:
                return gsec.CommandResult(0, json.dumps(secrets_json).encode(), b"")
            if cmd[1:4] == ["secrets", "versions", "access"]:
                return gsec.CommandResult(0, b"KEY_A=super_secret_val_1\nKEY_B='super_secret_val_2'\n", b"")
            return gsec.CommandResult(0, b"", b"")

        io_list = FakeIO(cmd_handler=handler)
        rc_list = gsec.main(["list", "--app", "blog", "--env", "dev"], io=io_list, gcloud_bin="gcloud")
        self.assertEqual(rc_list, 0)
        self.assertIn("--filter=labels.app=blog AND labels.env=dev", io_list.commands[0][0])

        io_keys = FakeIO(cmd_handler=handler)
        rc_keys = gsec.main(["keys", "blog__root__dev__env"], io=io_keys, gcloud_bin="gcloud")
        self.assertEqual(rc_keys, 0)
        self.assertEqual(io_keys.stdout_lines, ["KEY_A", "KEY_B"])
        self.assertNotIn("super_secret_val", "\n".join(io_keys.stdout_lines))


class ConfirmTtyRegressionTests(unittest.TestCase):
    def test_confirm_with_real_pty_stdin(self) -> None:
        master_fd, slave_fd = pty.openpty()
        try:
            os.write(master_fd, b"y\n")
            with os.fdopen(slave_fd, "r", encoding="utf-8") as slave_in:
                err_buf = io.StringIO()
                runtime_io = gsec.RuntimeIO()
                with mock.patch.object(sys, "stdin", slave_in), mock.patch.object(sys, "stderr", err_buf):
                    self.assertTrue(runtime_io.confirm("Proceed?"))
                self.assertIn("Proceed? [y/N]: ", err_buf.getvalue())
        finally:
            os.close(master_fd)

    def test_confirm_non_tty_stdin_opens_separate_read_write_handles(self) -> None:
        master_fd, slave_fd = pty.openpty()
        slave_path = os.ttyname(slave_fd)
        real_open = open
        try:
            os.write(master_fd, b"n\n")
            fake_stdin = io.StringIO("")
            runtime_io = gsec.RuntimeIO()

            def open_redirect(path, mode="r", *args, **kwargs):
                if path == "/dev/tty":
                    self.assertIn(mode, ("r", "w"))
                    return real_open(slave_path, mode, *args, **kwargs)
                return real_open(path, mode, *args, **kwargs)

            with (
                mock.patch.object(sys, "stdin", fake_stdin),
                mock.patch("builtins.open", side_effect=open_redirect),
            ):
                self.assertFalse(runtime_io.confirm("Proceed?"))
        finally:
            os.close(slave_fd)
            os.close(master_fd)


class EnvDecodePropertyTests(unittest.TestCase):
    def test_decode_format_roundtrip_property(self) -> None:
        samples = [
            "",
            "simple-val_1.2:3/a@b+c",
            "has space and\ttab",
            "$dollar#hash",
            "it's $100 and `cmd`",
            'quote "inside" and \\backslash',
            "line1\nline2\nline3",
            "crlf\r\nline2\rtrailing",
            "single'quote\nwith\nnewlines and \"double\" and $var and \\path",
            "日本語の値 $100 'テスト'",
            "   leading and trailing   ",
            "===equals===",
            "abc\n",
            "has\vvertical\fform\x1csep\x85nel\u2028ls\u2029ps",
        ]
        for idx, val in enumerate(samples):
            doc = f"KEY_{idx}={gsec.format_env_value(val)}\n"
            decoded = gsec.decode_env_document(doc, secret_name="app__mod__prod__env")
            self.assertEqual(decoded[f"KEY_{idx}"], val, msg=f"roundtrip failed for sample {idx}: {val!r}")

    def test_decode_export_crlf_and_empty_values(self) -> None:
        doc = "export FIRST=ok\r\nSECOND=\r\nexport THIRD=\r\n"
        decoded = gsec.decode_env_document(doc, secret_name="app__mod__prod__env")
        self.assertEqual(decoded, {"FIRST": "ok", "SECOND": "", "THIRD": ""})

    def test_decode_and_extract_never_leak_pem_base64_fragment(self) -> None:
        base64_frag = "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAx"
        pem_doc = f"PK=-----BEGIN\n{base64_frag}==\n"
        with self.assertRaises(gsec.GsecError) as ctx:
            gsec.decode_env_document(pem_doc, secret_name="app__mod__prod__env")
        self.assertNotIn(base64_frag, str(ctx.exception))
        self.assertEqual(gsec.extract_env_keys(pem_doc), ["PK"])

    def test_decode_rejects_invalid_syntax_without_leaking_values(self) -> None:
        secret_sentinel = "SENSITIVE_TOKEN_XYZ987"
        bad_docs = [
            f"A='unclosed {secret_sentinel}",
            f'A="unclosed {secret_sentinel}',
            f"A='ok' trailing_{secret_sentinel}",
            f'A="ok" trailing_{secret_sentinel}',
            f'A="bad \\x escape {secret_sentinel}"',
            f"A=unquoted {secret_sentinel}",
            f"A=unquoted${secret_sentinel}",
            f"A=unquoted#{secret_sentinel}",
            f"A={secret_sentinel}\nA=second\n",
            f"bad_lower={secret_sentinel}\n",
            f"not_a_kv_line_{secret_sentinel}\n",
        ]
        for doc in bad_docs:
            with self.assertRaises(gsec.GsecError) as ctx:
                gsec.decode_env_document(doc, secret_name="app__mod__prod__env")
            self.assertNotIn(secret_sentinel, str(ctx.exception))


class RunSubcommandTests(unittest.TestCase):
    def test_run_merges_multiple_secrets_and_keeps_stdout_clean(self) -> None:
        secrets_map = {
            "coding-ai__mem0__prod__env": (
                "# comment\n"
                "OPENAI_API_KEY=sk-test-123\n"
                "POSTGRES_PASSWORD='p@ss $word #1'\n"
            ),
            "coding-ai__trace__prod__env": (
                "TAILSCALE_AUTH_KEY=tskey-auth-abc\n"
                "TAILSCALE_EXTRA_ARGS='--advertise-tags=tag:coding-ai'\n"
            ),
        }

        def handler(cmd: list[str], inp: bytes | None):
            secret_flag = [a for a in cmd if a.startswith("--secret=")][0]
            name = secret_flag.split("=", 1)[1]
            return gsec.CommandResult(0, secrets_map[name].encode("utf-8"), b"")

        io = FakeIO(env={"GSEC_PROJECT": "vault-proj", "EXISTING": "keep"}, cmd_handler=handler)
        rc = gsec.main(
            [
                "run",
                "--require",
                "OPENAI_API_KEY,POSTGRES_PASSWORD",
                "--require",
                "TAILSCALE_AUTH_KEY",
                "coding-ai__mem0__prod__env",
                "coding-ai__trace__prod__env",
                "--",
                "docker",
                "compose",
                "--project",
                "coding-ai",
                "up",
                "-d",
            ],
            io=io,
            gcloud_bin="gcloud",
        )
        self.assertEqual(rc, 0)
        self.assertEqual(io.stdout_lines, [])
        self.assertEqual(len(io.exec_calls), 1)
        argv, env = io.exec_calls[0]
        self.assertEqual(argv, ["docker", "compose", "--project", "coding-ai", "up", "-d"])
        self.assertEqual(env["OPENAI_API_KEY"], "sk-test-123")
        self.assertEqual(env["POSTGRES_PASSWORD"], "p@ss $word #1")
        self.assertEqual(env["TAILSCALE_AUTH_KEY"], "tskey-auth-abc")
        self.assertEqual(env["TAILSCALE_EXTRA_ARGS"], "--advertise-tags=tag:coding-ai")
        self.assertEqual(env["EXISTING"], "keep")

    def test_run_prefers_secret_over_parent_env_and_notifies_stderr_only(self) -> None:
        def handler(cmd: list[str], inp: bytes | None):
            return gsec.CommandResult(0, b"OPENAI_API_KEY=from-secret-999\n", b"")

        io = FakeIO(
            env={"GSEC_PROJECT": "vault-proj", "OPENAI_API_KEY": "from-parent-000"},
            cmd_handler=handler,
        )
        rc = gsec.main(
            ["run", "coding-ai__mem0__prod__env", "--", "env"],
            io=io,
            gcloud_bin="gcloud",
        )
        self.assertEqual(rc, 0)
        self.assertEqual(io.stdout_lines, [])
        self.assertEqual(io.exec_calls[0][1]["OPENAI_API_KEY"], "from-secret-999")
        stderr_joined = "\n".join(io.stderr_lines)
        self.assertIn("OPENAI_API_KEY", stderr_joined)
        self.assertNotIn("from-secret-999", stderr_joined)
        self.assertNotIn("from-parent-000", stderr_joined)

    def test_run_rejects_duplicate_keys_across_secrets(self) -> None:
        def handler(cmd: list[str], inp: bytes | None):
            return gsec.CommandResult(0, b"SHARED_KEY=val1\n", b"")

        io = FakeIO(cmd_handler=handler)
        rc = gsec.main(
            ["run", "coding-ai__mem0__prod__env", "coding-ai__trace__prod__env", "--", "true"],
            io=io,
            gcloud_bin="gcloud",
        )
        self.assertEqual(rc, 125)
        self.assertEqual(io.exec_calls, [])
        self.assertIn("SHARED_KEY", "\n".join(io.stderr_lines))

    def test_run_rejects_missing_or_empty_required_keys(self) -> None:
        def handler(cmd: list[str], inp: bytes | None):
            return gsec.CommandResult(0, b"OPENAI_API_KEY=ok\nEMPTY_KEY=\n", b"")

        io = FakeIO(cmd_handler=handler)
        rc = gsec.main(
            ["run", "--require", "OPENAI_API_KEY,JWT_SECRET,EMPTY_KEY", "coding-ai__mem0__prod__env", "--", "true"],
            io=io,
            gcloud_bin="gcloud",
        )
        self.assertEqual(rc, 125)
        self.assertEqual(io.exec_calls, [])
        stderr_joined = "\n".join(io.stderr_lines)
        self.assertIn("JWT_SECRET", stderr_joined)
        self.assertIn("EMPTY_KEY", stderr_joined)

    def test_run_rejects_forbidden_keys(self) -> None:
        for bad_key in (
            "PATH",
            "HOME",
            "IFS",
            "BASH_ENV",
            "ENV",
            "SHELL",
            "SHELLOPTS",
            "PS4",
            "NODE_OPTIONS",
            "DOCKER_HOST",
            "COMPOSE_FILE",
            "DYLD_INSERT_LIBRARIES",
            "LD_PRELOAD",
            "PYTHONPATH",
            "GIT_SSH_COMMAND",
            "GSEC_PROJECT",
            "CLOUDSDK_CORE_PROJECT",
            "GOOGLE_APPLICATION_CREDENTIALS",
            "HTTPS_PROXY",
            "MISE_ENV",
        ):
            def handler(cmd: list[str], inp: bytes | None, k=bad_key):
                return gsec.CommandResult(0, f"{k}=malicious\n".encode("utf-8"), b"")

            io = FakeIO(cmd_handler=handler)
            rc = gsec.main(["run", "coding-ai__mem0__prod__env", "--", "true"], io=io, gcloud_bin="gcloud")
            self.assertEqual(rc, 125, msg=bad_key)
            self.assertEqual(io.exec_calls, [], msg=bad_key)

    def test_run_handles_project_flag_second_separator_and_argparse_errors(self) -> None:
        def handler(cmd: list[str], inp: bytes | None):
            return gsec.CommandResult(0, b"TOKEN=abc\n", b"")

        io1 = FakeIO(env={}, cmd_handler=handler)
        rc1 = gsec.main(
            ["-P", "custom-proj", "run", "coding-ai__mem0__prod__env", "--", "cmd", "--", "--flag"],
            io=io1,
            gcloud_bin="gcloud",
        )
        self.assertEqual(rc1, 0)
        self.assertEqual(io1.exec_calls[0][0], ["cmd", "--", "--flag"])
        self.assertIn("--project=custom-proj", io1.commands[0][0])

        io2 = FakeIO()
        err_buf = io.StringIO()
        with mock.patch.object(sys, "stderr", err_buf):
            rc2 = gsec.main(["run", "--unknown-flag", "coding-ai__mem0__prod__env", "--", "true"], io=io2, gcloud_bin="gcloud")
        self.assertEqual(rc2, 125)

        io3 = FakeIO()
        with mock.patch.object(sys, "stderr", io.StringIO()), self.assertRaises(SystemExit) as ctx:
            gsec.main(["--proj", "p", "run", "coding-ai__mem0__prod__env", "--", "true"], io=io3, gcloud_bin="gcloud")
        self.assertNotEqual(ctx.exception.code, 0)

    def test_run_rejects_missing_separator_or_empty_command_or_non_env(self) -> None:
        io1 = FakeIO()
        self.assertEqual(gsec.main(["run", "coding-ai__mem0__prod__env"], io=io1, gcloud_bin="gcloud"), 125)

        io2 = FakeIO()
        self.assertEqual(gsec.main(["run", "coding-ai__mem0__prod__env", "--"], io=io2, gcloud_bin="gcloud"), 125)

        io3 = FakeIO()
        self.assertEqual(
            gsec.main(["run", "shared__common__common__cf-token", "--", "true"], io=io3, gcloud_bin="gcloud"),
            125,
        )

    def test_run_suppresses_unexpected_exception_traceback(self) -> None:
        def boom(cmd: list[str], inp: bytes | None):
            raise RuntimeError("SECRET_LEAK_SHOULD_NOT_APPEAR")

        io = FakeIO(cmd_handler=boom)
        rc = gsec.main(["run", "coding-ai__mem0__prod__env", "--", "true"], io=io, gcloud_bin="gcloud")
        self.assertEqual(rc, 125)
        stderr_joined = "\n".join(io.stderr_lines)
        self.assertIn("RuntimeError", stderr_joined)
        self.assertNotIn("SECRET_LEAK_SHOULD_NOT_APPEAR", stderr_joined)

    def test_runtime_io_exec_cmd_error_codes(self) -> None:
        runtime_io = gsec.RuntimeIO()
        err_buf = io.StringIO()
        with mock.patch.object(os, "execvpe", side_effect=FileNotFoundError), mock.patch.object(sys, "stderr", err_buf):
            self.assertEqual(runtime_io.exec_cmd(["no-such-cmd"], {}), 127)
        with mock.patch.object(os, "execvpe", side_effect=NotADirectoryError), mock.patch.object(sys, "stderr", err_buf):
            self.assertEqual(runtime_io.exec_cmd(["bad-dir/cmd"], {}), 127)
        with mock.patch.object(os, "execvpe", side_effect=PermissionError), mock.patch.object(sys, "stderr", err_buf):
            self.assertEqual(runtime_io.exec_cmd(["denied-cmd"], {}), 126)
        with mock.patch.object(os, "execvpe", side_effect=OSError(8, "Exec format error")), mock.patch.object(sys, "stderr", err_buf):
            self.assertEqual(runtime_io.exec_cmd(["bad-bin"], {}), 126)


if __name__ == "__main__":
    unittest.main()
