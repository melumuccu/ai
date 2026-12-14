# runner の命名と label

runner 名・label・workflow の `runs-on` をそろえる決まり。runner の install・常駐は [host-install-verify.md](host-install-verify.md)、cache は [cache-overview.md](cache-overview.md) が担当する。

## 使う場面

- bootstrap で CI = Mac Studio self-hosted を **適用** するとき
- `.github/workflows/*.yml` を新規作成・改修するとき
- reusable workflow 内 job の `runs-on` を決めるとき
- self-hosted job が queue 待ちのまま進まないとき

## 前提

- Mac Studio（Apple Silicon / arm64）上の **repo 専用** self-hosted runner
- 1 repo = 1 runner プロセス。`<repo-slug>` label で workflow から runner を指定する
- runner は repo 専用の macOS ユーザで動かす([host-isolation.md](host-isolation.md))

## 命名規約（要約）

| 概念 | 規約 | 例 |
|------|------|-----|
| `<repo-slug>` | GitHub リポジトリ名（kebab-case） | `gitdoc-v2`, `hacksaw-shop` |
| `<label>` | `<repo-slug>` と同一 | `gitdoc-v2` |
| `<runner-name>` | `macstudio-<repo-slug>` | `macstudio-gitdoc-v2` |
| config.sh labels | `self-hosted,macOS,ARM64,<repo-slug>` | — |
| 専用ユーザ | `_ghrunner-<repo-slug>`(31 文字まで) | `_ghrunner-gitdoc-v2` |
| workflow `runs-on` | `[self-hosted, <repo-slug>]` | 必須 |

## 読み進め方

1. `runs-on` 記述と reusable workflow → [label-workflow-runs-on.md](label-workflow-runs-on.md)
2. merge 前確認と troubleshooting → [label-runner-prerequisites.md](label-runner-prerequisites.md)
3. cache bootstrap / mise 分割 → [cache-overview.md](cache-overview.md)

## 共通チェック

- host 側 runner 登録が **workflow merge より先** か
- self-hosted で動かす **すべての job**（reusable 内含む）が `runs-on: [self-hosted, <repo-slug>]` か
- runner の `--labels` に `<repo-slug>` が含まれるか（Settings → Actions → Runners）
- cache 最適化が必要なら sibling skill の bootstrap step があるか

## 並列実行

- 1 runner プロセス = 同時 1 job
- repo ごとにプロセスを分ければ **repo 間は並列可**（例: gitdoc-v2 + hacksaw-shop 同時 CI）
- **同一 repo 内**の複数 job は 1 台 runner なら queue 待ち
