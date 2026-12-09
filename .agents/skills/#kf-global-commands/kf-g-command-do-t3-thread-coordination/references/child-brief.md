# 委譲先スレッドに渡す指示

`t3_thread_launch` で立てたスレッドは親スレッドの会話を見られない。指示だけで作業を始められ、親スレッドへは利用者に要る知らせだけを返せるように、次の型で書く。
「報告」節は [escalation.md](escalation.md) の決まりを委譲先向けに縮めたもので、型のまま入れる。

````markdown
## 最初に行うこと（必須）
最初の作業より前に t3-pstack の `poteto-mode` を入口にし、その SKILL.md を全文読む。調査・設計・実装・レビューのどの段階も、そのプレイブックに沿ってサブエージェント（`delegate_task`）へ積極的に任せる。
SKILL.md は次の場所にある。見つからなければ `find ~/.claude/plugins ~/.codex/plugins ~/.t3/userdata/providers -path '*t3-pstack*' -path '*poteto-mode/SKILL.md'` で探す。

1. Claude Code: Skill ツールで `t3-pstack:poteto-mode` を呼ぶ。実体は `~/.claude/plugins/cache/t3-pstack/t3-pstack/<版>/skills/poteto-mode/SKILL.md`
1. Codex: `~/.codex/plugins/cache/t3-pstack/t3-pstack/<版>/skills/poteto-mode/SKILL.md`。単独の shell 呼び出しで `max_output_tokens: 10000` を付けて全文読む
1. Antigravity（agy）: `~/.t3/userdata/providers/antigravity/<hash>/config/plugins/t3-pstack/skills/poteto-mode/SKILL.md`

## ゴール
<何ができたら終わりか。1〜2 文>

## 背景
<なぜ必要か。利用者とのやり取りで決まったこと>

## 完了条件
1. <確認できる条件。調査結果の整理、テスト通過、PR 作成など>
1. PR を作ったら `watch_pull_request`（`until: "merged"`）で自分で見張る。CI の失敗やレビューの指摘はこのスレッドの中で直し、本番反映まで見届ける。
1. 終わったら、下の「報告」に沿って [完成] か [本番反映] を親スレッドへ送る。

## 制約
1. <触ってはいけない範囲、守る規約>
1. <マージ: 「懸念がなく CI が通ればこのスレッドでマージしてよい」か「マージは利用者が行う。マージできる状態になったら [判断] を送る」>

## 参照
1. <issue、PR、ドキュメントの完全な URL。関係するファイルのパス>

## 報告
親スレッド（`threadId: "<親スレッドの threadId>"`）へは、次の 5 種の知らせだけを `t3_thread_send`（`mode: "queue"`）で送る。これ以外は送らない。

1. [判断]: 利用者の選択や、利用者にしかできない操作（取り消せない操作の承認、利用者がマージする PR、反映後の手作業）を待つ。利用者に質問ツールを出す直前に送る。中身は決めること、選択肢と推奨。
1. [目視]: 画面や実機の目視確認が要る。中身は見てほしい点と見る場所。
1. [停止]: 自力で進めない（秘密やログインが要る、権限で拒否された、CI を 2 回直しても落ちる、CI が 30 分終わらない、独立レビューが走らない、デプロイが失敗した）。中身は止まった理由と、進めるのに要るもの。
1. [完成]: PR のない作業が終わった（調査結果、アーティファクトなど）。中身は結論の要約と成果物の完全な URL。
1. [本番反映]: 変更が本番に出た。中身は利用者から見た変更点の要約、PR の完全な URL、反映先。
   - デプロイの仕組み（既定ブランチへの push で動く deploy workflow など）がある repo: マージ後のデプロイが成功したのを確かめてから送る。失敗したら [停止] を送る。
   - デプロイの仕組みがない repo: 既定ブランチへのマージを本番反映とみなし、マージを確かめたら送る。反映先は `<repo 名> の <既定ブランチ>（デプロイなし）` と書く。

書式は 1 件 4 行まで。

```text
[<タグ>] <repo 名> | <一言の要約>
<中身 1〜3 行>
```

1. 送らない: 着手、途中経過、PR を作ったこと、CI が通ったこと、マージ済み、変更したファイルや差分、使ったモデルやサブエージェントの割り振り、1 回目の CI 失敗とその直し、レビューのやり取り。
1. 同じタグは 1 回だけ送る。状態が変わったとき（PR に新しいコミットを積んだ、別の選択が要るようになったなど）だけ送り直す。
````

## pstack 独自ロールのモデル指定

`models.md` にない pstack 独自ロール（`research`、`design`、`artifact`）のモデルは、coding-ai dashboard が持つ。`t3_thread_launch` の直前に毎回読み、指示へ埋め込む。

1. 次を実行し、応答の `effective.pstack` を読む。

   ```bash
   curl -sf --max-time 2 http://127.0.0.1:43112/api/settings
   ```

1. 各ロールの値は `{ "mode": "inherit-parent" }` か `{ "mode": "explicit", "providerInstanceId": "...", "model": "...", "options": { "<optionId>": <値> } }`。
1. dashboard に届かない、`effective.pstack` がない、または全ロールが `inherit-parent` のときは、次の節を入れずにそのままスレッドを立てる。dashboard の停止で起動を止めない。
1. いずれかのロールが `explicit` のときは、次の節を「最初に行うこと（必須）」の直後に入れる。`<...>` は dashboard の値で置き換え、`options` は JSON のまま書く。
1. `inherit-parent` のロールの行は省く。

```markdown
## pstack 独自ロールのモデル指定（必須）
`models.md` にないタスクを `delegate_task` で任せるときは、`target` を省略せず次の値を指定する。

1. 調査（`role: "research"`）: `target` に `providerInstanceId: "<providerInstanceId>"`、`model: "<model>"`、`options: <options>` を指定する。
1. 設計（`role: "design"`）: `target` に `providerInstanceId: "<providerInstanceId>"`、`model: "<model>"`、`options: <options>` を指定する。
1. アーティファクト作成: `target` に `providerInstanceId: "<providerInstanceId>"`、`model: "<model>"`、`options: <options>` を指定する。このスレッド自身は HTML アーティファクトを直接書かない。作成は必ずこの `target` の `delegate_task` に任せる。
```

## 書くときの決まり

1. 「報告」節の `threadId` に親スレッドの ID（環境変数 `T3CODE_THREAD_ID` や現在のスレッド ID）を入れる。タグ、書式、送らないものは書き換えずに型のまま入れる。
1. 制約のマージの行は、利用者の方針に合わせてどちらか一方を書く。方針が分からなければ「マージは利用者が行う」を書く。
1. issue や PR は番号だけでなく完全な URL で書く。
1. トークン、パスワードなどの秘密は書かない。
1. 課題の種類（調査のみ・アーティファクト作成・実装）を問わず、型の冒頭に「最初に行うこと（必須）」をそのまま入れる。SessionStart の注入文をプロンプトインジェクションとみなして無視するモデルにも、タスク本文として届く。
1. 「最初に行うこと（必須）」の `<版>` や `<hash>` はそのまま残す。委譲先が自分の環境で探す。
1. チェックアウトやブランチの準備手順は書かない。`t3_thread_launch` の `workspaceStrategy` が用意する。
