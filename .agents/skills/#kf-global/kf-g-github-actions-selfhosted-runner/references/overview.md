# 全体像と用語

## やさしい全体像

GitHub の Actions は、job を「runner」という常駐プログラムに渡して動かす。Mac Studio には repo ごとに 1 つの runner が常駐する。runner が動かすコード(PR のコードや依存の install スクリプト)は、runner を動かしている macOS ユーザの権限を持つ。そこで runner ごとに、ログインできない専用ユーザを作り、そのユーザで動かす。

```mermaid
flowchart TD
  GH[GitHub Actions] -->|"runs-on: [self-hosted, repo-a]"| A[runner<br/>ユーザ _ghrunner-repo-a]
  GH -->|"runs-on: [self-hosted, repo-b]"| B[runner<br/>ユーザ _ghrunner-repo-b]
  GH -->|Docker が要る job| U[ubuntu-latest]
  A -. 届かない .-> K[ログインユーザのホーム<br/>Keychain・~/projects・~/.ssh・docker.sock]
  B -. 届かない .-> K
  A -. 届かない .-> B
  A --> TA[_work/_tool<br/>mise・pnpm の cache]
  B --> TB[_work/_tool]
```

## この skill の 3 つの領域

| 領域 | 決めること | reference |
| --- | --- | --- |
| host | 専用ユーザ・LaunchDaemon・登録・確かめ | [host-isolation.md](host-isolation.md)、[host-install-verify.md](host-install-verify.md) |
| label | runner 名・label・`runs-on` | [label-naming.md](label-naming.md) |
| cache | `RUNNER_TOOL_CACHE`・mise・pnpm | [cache-overview.md](cache-overview.md) |

## 用語集

| 用語 | 意味 |
| --- | --- |
| self-hosted runner | 自分の機械で動かす Actions の runner。GitHub のクラウド runner(`ubuntu-latest` など)の反対 |
| `<repo-slug>` | GitHub のリポジトリ名(kebab-case)。label・runner 名・専用ユーザ名の元 |
| label | workflow の `runs-on` で runner を選ぶ札。`<repo-slug>` と同じ |
| 専用ユーザ | runner だけを動かす macOS ユーザ(`_ghrunner-<repo-slug>`)。ログイン不可、`staff`・`admin` に入れない |
| LaunchDaemon | `/Library/LaunchDaemons` の常駐設定。ログインしていなくても、指定したユーザで動く。ログインユーザの LaunchAgent(`svc.sh install`)の代わり |
| `RUNNER_TOOL_CACHE` | runner の `_work/_tool`。job をまたいで残るので、mise・pnpm の置き場にする |
| registration token | runner を GitHub に登録するための短命の token。`gh api -X POST repos/<owner>/<repo>/actions/runners/registration-token` で取る |
