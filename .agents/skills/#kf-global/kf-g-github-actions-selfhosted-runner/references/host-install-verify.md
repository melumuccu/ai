# runner を入れる・確かめる

この skill の `scripts/install.sh`・`scripts/verify.sh` を Mac で打つ。runner の登録・常駐はここが正本。

## 前提

1. Mac のログインユーザ(管理者)で打つ。`sudo` は付けない。中で管理者のパスワードを聞かれる
1. repo が private である(public なら install.sh が止まる。[host-isolation.md](host-isolation.md) の「private の repo だけ」)
1. `gh` にログインしている(`gh auth status`)。repo の admin 権限がある
1. この skill が global install されている(`~/.agents/skills/kf-g-github-actions-selfhosted-runner/`)
1. その repo の Actions 画面で、job が動いていない
1. 先に [host-isolation.md](host-isolation.md) の「移す前に workflow を読む」を済ませる

## やること(install.sh)

```mermaid
flowchart LR
  A[1 専用ユーザを作る] --> B[2 前の LaunchAgent を止める] --> C[3 runner を置く] --> D["4 登録(--replace)"] --> E[5 LaunchDaemon で起こす] --> F["6 前のフォルダを ~/projects/_back/ へ"]
```

何度打ってもよい。できている所は飛ばす。最初に起動ディスクの空きを出す(runner ごとに `_work/_tool` が増える)。

## 打つ

例は `melumuccu/hacksaw-shop`。別の repo は `melumuccu/hacksaw-shop` をその repo に替える。

入れる:

```fish
bash ~/.agents/skills/kf-g-github-actions-selfhosted-runner/scripts/install.sh melumuccu/hacksaw-shop
```

確かめる(何も変えない。全部 ✅ ならよい):

```fish
bash ~/.agents/skills/kf-g-github-actions-selfhosted-runner/scripts/verify.sh melumuccu/hacksaw-shop
```

外付けディスクなど、届いてはいけないパスを足して確かめる:

```fish
env VERIFY_DENY_PATHS=/Volumes/1TB_Immich bash ~/.agents/skills/kf-g-github-actions-selfhosted-runner/scripts/verify.sh melumuccu/hacksaw-shop
```

## 既定値と上書き

| 環境変数 | 既定値 |
| --- | --- |
| `RUNNER_NAME` | `macstudio-<repo>` |
| `RUNNER_LABELS` | `self-hosted,macOS,ARM64,<repo>` |
| `OLD_DIR` | `~/projects/_github-selfhosted-actions-runner/<repo>` |
| `BACKUP_ROOT` | `~/projects/_back` |

専用ユーザとその置き場は上書きできない(名前のずれを作らないため)。

| 項目 | 値 |
| --- | --- |
| 専用ユーザ | `_ghrunner-<repo>`(31 文字まで) |
| ホーム | `/Users/_ghrunner-<repo>` |
| runner の置き場 | `/Users/_ghrunner-<repo>/<repo>` |

別の名前で作ってしまったときは、verify.sh が ❌ で止まる。下の「専用ユーザの名前を変える・外す」で既定の名前へ移す。

## verify.sh が見ること

| 区分 | 中身 |
| --- | --- |
| repo | private である |
| 専用ユーザ | ある、`staff`・`admin` に入っていない |
| runner | LaunchDaemon が読み込まれている、`Runner.Listener` が専用ユーザの UID で動いている、前の LaunchAgent と plist が無い |
| 届かない | ログインユーザのホーム・`~/projects`・Keychain・`~/.ssh`・Docker、`VERIFY_DENY_PATHS` |
| 他の repo | ほかの `_ghrunner*` ユーザのホーム |

## 状態を見る・止める・起こす

`<label>` は `actions.runner.<owner>-<repo>.macstudio-<repo>`。例は `melumuccu/hacksaw-shop`。

```fish
sudo launchctl print system/actions.runner.melumuccu-hacksaw-shop.macstudio-hacksaw-shop
```

```fish
sudo launchctl bootout system/actions.runner.melumuccu-hacksaw-shop.macstudio-hacksaw-shop
```

```fish
sudo launchctl bootstrap system /Library/LaunchDaemons/actions.runner.melumuccu-hacksaw-shop.macstudio-hacksaw-shop.plist
```

ログは `/Users/_ghrunner-<repo>/runner.stdout.log`・`runner.stderr.log` と `/Users/_ghrunner-<repo>/<repo>/_diag/`。

## 専用ユーザの名前を変える・外す

名前は書き換えず、新しいユーザを作って移し、古いユーザを片付ける。macOS のユーザ名を書き換えると、ホームのパス・LaunchDaemon・runner の設定に古い名前が残るため。

```mermaid
flowchart LR
  A["install.sh <owner>/<repo><br/>新しいユーザで登録し直す"] --> B["verify.sh <owner>/<repo><br/>全部 ✅"] --> C["retire-user.sh <古いユーザ><br/>ホームを控えへ移して消す"]
```

| 段 | 何が起きるか |
| --- | --- |
| install.sh | 新しいユーザを作り、runner を置き、同じ名前で `--replace` 登録する。LaunchDaemon の plist を新しいユーザで書き直し、古いユーザの runner を止めて新しいほうを起こす |
| verify.sh | 新しいユーザで動いていることと、古いユーザのホームに届かないことを見る |
| retire-user.sh | 古いユーザで動く LaunchDaemon・プロセスが無いことを確かめ、ホームを `~/projects/_back/runner-user-<ユーザ>-<日時>` へ移し、ユーザとグループを消す。`y` を打ったときだけ消す |

前提は「入れる」と同じ(job が動いていない時間に打つ)。`_work/_tool` の cache は新しいユーザで取り直すので、次の 1 回目の job は遅い。

例(melumuccu/my-assistants の `_ghrunner` を `_ghrunner-my-assistants` へ):

```fish
bash ~/.agents/skills/kf-g-github-actions-selfhosted-runner/scripts/install.sh melumuccu/my-assistants
```

```fish
bash ~/.agents/skills/kf-g-github-actions-selfhosted-runner/scripts/verify.sh melumuccu/my-assistants
```

```fish
bash ~/.agents/skills/kf-g-github-actions-selfhosted-runner/scripts/retire-user.sh _ghrunner
```

## 気をつけること

- `RUNNER_VERSION` は最初に置く版。runner は自分で新しい版に上がる
- 前の runner のフォルダは消さず `~/projects/_back/` へ移す。中の認証情報は `--replace` で無効になっている
- ログインユーザの `~/.cache/<repo>/`(前の `.env` の cache)は使われなくなる。要らなければ `~/projects/_back/` へ移す
