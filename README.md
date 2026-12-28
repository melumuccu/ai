# skills

## Setup

`mise install` で `pre-commit` と `gitleaks` も入る。先に `mise` を使える状態にしてから進める。

```sh
mise install
mise run hooks-install
```

`hooks-install` は `pre-commit install` と `pre-commit install --hook-type pre-push` をまとめて実行する。

## Tasks

フック設定を確認する:

```sh
mise run hooks-validate
```

## @kf/lint

スキル規約を静的 lint 化した CLI。詳細は [packages/kf-lint/README.md](packages/kf-lint/README.md)。

```sh
pnpm --dir packages/kf-lint install
pnpm --dir packages/kf-lint test
```

## グローバル skill を Claude Code・Antigravity へ届ける

main にマージしたあと、この Mac で次を実行する:

```sh
scripts/sync-global-skills-for-home.sh
```

スクリプトは `npx skills add melumuccu/ai -g -a claude-code antigravity -s '*' -y` で入れ、各 agent が読む場所が `origin/main` と一致するかを確かめる。
無人でも動くため、`skills` の版はスクリプトの `SKILLS_CLI` で固定する。版を上げるときは、[scripts/t3-workflows/skill-drift-check.ts](scripts/t3-workflows/skill-drift-check.ts) の AI への指示文にある版も合わせる。
確認だけなら `--check` を付ける。不一致があれば `NG:` を出して exit 1 で終わる。

| agent | 読む場所 | 中身 |
| --- | --- | --- |
| 正本 | `~/.agents/skills/<skill>` | 実体 |
| Claude Code | `~/.claude/skills/<skill>` | 正本への symlink |
| Antigravity（`agy`） | `~/.gemini/config/skills/<skill>` | 正本への symlink |
| T3 Code の Antigravity | `~/.t3/userdata/providers/antigravity/<hash>/config/` の `skills` か `skills.json` | `~/.gemini/config/skills` への symlink、または `skills.json` の `entries[].path`（どちらもないときはスクリプトが symlink を張る） |

1. agent は必ず `claude-code` と `antigravity` の 2 つを指定する。配布先が 1 か所だと、CLI は symlink ではなくコピーを置き、正本の `~/.agents/skills` を更新しない。
1. Codex は使っていないので指定しない。
1. `npx skills update -g` と `--discover` は使わない。agent（Claude Code など）の中で実行すると、`-a` を付けない操作はその agent と `~/.agents/skills` を直接読む agent にしかリンクしないので、新しい skill が Antigravity へ届かない。スクリプトを流し直す。
1. skill を消した・改名したときは、スクリプトが `WARN:` で古い名前を出す。`npx skills remove -g <古い skill 名> -y` で外す。
1. `~/.gemini/antigravity/skills`（CLI 1.4 系の配置先）と `~/.gemini/skills`（Gemini CLI）は配布先にしない。

## 配布 skill のずれを毎日検査して直す

T3 workflow（T3 Code の Labs 機能）の `skill-drift-check` が毎日 9:30 に動く。

1. `scripts/sync-global-skills-for-home.sh --check` で検査する。`origin/main` と一致しなければ 15 分後に再検査する
1. それでもずれていれば、`scripts/sync-global-skills-for-home.sh` で同期する
1. 同期で直らない、または検査できないときは、T3 の `hq` プロジェクト（`~/hq`）で AI を 1 回起動して直す。モデルは Claude と Gemini のうち週の残量が多いほうを選ぶ。どちらも使えなければ起動しない
1. workflow が検査し直す。一致しなければ T3 Code の Workflows 画面に質問を出す。AI も `ai` のオーケストレーターへ `[要確認]` を送る

直った日は知らせない。

AI は全権限（`full-access`）で動く。してよい操作は指示文（`skill-drift-check.ts` の `REPAIR_BRIEF`）で絞るだけで、技術的な制限ではない。
使うモデルは同じファイルの `MODELS` に書く。種類ごとの最新から一番安いものを選び、新しいモデルが出たら手で替える（Haiku は、`check_model_availability.py` の許可一覧に新しい版が載るとテストが落ちる）。

正本は [scripts/t3-workflows/skill-drift-check.ts](scripts/t3-workflows/skill-drift-check.ts)。`~/projects/ai` の checkout を検査と同期に使う。

置く・更新する（symlink にしない。編集途中の内容が自動実行に入るため）:

```sh
git -C ~/projects/ai pull --ff-only
mkdir -p ~/.t3/workflows
cp ~/projects/ai/scripts/t3-workflows/skill-drift-check.ts ~/.t3/workflows/
```

本体を変えたときは `version` を上げる。未完了の実行が残っている間は、古い `version` の定義も残す。

手動で動かす（`--key` は毎回変える）:

```sh
t3 workflow start skill-drift-check --input "{\"scheduledAt\":\"$(date -u +%Y-%m-%dT%H:%M:%SZ)\"}" --key "manual-$(date +%Y%m%d-%H%M%S)"
```

- 「ずれ N 件を自動で直せなかった」と出たとき: `scripts/sync-global-skills-for-home.sh` を実行し、残った `NG:`・`WARN:` を直してから、質問で再検査を選ぶ
- 「検査スクリプトが古い、または編集中」と出たとき: `git -C ~/projects/ai diff origin/main -- scripts/sync-global-skills-for-home.sh` で差分を確かめてから `pull --ff-only` する
- 止めるとき: 未完了の実行を `t3 workflow cancel <run>` で止め、`~/.t3/workflows/skill-drift-check.ts` を消す

## サブエージェント 設定の sync 方法

### Cursor

以下を実行 -> ~/.cursor/.agents ディレクトリに sync される

```
scripts/sync-agents-for-cursor.sh
```

## Cursor hooks

日本語校正 hook の手順は [.agents/hooks/ai-ja-readability/README.md](.agents/hooks/ai-ja-readability/README.md) にある。

## (PJ ごとに要対応) marketingskills カスタマイズ

グローバル skills として入れた coreyhaines31/marketingskills 向け。
正本は `.agents/custom/coreyhaines31/marketingskills/`。
コピー先は skill が読むパス（プロジェクトの `.agents/` と `~/marketing-plans/`）。

```
scripts/sync-marketingskills-custom-for-local.sh --project /path/to/product-repo
```
