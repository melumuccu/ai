# .agents ディレクトリ

AI エージェントに関する設定・スキル・フックの正本を配置する。

## ディレクトリ構成

```
.agents/
├── _back/             ... 退役・退避した skills（配信対象外）
├── custom/            ... 外部 skills 向けカスタマイズの正本
├── hooks/             ... Cursor hook 実装の正本（利用時は ~/.cursor/hooks へコピー）
├── on-demand-skills/  ... 低頻度スキル（配信対象外。Mem0 経由で必要時のみ直接参照）
├── rules/             ... ルールの設定ファイル
├── skills/            ... 常時グローバル配信するスキル・コマンド
└── *.md               ... エージェントの設定ファイル
```

### Cursor hooks（日本語校正）

`.agents/hooks/ai-ja-readability/` を正本とし、`install-to-cursor.sh` で `~/.cursor/hooks` に展開する。詳細は同ディレクトリの README を参照。
