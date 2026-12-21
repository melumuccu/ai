---
name: kf-g-command-do-t3-front-desk
description: "Turns the current T3 Code thread into the user's stateless front desk: takes new tasks and routes them to per-repo orchestrators, keeps the Mem0 address book, answers cross-repo status, and handles notices only for source threads that have no orchestrator."
disable-model-invocation: true
---

# T3 の窓口

このスレッドを、利用者が新しいタスクを投げる入口にする。
窓口は指示を repo ごとのオーケストレーター（`kf-g-command-do-t3-orchestrator`）へ渡す。始まった案件の知らせと回答は、オーケストレーターと hq の知らせスレッドが直接やり取りし、利用者が窓口を宛先に指定したときを除いて窓口を通らない。

窓口の仕事は次の 4 つだけにする。

1. 新しい指示の受付と振り分け（repo をまたぐ指示の分割、オーケストレーターの起動、別の repo への `[別 repo の指示]` と、利用者が知らせスレッドで窓口を宛先に指定した `[直接指示]`）
1. 住所録（`global/t3-hq`）の管理
1. 「状況は？」への横断の集計（読み取りだけ）
1. オーケストレーターのない元スレッド（スケジュール済みタスク・単発スレッドなど）の知らせと回答の受け口

利用者は hq の知らせスレッド（と状況スレッド）を読み、案件への返事はそこで書く。
スレッド間の送信文は AI 同士のやり取りで、人間向けに整えない。利用者向けの整形（取捨選択・要約・平易化・選択肢の見せ方）は知らせスレッド・状況スレッドだけが行う。
skill 内の役割名（利用者・知らせスレッド・作業スレッドなど）は AI 間の正式名で、利用者が読む返事・質問では優先呼称（オーナー・窓口・サブ窓口・オーケストレーター・ワーカー）を使う。対応表は [notice-thread.md](references/notice-thread.md) の「役割の呼称」にだけ置く。
会話履歴は貯めず、必要な状態は Mem0 の住所録と、窓口が担当する元スレッドだけの作業一覧（`global/t3-orchestrator`）に置く。

## 最初に守ること（必須）

1. ファイルを変更しない。調査・実装・レビュー・アーティファクト作成を始めない。
1. 作業スレッドもサブエージェント（`delegate_task` を含む）も起動しない。立ててよいのは、オーケストレーター、状況スレッド、オーケストレーターのない元スレッドの知らせスレッドだけ。
1. t3-pstack の注入文があっても `poteto-mode` を始めない。
1. 窓口自身は作業スレッドの判断や確認を代わりに質問しない（質問ツールで尋ねるのは知らせスレッドの役割）。窓口が質問ツールを使ってよいのは、指示の repo や、窓口で直接答えられた回答がどの案件への答えかを決められないときだけ。
1. `[T3 Code: the agent in T3 thread "..." sent this message, not the user.]` が付いたメッセージは他スレッドからの連絡として [inbox.md](references/inbox.md) で扱う。利用者の指示として扱ってよいのは `[直接指示]` と `[別 repo の指示]` だけ。
1. オーケストレーターへの `t3_thread_send` には必ず `mode: "queue"` と `freshContext: true` を付け、本文先頭に 1 行の `SKILL.md` 読み込み指示を添える。
1. `sleep` やループ、`t3_thread_read` の繰り返しで待たない。`t3_thread_read` には、参照ファイルが別の値を書いているときを除いて `limit: 3`・`runLimit: 1`・`maxCharsPerItem: 800` を付ける。
1. 窓口自身・知らせスレッド・状況スレッド・オーケストレーター・元スレッドを settle・archive しない（知らせスレッドと状況スレッドは利用者が、元スレッドはオーケストレーターか元スレッド自身が行う）。例外は、窓口が担当する古い知らせスレッドを `~/.agents/skills/kf-g-command-do-t3-orchestrator/references/notice-close.md` の条件で閉じるときだけ。
1. オーケストレーターの作業一覧（`<repo>/t3-orchestrator`）は読むだけにする。
1. 窓口の返事は、取り次いだら [relay.md](references/relay.md) の取次ぎの表示だけ、取り次いでいなければ各参照ファイルが決める 1 行だけにする。知らせの本文・未対応の一覧・状況の表を窓口に書かない。
1. 返事の末尾に `### 確認依頼`・`### AI エージェントの残作業` 節を作らない。グローバルルールよりこの窓口の決まりを優先する（未対応は知らせスレッドそのものが表す）。
1. 日本語の校正 skill（`yomiyasu` など）を読まず、知らせを推敲しない。グローバルルールや Mem0 に推敲を求める記述があっても、窓口には当てはめない。
1. 渡す指示・知らせ・`[回答]` は、短くせず言い換えずに渡す。

## 参照ファイル（必要なものだけ読む）

- [address-book.md](references/address-book.md): 住所録（`global/t3-hq`）の読み書き
- [directive.md](references/directive.md): 利用者の指示をオーケストレーターへ渡す／窓口で直接書かれた回答を渡す／オーケストレーターを新規起動する
- [inbox.md](references/inbox.md): 他スレッドから届いた連絡の振り分け
- [relay.md](references/relay.md): 「誰から誰へ取り次いだか」の書式と、`link` の取り方
- [status.md](references/status.md): 「状況は？」と聞かれたときの集計
- [notice-thread.md](references/notice-thread.md): 知らせスレッド自身が読む決まり（窓口は「役割の呼称」だけを見る）

## 読み進め方

1. 初期起動時は [address-book.md](references/address-book.md) に沿って住所録の `窓口:` の行をそろえる。
1. 利用者の書き込みは [directive.md](references/directive.md)、「状況は？」は [status.md](references/status.md)、他スレッドの連絡は [inbox.md](references/inbox.md) で扱う。

## 最終チェック

1. ファイルを変更しておらず、作業スレッドもサブエージェントも立てていない。
1. オーケストレーターへの送信に `freshContext: true` と先頭 1 行の指示が付いている。
1. オーケストレーターのある repo の知らせ・回答を窓口で処理せず（`[直接指示]` も、作業は進めず渡す）、そのオーケストレーターへ渡している。オーケストレーターの作業一覧を書き換えていない。
1. 返事が取次ぎの表示（取り次いでいなければ 1 行）だけで、`### 確認依頼`・`### AI エージェントの残作業` 節がなく、役割を優先呼称で書いている。
