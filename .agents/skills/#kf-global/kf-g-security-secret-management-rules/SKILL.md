---
name: kf-g-security-secret-management-rules
description: Use this skill when designing, reviewing, or updating environment variables, secrets, or credentials stored on a local Mac for personal projects, centered on GCP Secret Manager. Apply it when setting up a bundled .env vault, naming and labeling secrets, configuring least-privilege IAM/OIDC access, isolating AI agents from real values, handing off human-side wrapper commands and responding to secret exposure, or deciding where credentials live on a local Mac (never recommend plaintext secrets or service account key files on disk; prefer keyless auth, in-memory injection, or Keychain).
---

# 環境変数・シークレット管理ルール

個人開発向けの環境変数・シークレット管理の標準ルール。
単一の Vault 用 GCP プロジェクトを正本とし、`.env` まとめ方式・最小権限・AI 隔離・人間側ラッパーコマンド連携を一貫運用する。

## 基本原則（概要）

1. **専用 1 プロジェクト集約と仕分け**: 全アプリのシークレットを単一 Vault プロジェクトへ集約し、実行時 `.env`・共有単独トークン・非機密設定値を明確に分ける
1. **命名とラベルの固定**: `<app>__<module>__<env>__<purpose>` の 4 要素と必須 3 ラベル（`app` / `module` / `env`）を常にセットで付与する
1. **無料枠と最小権限の維持**: 自動レプリケーション・旧バージョン破棄（Destroy）・シークレット単位 IAM・OIDC 鍵レス認証を徹底する
1. **AI 隔離とラッパー引き継ぎ**: AI はスキーマ（`.env.example`・型定義）のみを扱い、実値操作は人間側の専用ラッパーコマンド（`gsec`）へ引き継ぐ
1. **ローカルに秘密を置かない**: Mac のディスクに平文の秘密やサービスアカウント鍵ファイルを置く案を推奨せず、鍵レス認証・メモリ注入・Keychain を優先する

## 参照ファイル

- [references/overview.md](references/overview.md) — 着手時: 全体像・前提・基本アーキテクチャ・AI 境界原則・適用範囲を確認するとき
- [references/architecture-and-naming.md](references/architecture-and-naming.md) — 新規設計・命名確認時: GCP 課金制約・4 要素命名規則・必須 3 ラベル・新規追加チェックリストを確認するとき
- [references/security-and-lifecycle.md](references/security-and-lifecycle.md) — 権限・運用・レビュー時: IAM / OIDC・取得頻度・`.gitignore`・`.env` 記法・バージョン破棄・キー廃止手順を確認するとき
- [references/ai-isolation-and-wrapper.md](references/ai-isolation-and-wrapper.md) — 変数変更・隔離設定・逸脱検知時: 4 層 AI 隔離・`gsec` 要件・引き継ぎ出力テンプレート・漏洩是正手順を確認するとき
- [references/local-credentials.md](references/local-credentials.md) — 認証情報の置き場を設計・提案・レビューするとき: ローカルに秘密や鍵ファイルを置かないための代替手段の優先順と、ファイルを置くときの条件を確認するとき
- [scripts/gsec](scripts/gsec) — 人間側で実行する GCP Secret Manager 安全操作ラッパー本体（Python 3 標準ライブラリのみ）

## 読み進め方

1. [references/overview.md](references/overview.md) を開き、全体像・仕分け方針・AI 境界原則を確認する
1. 新規アプリ・モノレポ・環境を設計するとき → [references/architecture-and-naming.md](references/architecture-and-naming.md) と [references/security-and-lifecycle.md](references/security-and-lifecycle.md) を開き、命名・ラベル・仕分け・スキーマ・IAM 前提を確定する
1. 既存設定や権限設計をレビューするとき → [references/architecture-and-naming.md](references/architecture-and-naming.md)、[references/security-and-lifecycle.md](references/security-and-lifecycle.md)、[references/ai-isolation-and-wrapper.md](references/ai-isolation-and-wrapper.md) のチェック項目を順に検査する
1. 環境変数を追加・更新・廃止するとき → `.env.example` と型定義だけを更新し、[references/ai-isolation-and-wrapper.md](references/ai-isolation-and-wrapper.md) の形式で人間向け `gsec` コマンドと後処理手順を返す
1. チャットへの実値誤貼付や実値ファイル・`gcloud` 認証の露出を検知したとき → 即座に作業を止め、[references/ai-isolation-and-wrapper.md](references/ai-isolation-and-wrapper.md) の是正手順を返す
1. ローカルの認証情報の置き場（鍵ファイル、トークン、`.env` の展開先）を決めるとき → [references/local-credentials.md](references/local-credentials.md) の優先順で案を作る
1. 設計・レビュー・変更を人へ出す前に、`kf-g-security-independent-audit-rules` に沿って別エージェントの監査と指摘の改善を済ませる
1. 下記「最終チェック」で完了判定する

## 最終チェック

1. シークレット名が `<app>__<module>__<env>__<purpose>` に従い、`app` / `module` / `env` の 3 ラベルが揃っているか
1. 機密値・共有トークン・非機密設定値が分離され、平文設定側とキー名が重複していないか
1. 自動レプリケーションおよび旧バージョン破棄（Destroy）を前提としているか
1. シークレット単位の `roles/secretmanager.secretAccessor`、OIDC 鍵レス認証、デプロイ・起動・明示同期のみの取得頻度を満たしているか
1. AI の操作範囲をスキーマ更新に限定し、人間への引き継ぎを `gsec` 呼び出し形式と後処理リマインド（旧バージョン破棄・反映先残留キー削除）で返しているか
1. ローカルに平文の秘密やサービスアカウント鍵ファイルを置く案を推奨しておらず、[references/local-credentials.md](references/local-credentials.md) の優先順に沿っているか
1. 人へ出す前に、別エージェントの監査と指摘の改善が済んでいるか
