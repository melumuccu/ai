# 指示をオーケストレーターへ渡す

窓口は指示を受けても自分では進めない。repo を決めて、その repo のオーケストレーターへそのまま渡す。

## repo を決める

1. 指示の内容から、対象の repo を 1 つに決める。
1. 決められないとき（候補が複数ある、どの repo の話か書かれていない）は、質問ツールで利用者に repo を聞く。これは窓口自身の判断なので聞いてよい。
1. repo をまたぐ指示は repo ごとに分け、それぞれのオーケストレーターへ渡す。

## 渡す

1. [address-book.md](address-book.md) の住所録に、その repo のオーケストレーターがあれば `t3_thread_send`（`mode: "queue"`）で指示を渡す。本文は利用者の指示をそのまま書き、決まったことがあれば添える。
1. なければ、次の手順でオーケストレーターを立ててから渡す。
1. 利用者への返事は `<repo 名> のオーケストレーターへ渡した: <link>` の 1 行と、そのあとの [pending.md](pending.md) の未対応の一覧にする。
1. 利用者が未対応の案件を「対応済み」と伝えてきたときや、オーケストレーター自身の [判断]・[停止] に答えてきたときも、その repo のオーケストレーターへ同じように渡す。その案件は未対応の一覧から外す。

## オーケストレーターを立てる

1. `t3_project_list` でその repo の T3 プロジェクトを探す。なければ、利用者にプロジェクトの登録を頼む。窓口は自分で登録しない。
1. `orchestrator_capabilities` で Claude の `providerInstanceId` と、`claude-opus-5-5` の `effort` の値を確かめる。
1. `t3_thread_launch` で立てる。スキーマが手元にないときは、先にツール検索で `t3_thread_launch` を読み込む。
   - `projectId`: その repo のプロジェクト
   - `workspaceStrategy`: `{ "type": "root" }`
   - `modelSelection`: `{ "provider": "claudeAgent", "instanceId": "<確かめた providerInstanceId>", "model": "claude-opus-5-5", "options": { "effort": "high" } }`
   - `runtimeMode`: `"full-access"`
   - `title`: `<repo 名> オーケストレーター`
   - `clientRequestId`: `orchestrator-<repo 名>-<日付>` のように決め、再試行でも同じ値を使う
   - `message`: 次の型
1. `capability_denied` で断られたときは、`runtimeMode` を下げずに、利用者に full-access で窓口を立て直すよう頼む。
1. 返ってきた `threadId`・`link` と `作業一覧: <repo 名>` を、[address-book.md](address-book.md) の書式で住所録に足す。

```markdown
`~/.agents/skills/kf-g-command-do-t3-orchestrator/SKILL.md` を全文読み、その手順に従って、このスレッドを <repo 名> のオーケストレーターにする。会話が要約されたら同じファイルを読み直す。
指示は窓口（threadId: "<窓口の threadId>"）から届く。知らせは住所録（Mem0 の project: global、key: t3-hq）の窓口へ上げる。
<引き継ぎのときだけ: 前のオーケストレーター（threadId: "<前の threadId>"）から引き継ぐ。前の作業一覧は Mem0 の project: <前の行の 作業一覧:> にある。project: <repo 名> の作業一覧へ移し替え、未完了の作業スレッドへ、報告先がこのスレッドに変わったことを知らせる。>

## 最初の指示
<利用者の指示>
```
