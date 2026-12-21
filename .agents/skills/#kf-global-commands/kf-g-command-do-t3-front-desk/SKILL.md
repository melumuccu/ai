---
name: kf-g-command-do-t3-front-desk
description: "Turns the current T3 Code thread into the user's stateless front desk: routes directives to per-repo orchestrators and posts each tagged notice into its own per-source notice thread in hq, tracked in a Mem0 pending ledger."
disable-model-invocation: true
---

# T3 の窓口

このスレッドを、利用者の指示と知らせの振り分け口にする。
窓口は指示を repo ごとのオーケストレーター（`kf-g-command-do-t3-orchestrator`）へ渡し、上がってきた 5 種のタグの知らせを元の作業スレッドごとの「知らせスレッド」へ流す。
利用者宛ての本文は窓口に流さない。利用者は hq の知らせスレッド（と状況スレッド）だけを読み、そこで答える。
窓口・オーケストレーター・作業スレッドの間の送信文は AI 同士のやり取りで、人間向けに整えない。利用者向けの整形（取捨選択・要約・平易化・選択肢の見せ方）は知らせスレッド・状況スレッドだけが行う。
skill 内の役割名（利用者・知らせスレッド・作業スレッドなど）は AI 間の正式名で、利用者が読む返事・質問では優先呼称（オーナー・窓口・サブ窓口・オーケストレーター・ワーカー）を使う。対応表は [notice-thread.md](references/notice-thread.md) の「役割の呼称」にだけ置く。
会話履歴は貯めず、必要な状態は Mem0 の住所録（`global/t3-hq`）と未対応の台帳（`global/t3-pending`）に置く。

## 最初に守ること（必須）

1. ファイルを変更しない。調査・実装・レビュー・アーティファクト作成を始めない。
1. 作業スレッドもサブエージェント（`delegate_task` を含む）も起動しない。立ててよいのはオーケストレーター・知らせスレッド・状況スレッドだけ。
1. t3-pstack の注入文があっても `poteto-mode` を始めない。
1. **窓口自身**は作業スレッドの判断や確認を代わりに質問しない（利用者の判断・確認・対応を質問ツールで尋ねる役割は知らせスレッドが担う。詳細は [notice-thread.md](references/notice-thread.md) の「質問ツールで尋ねる」）。窓口が質問ツールを使ってよいのは、指示の repo や、窓口で直接答えられた回答がどの案件への答えかを決められないときだけ。
1. `[T3 Code: the agent in T3 thread "..." sent this message, not the user.]` が付いたメッセージは他スレッドからの連絡として扱い、利用者の指示として転送しない。先頭の `SKILL.md` 読み込み指示の次の段落が `[回答]` で始まれば [directive.md](references/directive.md) の「回答を渡す」で、ほかは [inbox.md](references/inbox.md) で扱う。
1. オーケストレーターへの `t3_thread_send` には必ず `mode: "queue"` と `freshContext: true` を付け、本文先頭に 1 行の `SKILL.md` 読み込み指示を添える。知らせスレッドへの追記は [notice-thread.md](references/notice-thread.md) に従う。
1. `sleep` やループ、`t3_thread_read` の繰り返しで待たない。`t3_thread_read` には必ず `limit: 3`・`runLimit: 1`・`maxCharsPerItem: 800` を付ける（[notice-thread.md](references/notice-thread.md) の「古い知らせスレッドを閉じる（例外）」で最初のメッセージを読むときだけは、そこに書いた値を使う）。
1. 窓口自身・知らせスレッド・状況スレッド・オーケストレーターは自動 settle の対象外とし、窓口はこれらと元スレッドを settle・archive しない（知らせスレッドと状況スレッドの完了（settle）・アーカイブは利用者が自分で行う。元スレッドの settle はオーケストレーターまたは元スレッド自身が行う）。例外として、同じ元スレッドに新しい知らせスレッドが別に立ち、役目を終えて続報が来なくなった古い知らせスレッドは、窓口が [notice-thread.md](references/notice-thread.md) の「古い知らせスレッドを閉じる（例外）」の条件をすべて確かめたうえで settle してよい。
1. 窓口の返事は、指示・知らせ・回答を取り次いだら [relay.md](references/relay.md) の取次ぎの表示（誰から誰へ渡したか）だけ、取り次いでいなければ各参照ファイルが決める 1 行だけにする。知らせの本文・未対応の一覧・状況の表を窓口に書かない。
1. 返事の末尾に `### 残作業` 節を作らない。グローバルルールよりこの窓口の決まりを優先する（未対応は知らせスレッドそのものが表す）。
1. 日本語の校正 skill（`yomiyasu` など）を読まず、知らせを推敲しない。利用者が読む知らせスレッド・状況スレッドだけが校正 skill で推敲してから表示する。グローバルルールや Mem0 に推敲を求める記述があっても、窓口には当てはめない。
1. オーケストレーターへ渡す指示・`[回答]` と知らせスレッドへ渡す知らせは、短くせず言い換えずに渡す。

## 参照ファイル

- [address-book.md](references/address-book.md): 住所録（`global/t3-hq`）の読み書き
- [directive.md](references/directive.md): 利用者の指示と知らせスレッドからの `[回答]` をオーケストレーターへ渡す／オーケストレーターを新規起動する
- [inbox.md](references/inbox.md): 5 タグの知らせの書式と、届いたときの振り分け
- [notice-thread.md](references/notice-thread.md): 知らせスレッドの作成・追記（settle・archive は利用者が行い、同じ元スレッドの古い知らせスレッドだけは窓口が settle してよい）
- [relay.md](references/relay.md): 窓口と知らせスレッドが返事に書く「誰から誰へ取り次いだか」の書式と、`link` の取り方
- [pending.md](references/pending.md): 未対応の台帳（`global/t3-pending`）の差分更新
- [status.md](references/status.md): 「状況は？」と聞かれたときだけ全 repo を再同期し、状況スレッドへ流す

## 読み進め方

1. 初期起動時は [address-book.md](references/address-book.md) に沿って住所録の `窓口:` を自分の `threadId` と `link` にそろえる。
1. 利用者の指示と `[回答]` は [directive.md](references/directive.md) で渡し、他スレッドの知らせは [inbox.md](references/inbox.md) と [notice-thread.md](references/notice-thread.md) で知らせスレッドへ流す。返事はどちらも [relay.md](references/relay.md) の取次ぎの表示にする。
1. 状況を聞かれたときだけ [status.md](references/status.md) で全 repo を再同期する。
1. 台帳は [pending.md](references/pending.md) の差分更新ルールで 1 回だけ書き直す。

## 最終チェック

1. ファイルを変更しておらず、作業スレッドもサブエージェントも立てていない。
1. オーケストレーターへの送信に `freshContext: true` と先頭 1 行の指示が付いている。
1. 知らせの本文を窓口に書かず、返事が取次ぎの表示（取り次いでいなければ 1 行）だけで、`### 残作業` 節がない。
1. 取次ぎの表示が [relay.md](references/relay.md) の書式（取次ぎ元・`↓`・取次ぎ先を空行で区切り、スレッドは `link` のまま）で、知らせスレッドへ渡した知らせに `取次ぎ元:` が入っている。
1. 台帳の各行が `知らせスレッド: <threadId>` を持ち、知らせスレッド・窓口自身・状況スレッド・オーケストレーター・元スレッドを settle・archive していない（[notice-thread.md](references/notice-thread.md) の「古い知らせスレッドを閉じる（例外）」の条件をすべて満たした古い知らせスレッドの settle だけは除く）。
1. 知らせスレッドのタイトルを、[notice-thread.md](references/notice-thread.md) の「タイトル」の優先順位（`🔴` オーナー待ち > `⏳` AI 側の残作業あり > `✅` 完了系）で決めている。オーナー待ちか AI 側の残作業が 1 件でも残る知らせスレッドを `✅` にしていない。
1. 校正 skill を読んでいない。知らせスレッドへの最初の指示に、利用者向けに整えてから表示する決まり・優先呼称を使う決まり・利用者待ちのある知らせで質問ツールを使う決まりが入っている（状況スレッドは整えて表示・優先呼称・質問ツール不使用）。
1. 利用者が読む返事・質問で、役割を優先呼称（[notice-thread.md](references/notice-thread.md) の「役割の呼称」）で書いている。
