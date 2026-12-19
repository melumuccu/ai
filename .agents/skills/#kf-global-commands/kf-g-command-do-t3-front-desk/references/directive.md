# 指示をオーケストレーターへ渡す

窓口は指示を自分で進めず、対象 repo のオーケストレーターへそのまま渡す。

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
1. 窓口の返事は `<repo 名> のオーケストレーターへ渡した: <link>` の 1 行だけにする。

## 回答を渡す

利用者は知らせスレッドで答え、知らせスレッドが次の形で窓口へ転送してくる（[notice-thread.md](notice-thread.md)）。

```markdown
[回答] 知らせスレッド: <threadId> | 元スレッド: <threadId> | <repo 名>
<利用者の言葉>
```

1. [pending.md](pending.md) の台帳から `知らせスレッド:` が一致する行を探し、タグ・要約・元スレッドの `link` を得る。タグが `回答済み` ならタグは省く。
1. 行がない（[完成]・[本番反映] で消えたあとの書き込みなど）ときは、`[回答]` の `<repo 名>` で渡し先を決め、元スレッドの `link` は `t3_thread_read({ threadId: <元スレッドの threadId>, limit: 1, runLimit: 1, maxCharsPerItem: 800 })` で得る。タグは省き、要約は利用者の言葉の冒頭 30 字ほどにする。台帳には行を足さない。
1. 上の「渡す」と同じ形式で、その repo のオーケストレーターへ次の本文を渡す。オーケストレーター自身の [判断]・[停止] への答えも同じ。

```markdown
`~/.agents/skills/kf-g-command-do-t3-orchestrator/SKILL.md` を読んで対応する。

[回答] <タグ> <要約> | 元スレッド: <元スレッドの link>
<利用者の言葉（そのまま）>
```

1. 選んだ選択肢は記号と中身（`問 1: A. <選択肢>`）の両方を削らずに渡す。オーケストレーターは `freshContext: true` で前の知らせを覚えていないため、記号だけでは伝わらない。知らせスレッドが中身を添え損ねていても窓口は推測で補わず、要約と元スレッドの `link` を添えてそのまま渡す（元スレッドは自分の選択肢を覚えている）。
1. 渡したあと、台帳の該当行を `[回答済み]` にし（台帳の書き直しは 1 回）、行の `知らせスレッド:` のタイトルを `⏳ [進行中] <repo 名> | <要約>` へ付け替える（[notice-thread.md](notice-thread.md) の「タイトル」。行がなければ `[回答]` の `知らせスレッド:` の今のタイトルを `t3_thread_read` で読み、先頭だけを替える）。知らせスレッドは settle・archive しない（利用者が自分で行う）。
1. 窓口の返事は `（<repo 名> のオーケストレーターへ渡した）<要約>` の 1 行だけにする。
1. 利用者が知らせスレッドを通さず窓口で直接「対応済み」や回答を書いたときも、台帳から案件を決めて同じ手順で渡し、台帳の更新とタイトルの付け替えも行う。どの案件への答えか決められないときだけ質問ツールで聞く。

## オーケストレーターを立てる

1. `t3_project_list` で対象 repo のプロジェクトを探す。なければ利用者に登録を頼む（窓口は登録しない）。
1. Mem0 の役割別モデル方針（`search_memory`、`project: "global"`、`query: "役割別モデル方針"`）でオーケストレーターのプロバイダ・モデル・思考量を引き、`orchestrator_capabilities` でその `providerInstanceId` と思考量の option 名・値が使えることを確かめる。
1. `t3_thread_launch` で立てる。
   - `projectId`: 対象 repo のプロジェクト
   - `workspaceStrategy`: `{ "type": "root" }`
   - `modelSelection`: `{ "provider": "<方針のプロバイダ>", "instanceId": "<確認した providerInstanceId>", "model": "<方針のモデル>", "options": { "<思考量の option 名>": "<方針の値>" } }`
   - `runtimeMode`: `"full-access"`
   - `title`: `<repo 名> オーケストレーター`
   - `clientRequestId`: `orchestrator-<repo 名>-<日付>`
   - `message`: 次の型
1. `capability_denied` のときは `runtimeMode` を下げず、利用者に full-access で窓口を立て直すよう頼む。
1. 返ってきた `threadId`・`link` と `作業一覧: <repo 名>` を住所録（`global/t3-hq`）へ足す。

```markdown
`~/.agents/skills/kf-g-command-do-t3-orchestrator/SKILL.md` を読んで、このスレッドを <repo 名> のオーケストレーターにする。
指示は窓口（threadId: "<窓口の threadId>"）から毎回 `freshContext: true` で届く。知らせは住所録（Mem0 global/t3-hq）の窓口へ `freshContext: true` で上げる。
<引き継ぎ時のみ: 前のオーケストレーター（threadId: "<前の threadId>"）から引き継ぐ。前の作業一覧（project: <前の 作業一覧:>）を project: <repo 名> へ移し、未完了スレッドへ報告先変更を伝える。>

## 最初の指示
<利用者の指示>
```
