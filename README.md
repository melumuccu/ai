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
確認だけなら `--check` を付ける。不一致があれば `NG:` を出して exit 1 で終わる。

| agent | 読む場所 | 中身 |
| --- | --- | --- |
| 正本 | `~/.agents/skills/<skill>` | 実体 |
| Claude Code | `~/.claude/skills/<skill>` | 正本への symlink |
| Antigravity（`agy`） | `~/.gemini/config/skills/<skill>` | 正本への symlink |
| T3 Code の Antigravity | `~/.t3/userdata/providers/antigravity/<hash>/config/skills` | `~/.gemini/config/skills` への symlink（ないときはスクリプトが張る） |

1. agent は必ず `claude-code` と `antigravity` の 2 つを指定する。配布先が 1 か所だと、CLI は symlink ではなくコピーを置き、正本の `~/.agents/skills` を更新しない。
1. Codex は使っていないので指定しない。
1. `npx skills update -g` と `--discover` は使わない。agent（Claude Code など）の中で実行すると、`-a` を付けない操作はその agent と `~/.agents/skills` を直接読む agent にしかリンクしないので、新しい skill が Antigravity へ届かない。スクリプトを流し直す。
1. skill を消した・改名したときは、スクリプトが `WARN:` で古い名前を出す。`npx skills remove -g <古い skill 名> -y` で外す。
1. `~/.gemini/antigravity/skills`（CLI 1.4 系の配置先）と `~/.gemini/skills`（Gemini CLI）は配布先にしない。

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
