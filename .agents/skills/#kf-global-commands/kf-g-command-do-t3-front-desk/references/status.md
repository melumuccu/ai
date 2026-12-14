# 状況を答える

「状況は？」と聞かれたときだけ、住所録の各 repo の作業一覧と、一覧に載っている未完了スレッドだけを読み直して答える。誰も起こさない。

## 手順

1. [address-book.md](address-book.md) の住所録から repo 名と `作業一覧:` の `project` を得る。
1. repo ごとに `list_memories(project: <project>, kind: "status")` を並べて呼び、`key: "t3-orchestrator"` の作業一覧を読む。
1. 各作業一覧に載っている未完了の作業スレッドだけを対象に、`t3_thread_read({ threadId, limit: 3, runLimit: 1, maxCharsPerItem: 800 })` を並べて呼び、最新の状態を確かめる。
1. 利用者待ち（`判断待ち`・`マージ待ち`・`目視待ち`・`停止`、または質問・エラーで停止中）の案件を抽出し、[pending.md](pending.md) の正本（`global/t3-pending`）を最新状態へ同期する。
1. 各 repo の作業一覧（`t3-orchestrator`）は書き換えない。

## 返し方

1. 利用者待ちの案件は表に書かず、末尾の [pending.md](pending.md) 未対応一覧へまとめる。
1. 残りの `差し戻し中`・`進行中` を表で返す（列: repo、課題、状態、待っていること、`link`）。どちらもなければ表を省く。
1. 作業一覧とスレッドの実態が食い違うときは、スレッドの実態を優先し食い違いを注記する。
