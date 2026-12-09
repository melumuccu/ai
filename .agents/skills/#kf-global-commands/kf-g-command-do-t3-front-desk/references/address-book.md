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
- <repo 名> | orchestrator: <threadId> | <link> | 作業一覧: <project>
```

1. repo 名は、GitHub の repo 名（`ai`、`coding-ai` など）にする。
1. `作業一覧:` は、そのオーケストレーターの作業一覧（Mem0 の `key: t3-orchestrator`）の `project` を書く。ふつうは repo 名で、repo でない作業ディレクトリで動くオーケストレーターは `global` になる。
1. 1 つの repo に 1 つのオーケストレーターだけを書く。

## 自分の threadId と link

1. `threadId` は、shell で `echo "$T3CODE_THREAD_ID"` を実行して得る。プロバイダー独自の会話 ID（Antigravity の Conversation ID など）は使わない。
1. `link` は、その `threadId` を `t3_thread_read` に渡して返ってきた `link` を使う。推測で書かない。

## 書き換えるとき

1. 書き換える前に必ず今の住所録を読み、変える行以外はそのまま残して全体を書き直す。
1. 窓口として呼ばれた直後に、`窓口:` の行を自分の `threadId` と `link` に書き換える。
1. オーケストレーターを立てたとき、行を足す。`作業一覧:` は repo 名にする。複数の repo で立てたときは、全部立て終えてから 1 回の `update_memory` でまとめて書く。
1. 利用者から既存の親スレッドをオーケストレーターとして使うよう言われたら、新しく立てず、その `threadId`・`link`・`作業一覧:` を行に足す。`作業一覧:` は、`list_memories` で `key` が `t3-orchestrator`（なければ `t3-coordinator`）の作業一覧を探し、見つかった `project` を書く。
1. オーケストレーターが応答しない、または消えたとわかったときは、[directive.md](directive.md) の「オーケストレーターを立てる」で引き継ぎとして立て直し、行を書き換える。新しい行の `作業一覧:` は repo 名にする。
