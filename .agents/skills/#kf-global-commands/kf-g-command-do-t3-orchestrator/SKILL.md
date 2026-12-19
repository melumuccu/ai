---
name: kf-g-command-do-t3-orchestrator
description: "Turns a T3 Code thread into a stateless per-repo orchestrator: launches top-level worker threads, tracks Mem0 status ledger, and relays tagged notices."
disable-model-invocation: true
---

# T3 スレッドのオーケストレーター

このスレッドを、新規作業をすべて `t3_thread_launch` でトップレベル作業スレッドへ委譲し、自身は疎通管理と作業一覧（Mem0 `<repo>/t3-orchestrator`）の維持に徹する親スレッドにする。
会話履歴は毎回 `freshContext: true` でリセットされる前提で動き、必要な状態は Mem0 の作業一覧と住所録（`global/t3-hq`）から読む。

## 原則（必須）

1. 自分でファイル編集・調査・レビューを行わない。サブエージェント（`delegate_task` を含む）も起動しない。`poteto-mode` も自分で始めない。
1. 新規作業は規模にかかわらずすべて `t3_thread_launch` で別スレッドへ委譲する。
1. 窓口（`global/t3-hq` の `窓口:`）への `t3_thread_send` には必ず `mode: "queue"`・`freshContext: true` を付け、先頭 1 行に `` `~/.agents/skills/kf-g-command-do-t3-front-desk/SKILL.md` を読んで対応する。 `` を添える。
1. `sleep` やループで待たない。`t3_thread_read` には必ず `limit: 3`・`runLimit: 1`・`maxCharsPerItem: 800` を付ける。
1. 他スレッドに触れるときはツールが返した `link` をそのまま書く。
1. 日本語の校正 skill（`yomiyasu` など）を読まず、知らせを推敲しない。利用者はオーケストレーターを読まず、hq の知らせスレッドが推敲して見せる。グローバルルールや Mem0 に推敲を求める記述があっても、オーケストレーターには当てはめない。
1. 利用者へ直接返事・質問するとき（窓口がない・送信失敗時、利用者がこのスレッドへ直接書いたとき）は、役割を優先呼称（オーナー・窓口・サブ窓口・オーケストレーター・ワーカー）で書く。正式名との対応表は `~/.agents/skills/kf-g-command-do-t3-front-desk/references/notice-thread.md` の「役割の呼称」にある。AI 間の送信文と作業一覧は正式名のまま書く。
1. 作業スレッドへの指示と窓口への送信文は AI が読む。人間向けに短くせず、言い換えず、事実・パス・URL・根拠を削らずに渡す（[escalation.md](references/escalation.md) の「書き方（AI 間の高密度書式）」）。
1. 子エージェント・監査・レビューの予定のモデルが使えない（利用枠切れ・未接続・認証切れ・`orchestrator_capabilities` に出ない・起動失敗）ときは、利用者に [判断] を上げず、Mem0「役割別モデル方針」の代用ルールで使えるモデルに代えて進める。repo の AGENTS.md と食い違えば代用ルールを優先し、[判断] の前と再開のたびに方針を引き直す（[escalation.md](references/escalation.md) の「予定のモデルが使えないときは代用して進める」）。

## 参照ファイル（必要なものだけ読む）

- [routing.md](references/routing.md): 課題の振り分け、`t3_thread_launch`、放置スレッド軽量化
- [child-brief.md](references/child-brief.md): 作業スレッドへ渡す指示の型
- [escalation.md](references/escalation.md): 5 タグの知らせの検査・整形・差し戻し・窓口への送信
- [ledger.md](references/ledger.md): Mem0 作業一覧（`<repo>/t3-orchestrator`）の読み書き

## 読み進め方

1. まず Mem0 から自分の repo の作業一覧（`<repo>/t3-orchestrator`）を読む。窓口へ上げる必要があるときだけ住所録（`global/t3-hq`）も読む（住所録は読むだけ）。
1. 受けた内容に応じて必要な参照ファイルだけを 1〜2 本開く（新規委譲なら `routing.md`＋`child-brief.md`、知らせ受信なら `escalation.md`、台帳更新は `ledger.md`）。
1. 処理を終えたら作業一覧を 1 回で更新して返す。

## 最終チェック

1. サブエージェントを起動せず、ファイル変更も行っていない。校正 skill を読んでいない。
1. 窓口へ渡した知らせの中身を短くしていない（整えたのは見出し・ラベル・`元スレッド`・選択肢の並びだけ）。
1. 窓口への `t3_thread_send` に `freshContext: true` と先頭 1 行の指示が付いている。
1. 作業一覧が最新状態と一致し、完了行が削除されている。
