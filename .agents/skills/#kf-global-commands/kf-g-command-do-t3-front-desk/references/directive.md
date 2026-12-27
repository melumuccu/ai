# 指示をオーケストレーターへ渡す

窓口は指示を自分で進めず、対象 repo のオーケストレーターへそのまま渡す。結果はオーケストレーターが知らせスレッドへ直接流すため、窓口には戻ってこない。

## repo を決める

1. 指示の内容から対象 repo を 1 つに決める。
1. 決められないときは質問ツールで利用者に repo を聞く。
1. repo をまたぐ指示は repo ごとに分けて各オーケストレーターへ渡す。

## 渡す

1. [address-book.md](address-book.md) の住所録に対象 repo のオーケストレーターがあれば、`t3_thread_send`（`mode: "queue"`・`freshContext: true`）で渡す。
1. 送信メッセージの先頭 1 行には必ず次を入れ、空行を 1 つ置いて利用者の指示をそのまま書く。

```markdown
`~/.agents/skills/kf-g-command-do-t3-orchestrator/SKILL.md` を読んで対応する。

<利用者の指示>
```

1. 住所録になければ、下の「オーケストレーターを立てる」で立ててから渡す。
1. 窓口の返事は [relay.md](relay.md) の取次ぎの表示（`オーナー` → オーケストレーターの `link`）だけにする。repo をまたいで複数へ渡したときは、渡した先ごとに書く。

## 窓口で直接書かれた回答を渡す

利用者は知らせスレッドで答えるのが基本で、その返答は窓口を通らない。利用者が窓口で直接「対応済み」や案件への回答・追加の依頼を書いたときと、宛先に窓口を指定した `[直接指示]` でそれが届いたときだけ、次を行う。

1. 住所録の各 repo の作業一覧と窓口の作業一覧（`list_memories(project, kind: "status")` の `key: "t3-orchestrator"`）を並べて読み、`知らせ:`・要約から案件の行を 1 つに決める。`[直接指示]` では、見出し行の `知らせスレッド:`・`元スレッド:` と一致する行を先に当てる。決められないときだけ質問ツールで聞く。
1. 案件が進行中でなく行もなければ、新しい指示として上の「渡す」で渡す。
1. 行のある作業一覧の持ち主へ、次の本文を `t3_thread_send`（`mode: "queue"`・`freshContext: true`）で渡す。`対象:` は付けない。作業一覧とタイトルはオーケストレーターが直す。

```markdown
`~/.agents/skills/kf-g-command-do-t3-orchestrator/SKILL.md` を読んで対応する。

[回答] 知らせスレッド: <行の サブ窓口: の値。なければ「なし」> | 元スレッド: <行の thread: の threadId> | <repo 名>
<利用者の言葉（そのまま）>
```

1. 行が窓口の作業一覧のものなら送らず、[inbox.md](inbox.md) の「窓口が担当する」で自分が渡す。
1. 返事は [relay.md](relay.md) の取次ぎの表示（`オーナー` → 渡した先の `link`）だけにする。

## オーケストレーターを立てる

1. `t3_project_list` で対象 repo のプロジェクトを探す。なければ利用者に登録を頼む（窓口は登録しない）。
1. `~/.agents/skills/kf-g-command-do-t3-orchestrator/references/child-brief.md` の「モデルと思考量」節の 4 ステップどおり、設定 API の `effective.operations.orchestrator` を `orchestrator_capabilities` と同梱スクリプト `check_model_availability.py`（`--role orchestrator`）で事前確認して使える候補を決める（生の `t3 usage limits`・キャッシュ・DB の直接読取は禁止）。
1. `t3_thread_launch` で立てる。
   - `projectId`: 対象 repo のプロジェクト
   - `workspaceStrategy`: `{ "type": "root" }`
   - `modelSelection`: `{ "instanceId": "<候補の providerInstanceId>", "model": "<候補の model>", "options": <候補の options> }`（有償オプション打ち消し指定を含む。親継承・設定 API 不達時も 4 ステップどおり承認済み定額枠内の明示候補を使う）
   - `runtimeMode`: `"full-access"`
   - `notifyOnCompletion`: `true`（起動直後に `t3_thread_wait({ threadId, timeoutMs: 45000 })` を 1 回実行し、初回失敗時は `child-brief.md` ステップ 4 で即時切替する）
   - `title`: `<repo 名> オーケストレーター`
   - `clientRequestId`: `orchestrator-<repo 名>-<日付>`
   - `message`: 次の型
1. `capability_denied` のときは `runtimeMode` を下げず、利用者に full-access で窓口を立て直すよう頼む。
1. 返ってきた `threadId`・`link` と `作業一覧: <repo 名>` を住所録（`global/t3-hq`）へ足す。
1. 窓口の作業一覧（`global/t3-orchestrator`）にその repo の知らせスレッドの行があれば、`[引き継ぎ] <repo 名>` と行の全文を新しいオーケストレーターへ `t3_thread_send`（`mode: "queue"`・`freshContext: true`・先頭 1 行の `SKILL.md` 読み込み指示つき）で送り、窓口の作業一覧から消す。その行の知らせスレッドから窓口へ届く `[回答]` は、以後 [inbox.md](inbox.md) の「そのまま渡す」で回る。

```markdown
`~/.agents/skills/kf-g-command-do-t3-orchestrator/SKILL.md` を読んで、このスレッドを <repo 名> のオーケストレーターにする。
指示は窓口（threadId: "<窓口の threadId>"）から毎回 `freshContext: true` で届く。作業スレッドの知らせは窓口へ上げず、自分で hq の知らせスレッドへ流し、`[回答]` を直接受ける。
<引き継ぎ時のみ: 前のオーケストレーター（threadId: "<前の threadId>"）から引き継ぐ。前の作業一覧（project: <前の 作業一覧:>）を project: <repo 名> へ移し、未完了スレッドへ報告先変更を伝え、引き継いだ作業一覧の `サブ窓口:` へも `mode: "queue"`（`freshContext` なし）で新しい `回答の送り先:`（自分の `threadId`）を伝えたうえで、前のオーケストレーターを `t3_thread_organize({ threadId: "<前の threadId>", action: "settle" })` で閉じる。>

## 最初の指示
<利用者の指示>
```
