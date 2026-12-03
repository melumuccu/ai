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

## グローバル skill を Claude Code へ届ける

`npx skills add -g` は skill の正本を `~/.agents/skills` に置き、選んだ agent のディレクトリへ symlink を張る。
Claude Code は `~/.claude/skills` しか読まないので、agent に `claude-code` を含めないと届かない。

入れるときに、`claude-code` と `~/.agents/skills` を読む agent（`codex` など）を両方指定する:

```sh
npx skills add melumuccu/ai -g -a claude-code codex -s '*' -y
```

1. `-a claude-code` だけだと配布先が 1 か所になり、CLI は symlink ではなくコピーを `~/.claude/skills` に置く。正本の `~/.agents/skills` も更新されない。
1. `~/.claude/skills` に同じ名前の実体フォルダがあれば、CLI がそれを消して symlink に置き換える。
1. 更新は `npx skills update -g` で行う。正本が書き換わるので、symlink 先の Claude Code にもそのまま届く。
1. `update -g --discover` で増えた skill は、検出した agent へリンクされる。
   ただし、Codex など別の agent の中で実行すると、その agent にしかリンクされない。
   ターミナルか Claude Code から実行する。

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
