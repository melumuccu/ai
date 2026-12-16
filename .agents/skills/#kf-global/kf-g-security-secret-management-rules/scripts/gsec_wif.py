"""WIF + Secure Enclave reader and admin commands for gsec (Python 3 stdlib only)."""

from __future__ import annotations

import base64
import dataclasses
import datetime
import hashlib
import http.client
import json
import os
import pathlib
import re
import shutil
import ssl
import stat
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Mapping, Sequence

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # pragma: no cover
    tomllib = None  # type: ignore[assignment]


class GsecError(Exception):
    """Domain or operational error with user-facing message."""


class WifHttpError(GsecError):
    """HTTP error raised by WifReader with status code and parsed API status/message."""

    def __init__(
        self,
        message: str,
        code: int,
        *,
        api_status: str = "",
        api_message: str = "",
    ) -> None:
        super().__init__(message)
        self.code = code
        self.api_status = api_status
        self.api_message = api_message


SEGMENT_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*\Z")
PROJECT_ID_RE = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]\Z")
PROJECT_NUMBER_RE = re.compile(r"^[0-9]+\Z")
ISSUER_URL_RE = re.compile(r"^https://[A-Za-z0-9.-]+(:[0-9]+)?(/[A-Za-z0-9._~/-]*)?\Z")
TOKEN_LIKE_RE = re.compile(
    r"ya29\.[A-Za-z0-9._-]+|eyJ[A-Za-z0-9_-]*\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*"
)

JWT_LIFETIME_SECONDS = 120
SA_TOKEN_LIFETIME = "600s"
HTTP_TIMEOUT_SECONDS = 10
SIGNER_TIMEOUT_SECONDS = 30
HTTP_RETRIES = 2
MAX_RESPONSE_BYTES = 1024 * 1024
SIGNER_KEY_UNUSABLE = 3
MAX_JWKS_KEYS = 8
KEY_MAX_AGE_DAYS = 365
AUDIT_LOG_LIMIT = 1000

CLOUD_PLATFORM_SCOPE = "https://www.googleapis.com/auth/cloud-platform"
STS_URL = "https://sts.googleapis.com/v1/token"
GENERATE_TOKEN_URL = (
    "https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/{}:generateAccessToken"
)
SECRET_ACCESS_URL = (
    "https://secretmanager.googleapis.com/v1/projects/{}/secrets/{}/versions/latest:access"
)
AUDIT_SERVICES = (
    "secretmanager.googleapis.com",
    "iam.googleapis.com",
    "sts.googleapis.com",
)
REQUIRED_APIS = (
    "iam.googleapis.com",
    "iamcredentials.googleapis.com",
    "sts.googleapis.com",
    "secretmanager.googleapis.com",
)
REVOKE_REMINDER = (
    "後処理リマインド: 管理作業後は人間の gcloud ログインを失効させてください -> "
    "gcloud auth revoke --all（ADC がある場合は gcloud auth application-default revoke も実行）"
)


@dataclasses.dataclass(frozen=True)
class ReaderConfig:
    auth: str
    app: str
    project_id: str
    project_number: str
    pool: str
    provider: str
    issuer: str
    subject: str
    signer: str
    blob: str
    secrets: dict[str, str]
    key_created_at: str = ""


def _reject_control_chars(value: str, *, label: str) -> str:
    for ch in value:
        code = ord(ch)
        if code < 0x20 or code == 0x7F:
            raise GsecError(f"{label}に制御文字を含めることはできません。")
    return value


def _reject_leading_dash(value: str, *, label: str) -> str:
    if not value or value.startswith("-"):
        raise GsecError(f"{label}の値が不正です（空または '-' 始まりは拒否）: '{value}'")
    return value


def validate_app_name(app: str) -> str:
    if not app or not SEGMENT_RE.fullmatch(app):
        raise GsecError(
            f"アプリ名 '{app}' が不正です（英小文字・数字・単一ハイフンのみ許可）。"
        )
    return app


def validate_project_id(project: str) -> str:
    if not project or not PROJECT_ID_RE.fullmatch(project):
        raise GsecError(f"GCP プロジェクト ID の形式が不正です: '{project}'")
    return project


def validate_issuer_url(issuer: str) -> str:
    if not issuer or not ISSUER_URL_RE.fullmatch(issuer):
        raise GsecError(
            f"issuer は引用符・空白・改行を含まない https URL にしてください: '{issuer}'"
        )
    return issuer


def derive_sa_name(app: str, module: str, env: str, purpose: str) -> str:
    """Derive collision-resistant 30-char-bounded SA account ID with 4-part SHA-256 suffix."""
    raw = f"{app}__{module}__{env}__{purpose}"
    parts = [app, module, env] if purpose == "env" else [app, module, env, purpose]
    base = "gsec-r-" + "-".join(parts)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:6]
    prefix = base[:23].rstrip("-")
    return f"{prefix}-{digest}"


def _bounded_resource_id(prefix: str, app: str, max_len: int = 32) -> str:
    base = f"{prefix}{app}"
    if len(base) <= max_len:
        return base
    digest = hashlib.sha256(app.encode("utf-8")).hexdigest()[:6]
    cut = base[: max_len - 7].rstrip("-")
    return f"{cut}-{digest}"


def derive_pool_name(app: str) -> str:
    return _bounded_resource_id("gsec-mac-", app, max_len=32)


def derive_provider_name(app: str) -> str:
    return _bounded_resource_id("mac-studio-", app, max_len=32)


def derive_subject(app: str) -> str:
    return f"mac-studio-{app}-reader"


def derive_default_issuer(app: str) -> str:
    return f"https://gsec-reader.{app}.invalid"


def default_config_root(config_path: pathlib.Path) -> pathlib.Path:
    return config_path.parent


def default_signer_path(home_dir: pathlib.Path | None = None) -> pathlib.Path:
    home = home_dir or pathlib.Path.home()
    return home / ".local" / "share" / "gsec" / "se-signer"


def reader_app_dir(config_root: pathlib.Path, app: str) -> pathlib.Path:
    validate_app_name(app)
    return config_root / "readers" / app


def reader_config_file(config_root: pathlib.Path, app: str) -> pathlib.Path:
    return reader_app_dir(config_root, app) / "config.toml"


def reader_blob_file(config_root: pathlib.Path, app: str) -> pathlib.Path:
    return reader_app_dir(config_root, app) / f"se-key-{app}.blob"


def reader_next_blob_file(config_root: pathlib.Path, app: str) -> pathlib.Path:
    return reader_app_dir(config_root, app) / f"se-key-{app}.next.blob"


def verify_secure_dir(path: pathlib.Path, *, label: str) -> None:
    try:
        st = os.lstat(path)
    except FileNotFoundError as exc:
        raise GsecError(f"{label}が存在しません: {path}") from exc
    except OSError as exc:
        raise GsecError(f"{label}の状態を確認できません: {path} ({exc})") from exc
    if not stat.S_ISDIR(st.st_mode):
        raise GsecError(f"{label}がディレクトリではありません（シンボリックリンク等は拒否）: {path}")
    if st.st_uid != os.getuid():
        raise GsecError(f"{label}の所有者が本人と一致しません: {path}")
    mode = stat.S_IMODE(st.st_mode)
    if mode != 0o700:
        raise GsecError(f"{label}の権限が 0700 ではありません（現在: {oct(mode)}）: {path}")


def verify_secure_file(path: pathlib.Path, *, expected_mode: int, label: str) -> None:
    try:
        st = os.lstat(path)
    except FileNotFoundError as exc:
        raise GsecError(f"{label}が存在しません: {path}") from exc
    except OSError as exc:
        raise GsecError(f"{label}の状態を確認できません: {path} ({exc})") from exc
    if not stat.S_ISREG(st.st_mode):
        raise GsecError(f"{label}が通常ファイルではありません（シンボリックリンク等は拒否）: {path}")
    if st.st_uid != os.getuid():
        raise GsecError(f"{label}の所有者が本人と一致しません: {path}")
    mode = stat.S_IMODE(st.st_mode)
    if mode != expected_mode:
        raise GsecError(
            f"{label}の権限が {oct(expected_mode)} ではありません（現在: {oct(mode)}）: {path}"
        )


def _read_secure_text_file(path: pathlib.Path, *, expected_mode: int, label: str) -> str:
    """Open with O_NOFOLLOW and verify fstat on the opened descriptor to prevent TOCTOU."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), flags)
    except FileNotFoundError as exc:
        raise GsecError(f"{label}が存在しません: {path}") from exc
    except OSError as exc:
        raise GsecError(f"{label}を開けません（シンボリックリンク等は拒否）: {path} ({exc})") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise GsecError(f"{label}が通常ファイルではありません: {path}")
        if st.st_uid != os.getuid():
            raise GsecError(f"{label}の所有者が本人と一致しません: {path}")
        mode = stat.S_IMODE(st.st_mode)
        if mode != expected_mode:
            raise GsecError(
                f"{label}の権限が {oct(expected_mode)} ではありません（現在: {oct(mode)}）: {path}"
            )
        with os.fdopen(fd, "r", encoding="utf-8") as handle:
            fd = -1
            try:
                return handle.read()
            except UnicodeDecodeError as exc:
                raise GsecError(
                    f"{label}の文字コードが不正です（UTF-8 として読めません）: {path}"
                ) from exc
    finally:
        if fd >= 0:
            os.close(fd)


def ensure_secure_dir(path: pathlib.Path) -> None:
    """Create directory with 0700 and reject symlink or non-owner."""
    if path.exists() or path.is_symlink():
        st = os.lstat(path)
        if not stat.S_ISDIR(st.st_mode):
            raise GsecError(f"ディレクトリではありません（シンボリックリンク等は拒否）: {path}")
        if st.st_uid != os.getuid():
            raise GsecError(f"ディレクトリの所有者が本人と一致しません: {path}")
        os.chmod(path, 0o700)
        verify_secure_dir(path, label="ディレクトリ")
        return
    path.mkdir(parents=True, mode=0o700, exist_ok=True)
    os.chmod(path, 0o700)
    verify_secure_dir(path, label="ディレクトリ")


def ensure_reader_dir_tree(config_root: pathlib.Path, app: str) -> pathlib.Path:
    validate_app_name(app)
    ensure_secure_dir(config_root)
    readers_dir = config_root / "readers"
    ensure_secure_dir(readers_dir)
    app_dir = readers_dir / app
    ensure_secure_dir(app_dir)
    return app_dir


def verify_reader_dir_tree(config_root: pathlib.Path, app: str) -> pathlib.Path:
    validate_app_name(app)
    verify_secure_dir(config_root, label="gsec 設定ディレクトリ")
    readers_dir = config_root / "readers"
    verify_secure_dir(readers_dir, label="readers ディレクトリ")
    app_dir = readers_dir / app
    verify_secure_dir(app_dir, label=f"アプリ '{app}' の設定ディレクトリ")
    return app_dir


def _toml_escape(value: str) -> str:
    _reject_control_chars(value, label="TOML 設定値")
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _parse_simple_toml(raw: str, path: pathlib.Path) -> dict[str, Any]:
    """Minimal TOML parser fallback for Python < 3.11 (supports top-level strings and [secrets] table)."""
    data: dict[str, Any] = {}
    current_table: dict[str, Any] = data
    line_re = re.compile(r'^("([^"\\]+)"|([A-Za-z0-9_-]+))\s*=\s*"((?:[^"\\]|\\.)*)"\s*(?:#.*)?\Z')
    for lineno, line in enumerate(raw.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            table_name = stripped[1:-1].strip()
            if not re.fullmatch(r"[A-Za-z0-9_-]+", table_name):
                raise GsecError(f"設定ファイル {path} の {lineno} 行目のテーブル名が不正です。")
            if table_name in data:
                raise GsecError(f"設定ファイル {path} の {lineno} 行目のテーブル定義が重複しています。")
            table: dict[str, Any] = {}
            data[table_name] = table
            current_table = table
            continue
        match = line_re.fullmatch(stripped)
        if not match:
            raise GsecError(f"設定ファイル {path} の {lineno} 行目を解析できません。")
        key = match.group(2) if match.group(2) is not None else match.group(3)
        if key in current_table:
            raise GsecError(f"設定ファイル {path} の {lineno} 行目のキー '{key}' が重複しています。")
        val = match.group(4).replace('\\"', '"').replace("\\\\", "\\")
        current_table[key] = val
    return data


def _parse_toml_text(raw: str, path: pathlib.Path) -> dict[str, Any]:
    if tomllib is not None:
        try:
            data = tomllib.loads(raw)
        except Exception as exc:
            raise GsecError(f"WIF 設定ファイル {path} の解析に失敗しました: {exc}") from exc
        if not isinstance(data, dict):
            raise GsecError(f"WIF 設定ファイル {path} の形式が不正です。")
        return data
    return _parse_simple_toml(raw, path)


def load_reader_config(
    path: pathlib.Path,
    *,
    expected_app: str | None = None,
    config_root: pathlib.Path | None = None,
    expected_signer: pathlib.Path | None = None,
    parse_secret_fn: Callable[[str], Any] | None = None,
) -> ReaderConfig:
    raw = _read_secure_text_file(path, expected_mode=0o600, label="WIF 設定ファイル")
    data = _parse_toml_text(raw, path)

    required_str_keys = (
        "auth",
        "app",
        "project_id",
        "project_number",
        "pool",
        "provider",
        "issuer",
        "subject",
        "signer",
        "blob",
    )
    missing = [
        k for k in required_str_keys if not isinstance(data.get(k), str) or not str(data.get(k)).strip()
    ]
    if missing:
        raise GsecError(
            f"WIF 設定ファイル {path} に必須項目がありません: {', '.join(missing)}"
        )

    auth = str(data["auth"]).strip()
    if auth != "wif":
        raise GsecError(f"WIF 設定ファイル {path} の auth が 'wif' ではありません: '{auth}'")

    app = validate_app_name(str(data["app"]).strip())
    if expected_app is not None and app != expected_app:
        raise GsecError(
            f"WIF 設定ファイルの app ('{app}') が要求アプリ '{expected_app}' と一致しません。"
        )
    project_id = validate_project_id(str(data["project_id"]).strip())
    project_number = str(data["project_number"]).strip()
    if not PROJECT_NUMBER_RE.fullmatch(project_number):
        raise GsecError(
            f"WIF 設定ファイル {path} の project_number が不正です: '{project_number}'"
        )
    issuer = validate_issuer_url(str(data["issuer"]).strip())

    pool = _reject_leading_dash(str(data["pool"]).strip(), label="pool")
    provider = _reject_leading_dash(str(data["provider"]).strip(), label="provider")
    subject = _reject_leading_dash(str(data["subject"]).strip(), label="subject")
    if pool != derive_pool_name(app):
        raise GsecError(
            f"WIF 設定ファイルの pool ('{pool}') が期待値 '{derive_pool_name(app)}' と一致しません。"
        )
    if provider != derive_provider_name(app):
        raise GsecError(
            f"WIF 設定ファイルの provider ('{provider}') が期待値 '{derive_provider_name(app)}' と一致しません。"
        )
    if subject != derive_subject(app):
        raise GsecError(
            f"WIF 設定ファイルの subject ('{subject}') が期待値 '{derive_subject(app)}' と一致しません。"
        )

    signer = _reject_control_chars(str(data["signer"]).strip(), label="signer")
    blob = _reject_control_chars(str(data["blob"]).strip(), label="blob")
    if expected_signer is not None and signer != str(expected_signer):
        raise GsecError(
            f"WIF 設定ファイルの signer ('{signer}') が期待値 '{expected_signer}' と一致しません。"
        )
    if config_root is not None:
        expected_blob = str(reader_blob_file(config_root, app))
        if blob != expected_blob:
            raise GsecError(
                f"WIF 設定ファイルの blob ('{blob}') が期待値 '{expected_blob}' と一致しません。"
            )

    raw_secrets = data.get("secrets")
    if not isinstance(raw_secrets, dict) or not raw_secrets:
        raise GsecError(f"WIF 設定ファイル {path} に [secrets] 対応表がありません。")
    secrets: dict[str, str] = {}
    for s_name, sa_email in raw_secrets.items():
        if not isinstance(s_name, str) or not isinstance(sa_email, str) or not sa_email.strip():
            raise GsecError(f"WIF 設定ファイル {path} の [secrets] 定義が不正です。")
        s_clean = _reject_leading_dash(s_name.strip(), label="シークレット名")
        sa_clean = _reject_leading_dash(sa_email.strip(), label="SA メール")
        if parse_secret_fn is not None:
            parsed = parse_secret_fn(s_clean)
            if parsed.app != app:
                raise GsecError(
                    f"WIF 設定の箱 '{s_clean}' の app が '{app}' と一致しません。"
                )
            expected_sa = f"{derive_sa_name(parsed.app, parsed.module, parsed.env, parsed.purpose)}@{project_id}.iam.gserviceaccount.com"
            if sa_clean != expected_sa:
                raise GsecError(
                    f"WIF 設定の箱 '{s_clean}' の SA ('{sa_clean}') が期待値 '{expected_sa}' と一致しません。"
                )
        secrets[s_clean] = sa_clean

    key_created_at = _reject_control_chars(str(data.get("key_created_at", "")).strip(), label="key_created_at")
    return ReaderConfig(
        auth=auth,
        app=app,
        project_id=project_id,
        project_number=project_number,
        pool=pool,
        provider=provider,
        issuer=issuer,
        subject=subject,
        signer=signer,
        blob=blob,
        secrets=secrets,
        key_created_at=key_created_at,
    )


def format_reader_config(cfg: ReaderConfig) -> str:
    lines = [
        "# gsec reader setup が自動生成（秘密ではない値のみ）",
        f'auth = "{_toml_escape(cfg.auth)}"',
        f'app = "{_toml_escape(cfg.app)}"',
        f'project_id = "{_toml_escape(cfg.project_id)}"',
        f'project_number = "{_toml_escape(cfg.project_number)}"',
        f'pool = "{_toml_escape(cfg.pool)}"',
        f'provider = "{_toml_escape(cfg.provider)}"',
        f'issuer = "{_toml_escape(cfg.issuer)}"',
        f'subject = "{_toml_escape(cfg.subject)}"',
        f'signer = "{_toml_escape(cfg.signer)}"',
        f'blob = "{_toml_escape(cfg.blob)}"',
    ]
    if cfg.key_created_at:
        lines.append(f'key_created_at = "{_toml_escape(cfg.key_created_at)}"')
    lines.append("")
    lines.append("[secrets]")
    for secret_name in sorted(cfg.secrets):
        lines.append(f'"{_toml_escape(secret_name)}" = "{_toml_escape(cfg.secrets[secret_name])}"')
    return "\n".join(lines) + "\n"


def write_reader_config(path: pathlib.Path, cfg: ReaderConfig) -> None:
    ensure_secure_dir(path.parent)
    if path.is_symlink():
        raise GsecError(f"WIF 設定ファイルがシンボリックリンクです（拒否）: {path}")
    rendered = format_reader_config(cfg)
    # 書き出し前にラウンドトリップ検証（壊れた TOML や値ずれで既存設定を置換しない）
    parsed = _parse_toml_text(rendered, path)
    if (
        parsed.get("auth") != cfg.auth
        or parsed.get("app") != cfg.app
        or parsed.get("project_id") != cfg.project_id
        or parsed.get("issuer") != cfg.issuer
        or parsed.get("secrets") != cfg.secrets
    ):
        raise GsecError(f"WIF 設定ファイルのラウンドトリップ検証に失敗しました: {path}")
    content = rendered.encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=".gsec-reader-", dir=str(path.parent))
    try:
        os.chmod(fd, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
        os.chmod(path, 0o600)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _json_bytes(value: object) -> bytes:
    return json.dumps(value, separators=(",", ":")).encode("utf-8")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Reject 3xx redirects so Authorization headers are never forwarded to another host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


def _build_default_opener() -> urllib.request.OpenerDirector:
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=ctx),
        _NoRedirect,
    )


_DEFAULT_OPENER = _build_default_opener()


class WifReader:
    """Read GCP Secret Manager secrets via Secure Enclave JWT + WIF + per-secret SA."""

    def __init__(
        self,
        config: ReaderConfig,
        *,
        opener: urllib.request.OpenerDirector | None = None,
        run_subprocess: Callable[..., subprocess.CompletedProcess[bytes]] = subprocess.run,
        sleep_fn: Callable[[float], None] = time.sleep,
        verify_files: bool = True,
    ) -> None:
        self.config = config
        self._opener = opener or _DEFAULT_OPENER
        self._run_subprocess = run_subprocess
        self._sleep = sleep_fn
        self._verify_files = verify_files

        provider_path = (
            f"iam.googleapis.com/projects/{config.project_number}"
            f"/locations/global/workloadIdentityPools/{config.pool}"
            f"/providers/{config.provider}"
        )
        self.sts_audience = "//" + provider_path
        self.jwt_audience = "https://" + provider_path
        self._federated_token: str | None = None
        self._sa_tokens: dict[str, str] = {}
        self._sensitive: list[str] = []

    def access_latest(self, secret_name: str, *, allow_empty_initial: bool = False) -> str:
        sa_email = self.config.secrets.get(secret_name)
        if not sa_email:
            raise GsecError(
                f"シークレット '{secret_name}' はアプリ '{self.config.app}' の WIF 対応表に登録されていません。"
                f"gsec reader setup --app {self.config.app} で設定を更新してください。"
            )
        token = self._sa_token(sa_email)
        url = SECRET_ACCESS_URL.format(
            urllib.parse.quote(self.config.project_id, safe=""),
            urllib.parse.quote(secret_name, safe=""),
        )
        try:
            resp = self._call(f"GCP Secret Manager ({secret_name}) の取得", url, token=token)
        except WifHttpError as exc:
            if allow_empty_initial and self._is_empty_secret_error(exc):
                return ""
            raise
        try:
            payload = resp["payload"]
            assert isinstance(payload, dict)
            encoded = payload["data"]
            assert isinstance(encoded, str)
            return base64.b64decode(encoded).decode("utf-8")
        except (AssertionError, KeyError, TypeError, ValueError):
            raise GsecError(f"GCP Secret Manager ({secret_name}) の応答を解析できません。") from None

    @staticmethod
    def _is_empty_secret_error(exc: WifHttpError) -> bool:
        # 空の箱（版 0 件の 404 NOT_FOUND）または全版破棄（400 FAILED_PRECONDITION + DESTROYED）のみ空扱い
        if exc.code == 404 and exc.api_status == "NOT_FOUND":
            return True
        if (
            exc.code == 400
            and exc.api_status == "FAILED_PRECONDITION"
            and "DESTROYED" in exc.api_message.upper()
        ):
            return True
        return False

    def _sa_token(self, email: str) -> str:
        if email not in self._sa_tokens:
            url = GENERATE_TOKEN_URL.format(urllib.parse.quote(email, safe=""))
            resp = self._call(
                f"読み取り専用 SA ({email}) の借用",
                url,
                token=self._federated(),
                json_body={"scope": [CLOUD_PLATFORM_SCOPE], "lifetime": SA_TOKEN_LIFETIME},
                hint=True,
            )
            self._sa_tokens[email] = self._remember(resp.get("accessToken"), "読み取り専用 SA の借用")
        return self._sa_tokens[email]

    def _federated(self) -> str:
        if self._federated_token is None:
            resp = self._call(
                "STS トークン交換",
                STS_URL,
                form_body={
                    "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
                    "audience": self.sts_audience,
                    "scope": CLOUD_PLATFORM_SCOPE,
                    "requested_token_type": "urn:ietf:params:oauth:token-type:access_token",
                    "subject_token": self._jwt(),
                    "subject_token_type": "urn:ietf:params:oauth:token-type:jwt",
                },
                hint=True,
            )
            self._federated_token = self._remember(resp.get("access_token"), "STS トークン交換")
        return self._federated_token

    def _remember(self, token: object, what: str) -> str:
        if not isinstance(token, str) or not token:
            raise GsecError(f"{what} の応答にトークンが含まれていません。")
        self._sensitive.append(token)
        return token

    def _jwt(self) -> str:
        now = int(time.time())
        header = {"alg": "ES256", "kid": self._kid(), "typ": "JWT"}
        claims = {
            "iss": self.config.issuer,
            "sub": self.config.subject,
            "aud": self.jwt_audience,
            "iat": now,
            "exp": now + JWT_LIFETIME_SECONDS,
            "jti": b64url(os.urandom(16)),
        }
        signing_input = b64url(_json_bytes(header)) + "." + b64url(_json_bytes(claims))
        signature = self._signer(
            "sign",
            self.config.issuer,
            self.config.subject,
            self.jwt_audience,
            stdin=signing_input.encode("ascii"),
        )
        jwt = signing_input + "." + signature
        self._sensitive.append(jwt)
        return jwt

    def _kid(self) -> str:
        try:
            data = json.loads(self._signer("jwk"))
            return str(data["keys"][0]["kid"])
        except (ValueError, KeyError, IndexError, TypeError):
            raise GsecError("se-signer jwk の出力を解析できません。") from None

    def _signer(self, sub: str, *args: str, stdin: bytes = b"") -> str:
        signer_path = pathlib.Path(self.config.signer)
        blob_path = pathlib.Path(self.config.blob)
        if self._verify_files:
            verify_secure_dir(signer_path.parent, label="se-signer フォルダ")
            verify_secure_file(signer_path, expected_mode=0o700, label="se-signer")
            verify_secure_dir(blob_path.parent, label="鍵の参照フォルダ")
            verify_secure_file(blob_path, expected_mode=0o600, label="鍵の参照ファイル")
        if not (os.path.isfile(self.config.signer) and os.access(self.config.signer, os.X_OK)):
            raise GsecError(
                f"se-signer が見つからないか実行できません: {self.config.signer}（gsec reader build を実行してください）"
            )
        if not os.path.isfile(self.config.blob):
            raise GsecError(
                f"鍵の参照ファイルが見つかりません: {self.config.blob}（gsec reader init --app {self.config.app} を実行してください）"
            )
        try:
            proc = self._run_subprocess(
                [self.config.signer, sub, self.config.blob, *args],
                input=stdin,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
                timeout=SIGNER_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired:
            raise GsecError(
                f"se-signer {sub} が {SIGNER_TIMEOUT_SECONDS} 秒以内に完了しませんでした。"
            ) from None
        except OSError as exc:
            raise GsecError(
                f"se-signer の起動に失敗しました: {self.config.signer} ({exc.strerror or type(exc).__name__})"
            ) from None
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", "replace").strip()[:300]
            if proc.returncode == SIGNER_KEY_UNUSABLE:
                raise GsecError(
                    f"{err}（再起動後の初回ログイン済みか確認し、破損時は gsec reader rotate --app {self.config.app} で入れ替えてください）"
                )
            raise GsecError(f"se-signer {sub} に失敗しました: {err}")
        return proc.stdout.decode("ascii", "replace").strip()

    def _call(
        self,
        what: str,
        url: str,
        *,
        token: str | None = None,
        json_body: object | None = None,
        form_body: Mapping[str, str] | None = None,
        hint: bool = False,
    ) -> dict[str, Any]:
        headers = {"Accept": "application/json"}
        data: bytes | None = None
        if json_body is not None:
            data = _json_bytes(json_body)
            headers["Content-Type"] = "application/json"
        elif form_body is not None:
            data = urllib.parse.urlencode(form_body).encode("ascii")
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        if token is not None:
            headers["Authorization"] = "Bearer " + token
        request = urllib.request.Request(
            url,
            data=data,
            headers=headers,
            method="POST" if data is not None else "GET",
        )
        raw = b""
        for attempt in range(HTTP_RETRIES + 1):
            last = attempt == HTTP_RETRIES
            try:
                with self._opener.open(request, timeout=HTTP_TIMEOUT_SECONDS) as resp:
                    raw = resp.read(MAX_RESPONSE_BYTES + 1)
                if len(raw) > MAX_RESPONSE_BYTES:
                    raise GsecError(f"{what} の応答サイズが上限を超えています。")
                break
            except urllib.error.HTTPError as exc:
                if 300 <= exc.code < 400:
                    exc.close()
                    raise WifHttpError(
                        f"{what} が HTTP {exc.code} リダイレクトを返しました（リダイレクトは拒否）。",
                        exc.code,
                    ) from None
                if exc.code >= 500 and not last:
                    exc.close()
                    self._sleep(attempt + 1)
                    continue
                api_status, api_message, summary = self._parse_error_body(exc)
                detail = f"HTTP {exc.code} {summary}".strip()
                message = f"{what} に失敗しました（{detail}）。"
                if hint:
                    message += f" 設定と権限を確認してください: gsec reader check --app {self.config.app}"
                raise WifHttpError(
                    message,
                    exc.code,
                    api_status=api_status,
                    api_message=api_message,
                ) from None
            except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:
                reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
                if isinstance(reason, ssl.SSLCertVerificationError):
                    raise GsecError(
                        f"{what} の TLS 証明書検証に失敗しました（再試行せず停止）。"
                    ) from None
                if not last:
                    self._sleep(attempt + 1)
                    continue
                text = (
                    type(reason).__name__
                    if isinstance(reason, http.client.HTTPException)
                    else str(reason)
                )
                raise GsecError(
                    f"{what} に接続できません: {self._redact(text or type(reason).__name__)}"
                ) from None

        try:
            parsed = json.loads(raw)
        except ValueError:
            raise GsecError(f"{what} の応答 JSON を解析できません。") from None
        if not isinstance(parsed, dict):
            raise GsecError(f"{what} の応答形式が不正です。")
        return parsed

    def _parse_error_body(self, exc: urllib.error.HTTPError) -> tuple[str, str, str]:
        try:
            body = json.loads(exc.read(8192))
        except Exception:
            return "", "", ""
        if not isinstance(body, dict):
            return "", "", ""
        err = body.get("error")
        if isinstance(err, dict):
            status = err.get("status")
            message = err.get("message")
        else:
            status = err
            message = body.get("error_description")
        status_str = str(status) if isinstance(status, str) else ""
        msg_str = str(message) if isinstance(message, str) else ""
        parts = [p for p in (status_str, msg_str) if p]
        summary = self._redact(": ".join(parts))[:200]
        return status_str, self._redact(msg_str)[:200], summary

    def _redact(self, text: str) -> str:
        for value in self._sensitive:
            text = text.replace(value, "<redacted>")
        return TOKEN_LIKE_RE.sub("<redacted>", text)


# --- gsec reader 管理サブコマンド群 ---


def _is_gcloud_not_found(stderr_bytes: bytes) -> bool:
    text = stderr_bytes.decode("utf-8", "replace").lower()
    return "not_found" in text or "not found" in text or "does not exist" in text


def _run_checked_gcloud(
    io: Any,
    gcloud_bin: str,
    project: str,
    args: Sequence[str],
    *,
    error_prefix: str,
) -> str:
    res = io.run_cmd([gcloud_bin, *args, f"--project={project}"])
    if res.returncode != 0:
        err = res.stderr.decode("utf-8", "replace").strip()
        raise GsecError(f"{error_prefix}: {err}")
    return res.stdout.decode("utf-8", "replace")


def _merge_jwks_objects(jwks_list: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    by_kid: dict[str, dict[str, Any]] = {}
    ordered: list[dict[str, Any]] = []
    for doc in jwks_list:
        keys = doc.get("keys")
        if not isinstance(keys, list):
            continue
        for key in keys:
            if not isinstance(key, dict):
                continue
            kid = str(key.get("kid", ""))
            if not kid:
                continue
            if kid not in by_kid:
                by_kid[kid] = dict(key)
                ordered.append(by_kid[kid])
    if len(ordered) > MAX_JWKS_KEYS:
        raise GsecError(f"プロバイダの鍵数が上限（{MAX_JWKS_KEYS} 個）を超えています: {len(ordered)} 個")
    return {"keys": ordered}


def _run_se_signer(io: Any, signer_path: pathlib.Path, args: Sequence[str]) -> str:
    verify_secure_dir(signer_path.parent, label="se-signer フォルダ")
    verify_secure_file(signer_path, expected_mode=0o700, label="se-signer")
    res = io.run_cmd([str(signer_path), *args])
    if res.returncode != 0:
        err = res.stderr.decode("utf-8", "replace").strip()
        raise GsecError(f"se-signer {' '.join(args[:1])} に失敗しました: {err}")
    return res.stdout.decode("utf-8", "replace").strip()


def _parse_jwk_json(raw: str) -> dict[str, Any]:
    try:
        doc = json.loads(raw)
        if not isinstance(doc, dict) or not isinstance(doc.get("keys"), list) or not doc["keys"]:
            raise ValueError("missing keys")
        return doc
    except Exception as exc:
        raise GsecError(f"JWKS JSON の解析に失敗しました: {exc}") from exc


def _list_app_secrets(
    io: Any,
    gcloud_bin: str,
    project: str,
    app: str,
    parse_secret_fn: Callable[[str], Any],
) -> list[str]:
    listed_raw = _run_checked_gcloud(
        io,
        gcloud_bin,
        project,
        ["secrets", "list", f"--filter=labels.app={app}", "--format=json"],
        error_prefix="アプリのシークレット一覧取得に失敗しました",
    )
    try:
        listed = json.loads(listed_raw or "[]")
        if not isinstance(listed, list):
            raise ValueError("not a list")
    except ValueError as exc:
        raise GsecError(f"アプリのシークレット一覧 JSON の解析に失敗しました: {exc}") from exc
    names: list[str] = []
    for item in listed:
        name = str(item.get("name", "")).rsplit("/", 1)[-1]
        if not name:
            continue
        parsed = parse_secret_fn(name)
        if parsed.app == app and name not in names:
            names.append(name)
    return sorted(names)


def cmd_reader_build(
    io: Any,
    *,
    source_path: pathlib.Path,
    signer_path: pathlib.Path,
    which_fn: Callable[[str], str | None] = shutil.which,
) -> int:
    if not source_path.is_file():
        raise GsecError(f"se-signer のソースが見つかりません: {source_path}")
    swiftc = which_fn("swiftc")
    if not swiftc:
        raise GsecError(
            "swiftc が見つかりません。Xcode Command Line Tools（xcode-select --install）を導入してください。"
        )
    ensure_secure_dir(signer_path.parent)
    if signer_path.is_symlink():
        raise GsecError(f"出力先がシンボリックリンクです（拒否）: {signer_path}")

    fd, tmp_name = tempfile.mkstemp(prefix=".se-signer-", dir=str(signer_path.parent))
    os.close(fd)
    try:
        res = io.run_cmd([swiftc, "-O", "-o", tmp_name, str(source_path)])
        if res.returncode != 0:
            err = res.stderr.decode("utf-8", "replace").strip()
            raise GsecError(f"se-signer のビルドに失敗しました: {err}")
        os.chmod(tmp_name, 0o700)
        os.replace(tmp_name, signer_path)
        os.chmod(signer_path, 0o700)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    io.out(f"ビルド完了: {signer_path} (mode 0700)")
    return 0


def cmd_reader_init(
    io: Any,
    *,
    app: str,
    config_root: pathlib.Path,
    signer_path: pathlib.Path,
    replace: bool = False,
) -> int:
    validate_app_name(app)
    app_dir = ensure_reader_dir_tree(config_root, app)
    blob_path = reader_blob_file(config_root, app)
    if replace:
        if blob_path.is_symlink():
            raise GsecError(f"鍵の参照がシンボリックリンクのため拒否しました: {blob_path}")
        # 一時パスへ新鍵を作成してから原子置換（中断しても既存鍵を壊さない）
        tmp_blob = app_dir / f".se-key-{app}.replace.{os.getpid()}.blob"
        if tmp_blob.exists() or tmp_blob.is_symlink():
            os.unlink(tmp_blob)
        try:
            _run_se_signer(io, signer_path, ["init", str(tmp_blob)])
            jwks = _run_se_signer(io, signer_path, ["jwk", str(tmp_blob)])
            os.replace(tmp_blob, blob_path)
            os.chmod(blob_path, 0o600)
            # 中断した rotate が残した .next.blob を削除（旧鍵復活を防止）
            next_blob = reader_next_blob_file(config_root, app)
            if next_blob.exists() or next_blob.is_symlink():
                os.unlink(next_blob)
        except Exception:
            try:
                if tmp_blob.exists():
                    os.unlink(tmp_blob)
            except OSError:
                pass
            raise
        io.err(f"新しい鍵へ置き換えました: {blob_path}")
        io.out(jwks)
        return 0

    _run_se_signer(io, signer_path, ["init", str(blob_path)])
    jwks = _run_se_signer(io, signer_path, ["jwk", str(blob_path)])
    io.out(jwks)
    return 0


def _ensure_audit_logs(io: Any, gcloud_bin: str, project: str) -> None:
    policy_raw = _run_checked_gcloud(
        io,
        gcloud_bin,
        project,
        ["projects", "get-iam-policy", project, "--format=json"],
        error_prefix="プロジェクト IAM ポリシーの取得に失敗しました",
    )
    policy = json.loads(policy_raw)
    audit_configs = list(policy.get("auditConfigs") or [])
    by_service = {item.get("service"): item for item in audit_configs if isinstance(item, dict)}
    changed = False
    for svc in AUDIT_SERVICES:
        entry = by_service.get(svc)
        if entry is None:
            entry = {"service": svc, "auditLogConfigs": []}
            audit_configs.append(entry)
            by_service[svc] = entry
            changed = True
        log_configs = list(entry.get("auditLogConfigs") or [])
        existing_types = {cfg.get("logType") for cfg in log_configs if isinstance(cfg, dict)}
        for log_type in ("ADMIN_READ", "DATA_READ"):
            if log_type not in existing_types:
                log_configs.append({"logType": log_type})
                changed = True
        entry["auditLogConfigs"] = log_configs
    if not changed:
        io.err("Data Access 監査ログは有効です。")
        return
    policy["auditConfigs"] = audit_configs
    fd, tmp_name = tempfile.mkstemp(prefix=".gsec-policy-")
    try:
        os.chmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(policy, handle)
        _run_checked_gcloud(
            io,
            gcloud_bin,
            project,
            ["projects", "set-iam-policy", project, tmp_name, "--format=none"],
            error_prefix="Data Access 監査ログの有効化に失敗しました",
        )
    finally:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
    io.err(f"Data Access 監査ログを有効にしました（{', '.join(AUDIT_SERVICES)}）。")


def _revoked_reasons(
    io: Any,
    gcloud_bin: str,
    project: str,
    *,
    pool: str,
    provider: str,
    secret_to_sa: Mapping[str, str],
) -> list[str]:
    """Inspect revoked state fail-closed: only NOT_FOUND is treated as absent."""
    reasons: list[str] = []
    pool_res = io.run_cmd(
        [
            gcloud_bin,
            "iam",
            "workload-identity-pools",
            "describe",
            pool,
            "--location=global",
            "--format=value(state)",
            f"--project={project}",
        ]
    )
    if pool_res.returncode == 0:
        if pool_res.stdout.decode("utf-8", "replace").strip() == "DELETED":
            reasons.append(f"WIF プール {pool} が削除されています。")
    elif not _is_gcloud_not_found(pool_res.stderr):
        err = pool_res.stderr.decode("utf-8", "replace").strip()
        raise GsecError(f"取り消し状態の確認（WIF プール {pool}）に失敗しました: {err}")

    prov_res = io.run_cmd(
        [
            gcloud_bin,
            "iam",
            "workload-identity-pools",
            "providers",
            "describe",
            provider,
            "--location=global",
            f"--workload-identity-pool={pool}",
            "--format=json",
            f"--project={project}",
        ]
    )
    if prov_res.returncode == 0:
        try:
            prov_data = json.loads(prov_res.stdout.decode("utf-8", "replace"))
            if not isinstance(prov_data, dict):
                raise ValueError("not an object")
        except Exception as exc:
            raise GsecError(
                f"取り消し状態の確認（プロバイダ {provider} JSON 解析）に失敗しました: {exc}"
            ) from exc
        if prov_data.get("state") == "DELETED":
            reasons.append(f"プロバイダ {provider} が削除されています。")
        elif prov_data.get("disabled") is True:
            reasons.append(f"プロバイダ {provider} が無効化（停止）されています。")
    elif not _is_gcloud_not_found(prov_res.stderr):
        err = prov_res.stderr.decode("utf-8", "replace").strip()
        raise GsecError(f"取り消し状態の確認（プロバイダ {provider}）に失敗しました: {err}")

    for secret_name, sa_email in secret_to_sa.items():
        sa_res = io.run_cmd(
            [
                gcloud_bin,
                "iam",
                "service-accounts",
                "describe",
                sa_email,
                "--format=value(email)",
                f"--project={project}",
            ]
        )
        if sa_res.returncode != 0:
            if _is_gcloud_not_found(sa_res.stderr):
                continue
            err = sa_res.stderr.decode("utf-8", "replace").strip()
            raise GsecError(f"取り消し状態の確認（SA {sa_email}）に失敗しました: {err}")
        pol_res = io.run_cmd(
            [
                gcloud_bin,
                "secrets",
                "get-iam-policy",
                secret_name,
                "--format=json",
                f"--project={project}",
            ]
        )
        if pol_res.returncode != 0:
            err = pol_res.stderr.decode("utf-8", "replace").strip()
            raise GsecError(
                f"取り消し状態の確認（箱 {secret_name} の IAM 取得）に失敗しました: {err}"
            )
        try:
            pol = json.loads(pol_res.stdout.decode("utf-8", "replace") or "{}")
        except ValueError as exc:
            raise GsecError(
                f"取り消し状態の確認（箱 {secret_name} の IAM 解析）に失敗しました: {exc}"
            ) from exc
        member = f"serviceAccount:{sa_email}"
        has_binding = any(
            b.get("role") == "roles/secretmanager.secretAccessor" and member in (b.get("members") or [])
            for b in (pol.get("bindings") or [])
        )
        if not has_binding:
            reasons.append(f"{sa_email} から {secret_name} の読み取り権限が外れています。")
    return reasons


def _guard_revoked(
    io: Any,
    gcloud_bin: str,
    project: str,
    *,
    app: str,
    pool: str,
    provider: str,
    secret_to_sa: Mapping[str, str],
    current_jwks: Mapping[str, Any],
    reenable: bool,
    same_key: bool,
) -> None:
    reasons = _revoked_reasons(
        io, gcloud_bin, project, pool=pool, provider=provider, secret_to_sa=secret_to_sa
    )
    if not reasons:
        return
    for reason in reasons:
        io.err(f"取り消し状態を検知: {reason}")
    if not reenable:
        raise GsecError(
            "取り消し後の状態のため何も変更せず停止しました。"
            f"原因除去後に gsec reader init --app {app} --replace で新しい鍵を作り、"
            f"gsec reader setup --app {app} --reenable で再開してください。"
        )
    current_kid = str(current_jwks["keys"][0]["kid"])
    prov_res = io.run_cmd(
        [
            gcloud_bin,
            "iam",
            "workload-identity-pools",
            "providers",
            "describe",
            provider,
            "--location=global",
            f"--workload-identity-pool={pool}",
            "--format=json",
            f"--project={project}",
        ]
    )
    if prov_res.returncode != 0:
        if _is_gcloud_not_found(prov_res.stderr):
            return
        if not same_key:
            err = prov_res.stderr.decode("utf-8", "replace").strip()
            raise GsecError(
                f"取り消し前の鍵を確認できないため安全のため停止しました（{err}）。"
                "同一鍵でないと確認できない場合は --same-key 無しでは再開できません。"
            )
        return
    try:
        prov_data = json.loads(prov_res.stdout.decode("utf-8", "replace"))
        existing_jwks = json.loads(prov_data.get("oidc", {}).get("jwksJson") or '{"keys":[]}')
        existing_kids = {k.get("kid") for k in (existing_jwks.get("keys") or [])}
    except Exception as exc:
        if not same_key:
            raise GsecError(
                f"プロバイダの既存 JWKS を解析できないため停止しました: {exc}"
            ) from exc
        return
    if current_kid in existing_kids and not same_key:
        raise GsecError(
            "現在の鍵は取り消し前からプロバイダに登録されていた鍵と同一のため停止しました。"
            f"漏洩の疑いがある場合は gsec reader init --app {app} --replace で新しい鍵を作成してください。"
            "漏洩していないと確証がある場合のみ --same-key を追加してください。"
        )
    if current_kid in existing_kids and same_key:
        io.err("注意: 取り消し前と同じ鍵で再開します（--same-key）。")


def _upload_provider_jwks(
    io: Any,
    gcloud_bin: str,
    project: str,
    *,
    pool: str,
    provider: str,
    jwks_doc: Mapping[str, Any],
) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=".gsec-jwks-")
    try:
        os.chmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(jwks_doc, handle)
        _run_checked_gcloud(
            io,
            gcloud_bin,
            project,
            [
                "iam",
                "workload-identity-pools",
                "providers",
                "update-oidc",
                provider,
                "--location=global",
                f"--workload-identity-pool={pool}",
                f"--jwk-json-path={tmp_name}",
                "--format=none",
            ],
            error_prefix="プロバイダ JWKS の更新に失敗しました",
        )
    finally:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass


def _connectivity_test(
    io: Any,
    cfg: ReaderConfig,
    *,
    reader_factory: Callable[[ReaderConfig], WifReader] = WifReader,
    attempts: int = 12,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> None:
    last_err = ""
    for attempt in range(1, attempts + 1):
        reader = reader_factory(cfg)
        try:
            for secret_name in sorted(cfg.secrets):
                reader.access_latest(secret_name, allow_empty_initial=True)
            io.err(f"疎通確認完了（全 {len(cfg.secrets)} 箱の WIF 読み取り成功）。")
            return
        except GsecError as exc:
            last_err = str(exc)
            if attempt < attempts:
                io.err(f"疎通待機中 ({attempt}/{attempts}, IAM 反映待ち): {last_err}")
                sleep_fn(10)
    raise GsecError(f"WIF 疎通確認に失敗しました: {last_err}")


def _verify_existing_sa_not_shared(
    io: Any,
    gcloud_bin: str,
    project: str,
    *,
    sa_email: str,
    expected_principal: str,
) -> None:
    """Reject reusing an existing SA if another app's principal or foreign member is bound."""
    pol_raw = _run_checked_gcloud(
        io,
        gcloud_bin,
        project,
        ["iam", "service-accounts", "get-iam-policy", sa_email, "--format=json"],
        error_prefix=f"既存 SA ({sa_email}) の IAM ポリシー確認に失敗しました",
    )
    pol = json.loads(pol_raw or "{}")
    for binding in pol.get("bindings") or []:
        role = str(binding.get("role", ""))
        for member in binding.get("members") or []:
            m_str = str(member)
            if not (role == "roles/iam.workloadIdentityUser" and m_str == expected_principal):
                raise GsecError(
                    f"既存 SA ({sa_email}) に想定外のバインディング（{role} {m_str}）が存在するため停止しました。"
                    "他アプリとの SA 共有を防ぐため、手動で確認してください。"
                )


def cmd_reader_setup(
    io: Any,
    *,
    app: str,
    project: str,
    gcloud_bin: str,
    parse_secret_fn: Callable[[str], Any],
    secrets_arg: Sequence[str],
    issuer_arg: str | None,
    reenable: bool,
    same_key: bool,
    config_root: pathlib.Path,
    signer_path: pathlib.Path,
    reader_factory: Callable[[ReaderConfig], WifReader] = WifReader,
    connectivity_attempts: int = 12,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> int:
    validate_app_name(app)
    validate_project_id(project)
    ensure_reader_dir_tree(config_root, app)
    cfg_path = reader_config_file(config_root, app)
    blob_path = reader_blob_file(config_root, app)

    if not blob_path.is_file():
        raise GsecError(
            f"鍵の参照ファイルがありません: {blob_path}（先に gsec reader init --app {app} を実行してください）"
        )
    verify_secure_file(blob_path, expected_mode=0o600, label="鍵の参照ファイル")

    existing_issuer = ""
    existing_created_at = ""
    if cfg_path.exists() or cfg_path.is_symlink():
        try:
            existing_cfg = load_reader_config(
                cfg_path,
                expected_app=app,
                config_root=config_root,
                expected_signer=signer_path,
                parse_secret_fn=parse_secret_fn,
            )
            existing_issuer = existing_cfg.issuer
            existing_created_at = existing_cfg.key_created_at
        except GsecError as exc:
            io.err(
                f"警告: 既存の WIF 設定ファイルを読み込めませんでした（{exc}）。"
                "key_created_at は現在時刻で再設定されます。"
            )

    issuer = validate_issuer_url(issuer_arg or existing_issuer or derive_default_issuer(app))
    pool = derive_pool_name(app)
    provider = derive_provider_name(app)
    subject = derive_subject(app)

    secret_names: list[str] = []
    if secrets_arg:
        for raw_name in secrets_arg:
            parsed = parse_secret_fn(raw_name)
            if parsed.app != app:
                raise GsecError(
                    f"シークレット '{raw_name}' の app 要素（{parsed.app}）が --app {app} と一致しません。"
                )
            if raw_name not in secret_names:
                secret_names.append(raw_name)
    else:
        secret_names = _list_app_secrets(io, gcloud_bin, project, app, parse_secret_fn)
    if not secret_names:
        raise GsecError(
            f"アプリ '{app}' のシークレットが見つかりません。先に gsec create で箱を作成してください。"
        )

    secret_to_sa_id: dict[str, str] = {}
    secret_to_sa_email: dict[str, str] = {}
    seen_sa_ids: dict[str, str] = {}
    for s_name in sorted(secret_names):
        parsed = parse_secret_fn(s_name)
        sa_id = derive_sa_name(parsed.app, parsed.module, parsed.env, parsed.purpose)
        if sa_id in seen_sa_ids:
            raise GsecError(
                f"SA 名 '{sa_id}' が箱 '{seen_sa_ids[sa_id]}' と '{s_name}' で重複したため停止しました。"
            )
        seen_sa_ids[sa_id] = s_name
        secret_to_sa_id[s_name] = sa_id
        secret_to_sa_email[s_name] = f"{sa_id}@{project}.iam.gserviceaccount.com"

    project_number = _run_checked_gcloud(
        io,
        gcloud_bin,
        project,
        ["projects", "describe", project, "--format=value(projectNumber)"],
        error_prefix="プロジェクト番号の取得に失敗しました",
    ).strip()
    if not PROJECT_NUMBER_RE.fullmatch(project_number):
        raise GsecError(f"プロジェクト番号を取得できませんでした: {project}")

    _run_checked_gcloud(
        io,
        gcloud_bin,
        project,
        ["services", "enable", *REQUIRED_APIS, "--format=none"],
        error_prefix="必要な GCP API の有効化に失敗しました",
    )

    current_jwks = _parse_jwk_json(_run_se_signer(io, signer_path, ["jwk", str(blob_path)]))
    _guard_revoked(
        io,
        gcloud_bin,
        project,
        app=app,
        pool=pool,
        provider=provider,
        secret_to_sa=secret_to_sa_email,
        current_jwks=current_jwks,
        reenable=reenable,
        same_key=same_key,
    )
    _ensure_audit_logs(io, gcloud_bin, project)

    # WIF プール
    pool_res = io.run_cmd(
        [
            gcloud_bin,
            "iam",
            "workload-identity-pools",
            "describe",
            pool,
            "--location=global",
            "--format=value(state)",
            f"--project={project}",
        ]
    )
    if pool_res.returncode == 0:
        pool_state = pool_res.stdout.decode("utf-8", "replace").strip()
    elif _is_gcloud_not_found(pool_res.stderr):
        pool_state = ""
    else:
        err = pool_res.stderr.decode("utf-8", "replace").strip()
        raise GsecError(f"WIF プール {pool} の確認に失敗しました: {err}")

    if not pool_state:
        _run_checked_gcloud(
            io,
            gcloud_bin,
            project,
            [
                "iam",
                "workload-identity-pools",
                "create",
                pool,
                "--location=global",
                f"--display-name=gsec Mac ({app})",
                f"--description=gsec WIF reader for {app} (Secure Enclave)",
                "--format=none",
            ],
            error_prefix=f"WIF プール {pool} の作成に失敗しました",
        )
    elif pool_state == "DELETED":
        _run_checked_gcloud(
            io,
            gcloud_bin,
            project,
            [
                "iam",
                "workload-identity-pools",
                "undelete",
                pool,
                "--location=global",
                "--format=none",
            ],
            error_prefix=f"WIF プール {pool} の復元に失敗しました",
        )

    # OIDC プロバイダ
    merged_jwks = _merge_jwks_objects([current_jwks])
    fd, jwks_tmp = tempfile.mkstemp(prefix=".gsec-jwks-")
    try:
        os.chmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(merged_jwks, handle)
        prov_res = io.run_cmd(
            [
                gcloud_bin,
                "iam",
                "workload-identity-pools",
                "providers",
                "describe",
                provider,
                "--location=global",
                f"--workload-identity-pool={pool}",
                "--format=value(state)",
                f"--project={project}",
            ]
        )
        if prov_res.returncode == 0:
            prov_state = prov_res.stdout.decode("utf-8", "replace").strip()
        elif _is_gcloud_not_found(prov_res.stderr):
            prov_state = ""
        else:
            err = prov_res.stderr.decode("utf-8", "replace").strip()
            raise GsecError(f"プロバイダ {provider} の確認に失敗しました: {err}")

        common_flags = [
            "--location=global",
            f"--workload-identity-pool={pool}",
            f"--issuer-uri={issuer}",
            f"--jwk-json-path={jwks_tmp}",
            "--attribute-mapping=google.subject=assertion.sub",
            f"--attribute-condition=assertion.sub == '{subject}'",
        ]
        if not prov_state:
            _run_checked_gcloud(
                io,
                gcloud_bin,
                project,
                [
                    "iam",
                    "workload-identity-pools",
                    "providers",
                    "create-oidc",
                    provider,
                    *common_flags,
                    f"--display-name=Mac Studio SE ({app})",
                    "--format=none",
                ],
                error_prefix=f"プロバイダ {provider} の作成に失敗しました",
            )
        else:
            if prov_state == "DELETED":
                _run_checked_gcloud(
                    io,
                    gcloud_bin,
                    project,
                    [
                        "iam",
                        "workload-identity-pools",
                        "providers",
                        "undelete",
                        provider,
                        "--location=global",
                        f"--workload-identity-pool={pool}",
                        "--format=none",
                    ],
                    error_prefix=f"プロバイダ {provider} の復元に失敗しました",
                )
            update_flags = list(common_flags)
            if reenable:
                update_flags.append("--no-disabled")
            _run_checked_gcloud(
                io,
                gcloud_bin,
                project,
                [
                    "iam",
                    "workload-identity-pools",
                    "providers",
                    "update-oidc",
                    provider,
                    *update_flags,
                    "--format=none",
                ],
                error_prefix=f"プロバイダ {provider} の更新に失敗しました",
            )
    finally:
        try:
            os.unlink(jwks_tmp)
        except OSError:
            pass

    # 箱ごとの SA 作成と最小権限付与
    principal = (
        f"principal://iam.googleapis.com/projects/{project_number}"
        f"/locations/global/workloadIdentityPools/{pool}/subject/{subject}"
    )
    for s_name in sorted(secret_names):
        sa_id = secret_to_sa_id[s_name]
        sa_email = secret_to_sa_email[s_name]
        sa_check = io.run_cmd(
            [
                gcloud_bin,
                "iam",
                "service-accounts",
                "describe",
                sa_email,
                "--format=value(email)",
                f"--project={project}",
            ]
        )
        if sa_check.returncode == 0:
            _verify_existing_sa_not_shared(
                io, gcloud_bin, project, sa_email=sa_email, expected_principal=principal
            )
        elif _is_gcloud_not_found(sa_check.stderr):
            _run_checked_gcloud(
                io,
                gcloud_bin,
                project,
                [
                    "iam",
                    "service-accounts",
                    "create",
                    sa_id,
                    f"--display-name=gsec reader ({s_name})",
                    "--format=none",
                ],
                error_prefix=f"SA {sa_email} の作成に失敗しました",
            )
        else:
            err = sa_check.stderr.decode("utf-8", "replace").strip()
            raise GsecError(f"SA {sa_email} の確認に失敗しました: {err}")

        _run_checked_gcloud(
            io,
            gcloud_bin,
            project,
            [
                "secrets",
                "add-iam-policy-binding",
                s_name,
                f"--member=serviceAccount:{sa_email}",
                "--role=roles/secretmanager.secretAccessor",
                "--condition=None",
                "--format=none",
            ],
            error_prefix=f"箱 {s_name} への secretAccessor 付与に失敗しました",
        )
        _run_checked_gcloud(
            io,
            gcloud_bin,
            project,
            [
                "iam",
                "service-accounts",
                "add-iam-policy-binding",
                sa_email,
                f"--member={principal}",
                "--role=roles/iam.workloadIdentityUser",
                "--condition=None",
                "--format=none",
            ],
            error_prefix=f"SA {sa_email} への workloadIdentityUser 付与に失敗しました",
        )

    now_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    cfg = ReaderConfig(
        auth="wif",
        app=app,
        project_id=project,
        project_number=project_number,
        pool=pool,
        provider=provider,
        issuer=issuer,
        subject=subject,
        signer=str(signer_path),
        blob=str(blob_path),
        secrets=secret_to_sa_email,
        key_created_at=existing_created_at or now_iso,
    )
    write_reader_config(cfg_path, cfg)
    if reenable:
        next_blob = reader_next_blob_file(config_root, app)
        if next_blob.exists() or next_blob.is_symlink():
            os.unlink(next_blob)
    io.out(f"設定を書き出しました: {cfg_path} (mode 0600)")
    _connectivity_test(
        io,
        cfg,
        reader_factory=reader_factory,
        attempts=connectivity_attempts,
        sleep_fn=sleep_fn,
    )
    io.out(f"セットアップ完了: app={app}, pool={pool}, provider={provider}, secrets={len(secret_names)}")
    io.out(REVOKE_REMINDER)
    return 0


def cmd_reader_rotate(
    io: Any,
    *,
    app: str,
    project: str,
    gcloud_bin: str,
    parse_secret_fn: Callable[[str], Any],
    config_root: pathlib.Path,
    signer_path: pathlib.Path,
    reader_factory: Callable[[ReaderConfig], WifReader] = WifReader,
    connectivity_attempts: int = 12,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> int:
    validate_app_name(app)
    validate_project_id(project)
    verify_reader_dir_tree(config_root, app)
    cfg_path = reader_config_file(config_root, app)
    cfg = load_reader_config(
        cfg_path,
        expected_app=app,
        config_root=config_root,
        expected_signer=signer_path,
        parse_secret_fn=parse_secret_fn,
    )
    if cfg.project_id != project:
        raise GsecError(
            f"指定プロジェクト '{project}' が設定ファイルの project_id '{cfg.project_id}' と一致しません。"
        )

    # 取り消し中の rotate を禁止（JWKS 書き換えや .next.blob 残留を防ぐ）
    reasons = _revoked_reasons(
        io, gcloud_bin, project, pool=cfg.pool, provider=cfg.provider, secret_to_sa=cfg.secrets
    )
    if reasons:
        for reason in reasons:
            io.err(f"取り消し状態を検知: {reason}")
        raise GsecError(
            "取り消し中のため rotate は実行できません。"
            f"gsec reader init --app {app} --replace のあと gsec reader setup --app {app} --reenable を実行してください。"
        )

    blob_path = pathlib.Path(cfg.blob)
    next_blob = reader_next_blob_file(config_root, app)

    prov_raw = _run_checked_gcloud(
        io,
        gcloud_bin,
        project,
        [
            "iam",
            "workload-identity-pools",
            "providers",
            "describe",
            cfg.provider,
            "--location=global",
            f"--workload-identity-pool={cfg.pool}",
            "--format=json",
        ],
        error_prefix="プロバイダ情報の取得に失敗しました",
    )
    prov_data = json.loads(prov_raw or "{}")
    registered_jwks = json.loads(prov_data.get("oidc", {}).get("jwksJson") or '{"keys":[]}')
    registered_kids = {k.get("kid") for k in (registered_jwks.get("keys") or []) if isinstance(k, dict)}

    reuse_next = False
    if next_blob.exists() or next_blob.is_symlink():
        verify_secure_file(next_blob, expected_mode=0o600, label="入れ替え途中の鍵ファイル")
        candidate_jwks = _parse_jwk_json(_run_se_signer(io, signer_path, ["jwk", str(next_blob)]))
        candidate_kid = str(candidate_jwks["keys"][0]["kid"])
        if candidate_kid in registered_kids:
            io.err(
                f"警告: 残留していた {next_blob} の鍵（kid={candidate_kid}）はプロバイダに既登録のため再利用せず新規作成します。"
            )
            os.unlink(next_blob)
        else:
            reuse_next = True
            next_jwks = candidate_jwks
            io.err(f"前回の入れ替え途中の鍵を再利用します: {next_blob}")

    if not reuse_next:
        _run_se_signer(io, signer_path, ["init", str(next_blob)])
        next_jwks = _parse_jwk_json(_run_se_signer(io, signer_path, ["jwk", str(next_blob)]))

    both_jwks = _merge_jwks_objects([registered_jwks, next_jwks])
    _upload_provider_jwks(
        io, gcloud_bin, project, pool=cfg.pool, provider=cfg.provider, jwks_doc=both_jwks
    )
    io.err(f"プロバイダに新しい鍵を追加しました（合計 {len(both_jwks['keys'])} 個）。")

    next_cfg = dataclasses.replace(cfg, blob=str(next_blob))
    _connectivity_test(
        io,
        next_cfg,
        reader_factory=reader_factory,
        attempts=connectivity_attempts,
        sleep_fn=sleep_fn,
    )

    os.replace(next_blob, blob_path)
    os.chmod(blob_path, 0o600)
    io.err(f"鍵ファイルを差し替えました: {blob_path}")

    try:
        _upload_provider_jwks(
            io, gcloud_bin, project, pool=cfg.pool, provider=cfg.provider, jwks_doc=next_jwks
        )
    except GsecError as exc:
        raise GsecError(
            f"重要警告: ローカル鍵は差し替え済みですが、プロバイダからの旧鍵削除に失敗しました（旧鍵が残留しています）: {exc}。"
            f"再度 gsec reader rotate --app {app} または gsec reader revoke --app {app} を実行してください。"
        ) from exc

    now_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    updated_cfg = dataclasses.replace(cfg, key_created_at=now_iso)
    write_reader_config(cfg_path, updated_cfg)
    _connectivity_test(
        io,
        updated_cfg,
        reader_factory=reader_factory,
        attempts=connectivity_attempts,
        sleep_fn=sleep_fn,
    )
    io.out(f"鍵の入れ替え完了: app={app}")
    io.out(REVOKE_REMINDER)
    return 0


def cmd_reader_revoke(
    io: Any,
    *,
    app: str,
    project: str,
    gcloud_bin: str,
    parse_secret_fn: Callable[[str], Any],
    config_root: pathlib.Path,
    signer_path: pathlib.Path,
) -> int:
    """Emergency revoke: disable provider FIRST without relying on local config, then strip all bindings."""
    validate_app_name(app)
    validate_project_id(project)
    pool = derive_pool_name(app)
    provider = derive_provider_name(app)
    subject = derive_subject(app)
    failed = False

    # 1. 最優先: ローカル設定に依存せずプロバイダを即座に無効化
    prov_res = io.run_cmd(
        [
            gcloud_bin,
            "iam",
            "workload-identity-pools",
            "providers",
            "update-oidc",
            provider,
            "--location=global",
            f"--workload-identity-pool={pool}",
            "--disabled",
            "--format=none",
            f"--project={project}",
        ]
    )
    if prov_res.returncode == 0:
        io.out(f"プロバイダ無効化完了: {provider} (pool={pool})")
    else:
        err = prov_res.stderr.decode("utf-8", "replace").strip()
        io.err(f"エラー: プロバイダ {provider} の無効化に失敗しました: {err}")
        failed = True

    # 2. プロジェクト番号取得（principal 構築用）
    project_number = ""
    num_res = io.run_cmd(
        [
            gcloud_bin,
            "projects",
            "describe",
            project,
            "--format=value(projectNumber)",
            f"--project={project}",
        ]
    )
    if num_res.returncode == 0 and PROJECT_NUMBER_RE.fullmatch(
        num_res.stdout.decode("utf-8", "replace").strip()
    ):
        project_number = num_res.stdout.decode("utf-8", "replace").strip()
    else:
        err = num_res.stderr.decode("utf-8", "replace").strip()
        io.err(f"エラー: プロジェクト番号の取得に失敗しました: {err}")
        failed = True

    # 3. 対象箱＋SA の収集（クラウド一覧 ∪ ローカル設定。ローカル設定が壊れていても続行）
    secret_to_sa: dict[str, str] = {}
    try:
        cloud_secrets = _list_app_secrets(io, gcloud_bin, project, app, parse_secret_fn)
        for s_name in cloud_secrets:
            parsed = parse_secret_fn(s_name)
            sa_id = derive_sa_name(parsed.app, parsed.module, parsed.env, parsed.purpose)
            secret_to_sa[s_name] = f"{sa_id}@{project}.iam.gserviceaccount.com"
    except Exception as exc:
        io.err(f"エラー: クラウド上の箱一覧取得に失敗しました: {exc}")
        failed = True

    cfg_path = reader_config_file(config_root, app)
    try:
        if cfg_path.exists() or cfg_path.is_symlink():
            cfg = load_reader_config(
                cfg_path,
                expected_app=app,
                config_root=config_root,
                expected_signer=signer_path,
                parse_secret_fn=parse_secret_fn,
            )
            if cfg.project_id == project:
                for s_name, sa_email in cfg.secrets.items():
                    secret_to_sa.setdefault(s_name, sa_email)
                if not project_number:
                    project_number = cfg.project_number
    except Exception as exc:
        io.err(f"警告: ローカル設定を読み込めませんでしたが遮断を続行します（{exc}）。")

    principal = (
        f"principal://iam.googleapis.com/projects/{project_number}"
        f"/locations/global/workloadIdentityPools/{pool}/subject/{subject}"
        if project_number
        else ""
    )

    # 4. 全箱の secretAccessor と全 SA の workloadIdentityUser を剥奪
    for s_name, sa_email in sorted(secret_to_sa.items()):
        try:
            rm_secret = io.run_cmd(
                [
                    gcloud_bin,
                    "secrets",
                    "remove-iam-policy-binding",
                    s_name,
                    f"--member=serviceAccount:{sa_email}",
                    "--role=roles/secretmanager.secretAccessor",
                    "--all",
                    "--format=none",
                    f"--project={project}",
                ]
            )
            if rm_secret.returncode == 0:
                io.out(f"権限剥奪: {sa_email} <- {s_name} (secretAccessor)")
            elif _is_gcloud_not_found(rm_secret.stderr):
                io.err(f"注記: {s_name} に該当バインディングはありませんでした。")
            else:
                err = rm_secret.stderr.decode("utf-8", "replace").strip()
                io.err(f"エラー: {s_name} の権限剥奪に失敗しました: {err}")
                failed = True
        except Exception as exc:
            io.err(f"エラー: {s_name} の権限剥奪中に例外が発生しました: {exc}")
            failed = True

        if principal:
            try:
                rm_sa = io.run_cmd(
                    [
                        gcloud_bin,
                        "iam",
                        "service-accounts",
                        "remove-iam-policy-binding",
                        sa_email,
                        f"--member={principal}",
                        "--role=roles/iam.workloadIdentityUser",
                        "--all",
                        "--format=none",
                        f"--project={project}",
                    ]
                )
                if rm_sa.returncode == 0:
                    io.out(f"借用遮断: {sa_email} <- {principal} (workloadIdentityUser)")
                elif _is_gcloud_not_found(rm_sa.stderr):
                    io.err(f"注記: {sa_email} に該当バインディングはありませんでした。")
                else:
                    err = rm_sa.stderr.decode("utf-8", "replace").strip()
                    io.err(f"エラー: {sa_email} の借用遮断に失敗しました: {err}")
                    failed = True
            except Exception as exc:
                io.err(f"エラー: {sa_email} の借用遮断中に例外が発生しました: {exc}")
                failed = True

    io.out("注意: すでに発行済みの短命 SA トークンは最大 10 分間有効です。")
    io.out(
        "次の手順: 1) 監査ログで調査・原因除去 -> 2) gsec reader init --app "
        f"{app} --replace で新鍵作成 -> 3) gsec reader setup --app {app} --reenable で再開 "
        "-> 4) 漏洩対象シークレットを再発行・再起動確認 -> 5) gsec destroy-old"
    )
    io.out(REVOKE_REMINDER)
    return 1 if failed else 0


def cmd_reader_check(
    io: Any,
    *,
    app: str,
    project: str,
    gcloud_bin: str,
    parse_secret_fn: Callable[[str], Any],
    config_root: pathlib.Path,
    signer_path: pathlib.Path,
    now_utc: datetime.datetime | None = None,
) -> int:
    validate_app_name(app)
    validate_project_id(project)
    ng = 0

    def ok(msg: str) -> None:
        io.out(f"OK  {msg}")

    def bad(msg: str) -> None:
        nonlocal ng
        io.out(f"NG  {msg}")
        ng = 1

    pool = derive_pool_name(app)
    provider = derive_provider_name(app)
    subject = derive_subject(app)
    cfg: ReaderConfig | None = None

    # 1. ローカル権限と鍵の経過日数（異常があってもクラウド点検は続行）
    io.out("--- ローカル権限と鍵の経過日数")
    cfg_path = reader_config_file(config_root, app)
    try:
        verify_reader_dir_tree(config_root, app)
        ok(f"設定ディレクトリ階層は 0700・本人所有・非シンボリックリンク ({cfg_path.parent})")
    except GsecError as exc:
        bad(str(exc))

    try:
        cfg = load_reader_config(
            cfg_path,
            expected_app=app,
            config_root=config_root,
            expected_signer=signer_path,
            parse_secret_fn=parse_secret_fn,
        )
        ok(f"設定ファイルは 0600・本人所有・派生値一致 ({cfg_path})")
        if cfg.project_id != project:
            bad(f"指定プロジェクト '{project}' と設定の project_id '{cfg.project_id}' が不一致")
    except GsecError as exc:
        bad(f"設定ファイルの検証に失敗: {exc}")

    blob_path = pathlib.Path(cfg.blob) if cfg else reader_blob_file(config_root, app)
    local_kid: str | None = None
    try:
        verify_secure_file(blob_path, expected_mode=0o600, label="鍵の参照ファイル")
        ok(f"鍵の参照ファイルは 0600・本人所有 ({blob_path})")
    except GsecError as exc:
        bad(str(exc))

    effective_signer = pathlib.Path(cfg.signer) if cfg else signer_path
    try:
        verify_secure_dir(effective_signer.parent, label="se-signer フォルダ")
        verify_secure_file(effective_signer, expected_mode=0o700, label="se-signer")
        ok(f"se-signer は 0700・本人所有 ({effective_signer})")
        if blob_path.is_file():
            try:
                local_jwks = _parse_jwk_json(_run_se_signer(io, effective_signer, ["jwk", str(blob_path)]))
                local_kid = str(local_jwks["keys"][0]["kid"])
            except GsecError as exc:
                bad(f"ローカル鍵の公開鍵取得に失敗: {exc}")
    except GsecError as exc:
        bad(str(exc))

    now = now_utc or datetime.datetime.now(datetime.timezone.utc)
    created_dt: datetime.datetime | None = None
    if cfg and cfg.key_created_at:
        try:
            created_dt = datetime.datetime.strptime(
                cfg.key_created_at, "%Y-%m-%dT%H:%M:%SZ"
            ).replace(tzinfo=datetime.timezone.utc)
        except ValueError:
            bad(f"key_created_at の形式が不正です: {cfg.key_created_at}")
    elif blob_path.is_file():
        created_dt = datetime.datetime.fromtimestamp(
            blob_path.stat().st_mtime, tz=datetime.timezone.utc
        )
    if created_dt is not None:
        age_days = (now - created_dt).days
        if age_days > KEY_MAX_AGE_DAYS:
            bad(
                f"鍵の作成から {age_days} 日経過（上限 {KEY_MAX_AGE_DAYS} 日）。"
                f"gsec reader rotate --app {app} で入れ替えてください"
            )
        else:
            ok(f"鍵の経過日数は {age_days} 日（上限 {KEY_MAX_AGE_DAYS} 日以内）")

    # 2. 24 時間の監査ログ集計
    io.out("--- 24 時間の読み取り監査ログ（件数 / メソッド / 主体 / IP）")
    since = (now - datetime.timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
    log_raw = _run_checked_gcloud(
        io,
        gcloud_bin,
        project,
        [
            "logging",
            "read",
            f'timestamp>="{since}" AND (protoPayload.methodName:"AccessSecretVersion" OR protoPayload.methodName:"GenerateAccessToken")',
            "--freshness=1d",
            f"--limit={AUDIT_LOG_LIMIT}",
            "--format=json",
        ],
        error_prefix="監査ログの取得に失敗しました",
    )
    entries = json.loads(log_raw or "[]")
    if len(entries) >= AUDIT_LOG_LIMIT:
        bad(f"監査ログが取得上限（{AUDIT_LOG_LIMIT} 件）に達したため切り捨ての可能性があります")
    counts: dict[tuple[str, str, str], int] = {}
    for entry in entries:
        proto = entry.get("protoPayload") or {}
        method = str(proto.get("methodName", "-")).rsplit(".", 1)[-1]
        auth_info = proto.get("authenticationInfo") or {}
        principal_str = str(
            auth_info.get("principalEmail") or auth_info.get("principalSubject") or "-"
        )
        ip = str((proto.get("requestMetadata") or {}).get("callerIp") or "-")
        key = (method, principal_str, ip)
        counts[key] = counts.get(key, 0) + 1
    if not counts:
        io.out("(記録なし。監査ログが有効か確認してください)")
    else:
        for (method, principal_str, ip), cnt in sorted(counts.items()):
            io.out(f"{cnt}\t{method}\t{principal_str}\t{ip}")

    # 3. 権限と WIF の点検
    io.out("--- 権限と WIF プロバイダの形")
    project_number = cfg.project_number if cfg else _run_checked_gcloud(
        io,
        gcloud_bin,
        project,
        ["projects", "describe", project, "--format=value(projectNumber)"],
        error_prefix="プロジェクト番号の取得に失敗しました",
    ).strip()

    secret_to_sa: dict[str, str] = {}
    if cfg:
        secret_to_sa.update(cfg.secrets)
    else:
        for s_name in _list_app_secrets(io, gcloud_bin, project, app, parse_secret_fn):
            parsed = parse_secret_fn(s_name)
            sa_id = derive_sa_name(parsed.app, parsed.module, parsed.env, parsed.purpose)
            secret_to_sa[s_name] = f"{sa_id}@{project}.iam.gserviceaccount.com"

    sa_emails = set(secret_to_sa.values())
    pool_marker = f"workloadIdentityPools/{pool}/"
    principal = (
        f"principal://iam.googleapis.com/projects/{project_number}"
        f"/locations/global/workloadIdentityPools/{pool}/subject/{subject}"
    )

    def _matching_bindings(policy: Mapping[str, Any]) -> list[str]:
        matched: list[str] = []
        for binding in policy.get("bindings") or []:
            role = str(binding.get("role", ""))
            for member in binding.get("members") or []:
                m_str = str(member)
                if pool_marker in m_str or any(
                    m_str == f"serviceAccount:{e}" for e in sa_emails
                ):
                    matched.append(f"{role} {m_str}")
        return sorted(matched)

    proj_policy = json.loads(
        _run_checked_gcloud(
            io,
            gcloud_bin,
            project,
            ["projects", "get-iam-policy", project, "--format=json"],
            error_prefix="プロジェクト IAM ポリシーの取得に失敗しました",
        )
        or "{}"
    )
    proj_matches = _matching_bindings(proj_policy)
    if not proj_matches:
        ok("プロジェクト IAM に読み取り専用 SA とプールの主体が無い")
    else:
        bad(f"プロジェクト IAM に不要なバインディングがある: {', '.join(proj_matches)}")

    audit_configs = proj_policy.get("auditConfigs") or []
    for svc in AUDIT_SERVICES:
        for log_type in ("ADMIN_READ", "DATA_READ"):
            enabled = any(
                ac.get("service") == svc
                and any(lc.get("logType") == log_type for lc in (ac.get("auditLogConfigs") or []))
                for ac in audit_configs
            )
            if enabled:
                ok(f"{svc} の {log_type} 監査ログは有効")
            else:
                bad(f"{svc} の {log_type} 監査ログが無効（setup で有効化）")
        has_exempt = any(
            ac.get("service") in (svc, "allServices")
            and any((lc.get("exemptedMembers") or []) for lc in (ac.get("auditLogConfigs") or []))
            for ac in audit_configs
        )
        if has_exempt:
            bad(f"{svc} の監査ログに除外主体（exemptedMembers）がある")
        else:
            ok(f"{svc} の監査ログに除外主体が無い")

    # 箱の IAM は全バインディングを検査（他アプリ SA や別主体の混入を見逃さない）
    for s_name, sa_email in sorted(secret_to_sa.items()):
        sec_pol = json.loads(
            _run_checked_gcloud(
                io,
                gcloud_bin,
                project,
                ["secrets", "get-iam-policy", s_name, "--format=json"],
                error_prefix=f"箱 {s_name} の IAM ポリシー取得に失敗しました",
            )
            or "{}"
        )
        all_bindings = sorted(
            f"{b.get('role')} {m}"
            for b in (sec_pol.get("bindings") or [])
            for m in (b.get("members") or [])
        )
        expected = [f"roles/secretmanager.secretAccessor serviceAccount:{sa_email}"]
        if all_bindings == expected:
            ok(f"{s_name} の IAM は期待どおり（他主体なし）")
        else:
            bad(f"{s_name} の IAM が期待と異なる: {', '.join(all_bindings) or '(なし)'}")

    for sa_email in sorted(sa_emails):
        keys_out = _run_checked_gcloud(
            io,
            gcloud_bin,
            project,
            [
                "iam",
                "service-accounts",
                "keys",
                "list",
                f"--iam-account={sa_email}",
                "--managed-by=user",
                "--format=value(name)",
            ],
            error_prefix=f"SA {sa_email} の鍵一覧取得に失敗しました",
        )
        user_keys = [line for line in keys_out.splitlines() if line.strip()]
        if not user_keys:
            ok(f"{sa_email} のユーザー管理鍵は 0 本")
        else:
            bad(f"{sa_email} にユーザー管理鍵が {len(user_keys)} 本存在")

        sa_pol = json.loads(
            _run_checked_gcloud(
                io,
                gcloud_bin,
                project,
                ["iam", "service-accounts", "get-iam-policy", sa_email, "--format=json"],
                error_prefix=f"SA {sa_email} の IAM ポリシー取得に失敗しました",
            )
            or "{}"
        )
        sa_bindings = sorted(
            f"{b.get('role')} {m}"
            for b in (sa_pol.get("bindings") or [])
            for m in (b.get("members") or [])
        )
        expected_sa = [f"roles/iam.workloadIdentityUser {principal}"]
        if sa_bindings == expected_sa:
            ok(f"{sa_email} を借用できるのは対象プール主体のみ")
        else:
            bad(f"{sa_email} の IAM が期待と異なる: {', '.join(sa_bindings) or '(なし)'}")

    # プール内のプロバイダ数を確認（別プロバイダ追加によるなりすまし検知）
    prov_list = json.loads(
        _run_checked_gcloud(
            io,
            gcloud_bin,
            project,
            [
                "iam",
                "workload-identity-pools",
                "providers",
                "list",
                "--location=global",
                f"--workload-identity-pool={pool}",
                "--format=json",
            ],
            error_prefix="プロバイダ一覧の取得に失敗しました",
        )
        or "[]"
    )
    active_providers = [
        str(p.get("name", "")).rsplit("/", 1)[-1]
        for p in prov_list
        if p.get("state") != "DELETED"
    ]
    if active_providers == [provider]:
        ok(f"プール {pool} の有効プロバイダは {provider} の 1 件のみ")
    else:
        bad(f"プール {pool} に想定外のプロバイダ構成: {', '.join(active_providers) or '(なし)'}")

    prov_desc = json.loads(
        _run_checked_gcloud(
            io,
            gcloud_bin,
            project,
            [
                "iam",
                "workload-identity-pools",
                "providers",
                "describe",
                provider,
                "--location=global",
                f"--workload-identity-pool={pool}",
                "--format=json",
            ],
            error_prefix="プロバイダ情報の取得に失敗しました",
        )
        or "{}"
    )
    jwks_keys = json.loads(prov_desc.get("oidc", {}).get("jwksJson") or '{"keys":[]}').get("keys") or []
    if 1 <= len(jwks_keys) <= 2:
        ok(f"プロバイダの公開鍵は {len(jwks_keys)} 個")
    else:
        bad(f"プロバイダの公開鍵が {len(jwks_keys)} 個（1〜2 個のはず）")

    registered_kids = {k.get("kid") for k in jwks_keys if isinstance(k, dict)}
    if local_kid is not None:
        if local_kid in registered_kids:
            ok(f"ローカル鍵（kid={local_kid}）はプロバイダに登録済み")
        else:
            bad(f"ローカル鍵（kid={local_kid}）がプロバイダの JWKS に登録されていない")

    expected_cond = f"assertion.sub == '{subject}'"
    if prov_desc.get("attributeCondition") == expected_cond:
        ok(f"プロバイダ条件は {expected_cond} のみ")
    else:
        bad(f"プロバイダ条件が期待と異なる: {prov_desc.get('attributeCondition')}")

    actual_issuer = str(prov_desc.get("oidc", {}).get("issuerUri", ""))
    expected_issuer = cfg.issuer if cfg else derive_default_issuer(app)
    if actual_issuer == expected_issuer:
        ok(f"プロバイダ発行元は期待どおり ({actual_issuer})")
    else:
        bad(f"プロバイダ発行元が期待と異なる: {actual_issuer} (期待: {expected_issuer})")

    if prov_desc.get("disabled"):
        bad(f"プロバイダ {provider} が無効（停止中）")
    else:
        ok(f"プロバイダ {provider} は有効")
    io.out(f"    プロバイダ: {'無効（停止中）' if prov_desc.get('disabled') else '有効'} / 発行元: {actual_issuer or '-'}")
    io.out(REVOKE_REMINDER)
    return ng
