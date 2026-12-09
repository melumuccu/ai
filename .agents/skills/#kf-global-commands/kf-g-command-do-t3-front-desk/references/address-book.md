# 住所録（Mem0 status）

窓口とオーケストレーターが互いの `threadId` を知るための対応表を、Mem0 の status に 1 件だけ持つ。
書き換えるのは窓口だけにする。オーケストレーターは読むだけにする。

## 置き場

1. `project` は `global`、`kind` は `status`、`key` は `t3-hq` にする。
1. `list_memories` に `project: "global"` と `kind: "status"` を渡し、`key` が `t3-hq` の記憶を探す。
1. なければ `add_memory` で作る。あれば `update_memory` で全体を書き直す。

## 書く内容

```text
窓口: <窓口の threadId> | <窓口の link>
- <repo 名> | orchestrator: <threadId> | <link>
```

1. repo 名は、GitHub の repo 名（`ai`、`coding-ai` など）にする。各オーケストレーターの作業一覧の `project` と同じ値になる。
1. 1 つの repo に 1 つのオーケストレーターだけを書く。

## 書き換えるとき

1. 窓口として呼ばれた直後に、`窓口:` の行を自分の `threadId` と `link` に書き換える。
1. オーケストレーターを立てたとき、行を足す。
1. オーケストレーターが応答しない、または消えたとわかったときは、新しく立て直して行を書き換える。新しいオーケストレーターには、前の作業一覧（Mem0 の `project: <repo 名>`、`key: t3-coordinator`）を引き継がせる。
