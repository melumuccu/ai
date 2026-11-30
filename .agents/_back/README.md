# `.agents/_back`

最近使っていない skills の退避先。しばらく様子を見てから削除する。

ここにある skills は配信しない。

- `.claude-plugin/marketplace.json` では、各 plugin の `//skills` に退避した skill を残す。Claude Code は未知の field を読み込み時に無視するため、`skills` から外した状態と同じになる。
- 外部 skill の lock エントリは [`skills-lock.json`](skills-lock.json) へ移した。ルートの `skills-lock.json` に残すと、同期スクリプトの check が落ち、`skills update` で復活する。

## 元に戻す手順

1. skill のディレクトリを `.agents/skills/` 配下の元の場所へ戻す。
1. `.claude-plugin/marketplace.json` の `//skills` から `skills` へエントリを戻す。
1. 外部 skill なら、[`skills-lock.json`](skills-lock.json) のエントリをルートの `skills-lock.json` へ戻し、`mise run sync-external-skills` を実行する。
