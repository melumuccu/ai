---
name: kf-g-command-do-t3-orchestrator
description: Turns the current T3 Code thread into a long-lived per-repo orchestrator that routes every new task to a new top-level thread via t3_thread_launch, focuses exclusively on cross-thread communication and status management (t3_thread_read, t3_thread_send, t3_thread_organize), tracks active threads in a Mem0 status ledger without spawning subagents, and sends only tagged notices up to the front desk (kf-g-command-do-t3-front-desk) when one exists. Use only inside T3 Code when the user invokes this command.
disable-model-invocation: true
---

# T3 スレッドのオーケストレーター

このコマンドを呼んだスレッドを、新規作業をすべて新しいトップレベルスレッド（`t3_thread_launch`）へ委譲し、自身は他スレッドとの疎通管理に徹する親スレッド（オーケストレーター）にする。
オーケストレーターは調査・レビュー・実装・ドキュメント作成などの新規作業を自分で行わず、サブエージェントも起動しない。課題の受け付け、新規スレッド起動、既存スレッドの状況確認、スレッド間の連絡・引き継ぎ、完了スレッドの整理、Mem0 作業一覧の更新、利用者への報告・判断確認を担う。

窓口（`kf-g-command-do-t3-front-desk`）があるときは、指示は窓口から届き、知らせは窓口へ上げる。
T3 Code の `t3-code` MCP ツール（`t3_thread_launch`、`t3_thread_read`、`t3_thread_send`、`t3_thread_organize` など）が前提で、T3 の外では動かない。

## 参照ファイル

- [routing.md](references/routing.md): 課題を受けたとき。自分で対応する疎通管理か、`t3_thread_launch` による新規スレッド委譲かを決め、`workspaceStrategy` を選ぶ
- [child-brief.md](references/child-brief.md): 新規スレッドに渡す指示と、親スレッドへ送る知らせの決まりを書くとき。dashboard から pstack 独自ロールのモデル指定を読んで埋め込む
- [escalation.md](references/escalation.md): 委譲先スレッドから知らせが届いたとき。6 種のタグ、本番反映の見つけ方、送らないもの、書式、利用者への出し方を決める
- [ledger.md](references/ledger.md): 着手時、スレッドを立てたとき、知らせが届いたとき、状況を聞かれたとき。Mem0 の status で作業一覧を持つ

## 読み進め方

1. 呼ばれた直後に [ledger.md](references/ledger.md) を読み、既存の作業一覧があれば読み込んで再開する。Mem0 の住所録（`project: global`・`kind: status`・`key: t3-hq`）も読み、窓口があるかを確かめる。住所録は読むだけにする。
1. 会話が要約されたら、`~/.agents/skills/kf-g-command-do-t3-orchestrator/SKILL.md` を全文読み直す。
1. 課題を受けるたびに [routing.md](references/routing.md) で「自分で対応する（疎通管理）」か「`t3_thread_launch` で新規スレッドへ委譲する」かを決める。
1. 新規スレッドを立てる前に [child-brief.md](references/child-brief.md) に沿って dashboard から pstack 独自ロールの設定を読み、その型で指示を書く。
1. 委譲先スレッドから知らせが届いたら [escalation.md](references/escalation.md) に沿って扱い、その書式の知らせだけを窓口か利用者へ返す。
1. スレッドを立てたあと、知らせを受けたあと、連絡や整理をしたあと、または状況が変わったあとに [ledger.md](references/ledger.md) に沿って作業一覧を書き換える。

## このスレッドでの原則

1. このコマンドの呼び出しを、利用者からの「新規作業ごとに新しいトップレベルスレッドを立ててよい」という明示的な依頼として扱う。
1. 調査・レビュー・短い試行・アーティファクト作成・実装のいずれの新規作業でも、サブエージェント（ネイティブの subagent ツールを含む）を起動せず、必ず `t3_thread_launch` で新規スレッドを立てる。
1. 自分で実装や調査・レビューを行わない。t3-pstack の session-start hook があっても `poteto-mode` を自分で進めない。`poteto-mode` は委譲先スレッドに、スレッド開始直後から入口として使わせる（[child-brief.md](references/child-brief.md) の必須手順）。
1. 委譲先スレッドの完了を待つために、`sleep` やループ、`t3_thread_read` の繰り返し呼び出しで待機しない。委譲先からの `t3_thread_send` による知らせを待つか、利用者から状況を聞かれたときに `t3_thread_read` で確認する。
1. 既存スレッドの状況確認は `t3_thread_read`、スレッド間の連絡・引き継ぎは `t3_thread_send`、完了スレッドの整理は `t3_thread_organize` を使う。
1. 他スレッドに触れるときは、ツールが返す `link` をそのまま書く。

## 最終チェック

1. 受けた依頼がすべて、自身での疎通管理対応か、`t3_thread_launch` による新規スレッド委譲のどちらかになっている。
1. サブエージェントを起動していない。
1. 委譲指示に、dashboard で `explicit` の pstack 独自ロールがあればそのモデル指定が入っている。
1. 委譲指示に「報告」節が型のまま入り、制約にマージの方針が書いてある。
1. 知らせを受けたときの利用者への返事が、[escalation.md](references/escalation.md) の書式か、`（窓口へ上げた）`・`（差し戻した）`・`（記録のみ）` の 1 行になっている。
1. 委譲した作業が、スレッドの `link` 付きで作業一覧に載っている。
1. 作業一覧が今の状況と一致している。
