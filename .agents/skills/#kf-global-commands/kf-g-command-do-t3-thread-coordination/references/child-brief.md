# 委譲先スレッドに渡す指示

`t3_thread_launch` で立てたスレッドは親スレッドの会話を見られない。指示だけで作業を始められ、完了後に親スレッドへ報告を返せるように、次の型で書く。

```markdown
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
1. 完了後、親スレッド（`threadId: "<親スレッドの threadId>"`）へ `t3_thread_send` で結果を報告する。

## 制約
1. <触ってはいけない範囲、守る規約>

## 参照
1. <issue、PR、ドキュメントの完全な URL。関係するファイルのパス>

## 報告
最後に、親スレッド（`threadId: "<親スレッドの threadId>"`）へ `t3_thread_send` で結果、作った PR の完全な URL、変更要点、CI 結果、残った課題を短く報告する。
```

## 書くときの決まり

1. 親スレッドへ完了報告を返せるよう、完了条件と報告セクションに親スレッドの `threadId`（環境変数 `T3CODE_THREAD_ID` や現在のスレッド ID）と `t3_thread_send` による報告手順を明記する。
1. issue や PR は番号だけでなく完全な URL で書く。
1. トークン、パスワードなどの秘密は書かない。
1. 課題の種類（調査のみ・アーティファクト作成・実装）を問わず、型の冒頭に「最初に行うこと（必須）」をそのまま入れる。SessionStart の注入文をプロンプトインジェクションとみなして無視するモデルにも、タスク本文として届く。
1. `<版>` や `<hash>` はそのまま残す。委譲先が自分の環境で探す。
1. チェックアウトやブランチの準備手順は書かない。`t3_thread_launch` の `workspaceStrategy` が用意する。
