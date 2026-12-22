# 状況を答える

「状況は？」と聞かれたときだけ、住所録の各 repo の作業一覧と、一覧に載っている未完了スレッドだけを読む。作業スレッドは起こさない。
結果は窓口に書かず、hq に新しく立てる「状況スレッド」へ流す。

## 集計の手順

1. [address-book.md](address-book.md) の住所録から repo 名と `作業一覧:` の `project` を得る。
1. repo ごとと窓口の分（`project: "global"`）の `list_memories(project, kind: "status")` を並べて呼び、`key: "t3-orchestrator"` の作業一覧を読む。書式は `~/.agents/skills/kf-g-command-do-t3-orchestrator/references/ledger.md`。
1. 載っている未完了の元スレッドだけを `t3_thread_read({ threadId, limit: 3, runLimit: 1, maxCharsPerItem: 800 })` で並べて読み、最新の状態を確かめる。
1. オーケストレーターの作業一覧は書き換えない。スレッドの実態と食い違う行があれば、その repo のオーケストレーターだけに次を `t3_thread_send`（`mode: "queue"`・`freshContext: true`）で送り、作業一覧とタイトルを直させる。窓口の作業一覧の行は、`ledger.md` と `notice.md` に沿って窓口が直す。

```markdown
`~/.agents/skills/kf-g-command-do-t3-orchestrator/SKILL.md` を読んで対応する。

[照合] <repo 名>
- <行の要約> | <元スレッドの link> | 作業一覧: <状態> | 実態: <確かめた状態>
```

## 状況スレッドへ流す

1. 「未対応」には `知らせ:` のある行を載せる（同じタスクの行が 1 本の知らせスレッドを共有していても、`知らせ:` のある行ごとに載せる）。その `サブ窓口:` の知らせスレッドは、`t3_thread_read({ threadId, limit: 1, runLimit: 1, maxCharsPerItem: 800 })` が返す `link` を使う。
1. `~/.agents/skills/kf-g-command-do-t3-orchestrator/references/notice.md` の「新しく立てる」とモデル・`runtimeMode`・`projectId` の扱いだけを同じにして、`t3_thread_launch` で立てる（作業一覧には足さない）。
   - `title`: `[状況] <YYYY-MM-DD HH:mm> 全 repo`
   - `clientRequestId`: `status-<YYYYMMDDHHmm>`
   - `message`: 下の型
1. 窓口の返事は `（状況スレッドへ流した）<状況スレッドの link>` の 1 行だけにする。
1. 状況スレッドは窓口・知らせスレッド・オーケストレーターと同様に自動 settle の対象外とし、窓口も状況スレッド自身も settle・archive しない（利用者が自分で行う）。
1. 窓口は状況の表を推敲しない。利用者向けの整形は状況スレッドが行う（[notice-thread.md](notice-thread.md) の「利用者に見せる前の整形」）。

````markdown
このスレッドは窓口（Front-desk）が立てた状況スレッド。利用者が読むのはこのスレッドで、区切り線の内側は AI 向けの短い記録から作った表。`~/.agents/skills/kf-g-command-do-t3-front-desk/references/notice-thread.md` の「役割の呼称」と「利用者に見せる前の整形」と `~/.agents/skills/yomiyasu/SKILL.md` を読み、件数・repo 名・タグ・状態・`link` を変えずに、課題名と「待っていること」を利用者がわかる平易な日本語に整えてから返信として表示する。利用者向けの文章では優先呼称（オーナー・窓口・サブ窓口・オーケストレーター・ワーカー）を使い、「利用者」「知らせスレッド」「作業スレッド」とは書かない。見出しと表の形は保つ。整形の過程・前置き・感想は書かない。状況スレッドは閲覧専用のため質問ツールを呼ばない。このスレッドを settle・archive しない（利用者が自分で行う）。
以降、利用者がこのスレッドに何か書いたら、自分では作業せず「指示は窓口で伝えてください」と 1 行だけ返す。

---

## 未対応（<件数> 件）

- **[判断]** <repo 名> | <要約>: <オーナーがすること>（サブ窓口: <link>）

## サブ窓口のないオーナー待ち

- <repo 名> | <課題>: <待っていること>（スレッド: <link>）

## 進行中

| repo | 課題 | 状態 | 待っていること | スレッド |
|---|---|---|---|---|

---
````

1. 「未対応」は [判断] → [停止] → [目視] の順（同じタグ内は古い順）。0 件なら見出しの下に `なし` と書く。
1. 「サブ窓口のないオーナー待ち」には、利用者待ち（`判断待ち`・`目視待ち`・`停止`、または質問・エラーで停止中）なのに `サブ窓口:` がない行を載せる。この節と「進行中」（`差し戻し中`・`進行中`）は、なければ節ごと省く。
1. 作業一覧とスレッドの実態が食い違うときは、スレッドの実態を優先し食い違いを注記する。
