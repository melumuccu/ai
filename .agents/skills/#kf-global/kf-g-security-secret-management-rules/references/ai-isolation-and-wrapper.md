# AI 隔離設計と人間側ラッパーコマンド連携

プロンプト上の禁止指示だけでは、デバッグ出力・シェル実行・プロンプトインジェクション等による漏洩を防ぎきれない。
**スキーマ分離・実行環境隔離・テスト設計・AI 行動規約**の 4 層で防御し、実値操作は人間側の専用ラッパーコマンドへ引き継ぐ。

## 4 層の AI 隔離設計

### スキーマ（変数名）と実値の完全分離

1. AI が読み書きする対象は `.env.example`（キー名・用途コメント・ダミー値）およびコード側の型定義・バリデーションスキーマ（Zod 等）のみに限定する
1. 新しい環境変数が必要なとき → AI はコード・型定義・`.env.example` を更新し、人間向けの登録・更新コマンドを提示して完了とする

### 実行環境の技術的隔離（OS・コンテナ・ツール権限）

| 優先度 | 隔離方式 | 必須構成 |
| --- | --- | --- |
| 最推奨 | DevContainer / Docker / 専用 OS ユーザーによるサンドボックス隔離 | `.env*`・`.dev.vars*` に加え、**`~/.config/gcloud`（GCP 認証情報）をマウント・許可対象から完全に除外する** |
| 次点 | エージェント側の無視・拒否ルール（ユーザー全体の `~/.claude/settings.json` 等、`.cursorignore`） | 実値ファイル・`~/.config/gsec/**`・`*se-key*.blob` の読取と `gcloud secrets` / `env` / `printenv` / `security find-generic-password` / `op` / `gsec` 全実行 / `se-signer` の実行をユーザー全体の拒否設定へ登録し、シェル実行を承認制にする |
| 併用必須 | ディスク非永続化 | 作業ディレクトリへ実値ファイルを常駐させず、`gsec run` で実行時にメモリ注入する。置き場の優先順は [local-credentials.md](local-credentials.md) に従う |

実値ファイルだけを隠しても `gcloud` 認証が通れば Secret Manager から直接取得できるため、`~/.config/gcloud` の遮断を必須とする。また、Mac 上の `gsec reader`（Secure Enclave + WIF）は同一 OS ユーザー内のプロセスからの利用を構造上防げない（`se-signer` の形状検証は誤用防止であり隔離境界ではない）。グローバル拒否設定は補助防壁とし、完全隔離には専用 OS ユーザーまたはコンテナ隔離を使う。

### AI のテスト・動作確認ルール

1. AI が実行する自動テストおよびローカル開発サーバーは、リポジトリ管理可能なダミー値（`.env.test` 等）とローカルエミュレータ／モックで完結させる
1. 本物の外部 API を使う結合確認および本番デプロイは、人間または OIDC 連携した CI/CD のみが実行する

### AI の行動規約

1. 実値ファイル（`.env` / `.dev.vars` 等）および実値取得コマンド（`env` / `printenv` / `gcloud secrets versions access` 等）には触れず、スキーマファイルとコードのみを参照する
1. ログや標準出力へ出す値はキー名やマスク済み表現に限定し、環境変数の実値を出力しない
1. 実値が必要な場合はユーザーへチャット貼付を求めず、専用ラッパーコマンド（`gsec`）での登録手順を案内する
1. 実値の登録・更新・本番反映は人間側へ引き継ぐ

## 人間側ラッパーコマンド（`gsec`）運用

AI へ実値を見せず、シェル履歴（`.zsh_history` 等）にも残さず、GCP コンソール手作業の手間を省くため、本スキルに人間側専用ラッパーコマンド [scripts/gsec](../scripts/gsec)（Python 3 標準ライブラリのみ）を同梱する。

### 初回セットアップ（人間側の端末）

1. グローバルスキル同期後、`~/.agents/skills/kf-g-security-secret-management-rules/scripts/gsec` を直接実行するか、`~/.local/bin/gsec` へ symlink を張る:
   ```sh
   ln -sf ~/.agents/skills/kf-g-security-secret-management-rules/scripts/gsec ~/.local/bin/gsec
   ```
1. Vault 用 GCP プロジェクトを環境変数 `GSEC_PROJECT`、または `~/.config/gsec/config.toml`（`default_project = "<vault-project-id>"`）へ設定する（誤爆防止のため `gcloud` の既定プロジェクトへはフォールバックしない）

### 主なサブコマンド

| サブコマンド | 用途 |
| --- | --- |
| `gsec create <secret>` | 4 要素命名・必須 3 ラベル・自動レプリケーションを強制して箱を作成 |
| `gsec set <secret> <KEY> [-p\|--prompt] [--pull]` | `.env` まとめシークレット（`purpose=env`）の指定キーのみ安全マージして新バージョン登録 |
| `gsec set-raw <secret> [-p\|--prompt]` | 単独トークン型（`purpose!=env`）を単独値として登録・更新 |
| `gsec unset <secret> <KEY>` | `.env` シークレットから指定キーを削除し、反映先の残留削除リマインドを表示 |
| `gsec pull <secret> [path]` | `dev` 環境の `.env` をローカル（`.dev.vars` / `.env`、権限 `0600`）へ展開。ツールが環境変数を読めず `gsec run` を使えないときだけ使い、作業後に消す |
| `gsec destroy-old <secret>` | 最新有効版以外の `ENABLED` / `DISABLED` バージョンを確認のうえ一括破棄（Destroy） |
| `gsec list [--app ... --module ... --env ...]` | ラベル絞り込みでシークレット一覧を表示（実値は非表示） |
| `gsec keys <secret>` | `.env` シークレットの登録済みキー名のみ表示（実値は非表示） |
| `gsec run [--require K1,K2] <secret...> -- <cmd...>` | `.env` シークレットをメモリ上で展開して子プロセスへ注入実行（ディスク書き込みなし・`os.execvpe` 置換・危険キー拒否・WIF 設定済みアプリは WIF 専用で Fail-closed、`GSEC_READ_AUTH=wif` で強制可能） |
| `gsec reader build` | Secure Enclave 署名ツール `se-signer` を `~/.local/share/gsec/se-signer`（`0700`）へビルド（`gcloud` 不要・Xcode CLT 要） |
| `gsec reader init --app <app> [--replace]` | アプリ用の Secure Enclave 鍵を作成し、参照（`se-key-<app>.blob`・`0600`）と公開鍵 JWKS を生成（`gcloud` 不要。取り消し後の再構築時は `--replace`） |
| `gsec reader setup --app <app> [--secret ...] [--issuer <url>] [--reenable [--same-key]]` | アプリ専用 WIF プール（`gsec-mac-<app>`）・プロバイダ（`mac-studio-<app>`）・箱別 SA（`gsec-r-...`）・Data Access 監査ログ・アプリ設定（`~/.config/gsec/readers/<app>/config.toml`）を構築して疎通確認 |
| `gsec reader rotate --app <app>` | Secure Enclave 鍵を無停止で入れ替え（新鍵追加 → 疎通確認 → 原子置換 → 旧鍵削除） |
| `gsec reader check --app <app>` | 24 時間監査ログ集計・IAM 最小権限・ローカル権限（`0700`/`0600`）・鍵の経過日数（365 日上限）を点検 |
| `gsec reader revoke --app <app>` | 緊急遮断: 対象アプリの全 SA から箱権限と借用権限を剥奪し、プロバイダを無効化 |

### 生 `gcloud` 書き換えワンライナーを専用ラッパーへ置き換える理由

`.env` まとめ方式で都度 `gcloud`＋`sed`/`awk` のワンライナーを生成すると、既存 `.env` の全上書き事故、特殊文字（`$`, `'`, `"`, 空白等）のエスケープ破損、OS ごとのクリップボード差異による失敗が起きやすい。
処理本体を人間側の固定ラッパーコマンドへ閉じ込め、AI はラッパーコマンドの呼び出し形式だけを提示する。

### ラッパーコマンドが満たすべき安全要件

1. **既存 `.env` との安全なマージ**:
   - 対象シークレットの `latest` を取得し、指定キーのみ安全にクォートして置換または追記したうえで新バージョンを登録する（クリップボード値での全体上書きを避ける）
   - 単独トークン型シークレットは単独値として登録・更新する専用モードまたはサブコマンドを分ける
   - 一時データが必要な場合はメモリ上処理、または終了時 `trap` による即時削除を行う
1. **取り違え防止のマスクプレビュー確認**:
   - クリップボードから取得後に末尾の不要改行を除去し、空なら中断する
   - 文字数と先頭・末尾の数文字のみ（例: `sk_l...9a2f (32文字)`）を表示し、人間の `y/N` 確認を通過した場合のみ登録する
1. **クリップボード履歴への残留対策**:
   - 登録成功後にクリップボードを空文字で上書きクリアする
   - クリップボード履歴ツール（Raycast / Alfred / Maccy / Windows 履歴等）利用時の対策として、クリップボード直読みに加えて**プロンプトへの非表示ペースト入力（`read -rs` 相当）**を選べるフォールバックを用意する
1. **旧バージョン破棄とローカル反映**:
   - 新バージョン登録直後は自動破棄せず、動作確認後に `gsec destroy-old <secret>` で旧バージョンを一括破棄（Destroy）する運用を既定とする
   - 開発環境（`dev`）向けでは、`gsec pull <secret>` または `gsec set --pull` でローカルの `.dev.vars` / `.env`（権限 `0600`）へ展開できるようにする。使うのは `gsec run` を使えないときだけにする（[local-credentials.md](local-credentials.md) の優先 4）

## AI から人間への引き継ぎ出力手順

環境変数の追加・変更・削除を伴う作業を終えたとき → 次の 3 要素を揃えて人間へ返す。

1. **更新したスキーマ箇所**: `.env.example` および型定義・バリデーションスキーマの変更点
1. **人間が実行する専用コマンド**: 変数ごとに「何をコピーした状態で実行するか」のコメント＋1 行コマンド（`gsec` 呼び出し形式のみ）
1. **後処理リマインド**: 更新後の旧バージョン破棄（Destroy）確認、および廃止キーがある場合は反映先（Cloudflare 等）からの明示削除

### 引き継ぎ出力テンプレート

````markdown
### スキーマ変更点
- `.env.example`: `STRIPE_SECRET_KEY` を追加、`LEGACY_API_KEY` を削除
- `src/env.ts`: スキーマ定義を同期

### 人間側で実行するコマンド（AI サンドボックス外）
```bash
# Stripe のシークレットキーをコピーした状態で実行（履歴ツール利用時は非表示入力モードを使用）
gsec set my-shop__api__prod__env STRIPE_SECRET_KEY

# 廃止キーを .env シークレットから削除
gsec unset my-shop__api__prod__env LEGACY_API_KEY
```

### 後処理チェック
- 新バージョン反映・動作確認後、旧バージョンが破棄（Destroy）されていることを確認
- 廃止した `LEGACY_API_KEY` を反映先（Cloudflare Workers / Pages 等）からも明示的に削除
````

## セキュリティ逸脱を検知したときの是正手順

### ユーザーがチャットへ実値を誤貼付したとき

1. 貼り付けられた実値は復唱・引用・ファイル転記せず、即座に漏洩警告を返す
1. 当該シークレットを新しい値へローテーションするよう案内する
1. ローテーション完了後、漏洩した旧バージョンを GCP Secret Manager から**破棄（Destroy）**するよう案内する

### AI 環境へ実値ファイルや `gcloud` 認証が露出している兆候を見つけたとき

1. 露出したファイルや認証情報の中身を読まず、即座に警告を返す
1. DevContainer / Docker / 専用 OS ユーザー設定から `.env*`・`.dev.vars*`・`~/.config/gcloud` のマウントを外す手順を案内する
1. コンテナ隔離を使わない環境の場合は、`.cursorignore` / `permissions.deny` とシェル承認制の設定を案内する
