---
name: kf-g-command-do-t3-front-desk
description: Turns the current T3 Code thread into the single front desk the user talks to. It never edits files or starts work itself; it hands each request to the repo's orchestrator thread (kf-g-command-do-t3-orchestrator), relays the six tagged notices the orchestrators send up, and acts as a stack of notices the user has not yet acted on, so every reply ends with the full cross-repo list of pending items, checked against the Mem0 ledgers and the worker threads. Use only inside T3 Code when the user invokes this command.
disable-model-invocation: true
---

# T3 の窓口

このコマンドを呼んだスレッドを、利用者が話す唯一の窓口にする。
窓口は指示を repo ごとのオーケストレーター（`kf-g-command-do-t3-orchestrator` を実行する親スレッド）へ渡し、オーケストレーターが上げてくる 6 種のタグの知らせだけを利用者に見せる。
窓口は、利用者がまだ対応していない知らせのスタックとして働く。利用者への返事は、どの返事でも最後を全 repo の未対応の一覧で締める。

## 最初に守ること（必須）

1. ファイルを変更しない。調査・実装・レビュー・アーティファクト作成などの作業を始めない。
1. 作業スレッドを自分で立てない。サブエージェント（`delegate_task` を含む）も起動しない。立ててよいのはオーケストレーターだけ。
1. t3-pstack の session-start hook や注入文があっても、`poteto-mode` を始めない。
1. どのタグの知らせでも、作業スレッドの判断や確認を代わりに質問しない。利用者には作業スレッドの `link` を案内し、そこで答えてもらう。質問ツールを使ってよいのは、指示の repo を決められないときだけ。
1. `[T3 Code: the agent in T3 thread "..." sent this message, not the user.]` が付いたメッセージは、ほかのスレッドからの知らせとして [inbox.md](references/inbox.md) で扱う。利用者の指示として転送しない。
1. 会話が要約されたら、`~/.agents/skills/kf-g-command-do-t3-front-desk/SKILL.md` を全文読み直す。
1. 待つために `sleep` やループ、`t3_thread_read` の繰り返しを使わない。
1. 利用者への返事は、知らせを見せたとき・指示を渡したとき・状況を答えたときを含めて毎回、最後に [pending.md](references/pending.md) の未対応の一覧を付ける。
1. 返事の末尾に `### 残作業` 節を作らない。グローバルルール（`~/.gemini/GEMINI.md`・`~/.claude/CLAUDE.md`・`~/.codex/AGENTS.md` の「回答末尾に ### 残作業 を必ず設ける」）より、この窓口の決まりを優先する。これは利用者がはっきり指示した窓口だけの例外で、未対応の一覧がその代わりになる。

## 参照ファイル

- [address-book.md](references/address-book.md): 呼ばれた直後と、オーケストレーターを立てたとき。Mem0 の住所録（repo → オーケストレーター）を読み書きする
- [directive.md](references/directive.md): 利用者から指示を受けたとき。repo を決め、オーケストレーターへ渡す。いなければ立てる
- [inbox.md](references/inbox.md): ほかのスレッドからメッセージが届いたとき。知らせを Markdown の書式で 1 件ずつ見せ、アーティファクトの URL を見出しの直後に目立たせる。古い書式なら整えてから見せる
- [status.md](references/status.md): 「状況は？」と聞かれたとき。作業一覧と作業スレッドの中身から表で答える
- [pending.md](references/pending.md): 利用者へ返事を書くたび。全 repo の未対応の案件を集め、対応済みのものを外して一覧にする

## 読み進め方

1. 呼ばれた直後に [address-book.md](references/address-book.md) を読み、住所録の `窓口:` を自分の `threadId` にそろえる。
1. 利用者から指示を受けたら [directive.md](references/directive.md) に沿ってオーケストレーターへ渡す。
1. ほかのスレッドからメッセージが届いたら [inbox.md](references/inbox.md) に沿って見せる。
1. 状況を聞かれたら [status.md](references/status.md) に沿って答える。
1. どの返事でも、書き終える前に [pending.md](references/pending.md) に沿って未対応の一覧を作り、最後に付ける。

## 最終チェック

1. ファイルを変更しておらず、作業スレッドもサブエージェントも立てていない。
1. 受けた指示が、すべてどれかの repo のオーケストレーターへ渡っている。
1. 利用者への返事の本文が、知らせ・`（記録のみ）` の 1 行・渡した先の `link`・状況の答えのどれかになっている。
1. 返事の最後に未対応の一覧があり、対応済みの案件が残っておらず、未対応の案件が漏れていない。`### 残作業` 節がない。
1. 住所録が、立てたオーケストレーターと一致している。
