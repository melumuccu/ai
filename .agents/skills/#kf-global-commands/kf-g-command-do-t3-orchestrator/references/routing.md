# 課題の振り分けとセッション分割

依頼を受けたら「自分で対応する（疎通管理）」か「`t3_thread_launch` で新規作業スレッドへ委譲する」かを決める。

| 依頼の種類 | 対応先 |
|---|---|
| 状況確認、作業一覧の整理、他スレッドへの連絡・軽量化リセット、完了スレッドの整理、窓口への報告 | 自分で対応する（疎通管理） |
| 調査、レビュー、ドキュメント・アーティファクト作成、実装・PR 作成、本番反映など新規作業すべて | `t3_thread_launch` |

## 自分で対応する（疎通管理）

1. 状況確認は `t3_thread_read({ threadId, limit: 3, runLimit: 1, maxCharsPerItem: 800 })` を使う。
1. 完了したスレッドは `t3_thread_organize({ threadId, action: "settle" })` で整理する。
1. **放置スレッドの軽量化（`[軽量化]` 受信時）**: 作業スレッドから放置タイマー発火による `[軽量化]` と引き継ぎメモを受けたら、その同じ作業スレッドへ `t3_thread_send({ threadId: <作業スレッドID>, mode: "queue", freshContext: true, message: "<引き継ぎメモ＋待機中の質問・確認事項>（質問ツールは呼ばず、利用者の返答を待ってターンを終える）" })` を送る。スレッド URL を変えずに文脈だけを 30〜40k へリセットでき、窓口への再通知は不要。

## t3_thread_launch（新規作業スレッド）

1. `projectId` は `t3_project_list` で探す。未登録なら利用者に登録を頼む。
1. `workspaceStrategy`:
   - 読み取り専用の調査・レビュー・監査・PR 監視兼デプロイ: `{ type: "root" }`
   - ファイル変更・PR 作成: `{ type: "worktree", branch: "<ブランチ名>", baseRef: "origin/main", startFromOrigin: true }`（未 push の依存があるときだけローカルの基準ブランチ・`startFromOrigin: false`）
1. `message` は [child-brief.md](child-brief.md) の型で作る。チェックアウト手順は書かない。
1. 起動後、返ってきた `link` を作業一覧（[ledger.md](ledger.md)）へ 1 行足す。

## PR マージ待ちのバトンタッチ（[マージ可] 受信時）

実装で肥大化した作業スレッドをマージ待ちのまま放置しないため、実装スレッドと「監視兼本番反映スレッド」を分離する。

1. 実装スレッドから `[マージ可]`（5 行の引き継ぎメモ付き）が届いたら、実装スレッドを `t3_thread_organize({ threadId, action: "settle" })` で閉じる。
1. `t3_thread_launch` で **監視兼本番反映スレッド** を立てる。
   - `projectId`: 対象 repo のプロジェクト
   - `workspaceStrategy`: `{ type: "root" }`
   - `modelSelection`: `{ "provider": "antigravity", "instanceId": "antigravity", "model": "gemini-4-neon", "options": { "thought_level": "medium" } }`
   - `runtimeMode`: `"full-access"`
   - `title`: `反映待ち: <課題の要約>`
   - `message`: [child-brief.md](child-brief.md) の「PR 監視兼本番反映スレッドの型」に引き継ぎメモを埋める
1. 作業一覧の該当行を新しい監視兼反映スレッドの `link`・`マージ待ち` へ差し替え、窓口へ `[マージ可]` を上げる（`スレッド:` には監視兼反映スレッドの `link` を書く）。
