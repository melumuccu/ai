# runner を専用ユーザで動かす

## private の repo だけ

self-hosted runner は **private の repo だけ**で使う。public の repo では絶対に使わない。

| | private | public |
| --- | --- | --- |
| PR を出せる人 | collaborator だけ | だれでも(fork から) |
| self-hosted runner | 使う | **使わない**。`ubuntu-latest` |

public の repo に self-hosted runner をつなぐと、だれでも fork から PR を出し、workflow を書き換えて Mac Studio でコードを動かせる。専用ユーザで分けても、ネットワーク・CPU・ディスク・他の外付けディスクには届くので、守りきれない(GitHub の公式ドキュメントも private の repo だけで使うよう勧めている: https://docs.github.com/en/actions/hosting-your-own-runners/managing-self-hosted-runners/about-self-hosted-runners#self-hosted-runner-security)。

- `install.sh` と `verify.sh` は、repo が private でなければ止まる(❌)
- private の repo を public にするときは、**先に** runner を外し、self-hosted の job を `ubuntu-latest` へ移す

## なぜ専用ユーザか

PR のコードや Dependabot が上げた依存の install スクリプトは、runner を動かすユーザの権限で動く。ログインユーザで動かすと、次に届く(melumuccu/my-assistants の監査 #247 の H2)。

| 届く先 | 専用ユーザにすると |
| --- | --- |
| Keychain(Bitwarden の鍵などの秘密) | ログインユーザのホームの中なので届かない |
| `~/projects`・`~/.ssh`・gh / wrangler のログイン | 同上 |
| Docker Desktop(`/var/run/docker.sock` はホームの中を指す) | 同上 |
| 外付けディスク(所有者が無効だと誰でも読める) | ディスクの所有者を有効にし、一番上を 750 にする(下の「外付けディスク」) |

## 決まり

| 項目 | 値 |
| --- | --- |
| ユーザ・グループ | `_ghrunner-<repo-slug>`。UID/GID は 450〜499 の空き。`staff`・`admin` に入れない。`UserShell /usr/bin/false`、`Password '*'`、`IsHidden 1` |
| 分け方 | **repo ごとに 1 ユーザ**。同居させると、ある repo の PR が別の repo の runner の登録情報(`.credentials`)や cache を書き換えられる |
| ホーム | `/Users/<user>`(700) |
| runner の置き場 | `/Users/<user>/<repo-slug>` |
| 常駐 | `/Library/LaunchDaemons/actions.runner.<owner>-<repo>.macstudio-<repo>.plist`。`UserName`・`GroupName` が専用ユーザ、`KeepAlive`、`HOME` を明示 |
| 登録 | registration token で `config.sh --replace`。同じ名前・label なので workflow は変えなくてよい |
| `.path` | `/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin`(ログインユーザのホームの中は入れない) |
| `.env` | `LANG`・`HOME` だけ。cache の場所は workflow が `RUNNER_TOOL_CACHE` で指定する |
| 前の runner | `svc.sh stop`・`svc.sh uninstall` の後、フォルダを `~/projects/_back/` へ移す(消さない) |

## 専用ユーザでは使えないもの

| もの | 代わり |
| --- | --- |
| Docker Desktop | その job を `ubuntu-latest` へ移す |
| Keychain・コード署名(Xcode) | 専用ユーザ側に署名用の Keychain を作る。方針は repo ごとに先に決める |
| ログインユーザの mise・nvm の node など | job で mise-action を使って入れる。checkout しない job は [cache-job-lightweight-pattern.md](cache-job-lightweight-pattern.md) の「checkout しない cleanup 系」 |
| ログインユーザの `~/.cache/<repo>` | workflow の bootstrap で `RUNNER_TOOL_CACHE` の下にする([cache-bootstrap-runner-tool-cache.md](cache-bootstrap-runner-tool-cache.md)) |

## 移す前に workflow を読む

`.github/workflows/*.yml` で次を探し、上の「代わり」に直してから runner を移す。

1. `docker`・`container:`・`services:`
1. `xcodebuild`・`codesign`・`security`・`fastlane`
1. `~/`・`$HOME`・`gh `(ログインユーザのログインを前提にしていないか)
1. checkout も mise-action も無いのに `node`・`npx`・`pnpm` を呼ぶ step

## 外付けディスク

所有者が無効の外付けディスクは、どのユーザからも読み書きできる。runner から届かせたくないディスクは、所有者を有効にし、一番上をログインユーザだけにする。`<login-user>` は Mac のユーザ名、`<volume>` はディスクのパス。

```fish
sudo diskutil enableOwnership <volume>
```

```fish
sudo chown <login-user>:staff <volume>
```

```fish
sudo chmod 750 <volume>
```

確かめるときは `verify.sh` に `VERIFY_DENY_PATHS=<volume>` を渡す([host-install-verify.md](host-install-verify.md))。

## ほかのユーザ

`staff` に入っているユーザは、ログインユーザのホーム(750・staff)を読める。用途の分からないユーザがいたら、消す・`staff` から外す・そのまま、のどれにするかを持ち主に決めてもらう。
