# .agents/on-demand-skills

使用頻度が低いためグローバル配布（`~/.agents/skills`）から外し、必要な場面でのみ直接参照するスキル置き場。

## 運用ルール

- 普段のセッションには読み込まない（固定トークン 0）。
- 各スキルの存在と用途は Mem0（`project: "global"`, `kind: "fact"`）に登録し、該当タスクが発話されたときだけエージェントがこのディレクトリ配下の `SKILL.md` を読む。
- どのリポジトリの作業中でも、`~/projects/ai/.agents/on-demand-skills/<skill 名>/SKILL.md` を直接参照する。

## 配置しているスキル

| スキル | 参照する場面 |
|---|---|
| `skill-creator` | 新規スキル作成・既存スキル改善・eval 実行時 |
| `kf-g-skill-authoring-body-structure-rules` | `SKILL.md` 本文の構造を設計・見直すとき |
| `kf-g-skill-naming-creation-organization-rules` | スキルの命名・配置・整理を決めるとき |
| `kf-g-project-bootstrap-new-project-rules` | 新規プロジェクト立ち上げ時の初期設定・規約整備 |
| `kf-g-github-actions-selfhosted-runner` | Mac Studio 向け self-hosted runner の新規構築・移行時 |
