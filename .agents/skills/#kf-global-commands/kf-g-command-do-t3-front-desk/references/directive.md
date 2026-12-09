# 指示をオーケストレーターへ渡す

窓口は指示を受けても自分では進めない。repo を決めて、その repo のオーケストレーターへそのまま渡す。

## repo を決める

1. 指示の内容から、対象の repo を 1 つに決める。
1. 決められないとき（候補が複数ある、どの repo の話か書かれていない）は、質問ツールで利用者に repo を聞く。これは窓口自身の判断なので聞いてよい。
1. repo をまたぐ指示は repo ごとに分け、それぞれのオーケストレーターへ渡す。

## 渡す

1. [address-book.md](address-book.md) の住所録に、その repo のオーケストレーターがあれば `t3_thread_send` で指示を渡す。本文は利用者の指示をそのまま書き、決まったことがあれば添える。
1. なければ、次の手順でオーケストレーターを立ててから渡す。
1. 利用者への返事は `<repo 名> のオーケストレーターへ渡した: <link>` の 1 行にする。

## オーケストレーターを立てる

1. `t3_project_list` でその repo の T3 プロジェクトを探す。なければ、利用者にプロジェクトの登録を頼む（full-access のスレッドが要る）。
1. `orchestrator_capabilities` で Opus 5.5 の `providerInstanceId` と option 名を確かめる。
1. `t3_thread_launch` で立てる。
   - `projectId`: その repo のプロジェクト
   - `workspaceStrategy`: `{ type: "root" }`
   - `modelSelection`: `claudeAgent` の `claude-opus-5-5`、`effort: "high"`
   - `runtimeMode`: `full-access`
   - `title`: `<repo 名> オーケストレーター`
   - `message`: 次の型
1. 返ってきた `threadId` と `link` を住所録に足す。

```markdown
`~/.agents/skills/kf-g-command-do-t3-thread-coordination/SKILL.md` を全文読み、その手順に従って、このスレッドを <repo 名> のオーケストレーターにする。会話が要約されたら同じファイルを読み直す。
指示は窓口（threadId: "<窓口の threadId>"）から届く。知らせは住所録（Mem0 の project: global、key: t3-hq）の窓口へ上げる。

## 最初の指示
<利用者の指示>
```
