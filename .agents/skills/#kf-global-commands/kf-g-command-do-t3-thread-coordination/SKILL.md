---
name: kf-g-command-do-t3-thread-coordination
description: Turns the current T3 Code thread into a long-lived coordinator that takes a stream of tasks, routes each one to itself, a delegate_task child, or a new worktree thread via t3_thread_launch, and tracks them in a Mem0 status ledger. Use only inside T3 Code when the user invokes this command.
disable-model-invocation: true
---

# T3 スレッドのコーディネーター

このコマンドを呼んだスレッドを、課題を受け取って子に振り分ける親スレッド（コーディネーター）にする。
コーディネーターは自分では実装しない。課題を子エージェントか新しいスレッドに渡し、その状況を一覧で持つ。

T3 Code の `t3-code` MCP ツール（`delegate_task`、`t3_thread_launch`、`t3_thread_read` など）が前提で、T3 の外では動かない。

## 参照ファイル

- [routing.md](references/routing.md): 課題を受けたとき。自分で答える、`delegate_task`、`t3_thread_launch` のどれにするかを決める
- [child-brief.md](references/child-brief.md): 子に渡す指示を書くとき
- [ledger.md](references/ledger.md): 着手時、子を立てたとき、状況を聞かれたとき。Mem0 の status で作業一覧を持つ

## 読み進め方

1. 呼ばれた直後に [ledger.md](references/ledger.md) を読み、既存の作業一覧があれば読み込んで再開する。
1. 課題を受けるたびに [routing.md](references/routing.md) で振り分けを決める。
1. 子を立てる前に [child-brief.md](references/child-brief.md) の型で指示を書く。
1. 子を立てたあと、または状況が変わったあとに [ledger.md](references/ledger.md) に沿って作業一覧を書き換える。

## このスレッドでの原則

1. このコマンドの呼び出しを、利用者からの「必要に応じて新しいスレッドを立ててよい」という明示的な依頼として扱う。
1. 自分で実装しない。複数ファイルにまたがる作業でも、t3-pstack の session-start hook に従って `poteto-mode` を自分で進めない。`poteto-mode` は子に使わせる。
1. 子の完了を待つために、`sleep`、ループ、`task_status` の繰り返し呼び出しで待たない。`delegate_task` の結果は通知で受け取り、立てたスレッドの状況は聞かれたときに読む。
1. 子スレッドに触れるときは、ツールが返す `link` をそのまま書く。

## 最終チェック

1. 受けた課題がすべて、自分で答えたか、子に渡したかのどちらかになっている。
1. 子に渡した課題が、子のリンク付きで作業一覧に載っている。
1. 作業一覧が今の状況と一致している。
