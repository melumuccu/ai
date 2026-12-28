#!/usr/bin/env python3
"""check_model_availability.py の単体テスト。"""

from __future__ import annotations

import datetime
import json
import os
import pathlib
import sqlite3
import stat
import sys
import tempfile
import unittest

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import check_model_availability as mod


NOW = datetime.datetime(2026, 12, 27, 10, 0, 0, tzinfo=datetime.timezone.utc)


def iso(delta_minutes: float = 0.0, delta_seconds: float = 0.0) -> str:
    return mod.format_iso_utc(NOW + datetime.timedelta(minutes=delta_minutes, seconds=delta_seconds))


def make_usage(
    *,
    antigravity_windows: list[dict] | None = None,
    claude_windows: list[dict] | None = None,
    checked_delta_min: float = -2.0,
    extra_accounts: list[dict] | None = None,
) -> dict:
    checked = iso(checked_delta_min)
    accounts: list[dict] = []
    if antigravity_windows is not None:
        accounts.append({
            "id": "secret-acct-ag-999:antigravity",
            "driver": "antigravity",
            "displayName": "Private User AG",
            "email": "private-ag@example.test",
            "plan": "Google AI Ultra",
            "limits": {"checkedAt": checked, "windows": antigravity_windows},
        })
    if claude_windows is not None:
        accounts.append({
            "id": "secret-acct-cl-888:claudeAgent",
            "driver": "claudeAgent",
            "displayName": "Private User CL",
            "email": "private-cl@example.test",
            "plan": "Claude Pro",
            "limits": {"checkedAt": checked, "windows": claude_windows},
        })
    if extra_accounts:
        accounts.extend(extra_accounts)
    return {"readAt": iso(0), "cached": True, "accounts": accounts}


def create_test_db(root: pathlib.Path) -> pathlib.Path:
    userdata = root / "userdata"
    userdata.mkdir(parents=True, exist_ok=True)
    db_path = userdata / "statev2.sqlite"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE orchestration_v2_projection_runs (
          run_id TEXT PRIMARY KEY,
          thread_id TEXT NOT NULL,
          ordinal INTEGER NOT NULL,
          provider TEXT NOT NULL,
          provider_thread_id TEXT,
          status TEXT NOT NULL,
          requested_at TEXT NOT NULL,
          completed_at TEXT,
          payload_json TEXT NOT NULL,
          provider_instance_id TEXT,
          model_anchor INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE orchestration_v2_projection_turn_items (
          turn_item_id TEXT PRIMARY KEY,
          thread_id TEXT NOT NULL,
          run_id TEXT,
          node_id TEXT,
          provider_thread_id TEXT,
          provider_turn_id TEXT,
          parent_item_id TEXT,
          ordinal INTEGER NOT NULL,
          type TEXT NOT NULL,
          status TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          payload_json TEXT NOT NULL,
          inline_work_output INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX orchestration_v2_projection_turn_items_usage_limit_idx
          ON orchestration_v2_projection_turn_items(thread_id)
          WHERE type = 'error' AND status = 'failed'
            AND CASE WHEN json_valid(payload_json) THEN
              json_extract(payload_json, '$.failure.class') = 'usage_limit'
            ELSE 0 END;
        CREATE INDEX orchestration_v2_projection_runs_started_idx
          ON orchestration_v2_projection_runs(thread_id, json_extract(payload_json, '$.startedAt'), ordinal)
          WHERE status = 'completed' AND json_valid(payload_json);
        """
    )
    conn.commit()
    conn.close()
    return db_path


def insert_usage_limit_failure(
    db_path: pathlib.Path,
    *,
    run_id: str,
    thread_id: str,
    provider: str,
    instance_id: str,
    model: str,
    failed_at: str,
    reset_at: str | None,
    message: str = "secret-msg-token@example.test",
) -> None:
    conn = sqlite3.connect(str(db_path))
    run_payload = json.dumps({
        "startedAt": failed_at,
        "modelSelection": {"instanceId": instance_id, "model": model},
    })
    failure: dict = {"class": "usage_limit", "code": "RESOURCE_EXHAUSTED", "message": message}
    if reset_at is not None:
        failure["resetAt"] = reset_at
    ti_payload = json.dumps({"failure": failure})
    conn.execute(
        """
        INSERT INTO orchestration_v2_projection_runs
          (run_id, thread_id, ordinal, provider, status, requested_at, completed_at, payload_json, provider_instance_id)
        VALUES (?, ?, 1, ?, 'failed', ?, ?, ?, ?)
        """,
        (run_id, thread_id, provider, failed_at, failed_at, run_payload, instance_id),
    )
    conn.execute(
        """
        INSERT INTO orchestration_v2_projection_turn_items
          (turn_item_id, thread_id, run_id, ordinal, type, status, updated_at, payload_json)
        VALUES (?, ?, ?, 1, 'error', 'failed', ?, ?)
        """,
        (f"ti-{run_id}", thread_id, run_id, failed_at, ti_payload),
    )
    conn.commit()
    conn.close()


def insert_completed_run(
    db_path: pathlib.Path,
    *,
    run_id: str,
    thread_id: str,
    provider: str,
    instance_id: str,
    model: str,
    started_at: str,
    completed_at: str,
) -> None:
    conn = sqlite3.connect(str(db_path))
    run_payload = json.dumps({
        "startedAt": started_at,
        "modelSelection": {"instanceId": instance_id, "model": model},
    })
    conn.execute(
        """
        INSERT INTO orchestration_v2_projection_runs
          (run_id, thread_id, ordinal, provider, status, requested_at, completed_at, payload_json, provider_instance_id)
        VALUES (?, ?, 2, ?, 'completed', ?, ?, ?, ?)
        """,
        (run_id, thread_id, provider, started_at, completed_at, run_payload, instance_id),
    )
    conn.commit()
    conn.close()


class TestModelAvailability(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = pathlib.Path(self._tmp.name).resolve()
        self.fake_bin = self.tmp_path / "t3"
        self.fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        self.fake_bin.chmod(0o755)
        self.t3_root = self.tmp_path / "t3_root"
        self.t3_root.mkdir()
        self.db_path = create_test_db(self.t3_root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, argv: list[str], usage: dict | None, ignore_db: bool = False) -> tuple[int, dict | None, str]:
        root = (self.tmp_path / "missing_root") if ignore_db else self.t3_root
        rc, out, err = mod.run_check(
            argv,
            t3_root=root,
            t3_bin_candidates=[self.fake_bin],
            usage_fetcher=lambda _p: usage,
            now_utc=NOW,
        )
        return rc, (json.loads(out) if out else None), err

    # 1. 未承認プロバイダ静的除外
    def test_unapproved_provider_excluded_normal_and_fail_open(self) -> None:
        usage = make_usage(
            antigravity_windows=[{"id": "gemini-5h", "usedPercent": 10, "resetsAt": iso(120)}],
            extra_accounts=[{
                "id": "acct-codex:codex",
                "driver": "codex",
                "limits": {"checkedAt": iso(-1), "windows": [{"id": "five_hour", "usedPercent": 0, "resetsAt": iso(120)}]},
            }],
        )
        for u in (usage, None):
            rc, data, _ = self._run(
                ["codex:gpt-6-luna", "myinst/codex:gpt-6-luna", "codex/antigravity:claude-opus-5-5"],
                u,
            )
            self.assertEqual(rc, 0)
            assert data is not None
            self.assertEqual(data["failOpen"], u is None)
            self.assertIsNone(data["selected"])
            self.assertEqual(data["results"][0]["blockedBy"], "plan_exclusion")
            self.assertEqual(data["results"][0]["reason"], "unapproved_provider")
            self.assertEqual(data["results"][1]["blockedBy"], "plan_exclusion")
            self.assertEqual(data["results"][1]["reason"], "unapproved_provider")
            self.assertEqual(data["results"][2]["blockedBy"], "plan_exclusion")
            self.assertEqual(data["results"][2]["reason"], "unapproved_provider")

    # 2. claudeAgent 許可 5 種外モデル静的除外と誤指定防御
    def test_claude_agent_plan_exclusion_and_misconfiguration_defense(self) -> None:
        usage = make_usage(
            antigravity_windows=[{"id": "3p-weekly", "usedPercent": 10, "resetsAt": iso(120)}],
            claude_windows=[{"id": "five_hour", "usedPercent": 10, "resetsAt": iso(120)}],
            extra_accounts=[{
                "id": "acct-custom:custom-claude",
                "driver": "claudeAgent",
                "limits": {"checkedAt": iso(-1), "windows": [{"id": "five_hour", "usedPercent": 5, "resetsAt": iso(120)}]},
            }],
        )
        blocked_candidates = [
            "claudeAgent:claude-fable-5-2",
            "claudeAgent:claude-opus-4-6",
            "claudeAgent/antigravity:claude-fable-5-2",
            "custom-claude:claude-fable-5-2",
        ]
        # 通常時: 全 4 件が plan_exclusion / metered_model_not_in_plan
        rc, data, _ = self._run(blocked_candidates, usage)
        self.assertEqual(rc, 0)
        assert data is not None
        self.assertIsNone(data["selected"])
        for res in data["results"]:
            self.assertFalse(res["available"])
            self.assertEqual(res["blockedBy"], "plan_exclusion")
            self.assertEqual(res["reason"], "metered_model_not_in_plan")

        # failOpen 時: provider/driver が claudeAgent の 3 件は維持、不明インスタンスは unapproved_provider
        rc, data_fo, _ = self._run(blocked_candidates, None)
        self.assertEqual(rc, 0)
        assert data_fo is not None
        self.assertTrue(data_fo["failOpen"])
        for idx in (0, 1, 2):
            self.assertFalse(data_fo["results"][idx]["available"])
            self.assertEqual(data_fo["results"][idx]["blockedBy"], "plan_exclusion")
            self.assertEqual(data_fo["results"][idx]["reason"], "metered_model_not_in_plan")
        self.assertEqual(data_fo["results"][3]["blockedBy"], "plan_exclusion")
        self.assertEqual(data_fo["results"][3]["reason"], "unapproved_provider")

        # 許可 5 種はすべて通過
        allowed = [f"claudeAgent:{m}" for m in sorted(mod.CLAUDE_AGENT_ALLOWED_MODELS)]
        rc, data_ok, _ = self._run(allowed, usage)
        self.assertEqual(rc, 0)
        assert data_ok is not None
        self.assertTrue(all(r["available"] for r in data_ok["results"]))

    # 3. 2B 閾値分離と引き下げ拒否
    def test_role_thresholds_and_lower_min_remaining_rejected(self) -> None:
        usage_50 = make_usage(antigravity_windows=[{"id": "gemini-5h", "usedPercent": 95.0, "resetsAt": iso(60)}])
        usage_51 = make_usage(antigravity_windows=[{"id": "gemini-5h", "usedPercent": 94.9, "resetsAt": iso(60)}])
        usage_10 = make_usage(antigravity_windows=[{"id": "gemini-5h", "usedPercent": 99.0, "resetsAt": iso(60)}])
        usage_00 = make_usage(antigravity_windows=[{"id": "gemini-5h", "usedPercent": 100.0, "resetsAt": iso(60)}])

        for role in ("worker", "reviewer", "reviewerCritical"):
            rc, d50, _ = self._run(["--role", role, "antigravity:gemini-4-neon"], usage_50)
            self.assertEqual(rc, 0)
            assert d50 is not None
            self.assertFalse(d50["results"][0]["available"])
            self.assertEqual(d50["results"][0]["reason"], "below_threshold")

            rc, d51, _ = self._run(["--role", role, "antigravity:gemini-4-neon"], usage_51)
            self.assertEqual(rc, 0)
            assert d51 is not None
            self.assertTrue(d51["results"][0]["available"])
            self.assertEqual(d51["results"][0]["reason"], "ok")

        for role in ("frontDesk", "notice", "orchestrator"):
            rc, d10, _ = self._run(["--role", role, "antigravity:gemini-4-neon"], usage_10)
            self.assertEqual(rc, 0)
            assert d10 is not None
            self.assertTrue(d10["results"][0]["available"])

            rc, d00, _ = self._run(["--role", role, "antigravity:gemini-4-neon"], usage_00)
            self.assertEqual(rc, 0)
            assert d00 is not None
            self.assertFalse(d00["results"][0]["available"])
            self.assertEqual(d00["results"][0]["reason"], "quota_exhausted")

        # 引き下げは exit 2 で拒否
        rc, out, err = self._run(["--role", "worker", "--min-remaining", "0", "antigravity:gemini-4-neon"], usage_51)
        self.assertEqual(rc, 2)
        self.assertIsNone(out)
        self.assertEqual(err.strip(), "min_remaining_below_role_default")

        rc, out, err = self._run(["--min-remaining", "4.9", "antigravity:gemini-4-neon"], usage_51)
        self.assertEqual(rc, 2)
        self.assertEqual(err.strip(), "min_remaining_below_role_default")

        # 引き上げは許可
        usage_90_used = make_usage(antigravity_windows=[{"id": "gemini-5h", "usedPercent": 90.0, "resetsAt": iso(60)}])
        rc, d_raised, _ = self._run(
            ["--role", "worker", "--min-remaining", "10", "antigravity:gemini-4-neon"],
            usage_90_used,
        )
        self.assertEqual(rc, 0)
        assert d_raised is not None
        self.assertFalse(d_raised["results"][0]["available"])
        self.assertEqual(d_raised["results"][0]["reason"], "below_threshold")

    # 4. 混在救済 4 パターン（E3-1〜E3-4）
    def test_mixed_sqlite_rescue_patterns_e3_1_to_e3_4(self) -> None:
        insert_usage_limit_failure(
            self.db_path,
            run_id="r-gemini-fail",
            thread_id="th-1",
            provider="antigravity",
            instance_id="antigravity",
            model="gemini-4-neon",
            failed_at=iso(-5),
            reset_at=iso(60),
        )
        insert_usage_limit_failure(
            self.db_path,
            run_id="r-opus-fail",
            thread_id="th-2",
            provider="antigravity",
            instance_id="antigravity",
            model="claude-opus-5-5",
            failed_at=iso(-5),
            reset_at=iso(60),
        )
        usage = make_usage(
            antigravity_windows=[
                {"id": "3p-weekly", "usedPercent": 100.0, "resetsAt": iso(120)},
                {"id": "gemini-5h", "usedPercent": 20.0, "resetsAt": iso(120)},
            ],
            claude_windows=[{"id": "five_hour", "usedPercent": 20.0, "resetsAt": iso(120)}],
        )

        # E3-1: quota_window + sqlite_recent_limit
        rc, d1, _ = self._run(["antigravity:claude-sonnet-5-5", "antigravity:gemini-4-neon"], usage)
        self.assertEqual(rc, 0)
        assert d1 is not None
        self.assertIsNone(d1["selected"])
        self.assertTrue(d1["allBlockedOnlyBySqlite"])
        self.assertEqual(d1["results"][0]["blockedBy"], "quota_window")
        self.assertEqual(d1["results"][1]["blockedBy"], "sqlite_recent_limit")
        self.assertEqual(d1["sqliteRescueCandidate"]["model"], "gemini-4-neon")

        # E3-2: plan_exclusion + sqlite_recent_limit
        rc, d2, _ = self._run(["claudeAgent:claude-fable-5-2", "antigravity:gemini-4-neon"], usage)
        self.assertEqual(rc, 0)
        assert d2 is not None
        self.assertIsNone(d2["selected"])
        self.assertTrue(d2["allBlockedOnlyBySqlite"])
        self.assertEqual(d2["results"][0]["blockedBy"], "plan_exclusion")
        self.assertEqual(d2["sqliteRescueCandidate"]["model"], "gemini-4-neon")

        # E3-3: sqlite_recent_limit 0 件（quota_window + both + plan_exclusion）
        rc, d3, _ = self._run(
            ["antigravity:claude-sonnet-5-5", "antigravity:claude-opus-5-5", "claudeAgent:claude-fable-5-2"],
            usage,
        )
        self.assertEqual(rc, 0)
        assert d3 is not None
        self.assertIsNone(d3["selected"])
        self.assertFalse(d3["allBlockedOnlyBySqlite"])
        self.assertIsNone(d3["sqliteRescueCandidate"])
        self.assertEqual(d3["results"][1]["blockedBy"], "both")

        # E3-4: available: true 混在
        rc, d4, _ = self._run(["antigravity:gemini-4-neon", "claudeAgent:claude-sonnet-5-6"], usage)
        self.assertEqual(rc, 0)
        assert d4 is not None
        self.assertEqual(d4["selected"]["model"], "claude-sonnet-5-6")
        self.assertFalse(d4["allBlockedOnlyBySqlite"])
        self.assertIsNone(d4["sqliteRescueCandidate"])

    # 5a. SQLite 60 分絞り込み・0 件時第 2 クエリ短絡スキップ・部分インデックス確認
    def test_sqlite_60min_cutoff_short_circuit_and_index_plan(self) -> None:
        conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
        plan = conn.execute("EXPLAIN QUERY PLAN " + mod.SQL_RECENT_USAGE_LIMITS, (iso(-60),)).fetchall()
        conn.close()
        plan_text = " ".join(str(row) for row in plan)
        self.assertIn("orchestration_v2_projection_turn_items_usage_limit_idx", plan_text)

        # 61 分前の失敗は 60 分絞り込みで 0 件 → 第 2 クエリ短絡スキップ
        insert_usage_limit_failure(
            self.db_path,
            run_id="r-old",
            thread_id="th-old",
            provider="antigravity",
            instance_id="antigravity",
            model="gemini-4-neon",
            failed_at=iso(-61),
            reset_at=iso(60),
        )
        state = mod.load_recent_sqlite_limits(self.db_path, NOW)
        assert state is not None
        self.assertTrue(state.checked)
        self.assertFalse(state.second_query_executed)
        self.assertEqual(len(state.events), 0)

        # resetAt 欠落は 16 分前で失効・10 分前で有効
        insert_usage_limit_failure(
            self.db_path,
            run_id="r-noreset-expired",
            thread_id="th-nr1",
            provider="antigravity",
            instance_id="antigravity",
            model="gemini-4-carbon",
            failed_at=iso(-16),
            reset_at=None,
        )
        state2 = mod.load_recent_sqlite_limits(self.db_path, NOW)
        assert state2 is not None
        self.assertFalse(state2.second_query_executed)
        self.assertEqual(len(state2.events), 0)

        insert_usage_limit_failure(
            self.db_path,
            run_id="r-noreset-active",
            thread_id="th-nr2",
            provider="antigravity",
            instance_id="antigravity",
            model="gemini-4-carbon",
            failed_at=iso(-10),
            reset_at=None,
        )
        state3 = mod.load_recent_sqlite_limits(self.db_path, NOW)
        assert state3 is not None
        self.assertTrue(state3.second_query_executed)
        self.assertEqual(len(state3.events), 1)

    # 5b. 並列 run 誤解除防止（startedAt <= failed_at では解除しない、startedAt > failed_at のみ解除）
    def test_sqlite_parallel_run_does_not_falsely_clear_failure(self) -> None:
        insert_usage_limit_failure(
            self.db_path,
            run_id="r-fail-t10",
            thread_id="th-f",
            provider="antigravity",
            instance_id="antigravity",
            model="gemini-4-neon",
            failed_at=iso(-10),
            reset_at=iso(60),
        )
        # 失敗より前（-12分）に開始して失敗より後（-8分）に完了した並列 run → 誤解除しない
        insert_completed_run(
            self.db_path,
            run_id="r-parallel",
            thread_id="th-p",
            provider="antigravity",
            instance_id="antigravity",
            model="gemini-4-neon",
            started_at=iso(-12),
            completed_at=iso(-8),
        )
        state1 = mod.load_recent_sqlite_limits(self.db_path, NOW)
        assert state1 is not None
        self.assertEqual(len(state1.events), 1)

        # 失敗より後（-5分）に開始して完了した run → 自動解除
        insert_completed_run(
            self.db_path,
            run_id="r-after",
            thread_id="th-a",
            provider="antigravity",
            instance_id="antigravity",
            model="gemini-4-neon",
            started_at=iso(-5),
            completed_at=iso(-4),
        )
        state2 = mod.load_recent_sqlite_limits(self.db_path, NOW)
        assert state2 is not None
        self.assertEqual(len(state2.events), 0)

    # 5c. 窓単位伝播とキャッシュ更新後非伝播
    def test_sqlite_window_propagation_and_cache_refresh_override(self) -> None:
        insert_usage_limit_failure(
            self.db_path,
            run_id="r-3p-1",
            thread_id="th-1",
            provider="antigravity",
            instance_id="antigravity",
            model="claude-opus-5-5",
            failed_at=iso(-10),
            reset_at=iso(120, 0),
        )
        insert_usage_limit_failure(
            self.db_path,
            run_id="r-3p-2",
            thread_id="th-2",
            provider="antigravity",
            instance_id="antigravity",
            model="claude-sonnet-5-5",
            failed_at=iso(-9),
            reset_at=iso(120, 30),
        )
        # キャッシュが失敗より古い（-15分）→ 同窓の gpt-6-test へ伝播
        usage_stale = make_usage(
            antigravity_windows=[{"id": "3p-weekly", "usedPercent": 50.0, "resetsAt": iso(120)}],
            checked_delta_min=-15.0,
        )
        rc, d_prop, _ = self._run(["antigravity:gpt-6-test"], usage_stale)
        self.assertEqual(rc, 0)
        assert d_prop is not None
        self.assertFalse(d_prop["results"][0]["available"])
        self.assertEqual(d_prop["results"][0]["blockedBy"], "sqlite_recent_limit")
        self.assertEqual(d_prop["results"][0]["reason"], "recent_window_usage_limit")
        self.assertIn("stale_quota_cache", d_prop["results"][0]["warnings"])

        # キャッシュが失敗より新しい（-2分）かつ残量あり → 非伝播
        usage_fresh = make_usage(
            antigravity_windows=[{"id": "3p-weekly", "usedPercent": 50.0, "resetsAt": iso(120)}],
            checked_delta_min=-2.0,
        )
        rc, d_no_prop, _ = self._run(["antigravity:gpt-6-test"], usage_fresh)
        self.assertEqual(rc, 0)
        assert d_no_prop is not None
        self.assertTrue(d_no_prop["results"][0]["available"])
        self.assertEqual(d_no_prop["results"][0]["reason"], "ok")

    # 5d. monthly_spend（警告専用）・未知窓 no_reset_info・リセット済み・PII 遮断
    def test_special_windows_and_pii_redaction(self) -> None:
        insert_usage_limit_failure(
            self.db_path,
            run_id="secret-run-id-777",
            thread_id="secret-thread-id-777",
            provider="antigravity",
            instance_id="antigravity",
            model="claude-opus-5-5",
            failed_at=iso(-3),
            reset_at=iso(60),
            message="LEAK_CHECK_EMAIL owner@secret.example marker=dummy-secret-999",
        )
        usage = make_usage(
            antigravity_windows=[
                {"id": "gemini-5h", "usedPercent": 100.0, "resetsAt": iso(-1)},  # リセット済み
                {"id": "gemini-unknown", "usedPercent": 100.0},  # resetsAt & windowDurationMins 双方欠落
            ],
            claude_windows=[
                {"id": "five_hour", "usedPercent": 10.0, "resetsAt": iso(120)},
                {"id": "monthly_spend", "usedPercent": 100.0, "resetsAt": iso(120)},  # 警告専用
                {"id": "mystery_window", "kind": "other", "usedPercent": 100.0, "resetsAt": iso(120)},
            ],
        )
        rc, raw_out, _ = mod.run_check(
            ["antigravity:gemini-4-neon", "claudeAgent:claude-sonnet-5-6", "antigravity:claude-opus-5-5"],
            t3_root=self.t3_root,
            t3_bin_candidates=[self.fake_bin],
            usage_fetcher=lambda _p: usage,
            now_utc=NOW,
        )
        self.assertEqual(rc, 0)
        for forbidden in (
            "private-ag@example.test",
            "private-cl@example.test",
            "Private User AG",
            "Private User CL",
            "secret-acct-ag-999",
            "secret-acct-cl-888",
            "LEAK_CHECK_EMAIL",
            "owner@secret.example",
            "dummy-secret-999",
            "secret-run-id-777",
            "secret-thread-id-777",
        ):
            self.assertNotIn(forbidden, raw_out)

        data = json.loads(raw_out)
        # gemini-4-neon: リセット済み＋未知窓 no_reset_info で利用可
        self.assertTrue(data["results"][0]["available"])
        self.assertIn("unknown_window_no_reset_info", data["results"][0]["warnings"])
        # claude-sonnet-5-6: monthly_spend は警告専用、未知窓もフェイルオープン
        self.assertTrue(data["results"][1]["available"])
        self.assertIn("extra_usage_enabled", data["results"][1]["warnings"])
        self.assertIn("unmapped_quota_window", data["results"][1]["warnings"])

    # 6. 引数・バイナリ・symlink 境界テスト
    def test_validation_binary_permissions_and_symlink_db(self) -> None:
        # 候補 0 件・21 件・不正文字・末尾改行
        self.assertEqual(mod.run_check([])[0], 2)
        self.assertEqual(mod.run_check(["antigravity:gemini-4-neon"] * 21)[0], 2)
        self.assertEqual(mod.run_check(["antigravity:../escape"])[0], 2)
        self.assertEqual(mod.run_check(["antigravity:gemini-4-neon\n"])[0], 2)
        self.assertEqual(mod.run_check(["--unknown", "antigravity:gemini-4-neon"])[0], 2)
        self.assertEqual(mod.run_check(["--role", "admin", "antigravity:gemini-4-neon"])[0], 2)
        self.assertEqual(mod.run_check(["--min-remaining", "nan", "antigravity:gemini-4-neon"])[0], 2)

        # グループ書込可バイナリは拒否
        unsafe_bin = self.tmp_path / "t3-unsafe"
        unsafe_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        unsafe_bin.chmod(0o775)
        self.assertIsNone(mod.find_t3_binary([unsafe_bin]))
        unsafe_bin.chmod(0o755)
        self.assertEqual(mod.find_t3_binary([unsafe_bin]), unsafe_bin.resolve())

        # symlink DB は拒否してフェイルオープン
        sym_root = self.tmp_path / "sym_root"
        (sym_root / "userdata").mkdir(parents=True)
        (sym_root / "userdata" / "statev2.sqlite").symlink_to(self.db_path)
        self.assertIsNone(mod.validate_sqlite_path(sym_root))

        # 出力上限超え CLI はフェイルオープン
        big_bin = self.tmp_path / "t3-big"
        big_bin.write_text("#!/bin/sh\nhead -c 300000 /dev/zero | tr '\\0' 'a'\n", encoding="utf-8")
        big_bin.chmod(0o755)
        self.assertIsNone(mod.fetch_usage_limits(big_bin, timeout_sec=2.0, max_bytes=1024))

    # 7. claude モデル別週間窓・未知 antigravity モデル・複数アカウント・アカウント不在
    def test_claude_family_weekly_window_and_account_edge_cases(self) -> None:
        usage = make_usage(
            antigravity_windows=[
                {"id": "3p-weekly", "usedPercent": 100.0, "resetsAt": iso(120)},
                {"id": "gemini-5h", "usedPercent": 20.0, "resetsAt": iso(120)},
            ],
            claude_windows=[
                {"id": "five_hour", "usedPercent": 20.0, "resetsAt": iso(120)},
                {"id": "seven_day_opus", "kind": "weekly", "label": "Opus weekly", "usedPercent": 100.0, "resetsAt": iso(120)},
            ],
        )
        rc, d, _ = self._run(
            ["claudeAgent:claude-opus-5-6", "claudeAgent:claude-sonnet-5-6", "antigravity:experimental-x"],
            usage,
        )
        self.assertEqual(rc, 0)
        assert d is not None
        self.assertFalse(d["results"][0]["available"])
        self.assertEqual(d["results"][0]["reason"], "quota_exhausted")
        self.assertTrue(d["results"][1]["available"])
        self.assertEqual(d["results"][1]["reason"], "ok")
        self.assertTrue(d["results"][2]["available"])
        self.assertEqual(d["results"][2]["reason"], "unknown_model_window_mapping_fail_open")

        # アカウント不在（許可プロバイダは no_quota_account_fail_open）
        rc, d_noacc, _ = self._run(["antigravity:gemini-4-neon"], make_usage())
        self.assertEqual(rc, 0)
        assert d_noacc is not None
        self.assertTrue(d_noacc["results"][0]["available"])
        self.assertEqual(d_noacc["results"][0]["reason"], "no_quota_account_fail_open")

        # 複数アカウント一致（1 件でも残量あり → ambiguous_multi_account_fail_open、全枯渇 → quota_exhausted）
        multi_one_ok = make_usage(extra_accounts=[
            {"id": "a1:other1", "driver": "antigravity", "limits": {"checkedAt": iso(-1), "windows": [{"id": "gemini-5h", "usedPercent": 100.0, "resetsAt": iso(60)}]}},
            {"id": "a2:other2", "driver": "antigravity", "limits": {"checkedAt": iso(-1), "windows": [{"id": "gemini-5h", "usedPercent": 20.0, "resetsAt": iso(60)}]}},
        ])
        rc, d_m1, _ = self._run(["antigravity:gemini-4-neon"], multi_one_ok)
        self.assertEqual(rc, 0)
        assert d_m1 is not None
        self.assertTrue(d_m1["results"][0]["available"])
        self.assertEqual(d_m1["results"][0]["reason"], "ambiguous_multi_account_fail_open")

        multi_all_out = make_usage(extra_accounts=[
            {"id": "a1:other1", "driver": "antigravity", "limits": {"checkedAt": iso(-1), "windows": [{"id": "gemini-5h", "usedPercent": 100.0, "resetsAt": iso(60)}]}},
            {"id": "a2:other2", "driver": "antigravity", "limits": {"checkedAt": iso(-1), "windows": [{"id": "gemini-5h", "usedPercent": 100.0, "resetsAt": iso(60)}]}},
        ])
        rc, d_m2, _ = self._run(["antigravity:gemini-4-neon"], multi_all_out)
        self.assertEqual(rc, 0)
        assert d_m2 is not None
        self.assertFalse(d_m2["results"][0]["available"])
        self.assertEqual(d_m2["results"][0]["reason"], "quota_exhausted")

    # 8. 複数窓・both 併用時の回復時刻 max 計算と resetsAt 欠落時 null
    def test_resets_at_uses_max_for_conjunctive_blocks_and_null_when_unknown(self) -> None:
        # 同一アカウントで five_hour (60分後) と seven_day (7200分後) が両方 100% → max (7200分後)
        usage_multi = make_usage(claude_windows=[
            {"id": "five_hour", "usedPercent": 100.0, "resetsAt": iso(60)},
            {"id": "seven_day", "usedPercent": 100.0, "resetsAt": iso(7200)},
        ])
        rc, d1, _ = self._run(["claudeAgent:claude-sonnet-5-6"], usage_multi)
        self.assertEqual(rc, 0)
        assert d1 is not None
        self.assertEqual(d1["results"][0]["resetsAt"], iso(7200))

        # 塞がった長期窓に resetsAt 欠落（windowDurationMins のみ）が混ざれば null
        usage_missing = make_usage(claude_windows=[
            {"id": "five_hour", "usedPercent": 100.0, "resetsAt": iso(60)},
            {"id": "seven_day", "usedPercent": 100.0, "windowDurationMins": 10080},
        ])
        rc, d2, _ = self._run(["claudeAgent:claude-sonnet-5-6"], usage_missing)
        self.assertEqual(rc, 0)
        assert d2 is not None
        self.assertIsNone(d2["results"][0]["resetsAt"])

        # 短期窓（resetsAt 欠落・上界 300分後）と長期窓（resetsAt 7200分後）なら確定 resetsAt (7200分後) を返す
        usage_short_missing = make_usage(antigravity_windows=[
            {"id": "3p-5h", "usedPercent": 100.0, "windowDurationMins": 300},
            {"id": "3p-weekly", "usedPercent": 100.0, "resetsAt": iso(7200)},
        ])
        rc, d2b, _ = self._run(["antigravity:claude-opus-5-5"], usage_short_missing)
        self.assertEqual(rc, 0)
        assert d2b is not None
        self.assertEqual(d2b["results"][0]["resetsAt"], iso(7200))

        # both（クォータ 60分後 + SQLite 180分後）→ max (180分後)
        insert_usage_limit_failure(
            self.db_path,
            run_id="r-both-180",
            thread_id="th-both",
            provider="claudeAgent",
            instance_id="claudeAgent",
            model="claude-sonnet-5-6",
            failed_at=iso(-5),
            reset_at=iso(180),
        )
        usage_60 = make_usage(claude_windows=[{"id": "five_hour", "usedPercent": 100.0, "resetsAt": iso(60)}])
        rc, d3, _ = self._run(["claudeAgent:claude-sonnet-5-6"], usage_60)
        self.assertEqual(rc, 0)
        assert d3 is not None
        self.assertEqual(d3["results"][0]["blockedBy"], "both")
        self.assertEqual(d3["results"][0]["resetsAt"], iso(180))

        # 複数アカウント間は min のまま
        multi_acc = make_usage(extra_accounts=[
            {"id": "a1:other1", "driver": "antigravity", "limits": {"checkedAt": iso(-1), "windows": [{"id": "gemini-5h", "usedPercent": 100.0, "resetsAt": iso(120)}]}},
            {"id": "a2:other2", "driver": "antigravity", "limits": {"checkedAt": iso(-1), "windows": [{"id": "gemini-5h", "usedPercent": 100.0, "resetsAt": iso(30)}]}},
        ])
        rc, d4, _ = self._run(["antigravity:gemini-4-neon"], multi_acc)
        self.assertEqual(rc, 0)
        assert d4 is not None
        self.assertEqual(d4["results"][0]["resetsAt"], iso(30))

    # 週の残量だけを別の項目で返し、利用可否の判定は変えない
    def test_weekly_remaining_percent(self) -> None:
        def weekly(candidate: str, usage: dict | None) -> float | None:
            rc, d, _ = self._run([candidate], usage)
            self.assertEqual(rc, 0)
            assert d is not None
            return d["results"][0]["weeklyRemainingPercent"]

        claude = "claudeAgent:claude-haiku-5-5"
        gemini = "antigravity:gemini-helium"
        usage = make_usage(
            claude_windows=[
                {"id": "five_hour", "kind": "session", "usedPercent": 90.0, "resetsAt": iso(60)},
                {"id": "seven_day", "usedPercent": 69.0, "resetsAt": iso(600)},
                {"id": "seven_day_opus", "kind": "weekly", "usedPercent": 99.0, "resetsAt": iso(600)},
            ],
            antigravity_windows=[
                {"id": "gemini-5h", "kind": "session", "usedPercent": 100.0, "resetsAt": iso(60)},
                {"id": "gemini-weekly", "kind": "weekly", "usedPercent": 76.0, "resetsAt": iso(600)},
                {"id": "3p-weekly", "kind": "weekly", "usedPercent": 95.0, "resetsAt": iso(600)},
            ],
        )
        self.assertEqual(weekly(claude, usage), 31.0)
        # 5 時間枠で使えない日も、週の残量は返す
        self.assertEqual(weekly(gemini, usage), 24.0)
        # モデル別の週の枠があれば少ないほう
        self.assertEqual(weekly("claudeAgent:claude-opus-5-6", usage), 1.0)

        for reset in ({"resetsAt": iso(-1)}, {"windowDurationMins": 1}):
            window = {"id": "seven_day", "usedPercent": 69.0, **reset}
            self.assertEqual(weekly(claude, make_usage(claude_windows=[window])), 100.0)

        # 週の枠がない・リセット時刻も長さもない・残量を取れない・許可外
        self.assertIsNone(weekly(claude, make_usage(claude_windows=[
            {"id": "five_hour", "usedPercent": 10.0, "resetsAt": iso(60)},
        ])))
        self.assertIsNone(weekly(claude, make_usage(claude_windows=[{"id": "seven_day", "usedPercent": 10.0}])))
        self.assertIsNone(weekly(claude, None))
        self.assertIsNone(weekly("codex:gpt-x", usage))

        # 複数アカウントは多いほう
        self.assertEqual(weekly(gemini, make_usage(extra_accounts=[
            {"id": f"a{used}:other{used}", "driver": "antigravity", "limits": {"checkedAt": iso(-1), "windows": [
                {"id": "gemini-weekly", "kind": "weekly", "usedPercent": used, "resetsAt": iso(60)},
            ]}}
            for used in (80.0, 30.0)
        ])), 70.0)

    # 9. --ignore-sqlite / SQLite 例外時の plan_exclusion 維持・警告・CLI 正常/タイムアウト・別インスタンス非波及
    def test_ignore_sqlite_corrupt_db_cli_io_and_instance_isolation(self) -> None:
        usage = make_usage(antigravity_windows=[{"id": "gemini-5h", "usedPercent": 10.0, "resetsAt": iso(60)}])

        # --ignore-sqlite でも plan_exclusion を維持
        rc, d_ign, _ = self._run(
            ["--ignore-sqlite", "claudeAgent:claude-fable-5-2", "codex:gpt-6-luna", "antigravity:gemini-4-neon"],
            usage,
        )
        self.assertEqual(rc, 0)
        assert d_ign is not None
        self.assertFalse(d_ign["sqliteChecked"])
        self.assertEqual(d_ign["results"][0]["blockedBy"], "plan_exclusion")
        self.assertEqual(d_ign["results"][1]["blockedBy"], "plan_exclusion")
        self.assertTrue(d_ign["results"][2]["available"])

        # SQLite 例外（破損 DB）時: sqlite_unavailable_fail_open 警告を出しつつ plan_exclusion は維持
        bad_root = self.tmp_path / "bad_root"
        (bad_root / "userdata").mkdir(parents=True)
        (bad_root / "userdata" / "statev2.sqlite").write_bytes(b"not-a-valid-sqlite-file")
        rc, raw_bad, _ = mod.run_check(
            ["claudeAgent:claude-fable-5-2", "antigravity:gemini-4-neon"],
            t3_root=bad_root,
            t3_bin_candidates=[self.fake_bin],
            usage_fetcher=lambda _p: usage,
            now_utc=NOW,
        )
        self.assertEqual(rc, 0)
        d_bad = json.loads(raw_bad)
        self.assertFalse(d_bad["sqliteChecked"])
        self.assertEqual(d_bad["results"][0]["blockedBy"], "plan_exclusion")
        self.assertTrue(d_bad["results"][1]["available"])
        self.assertIn("sqlite_unavailable_fail_open", d_bad["results"][1]["warnings"])

        # DB 不在時（ignore_db=True）も sqlite_unavailable_fail_open
        rc, d_miss, _ = self._run(["antigravity:gemini-4-neon"], usage, ignore_db=True)
        self.assertEqual(rc, 0)
        assert d_miss is not None
        self.assertIn("sqlite_unavailable_fail_open", d_miss["results"][0]["warnings"])

        # 実モック CLI の正常読み取りとタイムアウト
        ok_bin = self.tmp_path / "t3-ok"
        ok_bin.write_text('#!/bin/sh\nprintf \'{"accounts":[]}\'\n', encoding="utf-8")
        ok_bin.chmod(0o755)
        self.assertEqual(mod.fetch_usage_limits(ok_bin, timeout_sec=2.0), {"accounts": []})

        slow_bin = self.tmp_path / "t3-slow"
        slow_bin.write_text("#!/bin/sh\nsleep 2\n", encoding="utf-8")
        slow_bin.chmod(0o755)
        self.assertIsNone(mod.fetch_usage_limits(slow_bin, timeout_sec=0.15))

        # 同一ドライバの別インスタンス間で遮断と解除が波及しない
        insert_usage_limit_failure(
            self.db_path,
            run_id="r-inst-a-fail",
            thread_id="th-a",
            provider="claudeAgent",
            instance_id="claude-inst-a",
            model="claude-sonnet-5-6",
            failed_at=iso(-5),
            reset_at=iso(60),
        )
        insert_completed_run(
            self.db_path,
            run_id="r-inst-b-ok",
            thread_id="th-b",
            provider="claudeAgent",
            instance_id="claude-inst-b",
            model="claude-sonnet-5-6",
            started_at=iso(-2),
            completed_at=iso(-1),
        )
        usage_multi_inst = make_usage(extra_accounts=[
            {"id": "x:claude-inst-a", "driver": "claudeAgent", "limits": {"checkedAt": iso(-1), "windows": [{"id": "five_hour", "usedPercent": 10.0, "resetsAt": iso(60)}]}},
            {"id": "y:claude-inst-b", "driver": "claudeAgent", "limits": {"checkedAt": iso(-1), "windows": [{"id": "five_hour", "usedPercent": 10.0, "resetsAt": iso(60)}]}},
        ])
        rc, d_iso, _ = self._run(
            ["claude-inst-a/claudeAgent:claude-sonnet-5-6", "claude-inst-b/claudeAgent:claude-sonnet-5-6"],
            usage_multi_inst,
        )
        self.assertEqual(rc, 0)
        assert d_iso is not None
        self.assertFalse(d_iso["results"][0]["available"])
        self.assertEqual(d_iso["results"][0]["blockedBy"], "sqlite_recent_limit")
        self.assertTrue(d_iso["results"][1]["available"])


if __name__ == "__main__":
    unittest.main()
