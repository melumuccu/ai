---
name: kf-g-security-secret-management-rules
description: Standard rules for personal-project environment variable and secret management using a dedicated GCP Secret Manager vault, bundled .env secrets, AI agent isolation, and a human-side clipboard wrapper command. Use this skill whenever designing secret architecture for a new app, monorepo, or environment; reviewing .env.example, .gitignore, naming, labels, or IAM/OIDC access design; adding, updating, or removing environment variables; or responding to accidental secret exposure in chat or AI sandboxes.
---

# 環境変数・シークレット管理ルール（GCP Secret Manager / AI 隔離対応）

個人開発における環境変数・シークレット管理の標準ルール。
単一のシークレット専用 GCP プロジェクトを正本とし、`.env` まとめ方式・最小権限・AI 隔離・人間側ラッパーコマンド連携を一貫運用する。

この `SKILL.md` は入口と常時遵守すべき原則を定める。詳細とチェックリストは `references/` 配下を参照する。

## 基本アーキテクチャ

- **専用 1 プロジェクト集約（Vault 方式）**: アプリごとに GCP プロジェクトを乱立させず、シークレット専用の単一 GCP プロジェクトへ集約する（決済など高度な分離やチーム開発が発生した場合のみ別プロジェクト切り出しを検討）
- **`.env` まるごと 1 シークレット＋共有トークン分離**: アプリ実行用の機密環境変数は「アプリ × モジュール × 環境」ごとに 1 つの `.env` シークレットへまとめる。デプロイ用やアプリ横断の認証情報は `.env` に混ぜず単独シークレットへ分離する
- **非機密設定値の分離**: プロジェクト ID・アカウント ID・公開可能な設定値はシークレットに入れず、CI の Variables や設定ファイル側で管理する。平文側と `.env` シークレット側でキー名を重複させない
- **命名規則と必須ラベル**: `<app>__<module>__<env>__<purpose>` の 4 要素固定形式と 3 ラベル（`app` / `module` / `env`）を常にセットで運用する
- **無料枠ガードレール**: レプリケーションは必ず自動（Automatic）。不要になった旧バージョンは無効化（Disabled）で放置せず必ず破棄（Destroy）する

## AI の絶対禁止ルール

作業 AI はプロンプト指示だけでなく環境隔離を含めて実値から切り離す。AI 自身は次を厳守する。

- **実値の読取・出力禁止**: `.env` / `.dev.vars` 等の実値ファイル参照、`env` / `printenv` / `gcloud secrets versions access` 等の実行、ログ・標準出力への環境変数値ダンプを行わない
- **チャット貼付の禁止**: ユーザーに実値をチャットへ貼るよう求めない。誤貼付を検知した場合は、即座に警告してローテーション（新値への差し替え＋旧バージョン破棄）を案内する
- **権限境界の遵守**: 実値の登録・更新・本番反映を AI 自身が実行しない。AI の責務は `.env.example`・型定義・バリデーションスキーマの更新と、人間向けラッパーコマンドの提示までとする
- **生 `gcloud` 書き換えワンライナー禁止**: `gcloud`＋`sed`/`awk` 等の書き換えコマンドを都度生成せず、必ず人間側の専用ラッパーコマンド（仮称: `gsec`）の呼び出し形式だけを提示する

## 参照ファイル

| ファイル | 読むタイミング |
| --- | --- |
| [references/architecture-and-naming.md](references/architecture-and-naming.md) | 新規アプリ・モノレポ・環境の設計、命名・ラベル確認、課金仕様・新規追加チェックリストの確認 |
| [references/security-and-lifecycle.md](references/security-and-lifecycle.md) | IAM / OIDC 権限設計、取得頻度・`.gitignore`・`.env` 記法・バージョン破棄・キー廃止・既存設定レビュー |
| [references/ai-isolation-and-wrapper.md](references/ai-isolation-and-wrapper.md) | AI 隔離設計（4 層防御）、テスト方針、人間側ラッパーコマンド（`gsec`）要件、引き継ぎテンプレート、逸脱検知時の対応 |

## 場面別の進め方

### 新規アプリ・モノレポ・環境を設計するとき

1. [references/architecture-and-naming.md](references/architecture-and-naming.md) を読み、シークレット名（4 要素）と必須 3 ラベルを決める
1. 機密値（`.env` まとめ対象）、分離トークン（単独シークレット）、非機密設定値（設定ファイル / CI Variables）を仕分ける
1. AI が扱うスキーマ（`.env.example` とコード側の型・バリデーション定義）を作成する
1. [references/security-and-lifecycle.md](references/security-and-lifecycle.md) で `.gitignore`・IAM・OIDC の前提を確認する

### 既存設定・権限設計をレビューするとき

1. [references/architecture-and-naming.md](references/architecture-and-naming.md) で命名規則・必須ラベル・非機密値の混在・キー重複を検査する
1. [references/security-and-lifecycle.md](references/security-and-lifecycle.md) でシークレット単位の最小権限、鍵レス認証（OIDC）、取得頻度アンチパターン、`.env` 記法、`.gitignore` を検査する
1. [references/ai-isolation-and-wrapper.md](references/ai-isolation-and-wrapper.md) で実値ファイルや `~/.config/gcloud` の隔離不備がないか検査する

### 環境変数を追加・更新・廃止するとき

1. AI 側は `.env.example` とコードの型・バリデーション定義だけを更新する（実値には触れない）
1. [references/ai-isolation-and-wrapper.md](references/ai-isolation-and-wrapper.md) の引き継ぎ形式に従い、更新したスキーマ箇所と人間が実行する専用ラッパーコマンド（`gsec`）を提示する
1. 更新後は旧バージョンの破棄（Destroy）、廃止時は反映先（Cloudflare 等）に残留するキーの明示削除を必ず添える

### セキュリティ逸脱を検知したとき

1. ユーザーがチャットへ実値を誤貼付した場合、または実値ファイル・`gcloud` 認証が AI のアクセス可能範囲に露出している兆候を見つけた場合は即座に作業を止めて警告する
1. [references/ai-isolation-and-wrapper.md](references/ai-isolation-and-wrapper.md) の是正手順に従い、ローテーション・旧バージョン破棄・隔離設定の修正を案内する

## 最終チェック

1. シークレット名が `<app>__<module>__<env>__<purpose>` に従い、`app` / `module` / `env` の 3 ラベルが揃っている
1. 非機密値がシークレットへ混在せず、平文設定側とキー名が重複していない
1. レプリケーションは自動（Automatic）、不要バージョンは破棄（Destroy）する前提になっている
1. IAM はシークレット単位の `roles/secretmanager.secretAccessor` のみ、認証は OIDC 鍵レス、取得頻度はデプロイ・起動・明示同期に限定されている
1. AI が実値・`gcloud` 認証へ触れず、人間への引き継ぎに生 `gcloud` 書き換えコマンドを含めず専用ラッパーコマンドを提示している
1. キー廃止時に反映先（Cloudflare 等）の残留キー削除リマインドを添えている
