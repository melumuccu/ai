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

入れるときに agent を指定する:

```sh
npx skills add melumuccu/ai -g -a claude-code -s '*' -y
```

この CLI は、`~/.claude/skills` に同じ名前の実体フォルダがあると、確認せずに消して symlink に置き換える。
手で置いたフォルダを残したいときは、先に退避する。

agent を指定せずに入れた skill や、後から増えた skill は、次のスクリプトでまとめてリンクする:

```sh
mise run link-skills-for-claude-code-dry-run  # 行う操作だけを表示する
mise run link-skills-for-claude-code
```

1. `~/.agents/skills/<skill>` を `~/.claude/skills/<skill>` へ symlink する。何度実行しても同じ結果になる。
1. 既存の実体フォルダと、別の場所を指す symlink は上書きせず、`skip` と表示する。
1. 正本から消えた skill を指す壊れた symlink は消す。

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
