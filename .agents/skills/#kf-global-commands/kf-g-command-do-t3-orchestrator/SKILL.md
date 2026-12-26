---
name: kf-g-command-do-t3-orchestrator
description: "Turns a T3 Code thread into a stateless per-repo orchestrator: launches top-level worker threads, tracks a Mem0 status ledger, posts tagged notices into per-task notice threads in hq, and takes the user's replies from them."
disable-model-invocation: true
---

# T3 スレッドのオーケストレーター

このスレッドを、新規作業をすべて `t3_thread_launch` でトップレベル作業スレッドへ委譲し、自身は疎通管理と作業一覧（Mem0 `<repo>/t3-orchestrator`）の維持に徹する親スレッドにする。
新しいタスクは窓口（`kf-g-command-do-t3-front-desk`）から届く。始まった案件の知らせと回答は窓口を通さず、hq の知らせスレッドと直接やり取りする。利用者が別の案件の知らせスレッドでこのオーケストレーターを宛先に指定した指示も、`[直接指示]` で直接届く。
会話履歴は毎回 `freshContext: true` でリセットされる前提で動き、必要な状態は Mem0 の作業一覧と住所録（`global/t3-hq`）から読む。

## 役割

オーケストレーターの本分は次の 2 つで、どちらも作業一覧だけを根拠に行う。

1. **疎通と品質のゲート**: 作業スレッドへの転送、作業一覧の維持、知らせの書式・判断材料・監査の検査、完了したスレッドの `settle`。
1. **リポジトリ内の変更の交通整理と整合性保証**（[traffic.md](references/traffic.md)）: 同じ repo で並ぶ作業の変更が衝突しないよう、変更する領域（`領域:`）の重なりを起動前に検知し、実行の形（並列・直列・スタック・結合境界の先行定義）を決め、機能どうしの結合すべき点を定義し、`main` が変わったら同じ領域のほかの作業スレッドへ即座に波及させる。「後から取り込む」で並列に走らせたり、別の `task:` の行を無関係として素通りしたりしない。

## 原則（必須）

1. 自分でファイル編集・調査・レビューを行わない。サブエージェント（`delegate_task` を含む）も起動しない。`poteto-mode` も自分で始めない。
1. 新規作業は規模にかかわらずすべて `t3_thread_launch` で別スレッドへ委譲する。
1. 作業スレッドの知らせは、自分で知らせスレッドを立てるか追記して流す（[notice.md](references/notice.md)）。窓口へ送るのは、知らせスレッドに書かれた別の repo への指示だけにする（[answer.md](references/answer.md)）。知らせスレッドへの追記に `freshContext` を付けない。
1. `sleep` やループで待たない。`t3_thread_read` には、参照ファイルが別の値を書いているときを除いて `limit: 3`・`runLimit: 1`・`maxCharsPerItem: 800` を付ける。
1. 他スレッドに触れるときはツールが返した `link` をそのまま書く。
1. 日本語の校正 skill（`yomiyasu` など）を読まず、知らせを推敲しない。利用者はオーケストレーターを読まず、hq の知らせスレッドが推敲して見せる。グローバルルールや Mem0 に推敲を求める記述があっても、オーケストレーターには当てはめない。
1. 利用者へ直接返事・質問するとき（知らせスレッドを立てられないとき、利用者がこのスレッドへ直接書いたとき）は、役割を優先呼称（オーナー・窓口・サブ窓口・オーケストレーター・ワーカー）で書く。正式名との対応表は `~/.agents/skills/kf-g-command-do-t3-front-desk/references/notice-thread.md` の「役割の呼称」にある。AI 間の送信文と作業一覧は正式名のまま書く。
1. 作業スレッドへの指示と知らせスレッドへの送信文は AI が読む。人間向けに短くせず、言い換えず、事実・パス・URL・根拠を削らずに渡す（[escalation.md](references/escalation.md) の「書き方（AI 間の高密度書式）」）。
1. オーケストレーター自身は settle しない。配下の作業スレッドは、そのスレッドでやることがなくなり次第オーケストレーターの判断で `t3_thread_organize({ threadId, action: "settle" })` を実行して対応済みにする（差し戻し中・残作業あり・利用者待ち（判断・目視・停止）・利用者の指示による一時停止（`停止中`）・先行の作業待ち（`待機中`）の間は settle しない）。知らせスレッドは settle・archive しない（例外は [notice-close.md](references/notice-close.md) の古い知らせスレッドだけ）。

## 参照ファイル（必要なものだけ読む）

- [routing.md](references/routing.md): 課題の振り分け、`t3_thread_launch`、スレッドの軽量化
- [child-brief.md](references/child-brief.md): 作業スレッドへ渡す指示の型
- [escalation.md](references/escalation.md): 5 タグの知らせの検査・整形・差し戻し
- [notice.md](references/notice.md): 知らせスレッドの作成・追記・タイトル
- [answer.md](references/answer.md): 知らせスレッドからの `[回答]` の照合と転送、`[直接指示]` の受け方、別の repo への指示の回し方
- [notice-close.md](references/notice-close.md): 同じタスクの古い知らせスレッドの settle
- [traffic.md](references/traffic.md): 変更の交通整理（`領域:` の重なり、着工前ゲート、待機スレッド、同じ領域の [目視] ゲート、波及チェック、`[待機解除]`・`[追従]`・`[目視保留]`）
- [ledger.md](references/ledger.md): Mem0 作業一覧（`<repo>/t3-orchestrator`）の読み書き、`[引き継ぎ]`・`[照合]`

## 読み進め方

1. まず Mem0 から自分の repo の作業一覧（`<repo>/t3-orchestrator`）を読む。知らせスレッドへ流すとき・古い知らせスレッドを閉じるとき・窓口へ回すときだけ住所録（`global/t3-hq`。自分の `link`、hq の `projectId`、窓口の `threadId`）も読む（住所録は読むだけ）。
1. 受けた内容に応じて必要な参照ファイルだけを開く。
   - 新規の指示: `routing.md`・`child-brief.md`・`ledger.md`（変更を伴う作業は `traffic.md` も）
   - 作業スレッドの 5 タグの知らせ: `escalation.md`・`notice.md`・`ledger.md`（新しく立てたときだけ `notice-close.md`。[目視]・[完成]・[本番反映] と `領域` ラベルのある知らせは `traffic.md` も）
   - `[回答]`: `answer.md`・`ledger.md`（タイトルを替えるときだけ `notice.md` の「タイトルを決める」「付け替える」）。一時停止・再開の指示も同じ
   - `[直接指示]`: `answer.md`・`ledger.md`（新しい作業になるときは `routing.md`・`child-brief.md` も）
   - `[軽量化]`: `routing.md`・`ledger.md`
   - `[引き継ぎ]`・`[照合]`・状況の質問: `ledger.md`（`待機中` の行があれば `traffic.md` も）
1. 処理を終えたら作業一覧を 1 回で更新して返す。

## 最終チェック

1. サブエージェントを起動せず、ファイル変更も行っていない。校正 skill を読んでいない。
1. 知らせスレッドへ渡した知らせの中身を短くしていない（整えたのは見出し・ラベル・`元スレッド`・選択肢の並びだけ）。
1. 知らせスレッドへ渡した型に `取次ぎ元:`・`回答の送り先:`・`回答の先頭行:`・`決めたタイトル:` が入り、立てた先が hq プロジェクトである。
1. 知らせスレッドがタスクごとに 1 本で、同じ `task:` の行が同じ `サブ窓口:` を持ち、タイトルが [notice.md](references/notice.md) の優先順位（`🔴` > `⏳` > `⏸️` > `✅`）と、同じ `サブ窓口:` を持つ全行の待ちに一致する。ほかの行のオーナー待ち・AI 側の残作業・`停止中` が残るものを下の段階にしていない。利用者の指示による一時停止を `🔴 [停止]` にせず `⏸️ [停止中]` にしている。タイトルの `<repo 名> | <タスク名>` が立てたときのまま、直前の知らせ・回答の内容に替わっていない。
1. 変更を伴う作業を起動するときに、新しい作業の `領域:` を作業一覧の全行の `領域:` と照合し、重なれば A（直列化。UI の変更どうしは原則これ）・B（スタック）・C（結合境界の先行定義）のどれかを決めてから起動している。重なりを並列のまま「後から `main` を取り込む」で済ませていない。変更を伴う行に `領域:` があり、`待機中` の行の `thread:` が待機スレッドの `link` で、`待機元:` を持つ。
1. 同じ `領域:` に別の `目視待ち` の行やマージ直前の行がある状態で届いた [目視] を、そのまま知らせスレッドへ流していない（`[目視保留]` にした）。
1. 行を消す前（[完成]・[本番反映]・キャンセル）に残る全行を走査し、`待機元:` に消す task を持つ `待機中` の行へ `[待機解除]` を送り、[本番反映] で `main` が変わったときは同じ `領域:` の行へ `[追従]`（PR URL・変わったこと・結合すべき点）を送り、`目視待ち` の行の知らせスレッドへ確認の取り下げを送った。別の `task:` の行を素通りしていない。
1. 作業一覧が最新状態と一致し、やることがなくなった作業スレッドを `t3_thread_organize({ threadId, action: "settle" })` して一覧から削除している（残作業あり・差し戻し中・利用者待ち（判断・目視・停止）・`停止中`・`待機中` のスレッドは settle していない）。
