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


if __name__ == "__main__":
    unittest.main()
