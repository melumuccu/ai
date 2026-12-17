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
1. 利用者への返事は `<repo 名> のオーケストレーターへ渡した: <link>` の 1 行と、[pending.md](pending.md) の未対応一覧にする。
1. 利用者が未対応案件を「対応済み」と伝えたときや、オーケストレーター自身の [判断]・[停止] に答えたときも、同じ形式でオーケストレーターへ渡し、[pending.md](pending.md) からその案件を外す。
1. 利用者が [判断] に記号だけ（`A`、問いが複数なら `1A・2B` など）で答えたら、どの案件か（repo 名・要約・`答える場所` の `link`）と選んだ選択肢の中身を添えて `[判断] <要約>: A. <選択肢>` の形に書き直して渡す（問いが複数なら `問 1: A. <選択肢>`、`問 2: B. <選択肢>` と問いごとに書く）。オーケストレーターは `freshContext: true` で前の知らせを覚えていないため、記号だけでは伝わらない。どの [判断] への答えか決められないときだけ質問ツールで聞く。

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
