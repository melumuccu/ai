# merge 前の前提条件と troubleshooting

## 順序（必須）

1. repo が private であることを確かめる（`gh api repos/<owner>/<repo> --jq .private` が `true`）。public なら self-hosted を使わない
1. host 側で runner を登録し、label を設定する
2. Settings → Actions → Runners で `<runner-name>` が Online であることを確認する
3. その後に workflow を merge する

**runner 側 label 未設定のまま workflow だけ merge すると、job がずっと queue 待ちになる。**

## host 運用手順

runner の専用ユーザ作成、GitHub 登録、LaunchDaemon 常駐は本 skill の `scripts/install.sh` が正本。手順は [host-install-verify.md](host-install-verify.md)。

- 新 repo 追加: `install.sh <owner>/<repo>` → `verify.sh <owner>/<repo>` が全部 ✅
- workflow 更新: [label-workflow-runs-on.md](label-workflow-runs-on.md)

## label 一致の確認

| 確認箇所 | 期待値 |
|----------|--------|
| `config.sh --labels` | `self-hosted,macOS,ARM64,<repo-slug>` |
| workflow `runs-on` | `[self-hosted, <repo-slug>]` |
| GitHub Settings → Runners | runner 名 `macstudio-<repo-slug>`、label `<repo-slug>` 表示 |

## troubleshooting: queue 待ち

**症状**: job が `Queued` のまま進まない。runner ログに job が来ない。

**原因候補**:

1. workflow の `<repo-slug>` label が runner の `--labels` と不一致
2. runner プロセスが停止（`sudo launchctl print system/actions.runner.<owner>-<repo>.macstudio-<repo>`）
3. 別 repo の runner に job が流れる設定になっていない（label なし `runs-on: self-hosted` は避ける）

**対処**:

1. Settings → Actions → Runners で label 一覧を確認
2. 不一致なら `install.sh <owner>/<repo>` を打ち直す(`RUNNER_LABELS` を確認。登録済みなら専用ユーザで `./config.sh remove` してから)
3. workflow の `runs-on` を `[self-hosted, <repo-slug>]` に修正

## 動作確認

```bash
gh workflow run <workflow-name> --repo <owner>/<repo> --ref main
gh run list --repo <owner>/<repo> --workflow <workflow-name> --limit 1
```

GitHub Actions 画面で runner 名が `macstudio-<repo-slug>` になっていることを確認する。
