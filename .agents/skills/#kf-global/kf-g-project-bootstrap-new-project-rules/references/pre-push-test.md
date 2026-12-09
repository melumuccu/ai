# pre-push で全テスト実行

## 方針

- push 前に PJ 内の全テストを実行する。
- 1 件でも失敗したら push を止める（hook が非ゼロ終了）。
- lefthook の `pre-push` で実行する。`lefthook.yml` の `pre-push.commands` に載せる。
- pre-push では gitleaks hook（[gitleaks-lefthook.md](gitleaks-lefthook.md)）と test hook の両方を置く。

## 前提

- `mise.toml` に `test` task があり、`mise run test` で全テストが走ること（[devcontainer-mise.md](devcontainer-mise.md) の mise 日常 task 一式）。
- frontend あり PJ では Vite+ の test コマンドを `test` task に載せる（[frontend-vite-plus.md](frontend-vite-plus.md)）。
- backend のみ PJ では、その言語の test runner を `test` task に集約する。

## `lefthook.yml`

- `pre-push.commands` に test 実行コマンドを追加する。
- gitleaks の pre-push hook と test hook は同じ `lefthook.yml` の `pre-push.commands` に共存させる。`parallel: true` で gitleaks と test の両方が走る。
- hook 例:

```yaml
pre-push:
  parallel: true
  commands:
    gitleaks:
      run: mise exec -- gitleaks git --redact --verbose
    test:
      run: mise run test
```

## 検証

- `lefthook run pre-push --command test` で手動実行できること。
- 意図的に失敗するテストを置き、`git push` が拒否されることを確認する。

## 不適用

- テストを書かない PJ、または `test` task を定義しない PJ では **不適用**。
