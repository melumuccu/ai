# ローカル認証情報の置き場

開発用の Mac のディスクに、平文の秘密やサービスアカウント鍵ファイルなどの認証情報を置かない。
GCP Secret Manager を使わない案件（ローカルの MCP サーバーの OAuth トークン、GitHub や外部 API のトークンなど）にも同じ決まりを当てる。

## 代替手段の優先順

優先 1〜3 を上から順に検討し、使える最初の手段を推奨案にする。
優先 4 は推奨案や既定の案にしない。優先 1〜3 がどれも使えず、ツールや設計を変えても避けられないときだけ、制約として案に併記する。

| 優先 | 手段 | 例 |
| --- | --- | --- |
| 1 | 鍵レス認証（短命のトークンを都度発行） | CI・外部サービスからは Workload Identity Federation（OIDC）。Mac の常駐・自動起動からの日常読み取りは、Secure Enclave の鍵 + WIF（`gsec reader`）で箱別 SA を 10 分だけ借り、日常起動から `gcloud` 依存を外す。管理作業で人の端末から `gcloud auth login` を使う場合も、最小権限の SA なりすましを使い、作業後は `gcloud auth revoke --all` で失効させる |
| 2 | 実行時のメモリ注入（ディスクに書かない） | `.env` まとめシークレット（`purpose=env`）は `gsec run <secret> -- <cmd>`。1Password CLI の `op run`（`op://` 参照）など |
| 3 | OS の鍵保管庫 | macOS Keychain に保存し、実行時に読み出して環境変数で渡す |
| 4 | 権限を絞った一時ファイル（推奨しない） | ツールがファイルしか読めないときだけ、作業の間だけ置いて必ず消す |

### 優先 1 の注意

1. なりすましには、利用者に対象 SA の `roles/iam.serviceAccountTokenCreator` と、IAM Service Account Credentials API の有効化が要る。
1. 利用者認証の更新トークンは `~/.config/gcloud` に残り、ADC のファイル（`application_default_credentials.json`）にも `source_credentials` として入る。利用者アカウントと同じ広い権限を持つため、`~/.config/gcloud` ごと AI のサンドボックスから外す。
1. それでも鍵ファイルより優先する。アプリごとに鍵を散らさず 1 か所にまとまり、利用者側の操作で失効でき（CLI は `gcloud auth revoke --all`、ADC は `gcloud auth application-default revoke`）、実際の API 呼び出しは最小権限の SA の短命トークンで行われるため。
1. 常駐・自動起動の日常読み取りでは `gsec reader`（Secure Enclave + アプリ専用 WIF プール + 箱別 SA）を使い、人間の `gcloud` ログインを常時維持しない。管理作業（`setup`・`rotate`・`check`・`revoke`・`set` 等）の終了後は必ず `gcloud auth revoke --all` で人間のログインを失効させる。

### 優先 2 の注意

1. `gsec run` は `purpose=env` のシークレット専用。単独トークン（`purpose!=env`）は優先 3 の Keychain か `op run` で注入する。
1. 注入した環境変数は子プロセスすべてへ引き継がれる。`<cmd>` は必要な最小のコマンドにし、対話シェルや AI エージェントのプロセスを丸ごと包まない。人間側のシェル（AI のサンドボックスの外）で実行する。

### 優先 3 の注意

1. 登録は値を引数に書かず、`security add-generic-password -a "$USER" -s <service> -w` のように `-w` を最後に置いて非表示のプロンプトで入力する。値を引数に書くとシェル履歴と `ps` に残る。既存の項目を更新するときは `-U` を付ける。
1. 注入は引数ではなく環境変数で行う（例: `TOKEN="$(security find-generic-password -a "$USER" -s <service> -w)" <cmd>`）。親のシェルへ `export` しない。
1. ログイン中の Keychain は、同じ OS ユーザーで動くプロセスが `security` コマンドで読み出せる。AI エージェントはコンテナや専用 OS ユーザーで隔離するか、`security` の実行を拒否設定に入れる（[ai-isolation-and-wrapper.md](ai-isolation-and-wrapper.md)）。

### 優先 4 の条件

1. `mktemp` で `$TMPDIR` に作り（作成時から `0600`）、`trap 'rm -f "$f"' EXIT` で終了時に必ず消す。`~/.config/` などの恒久的な場所には置かない。
1. ツールが作業ディレクトリ内のファイルしか読めないとき（`wrangler dev` の `.dev.vars` など）だけ、`.gitignore` 済み・`0600` で置き、作業後に消す。`gsec pull` と `gsec set --pull` はこの場合に限って使う。
1. 案には、優先 1〜3 を使えない理由、置き場所、権限、消すタイミング、残るリスクを書く。
1. サービスアカウント鍵（JSON キー）は優先 4 でも作らない。必要に見えたら、優先 1 のなりすましか OIDC で置き換える。

## 設計・提案するときの決まり

1. 認証情報の置き場を含む案を比べるときは、上の優先順で並べ、各案の「ディスクに残るもの」を表に書く。
1. 利用者の手作業が増えても、ディスクに秘密を残さない案を優先する。手作業は秘密の値を含まない 1 行のコマンドで渡す。
1. 認証情報の置き場を決める設計は、設計メモで `kf-g-security-independent-audit-rules` の設計監査を通してからオーナー向け HTML を作って設計 OK を得、実装・設定変更はコードレビュー後に実装監査を通す（オーナー向け HTML とチャットには通過済みの監査経緯を載せず、残るリスク・トレードオフと条件を満たすときのみ「独立監査済み」バッジを載せる）。

## レビューチェックリスト

1. 平文の秘密やサービスアカウント鍵ファイルを、ホームディレクトリ（`~/.config/` など）やリポジトリに置く設計になっていないか
1. 鍵レス認証、メモリ注入、Keychain のどれかで置き換えられる箇所が残っていないか
1. 秘密の値がコマンドの引数、シェル履歴、親シェルの環境変数に残る手順になっていないか
1. 一時ファイルを置く箇所が `mktemp` と終了時の削除になっているか。作業ディレクトリ内なら `.gitignore`・`0600`・作業後の削除が書いてあるか
