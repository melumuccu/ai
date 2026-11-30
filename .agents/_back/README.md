# `.agents/_back`

最近使っていない skills の退避先。しばらく様子を見てから削除する。

ここにある skills は配信しない。

- `.claude-plugin/marketplace.json` の `skills` からは外してある。
- 外部 skill の lock エントリは [`skills-lock.json`](skills-lock.json) へ移した。ルートの `skills-lock.json` に残すと、同期スクリプトの check が落ち、`skills update` で復活する。

## 元に戻す手順

1. skill のディレクトリを `.agents/skills/` 配下の元の場所へ戻す。
1. `.claude-plugin/marketplace.json` の該当 plugin の `skills` へエントリを足す。
1. 外部 skill なら、[`skills-lock.json`](skills-lock.json) のエントリをルートの `skills-lock.json` へ戻し、`mise run sync-external-skills` を実行する。
