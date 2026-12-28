#!/usr/bin/env python3
"""サブエージェント・トップレベルスレッド起動前のモデル利用可否を一括判定する。

`t3 usage limits`（公式 CLI）と `~/.t3/userdata/statev2.sqlite`（読み取り専用）を参照し、
許可プロバイダ外・claudeAgent 定額枠外モデルの静的除外、クォータ窓残量、直近 60 分の
usage_limit 履歴を統合して PII を除いた 1 行 JSON を出力する。

使い方:
  python3 -I check_model_availability.py [--role <role>] [--min-remaining <num>] [--ignore-sqlite] \
    '<providerInstanceId>[/<driverKind>]:<modelId>' [...]

終了コード:
  0: 判定 JSON を stdout に 1 行出力
  2: 引数バリデーション失敗（外部 CLI・DB に触れず stderr に固定エラーコードのみ出力）
"""

from __future__ import annotations

import dataclasses
import datetime
import json
import math
import os
import pathlib
import re
import selectors
import sqlite3
import stat
import subprocess
import sys
import time
from typing import Any, Callable, Sequence

APPROVED_PROVIDERS = frozenset({"antigravity", "claudeagent"})
KNOWN_UNAPPROVED_PROVIDERS = frozenset({
    "codex",
    "cursor",
    "opencode",
    "githubcopilot",
    "fx",
    "kiro",
    "muse",
    "pi",
})
CLAUDE_AGENT_ALLOWED_MODELS = frozenset({
    "claude-opus-5-6",
    "claude-sonnet-5-6",
    "claude-sonnet-5-5",
    "claude-opus-5-5",
    "claude-haiku-5-5",
})

ROLE_DEFAULT_MIN_REMAINING: dict[str, float] = {
    "worker": 5.0,
    "reviewer": 5.0,
    "reviewerCritical": 5.0,
    "frontDesk": 0.0,
    "notice": 0.0,
    "orchestrator": 0.0,
}

MAX_CANDIDATES = 20
MAX_MIN_REMAINING = 50.0
CLI_TIMEOUT_SEC = 3.0
MAX_CLI_OUTPUT_BYTES = 262_144
SQLITE_TIMEOUT_SEC = 1.0
SQLITE_LOOKBACK_MINUTES = 60
SQLITE_NO_RESET_TTL_MINUTES = 15
WINDOW_PROPAGATION_RESET_TOLERANCE_SEC = 60.0
STALE_CACHE_THRESHOLD_SEC = 600

PROVIDER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")
CLAUDE_FAMILIES = ("opus", "sonnet", "haiku")
THIRD_PARTY_MODEL_PREFIXES = ("claude-", "gpt-", "o1-", "o3-", "o4-")

SQL_RECENT_USAGE_LIMITS = """
SELECT
  ti.updated_at,
  json_extract(ti.payload_json, '$.failure.resetAt') AS reset_at,
  r.provider,
  COALESCE(
    r.provider_instance_id,
    json_extract(r.payload_json, '$.modelSelection.instanceId'),
    r.provider
  ) AS instance_id,
  json_extract(r.payload_json, '$.modelSelection.model') AS model_id
FROM orchestration_v2_projection_turn_items ti
INNER JOIN orchestration_v2_projection_runs r ON r.run_id = ti.run_id
WHERE ti.type = 'error'
  AND ti.status = 'failed'
  AND (
    CASE WHEN json_valid(ti.payload_json) THEN
      json_extract(ti.payload_json, '$.failure.class') = 'usage_limit'
    ELSE 0 END
  )
  AND ti.updated_at >= ?
ORDER BY ti.updated_at DESC
"""

SQL_COMPLETED_RUNS_AFTER = """
SELECT
  r.provider,
  COALESCE(
    r.provider_instance_id,
    json_extract(r.payload_json, '$.modelSelection.instanceId'),
    r.provider
  ) AS instance_id,
  json_extract(r.payload_json, '$.modelSelection.model') AS model_id,
  json_extract(r.payload_json, '$.startedAt') AS started_at
FROM orchestration_v2_projection_runs r
WHERE r.status = 'completed'
  AND json_valid(r.payload_json)
  AND json_extract(r.payload_json, '$.startedAt') > ?
"""


class ArgError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclasses.dataclass(frozen=True)
class Candidate:
    provider_instance_id: str
    driver_kind: str | None
    model_id: str

    @property
    def model_leaf(self) -> str:
        return self.model_id.rsplit("/", 1)[-1].lower()


@dataclasses.dataclass(frozen=True)
class SqliteFailureEvent:
    failed_at: datetime.datetime
    reset_at: datetime.datetime | None
    provider: str
    instance_id: str
    model_leaf: str


@dataclasses.dataclass(frozen=True)
class SqliteLimitState:
    checked: bool
    second_query_executed: bool
    events: tuple[SqliteFailureEvent, ...]


def parse_iso_utc(value: Any) -> datetime.datetime | None:
    if not isinstance(value, str) or not value:
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(datetime.timezone.utc)


def format_iso_utc(dt: datetime.datetime) -> str:
    utc = dt.astimezone(datetime.timezone.utc)
    return utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc.microsecond // 1000:03d}Z"


def is_finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def parse_candidate(raw: str) -> Candidate:
    if ":" not in raw:
        raise ArgError("invalid_candidate_format")
    left, model_id = raw.split(":", 1)
    if not left or not model_id or ":" in model_id or ".." in model_id:
        raise ArgError("invalid_candidate_format")
    if "/" in left:
        parts = left.split("/")
        if len(parts) != 2:
            raise ArgError("invalid_candidate_format")
        provider_id, driver_kind = parts
        if not PROVIDER_RE.fullmatch(provider_id) or not PROVIDER_RE.fullmatch(driver_kind):
            raise ArgError("invalid_candidate_format")
    else:
        provider_id = left
        driver_kind = None
        if not PROVIDER_RE.fullmatch(provider_id):
            raise ArgError("invalid_candidate_format")
    if not MODEL_RE.fullmatch(model_id):
        raise ArgError("invalid_candidate_format")
    return Candidate(provider_instance_id=provider_id, driver_kind=driver_kind, model_id=model_id)


def parse_args(argv: Sequence[str]) -> tuple[str, float, bool, list[Candidate]]:
    role: str | None = None
    min_remaining_raw: str | None = None
    ignore_sqlite = False
    raw_candidates: list[str] = []

    i = 0
    positional_only = False
    while i < len(argv):
        token = argv[i]
        if positional_only:
            raw_candidates.append(token)
            i += 1
            continue
        if token == "--":
            positional_only = True
            i += 1
            continue
        if token == "--role":
            if role is not None or i + 1 >= len(argv):
                raise ArgError("invalid_arguments")
            role = argv[i + 1]
            i += 2
            continue
        if token.startswith("--role="):
            if role is not None:
                raise ArgError("invalid_arguments")
            role = token.split("=", 1)[1]
            i += 1
            continue
        if token == "--min-remaining":
            if min_remaining_raw is not None or i + 1 >= len(argv):
                raise ArgError("invalid_arguments")
            min_remaining_raw = argv[i + 1]
            i += 2
            continue
        if token.startswith("--min-remaining="):
            if min_remaining_raw is not None:
                raise ArgError("invalid_arguments")
            min_remaining_raw = token.split("=", 1)[1]
            i += 1
            continue
        if token == "--ignore-sqlite":
            if ignore_sqlite:
                raise ArgError("invalid_arguments")
            ignore_sqlite = True
            i += 1
            continue
        if token.startswith("-"):
            raise ArgError("invalid_arguments")
        raw_candidates.append(token)
        i += 1

    effective_role = "worker" if role is None else role
    if effective_role not in ROLE_DEFAULT_MIN_REMAINING:
        raise ArgError("invalid_role")

    role_default = ROLE_DEFAULT_MIN_REMAINING[effective_role]
    if min_remaining_raw is None:
        min_remaining = role_default
    else:
        try:
            min_remaining = float(min_remaining_raw)
        except ValueError:
            raise ArgError("invalid_min_remaining") from None
        if not math.isfinite(min_remaining) or min_remaining < 0.0 or min_remaining > MAX_MIN_REMAINING:
            raise ArgError("invalid_min_remaining")
        if min_remaining < role_default:
            raise ArgError("min_remaining_below_role_default")

    if not (1 <= len(raw_candidates) <= MAX_CANDIDATES):
        raise ArgError("invalid_candidate_count")

    candidates = [parse_candidate(item) for item in raw_candidates]
    return effective_role, min_remaining, ignore_sqlite, candidates


def default_t3_binary_candidates() -> list[pathlib.Path]:
    return [
        pathlib.Path.home() / ".local" / "bin" / "t3",
        pathlib.Path("/opt/homebrew/bin/t3"),
        pathlib.Path("/usr/local/bin/t3"),
    ]


def find_t3_binary(candidates: Sequence[pathlib.Path] | None = None) -> pathlib.Path | None:
    euid = os.geteuid()
    paths = default_t3_binary_candidates() if candidates is None else list(candidates)
    for path in paths:
        try:
            lst = path.lstat()
        except OSError:
            continue
        if stat.S_ISLNK(lst.st_mode) and lst.st_uid not in (0, euid):
            continue
        try:
            resolved = path.resolve(strict=True)
            st = resolved.stat()
        except (OSError, RuntimeError):
            continue
        if not stat.S_ISREG(st.st_mode):
            continue
        if st.st_uid not in (0, euid):
            continue
        if (st.st_mode & 0o022) != 0:
            continue
        if not os.access(resolved, os.X_OK):
            continue
        return resolved
    return None


def build_minimal_env() -> dict[str, str]:
    env: dict[str, str] = {
        "HOME": str(pathlib.Path.home()),
        "PATH": "/usr/bin:/bin",
        "LC_ALL": "C.UTF-8",
    }
    for key in ("USER", "LOGNAME"):
        val = os.environ.get(key)
        if val:
            env[key] = val
    return env


def fetch_usage_limits(
    t3_bin: pathlib.Path,
    timeout_sec: float = CLI_TIMEOUT_SEC,
    max_bytes: int = MAX_CLI_OUTPUT_BYTES,
) -> dict[str, Any] | None:
    try:
        proc = subprocess.Popen(
            [str(t3_bin), "usage", "limits"],
            shell=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=build_minimal_env(),
        )
    except OSError:
        return None

    chunks: list[bytes] = []
    total = 0
    deadline = time.monotonic() + timeout_sec
    exceeded = False
    timed_out = False

    assert proc.stdout is not None
    sel = selectors.DefaultSelector()
    try:
        sel.register(proc.stdout, selectors.EVENT_READ)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
                break
            events = sel.select(timeout=min(remaining, 0.1))
            if not events:
                if proc.poll() is not None:
                    break
                continue
            chunk = os.read(proc.stdout.fileno(), min(65536, max_bytes - total + 1))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > max_bytes:
                exceeded = True
                break
    except OSError:
        proc.kill()
        proc.wait()
        return None
    finally:
        sel.close()
        proc.stdout.close()

    if timed_out or exceeded:
        proc.kill()
        try:
            proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            pass
        return None

    try:
        rc = proc.wait(timeout=max(0.05, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            pass
        return None

    if rc != 0:
        return None

    try:
        payload = json.loads(b"".join(chunks).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    return payload


def validate_t3_root(t3_root: pathlib.Path) -> pathlib.Path | None:
    euid = os.geteuid()
    try:
        lst = t3_root.lstat()
        if stat.S_ISLNK(lst.st_mode) or not stat.S_ISDIR(lst.st_mode):
            return None
        resolved = t3_root.resolve(strict=True)
        st = resolved.stat()
    except (OSError, RuntimeError):
        return None
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != euid:
        return None
    return resolved


def validate_sqlite_path(t3_root: pathlib.Path) -> pathlib.Path | None:
    resolved_root = validate_t3_root(t3_root)
    if resolved_root is None:
        return None
    euid = os.geteuid()
    userdata_dir = resolved_root / "userdata"
    db_path = userdata_dir / "statev2.sqlite"
    try:
        u_lst = userdata_dir.lstat()
        if stat.S_ISLNK(u_lst.st_mode) or not stat.S_ISDIR(u_lst.st_mode) or u_lst.st_uid != euid:
            return None
        d_lst = db_path.lstat()
        if stat.S_ISLNK(d_lst.st_mode) or not stat.S_ISREG(d_lst.st_mode) or d_lst.st_uid != euid:
            return None
        resolved_db = db_path.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    if not resolved_db.is_relative_to(resolved_root):
        return None
    return resolved_db


def load_recent_sqlite_limits(
    db_path: pathlib.Path,
    now_utc: datetime.datetime,
    timeout_sec: float = SQLITE_TIMEOUT_SEC,
) -> SqliteLimitState | None:
    cutoff = format_iso_utc(now_utc - datetime.timedelta(minutes=SQLITE_LOOKBACK_MINUTES))
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=timeout_sec)
        conn.execute("PRAGMA query_only = ON;")
        deadline = time.monotonic() + timeout_sec
        conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 1000)

        raw_rows = conn.execute(SQL_RECENT_USAGE_LIMITS, (cutoff,)).fetchall()
        if not raw_rows:
            return SqliteLimitState(checked=True, second_query_executed=False, events=())

        active_events: list[SqliteFailureEvent] = []
        for updated_at_raw, reset_at_raw, provider_raw, instance_raw, model_raw in raw_rows:
            failed_at = parse_iso_utc(updated_at_raw)
            if failed_at is None:
                continue
            if not isinstance(model_raw, str) or not model_raw:
                continue
            provider_str = str(provider_raw).lower() if isinstance(provider_raw, str) and provider_raw else ""
            instance_str = str(instance_raw).lower() if isinstance(instance_raw, str) and instance_raw else provider_str
            if not provider_str and not instance_str:
                continue

            reset_at = parse_iso_utc(reset_at_raw)
            if reset_at is not None:
                if reset_at <= now_utc:
                    continue
                if failed_at + datetime.timedelta(minutes=SQLITE_LOOKBACK_MINUTES) <= now_utc:
                    continue
            else:
                if failed_at + datetime.timedelta(minutes=SQLITE_NO_RESET_TTL_MINUTES) <= now_utc:
                    continue

            model_leaf = model_raw.rsplit("/", 1)[-1].lower()
            active_events.append(
                SqliteFailureEvent(
                    failed_at=failed_at,
                    reset_at=reset_at,
                    provider=provider_str,
                    instance_id=instance_str,
                    model_leaf=model_leaf,
                )
            )

        if not active_events:
            return SqliteLimitState(checked=True, second_query_executed=False, events=())

        earliest_failed = min(ev.failed_at for ev in active_events)
        completed_rows = conn.execute(SQL_COMPLETED_RUNS_AFTER, (format_iso_utc(earliest_failed),)).fetchall()
        max_completed_started: dict[tuple[str, str], datetime.datetime] = {}
        for c_provider, c_instance, c_model, c_started_raw in completed_rows:
            started_at = parse_iso_utc(c_started_raw)
            if started_at is None or not isinstance(c_model, str) or not c_model:
                continue
            leaf = c_model.rsplit("/", 1)[-1].lower()
            inst_key = (
                c_instance.lower()
                if isinstance(c_instance, str) and c_instance
                else (c_provider.lower() if isinstance(c_provider, str) and c_provider else "")
            )
            if not inst_key:
                continue
            pair = (inst_key, leaf)
            prev = max_completed_started.get(pair)
            if prev is None or started_at > prev:
                max_completed_started[pair] = started_at

        unresolved: list[SqliteFailureEvent] = []
        for ev in active_events:
            lookup_key = ev.instance_id or ev.provider
            started = max_completed_started.get((lookup_key, ev.model_leaf)) if lookup_key else None
            if started is None or started <= ev.failed_at:
                unresolved.append(ev)

        return SqliteLimitState(checked=True, second_query_executed=True, events=tuple(unresolved))
    except sqlite3.Error:
        return None
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass


def window_group_for(provider_key: str, model_leaf: str) -> tuple[str, str] | None:
    if provider_key == "claudeagent":
        if model_leaf in CLAUDE_AGENT_ALLOWED_MODELS:
            return ("claudeagent", "shared")
        return None
    if provider_key == "antigravity":
        if model_leaf.startswith("gemini-"):
            return ("antigravity", "gemini")
        if model_leaf.startswith(THIRD_PARTY_MODEL_PREFIXES):
            return ("antigravity", "3p")
    return None


def match_accounts(candidate: Candidate, accounts: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    suffix_exact = f":{candidate.provider_instance_id}"
    exact_matches = [
        acc for acc in accounts
        if isinstance(acc, dict) and isinstance(acc.get("id"), str) and acc["id"].endswith(suffix_exact)
    ]
    if exact_matches:
        return exact_matches

    suffix_lower = suffix_exact.lower()
    ci_id_matches = [
        acc for acc in accounts
        if isinstance(acc, dict) and isinstance(acc.get("id"), str) and acc["id"].lower().endswith(suffix_lower)
    ]
    if ci_id_matches:
        return ci_id_matches

    driver_target = (candidate.driver_kind or candidate.provider_instance_id).lower()
    return [
        acc for acc in accounts
        if isinstance(acc, dict) and isinstance(acc.get("driver"), str) and acc["driver"].lower() == driver_target
    ]


def evaluate_account_quota(
    account: dict[str, Any],
    is_claude_agent: bool,
    model_leaf: str,
    min_remaining: float,
    now_utc: datetime.datetime,
) -> tuple[
    bool, str | None, float | None, datetime.datetime | None, datetime.datetime | None, list[str], bool, float | None
]:
    """単一アカウントに対するクォータ窓評価。

    戻り値: (blocked, reason, min_rem, earliest_reset, checked_at, warnings, evaluated_any_window, weekly_rem)
    """
    warnings: list[str] = []
    limits = account.get("limits")
    if not isinstance(limits, dict):
        return False, None, None, None, None, warnings, False, None

    checked_at = parse_iso_utc(limits.get("checkedAt"))
    if checked_at is not None:
        age_sec = (now_utc - checked_at).total_seconds()
        if age_sec > STALE_CACHE_THRESHOLD_SEC:
            warnings.append("stale_quota_cache")

    windows_raw = limits.get("windows")
    if not isinstance(windows_raw, list):
        return False, None, None, None, checked_at, warnings, False, None

    selected_windows: list[dict[str, Any]] = []
    unknown_antigravity_model = False

    if is_claude_agent:
        for w in windows_raw:
            if not isinstance(w, dict):
                continue
            wid = str(w.get("id", "")).lower()
            wkind = str(w.get("kind", "")).lower()
            wlabel = str(w.get("label", "")).lower()
            if wid == "monthly_spend":
                if "extra_usage_enabled" not in warnings:
                    warnings.append("extra_usage_enabled")
                continue
            if wid in ("five_hour", "seven_day"):
                selected_windows.append(w)
                continue
            if wkind == "weekly":
                matched_family = next(
                    (fam for fam in CLAUDE_FAMILIES if fam in wid or fam in wlabel),
                    None,
                )
                if matched_family is not None:
                    if matched_family in model_leaf:
                        selected_windows.append(w)
                    continue
            if "unmapped_quota_window" not in warnings:
                warnings.append("unmapped_quota_window")
    else:
        if model_leaf.startswith("gemini-"):
            for w in windows_raw:
                if isinstance(w, dict) and str(w.get("id", "")).lower().startswith("gemini-"):
                    selected_windows.append(w)
        elif model_leaf.startswith(THIRD_PARTY_MODEL_PREFIXES):
            for w in windows_raw:
                if isinstance(w, dict) and str(w.get("id", "")).lower().startswith("3p-"):
                    selected_windows.append(w)
        else:
            unknown_antigravity_model = True
            for w in windows_raw:
                if isinstance(w, dict):
                    wid = str(w.get("id", "")).lower()
                    if wid.startswith("gemini-") or wid.startswith("3p-"):
                        selected_windows.append(w)

    evaluated_count = 0
    blocked_count = 0
    exhausted = False
    below = False
    min_rem: float | None = None
    weekly_rem: float | None = None
    latest_exact_reset: datetime.datetime | None = None
    latest_upper_bound: datetime.datetime | None = None
    has_unbounded_missing_reset = False

    for w in selected_windows:
        resets_at = parse_iso_utc(w.get("resetsAt"))
        is_weekly = str(w.get("kind", "")).lower() == "weekly" or str(w.get("id", "")).lower() == "seven_day"
        duration_mins = w.get("windowDurationMins")
        has_duration = is_finite_number(duration_mins) and float(duration_mins) > 0.0

        if resets_at is None and not has_duration:
            if "unknown_window_no_reset_info" not in warnings:
                warnings.append("unknown_window_no_reset_info")
            continue

        if resets_at is not None and resets_at <= now_utc:
            if is_weekly:
                weekly_rem = 100.0 if weekly_rem is None else weekly_rem
            continue
        upper_bound: datetime.datetime | None = None
        if resets_at is None and has_duration and checked_at is not None:
            upper_bound = checked_at + datetime.timedelta(minutes=float(duration_mins))
            if upper_bound <= now_utc:
                if is_weekly:
                    weekly_rem = 100.0 if weekly_rem is None else weekly_rem
                continue

        used = w.get("usedPercent")
        rem_raw = w.get("remainingPercent")
        if is_finite_number(used):
            rem = max(0.0, 100.0 - float(used))
        elif is_finite_number(rem_raw):
            rem = max(0.0, float(rem_raw))
        else:
            continue

        evaluated_count += 1
        if min_rem is None or rem < min_rem:
            min_rem = rem
        if is_weekly:
            weekly_rem = rem if weekly_rem is None else min(weekly_rem, rem)

        if rem <= 0.0 or rem <= min_remaining:
            blocked_count += 1
            if rem <= 0.0:
                exhausted = True
            else:
                below = True
            if resets_at is not None:
                if latest_exact_reset is None or resets_at > latest_exact_reset:
                    latest_exact_reset = resets_at
            elif upper_bound is not None:
                if latest_upper_bound is None or upper_bound > latest_upper_bound:
                    latest_upper_bound = upper_bound
            else:
                has_unbounded_missing_reset = True

    if has_unbounded_missing_reset or latest_exact_reset is None:
        effective_account_reset = None
    elif latest_upper_bound is not None and latest_exact_reset < latest_upper_bound:
        effective_account_reset = None
    else:
        effective_account_reset = latest_exact_reset

    if unknown_antigravity_model:
        if evaluated_count > 0 and blocked_count == evaluated_count:
            reason = "quota_exhausted" if exhausted else "below_threshold"
            return True, reason, min_rem, effective_account_reset, checked_at, warnings, True, weekly_rem
        return False, "unknown_model_window_mapping_fail_open", min_rem, None, checked_at, warnings, False, weekly_rem

    if exhausted:
        return True, "quota_exhausted", min_rem, effective_account_reset, checked_at, warnings, evaluated_count > 0, weekly_rem
    if below:
        return True, "below_threshold", min_rem, effective_account_reset, checked_at, warnings, evaluated_count > 0, weekly_rem
    return False, None, min_rem, None, checked_at, warnings, evaluated_count > 0, weekly_rem


def compute_window_propagations(
    events: Sequence[SqliteFailureEvent],
) -> dict[tuple[str, str], tuple[datetime.datetime, datetime.datetime]]:
    """同窓 2 モデル以上が同一 resetAt (±60 秒) で失敗した窓グループを返す。

    戻り値: {window_group: (latest_failed_at, earliest_reset_at)}
    """
    grouped: dict[tuple[str, str], list[SqliteFailureEvent]] = {}
    for ev in events:
        if ev.reset_at is None:
            continue
        provider_key = "claudeagent" if (ev.provider == "claudeagent" or ev.instance_id == "claudeagent") else (
            "antigravity" if (ev.provider == "antigravity" or ev.instance_id == "antigravity") else ""
        )
        if not provider_key:
            continue
        wg = window_group_for(provider_key, ev.model_leaf)
        if wg is None:
            continue
        grouped.setdefault(wg, []).append(ev)

    propagated: dict[tuple[str, str], tuple[datetime.datetime, datetime.datetime]] = {}
    for wg, evs in grouped.items():
        matched_events: list[SqliteFailureEvent] = []
        for idx, e1 in enumerate(evs):
            assert e1.reset_at is not None
            for e2 in evs[idx + 1 :]:
                assert e2.reset_at is not None
                if e1.model_leaf == e2.model_leaf:
                    continue
                diff = abs((e1.reset_at - e2.reset_at).total_seconds())
                if diff <= WINDOW_PROPAGATION_RESET_TOLERANCE_SEC:
                    matched_events.append(e1)
                    matched_events.append(e2)
        if matched_events:
            latest_failed = max(ev.failed_at for ev in matched_events)
            earliest_reset = min(ev.reset_at for ev in matched_events if ev.reset_at is not None)
            propagated[wg] = (latest_failed, earliest_reset)
    return propagated


def merge_warnings(*lists: Sequence[str]) -> list[str]:
    out: list[str] = []
    for lst in lists:
        for item in lst:
            if item not in out:
                out.append(item)
    return out


def evaluate_candidates(
    candidates: Sequence[Candidate],
    role: str,
    min_remaining: float,
    usage_data: dict[str, Any] | None,
    sqlite_state: SqliteLimitState | None,
    ignore_sqlite: bool,
    now_utc: datetime.datetime,
) -> dict[str, Any]:
    cli_fail_open = usage_data is None
    accounts_raw = usage_data.get("accounts") if isinstance(usage_data, dict) else None
    accounts: list[dict[str, Any]] = accounts_raw if isinstance(accounts_raw, list) else []

    sqlite_checked = (not ignore_sqlite) and (sqlite_state is not None and sqlite_state.checked)
    sqlite_unavailable = (not ignore_sqlite) and (sqlite_state is None)
    sqlite_events = sqlite_state.events if (sqlite_checked and sqlite_state is not None) else ()
    window_propagations = compute_window_propagations(sqlite_events) if sqlite_events else {}

    results: list[dict[str, Any]] = []
    for cand in candidates:
        matched_accounts = match_accounts(cand, accounts) if not cli_fail_open else []
        provider_lower = cand.provider_instance_id.lower()
        driver_lower = cand.driver_kind.lower() if cand.driver_kind else None
        matched_drivers = {
            str(acc.get("driver", "")).lower()
            for acc in matched_accounts
            if isinstance(acc.get("driver"), str) and acc.get("driver")
        }

        identity_tokens = {provider_lower} | ({driver_lower} if driver_lower else set()) | matched_drivers
        provider_explicitly_unapproved = provider_lower in KNOWN_UNAPPROVED_PROVIDERS
        driver_explicitly_unapproved = driver_lower is not None and driver_lower not in APPROVED_PROVIDERS
        account_drivers_unapproved = bool(matched_drivers) and not (matched_drivers & APPROVED_PROVIDERS)
        no_approved_identity = not (identity_tokens & APPROVED_PROVIDERS)

        if (
            provider_explicitly_unapproved
            or driver_explicitly_unapproved
            or account_drivers_unapproved
            or no_approved_identity
        ):
            results.append({
                "provider": cand.provider_instance_id,
                "model": cand.model_id,
                "available": False,
                "blockedBy": "plan_exclusion",
                "reason": "unapproved_provider",
                "minRemainingPercent": None,
                "weeklyRemainingPercent": None,
                "resetsAt": None,
                "warnings": [],
            })
            continue

        is_claude_agent = (
            provider_lower == "claudeagent"
            or driver_lower == "claudeagent"
            or "claudeagent" in matched_drivers
        )
        if is_claude_agent and cand.model_leaf not in CLAUDE_AGENT_ALLOWED_MODELS:
            results.append({
                "provider": cand.provider_instance_id,
                "model": cand.model_id,
                "available": False,
                "blockedBy": "plan_exclusion",
                "reason": "metered_model_not_in_plan",
                "minRemainingPercent": None,
                "weeklyRemainingPercent": None,
                "resetsAt": None,
                "warnings": [],
            })
            continue

        provider_key = "claudeagent" if is_claude_agent else "antigravity"
        warnings: list[str] = []
        if sqlite_unavailable:
            warnings.append("sqlite_unavailable_fail_open")

        quota_blocked = False
        quota_reason: str | None = None
        quota_min_rem: float | None = None
        weekly_rem: float | None = None
        quota_reset: datetime.datetime | None = None
        quota_checked_at: datetime.datetime | None = None
        quota_confirmed_remaining = False

        if cli_fail_open:
            quota_reason = "cli_unavailable_fail_open"
        elif not matched_accounts:
            quota_reason = "no_quota_account_fail_open"
        else:
            account_evals = [
                evaluate_account_quota(acc, is_claude_agent, cand.model_leaf, min_remaining, now_utc)
                for acc in matched_accounts
            ]
            for ev_item in account_evals:
                warnings = merge_warnings(warnings, ev_item[5])
            weekly_rem = max((item[7] for item in account_evals if item[7] is not None), default=None)

            if len(account_evals) == 1:
                blocked, q_reason, q_min, q_reset, q_checked, _, eval_any, _ = account_evals[0]
                quota_blocked = blocked
                quota_reason = q_reason
                quota_min_rem = q_min
                quota_reset = q_reset
                quota_checked_at = q_checked
                quota_confirmed_remaining = (not blocked) and eval_any
            else:
                if all(item[0] for item in account_evals):
                    quota_blocked = True
                    quota_reason = (
                        "quota_exhausted"
                        if any(item[1] == "quota_exhausted" for item in account_evals)
                        else "below_threshold"
                    )
                    rems = [item[2] for item in account_evals if item[2] is not None]
                    quota_min_rem = max(rems) if rems else None
                    resets = [item[3] for item in account_evals if item[3] is not None]
                    quota_reset = min(resets) if resets else None
                else:
                    quota_blocked = False
                    quota_reason = "ambiguous_multi_account_fail_open"
                    rems = [item[2] for item in account_evals if item[2] is not None]
                    quota_min_rem = max(rems) if rems else None
                    checked_list = [item[4] for item in account_evals if item[4] is not None]
                    quota_checked_at = max(checked_list) if checked_list else None
                    quota_confirmed_remaining = any((not item[0]) and item[6] for item in account_evals)

        sqlite_blocked = False
        sqlite_reason: str | None = None
        sqlite_reset: datetime.datetime | None = None

        if sqlite_checked and sqlite_events:
            direct_events = [
                ev for ev in sqlite_events
                if ev.model_leaf == cand.model_leaf
                and (
                    (ev.instance_id and ev.instance_id == provider_lower)
                    or (not ev.instance_id and ev.provider == provider_key)
                )
            ]
            if direct_events:
                sqlite_blocked = True
                sqlite_reason = "recent_model_usage_limit"
                if any(ev.reset_at is None for ev in direct_events):
                    sqlite_reset = None
                else:
                    sqlite_reset = max(ev.reset_at for ev in direct_events if ev.reset_at is not None)
            else:
                wg = window_group_for(provider_key, cand.model_leaf)
                if wg is not None and wg in window_propagations:
                    latest_failed, prop_reset = window_propagations[wg]
                    cache_refreshed_with_remaining = (
                        quota_confirmed_remaining
                        and quota_checked_at is not None
                        and quota_checked_at > latest_failed
                    )
                    if not cache_refreshed_with_remaining:
                        sqlite_blocked = True
                        sqlite_reason = "recent_window_usage_limit"
                        sqlite_reset = prop_reset

        if quota_blocked and sqlite_blocked:
            available = False
            blocked_by: str | None = "both"
            reason = quota_reason or "quota_exhausted"
            effective_reset_dt = (
                max(quota_reset, sqlite_reset)
                if (quota_reset is not None and sqlite_reset is not None)
                else None
            )
        elif quota_blocked:
            available = False
            blocked_by = "quota_window"
            reason = quota_reason or "quota_exhausted"
            effective_reset_dt = quota_reset
        elif sqlite_blocked:
            available = False
            blocked_by = "sqlite_recent_limit"
            reason = sqlite_reason or "recent_model_usage_limit"
            effective_reset_dt = sqlite_reset
        else:
            available = True
            blocked_by = None
            reason = quota_reason or "ok"
            effective_reset_dt = None

        effective_reset = format_iso_utc(effective_reset_dt) if effective_reset_dt is not None else None
        rounded_rem = round(quota_min_rem, 2) if quota_min_rem is not None else None

        results.append({
            "provider": cand.provider_instance_id,
            "model": cand.model_id,
            "available": available,
            "blockedBy": blocked_by,
            "reason": reason,
            "minRemainingPercent": rounded_rem,
            "weeklyRemainingPercent": round(weekly_rem, 2) if weekly_rem is not None else None,
            "resetsAt": effective_reset,
            "warnings": warnings,
        })

    selected_item = next((r for r in results if r["available"]), None)
    if selected_item is not None:
        selected: dict[str, str] | None = {
            "provider": selected_item["provider"],
            "model": selected_item["model"],
            "reason": selected_item["reason"],
        }
        all_blocked_only_by_sqlite = False
        sqlite_rescue_candidate: dict[str, str] | None = None
    else:
        selected = None
        rescue_item = next((r for r in results if r["blockedBy"] == "sqlite_recent_limit"), None)
        if rescue_item is not None:
            all_blocked_only_by_sqlite = True
            sqlite_rescue_candidate = {
                "provider": rescue_item["provider"],
                "model": rescue_item["model"],
                "reason": rescue_item["reason"],
            }
        else:
            all_blocked_only_by_sqlite = False
            sqlite_rescue_candidate = None

    return {
        "checkedAt": format_iso_utc(now_utc),
        "role": role,
        "minRemainingThreshold": min_remaining,
        "failOpen": cli_fail_open,
        "sqliteChecked": sqlite_checked,
        "selected": selected,
        "allBlockedOnlyBySqlite": all_blocked_only_by_sqlite,
        "sqliteRescueCandidate": sqlite_rescue_candidate,
        "results": results,
    }


def run_check(
    argv: Sequence[str],
    *,
    t3_root: pathlib.Path | None = None,
    t3_bin_candidates: Sequence[pathlib.Path] | None = None,
    usage_fetcher: Callable[[pathlib.Path], dict[str, Any] | None] | None = None,
    now_utc: datetime.datetime | None = None,
) -> tuple[int, str, str]:
    try:
        role, min_remaining, ignore_sqlite, candidates = parse_args(argv)
    except ArgError as err:
        return 2, "", err.code + "\n"

    current_time = now_utc or datetime.datetime.now(datetime.timezone.utc)
    t3_bin = find_t3_binary(t3_bin_candidates)
    usage_data: dict[str, Any] | None = None
    if t3_bin is not None:
        fetcher = fetch_usage_limits if usage_fetcher is None else usage_fetcher
        usage_data = fetcher(t3_bin)

    sqlite_state: SqliteLimitState | None = None
    if not ignore_sqlite:
        root = (pathlib.Path.home() / ".t3") if t3_root is None else t3_root
        db_path = validate_sqlite_path(root)
        if db_path is not None:
            sqlite_state = load_recent_sqlite_limits(db_path, current_time)

    report = evaluate_candidates(
        candidates=candidates,
        role=role,
        min_remaining=min_remaining,
        usage_data=usage_data,
        sqlite_state=sqlite_state,
        ignore_sqlite=ignore_sqlite,
        now_utc=current_time,
    )
    return 0, json.dumps(report, ensure_ascii=False, separators=(",", ":")) + "\n", ""


def main(argv: Sequence[str]) -> int:
    rc, out, err = run_check(argv)
    if out:
        sys.stdout.write(out)
    if err:
        sys.stderr.write(err)
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
