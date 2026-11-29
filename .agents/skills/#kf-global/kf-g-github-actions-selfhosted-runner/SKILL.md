---
name: kf-g-github-actions-selfhosted-runner
description: Use when setting up, migrating, or authoring GitHub Actions workflows for repository-specific self-hosted runners on the Mac Studio. Covers running each runner as its own dedicated macOS user via LaunchDaemon with install and verify scripts, runner name and runs-on label conventions, and RUNNER_TOOL_CACHE with mise and pnpm caching. Self-hosted runners are for private repositories only; never use them for public repositories.
---

# GitHub Actions self-hosted runner(Mac Studio)

Mac Studio の repo 専用 self-hosted runner を、専用ユーザで入れ、label で呼び、cache で速くするための決まり。SKILL.md は目次で、詳細は references を読む。

**self-hosted runner は private の repo だけで使う。public の repo では絶対に使わず、`ubuntu-latest` にする**(理由は [host-isolation.md](references/host-isolation.md) の「private の repo だけ」)。

## 参照ファイル

- [references/overview.md](references/overview.md) — 着手時: 全体像の図と用語を確かめるとき
- [references/host-isolation.md](references/host-isolation.md) — runner を入れる・移す前: 専用ユーザの決まりと、専用ユーザで使えないもの
- [references/host-install-verify.md](references/host-install-verify.md) — runner を入れる・移す・専用ユーザの名前を変えるとき: `scripts/install.sh`・`scripts/verify.sh`・`scripts/retire-user.sh` の打ち方
- [references/label-naming.md](references/label-naming.md) — workflow を書くとき: runner 名・label・並列実行
- [references/label-workflow-runs-on.md](references/label-workflow-runs-on.md) — `runs-on`・reusable workflow・gitleaks の `on:`
- [references/label-runner-prerequisites.md](references/label-runner-prerequisites.md) — merge 前の確認と queue 待ちの対処
- [references/cache-overview.md](references/cache-overview.md) — workflow を速くするとき: 採用パターンと計測の目安
- [references/cache-bootstrap-runner-tool-cache.md](references/cache-bootstrap-runner-tool-cache.md) — `RUNNER_TOOL_CACHE` の bootstrap
- [references/cache-mise-ci-config-split.md](references/cache-mise-ci-config-split.md) — workflow ごとの `mise.*.toml`
- [references/cache-job-lightweight-pattern.md](references/cache-job-lightweight-pattern.md) — cleanup などの軽い job、checkout しない job
- [references/cache-anti-patterns.md](references/cache-anti-patterns.md) — 採用しなかった変更
- [references/cache-measurement-and-verification.md](references/cache-measurement-and-verification.md) — 計測と warm run の比較

## 読み進め方

1. 必ず最初に repo が private かを確かめる(`gh api repos/<owner>/<repo> --jq .private` が `true`)。`false` なら self-hosted を使わず、`ubuntu-latest` にして終える
1. [overview.md](references/overview.md) で、どの領域(host・label・cache)の作業かを決める
1. runner を入れる・移すときは、[host-isolation.md](references/host-isolation.md) で workflow を読んでから [host-install-verify.md](references/host-install-verify.md) の手順を出す
1. workflow を書くときは、[label-naming.md](references/label-naming.md) と [cache-overview.md](references/cache-overview.md) を開く
1. 下の「最終チェック」で完了を判定する

## 最終チェック

1. repo が private で、self-hosted の job を持つ repo に public のものが無い
1. runner が `_ghrunner-<repo-slug>` の LaunchDaemon で動き、`verify.sh` が全部 ✅
1. self-hosted のすべての job が `runs-on: [self-hosted, <repo-slug>]`
1. host の runner 登録が workflow の merge より先
1. Docker・Keychain・ログインユーザのホームを前提にした self-hosted job が無い
1. bootstrap step が `RUNNER_TOOL_CACHE` を使い、mise-action が `cache: false`
