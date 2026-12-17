# 課題の振り分けとスレッド運用

依頼を受けたら「自分で対応する（疎通管理）」か「`t3_thread_launch` で新規作業スレッドへ委譲する」かを決める。

| 依頼の種類 | 対応先 |
|---|---|
| 状況確認、作業一覧の整理、他スレッドへの連絡・軽量化リセット、完了スレッドの整理、窓口への報告 | 自分で対応する（疎通管理） |
| 調査、レビュー、ドキュメント・アーティファクト作成、実装・PR 作成、本番反映など新規作業すべて | `t3_thread_launch` |

## 自分で対応する（疎通管理）

1. 状況確認は `t3_thread_read({ threadId, limit: 3, runLimit: 1, maxCharsPerItem: 800 })` を使う。
1. 完了したスレッドは `t3_thread_organize({ threadId, action: "settle" })` で整理する。
1. **窓口からの回答・対応完了の転送**: 窓口から利用者の回答（先頭の読み込み指示の次の段落が `[回答] <タグ> <要約> | 元スレッド: <link>`。タグは省かれることがある。`[判断]` の選択・`[目視]` の完了・`[停止]` への対応・質問を含む）が届いたら、作業一覧の該当 `thread` へ `t3_thread_send({ threadId, mode: "queue", message })` で転送し、作業一覧の状態を `進行中` に戻す（`上げ済み:` を消す）。[判断] の選択は記号と選択肢の中身（`A. <選択肢>`）の両方を削らずに渡す。`元スレッド` が自分自身（オーケストレーター自身の [判断]・[停止] への答え）なら転送せず、自分で受けて続ける。
1. **放置スレッドの軽量化（`[軽量化]` 受信時）**: 作業スレッドから放置タイマー発火による `[軽量化]` と引き継ぎメモを受けたら、その同じ作業スレッドへ `t3_thread_send({ threadId: <作業スレッドID>, mode: "queue", freshContext: true, message: "<引き継ぎメモ＋待機中の質問・確認事項>（質問ツールは呼ばず、利用者の返答を待ってターンを終える）" })` を送る。スレッド URL を変えずに文脈だけを 30〜40k へリセットでき、窓口への再通知は不要。

## t3_thread_launch（新規作業スレッド）

1. `projectId` は `t3_project_list` で探す。未登録なら利用者に登録を頼む。
1. `workspaceStrategy`:
   - 読み取り専用の調査・レビュー・監査: `{ type: "root" }`
   - ファイル変更・PR 作成: `{ type: "worktree", branch: "<ブランチ名>", baseRef: "origin/main", startFromOrigin: true }`（未 push の依存があるときだけローカルの基準ブランチ・`startFromOrigin: false`）
1. `modelSelection` は [child-brief.md](child-brief.md) の「モデルと思考量」節どおり Mem0 の方針と `orchestrator_capabilities` で決める。
1. `message` は [child-brief.md](child-brief.md) の型で作る。チェックアウト手順は書かない。作業一覧に repo 固有のマージ前条件・追加監査の記載があれば、完了条件へ転記する。
1. 起動後、返ってきた `link` を作業一覧（[ledger.md](ledger.md)）へ 1 行足す。
