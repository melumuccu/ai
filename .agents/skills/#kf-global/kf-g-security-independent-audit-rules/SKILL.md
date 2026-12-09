---
name: kf-g-security-independent-audit-rules
description: Use this skill whenever you create, design, or implement anything that touches security, such as authentication, authorization, secrets, keys, tokens, credentials, IAM or permissions, network exposure, encryption, sandboxing, or a decision artifact that recommends one of these. Apply it before asking a human to review, approve, decide, merge, or visually check that work, to require an audit by a different agent and to finish fixing its findings first.
---

# セキュリティ作業の独立監査ルール

セキュリティが絡む成果物を作成・設計・実装したら、作業したエージェントとは別のエージェントに監査させる。
監査が終わり、指摘の改善まで済んだ状態で初めて人に確認を求める。

## 基本原則（概要）

1. **別エージェントによる監査**: 作業したエージェント自身のレビュー、テストの通過、CI の通過を監査の代わりにしない
1. **改善してから人へ**: 監査の指摘を直し、直さない指摘には理由を書いてから人に確認を求める
1. **監査できなければ止まる**: 別エージェントの監査が走らないときは、未監査のまま人に判断や承認を求めず、止まった理由として報告する

## 参照ファイル

- [references/audit-procedure.md](references/audit-procedure.md) — 着手時・人へ出す前: 対象の見分け方、監査者の選び方、監査の観点、改善と再監査、人へ出すときの書き方を確認するとき

## 読み進め方

1. 作業がセキュリティに絡むかを [references/audit-procedure.md](references/audit-procedure.md) の「対象」で判定する
1. 秘密や認証情報の置き場を設計・提案するときは、`kf-g-security-secret-management-rules` の [ローカル認証情報の置き場](../kf-g-security-secret-management-rules/references/local-credentials.md) に従って案を作る
1. 成果物ができたら、[references/audit-procedure.md](references/audit-procedure.md) の「監査者の選び方」「監査の依頼」に沿って別エージェントへ監査を依頼する
1. 指摘を「改善と再監査」に沿って直し、必要なら再監査する
1. 「人へ出すとき」の形で監査結果を添え、人に確認を求める
1. 下記「最終チェック」で完了判定する

## 最終チェック

1. 監査したのが作業したエージェントとは別のエージェント（新しい文脈で起動したもの）で、モデルの系統も分かっている
1. 監査の指摘がすべて、直したか、直さない理由を書いたかのどちらかになっている
1. 直した量が多いときに再監査を済ませ、未解決の重大な指摘が残っていない
1. 人へ出す成果物（判断用アーティファクト、PR の本文、知らせ）に、監査者と結果の要約が載っている
1. 推奨案が、ローカルへの平文の秘密や鍵ファイルの配置を前提にしていない。やむを得ないときは代替手段を試せない理由と残るリスクが書いてある
