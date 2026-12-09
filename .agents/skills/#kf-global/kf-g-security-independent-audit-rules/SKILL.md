---
name: kf-g-security-independent-audit-rules
description: Use this skill whenever you create, design, implement, or modify anything that touches security, such as authentication, authorization, secrets, keys, tokens, credentials, IAM or permissions, network exposure, encryption, sandboxing, untrusted input boundaries (path handling, shell or SQL execution), or a decision artifact that recommends one of these. Apply it before asking a human to review, approve, decide, merge, or visually check that work, to require an audit by a different agent and to finish fixing its findings first.
---

# セキュリティ作業の独立監査ルール

セキュリティが絡む成果物を作成・設計・実装・変更したら、作業したエージェントとは別のエージェントに監査させる。
監査が終わり、指摘の改善まで済んだ状態で初めて人に確認を求める。

## 基本原則（概要）

1. **別エージェントによる監査**: 作業したエージェント自身の見直し、テストの通過、CI の通過を監査の代わりにしない
1. **改善してから人へ**: 重大と要対応の指摘を直し、直した結果を再監査に通してから人に確認を求める
1. **監査できなければ止まる**: 別エージェントの監査が走らないとき、または直しても重大・要対応の指摘が残るときは、人に判断や承認を求めず、止まった理由として報告する

## 参照ファイル

- [references/audit-procedure.md](references/audit-procedure.md) — 着手時・人へ出す前: 対象の見分け方、監査者の選び方、監査の観点、改善と再監査、人へ出すときの書き方を確認するとき

## 読み進め方

1. 作業がセキュリティに絡むかを [references/audit-procedure.md](references/audit-procedure.md) の「対象」で判定する
1. 成果物ができたら、「監査者の選び方」「監査の依頼」に沿って別エージェントへ監査を依頼する
1. 指摘を「改善と再監査」に沿って直し、再監査する
1. 「人へ出すとき」の形で監査結果を添え、人に確認を求める
1. 下記「最終チェック」で完了判定する

## 最終チェック

1. 監査したのが、作業したエージェントとも指示を出した親エージェントとも別に起動したエージェントで、モデルが記録されている
1. 重大と要対応の指摘がすべて直り、直した結果が再監査を通っている
1. 直さなかった指摘が軽微だけで、それぞれに理由が書いてある
1. 人へ出す成果物（判断用アーティファクト、PR の本文、知らせ、チャットでの提案）に、監査者と結果の要約が載っている
