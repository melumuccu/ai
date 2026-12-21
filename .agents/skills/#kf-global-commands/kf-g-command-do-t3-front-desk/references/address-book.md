# 住所録（Mem0 status）

窓口とオーケストレーターが互いの `threadId` を知るための対応表を、Mem0 の status に 1 件だけ持つ。
書き換えるのは窓口だけ。オーケストレーターは読むだけにする。

## 置き場と書式

1. `project: "global"`、`kind: "status"`、`key: "t3-hq"` に置く。
1. `list_memories(project: "global", kind: "status")` で探し、なければ `add_memory`、あれば `update_memory` で全体を書き直す。

```text
窓口: <窓口の threadId> | <窓口の link> | hq: <hq プロジェクトの projectId>
- <repo 名> | orchestrator: <threadId> | <link> | 作業一覧: <project>
```

1. repo 名は GitHub の repo 名（`ai`、`coding-ai` など）、`作業一覧:` はそのオーケストレーターが使う Mem0 `project` 名にする。
1. 1 つの repo に 1 つのオーケストレーターだけを書く。
1. `hq:` は窓口がいる T3 プロジェクトの `projectId`。オーケストレーターが知らせスレッドを hq に立てるのに使う。

## 自分の threadId と link

1. `threadId` は shell で `echo "$T3CODE_THREAD_ID"` を実行して得る。プロバイダー独自の会話 ID は使わない。
1. `link` は `t3_thread_read({ threadId, limit: 1, runLimit: 1 })` が返した `thread.link` を、`hq:` は同じ結果の `thread.projectId` を使う。

## 書き換えるとき

1. 書き換える前に必ず今の住所録を読み、変える行以外はそのまま残して全体を書き直す。
1. 初期起動時は `窓口:` の行を自分の `threadId`・`link`・`hq:` に書き換える。
1. オーケストレーターを立てたとき・引き継いだときは該当行を追加・更新する。
