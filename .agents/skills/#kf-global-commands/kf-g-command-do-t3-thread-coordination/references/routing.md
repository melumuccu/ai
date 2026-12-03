# 課題の振り分け

課題を受けたら、次の表で振り分け先を 1 つ決める。
迷ったら、利用者が後からそのスレッドを開いて直接やり取りしたくなるかで決める。なりそうなら `t3_thread_launch` にする。

| 課題の種類 | 振り分け先 |
|---|---|
| 質問、状況確認、作業一覧の整理 | 自分で答える |
| 調査、レビュー、短い試行 | `delegate_task` |
| PR まで進める実装、長く続く作業 | `t3_thread_launch` |

## 自分で答える

1. 答えるのに必要な読み取りだけをする。ファイルは編集しない。
1. 1 行で済む修正でも、リポジトリに変更が入るなら子に渡す。親の作業ツリーを汚さないため。

## delegate_task

1. `mode` は既定の `async` にする。結果がこのターンのうちに要るときだけ `wait` にする。
1. `role` は課題に合わせて `research`、`review`、`implementation` などを選ぶ。
1. ファイルを変える子は `isolation: "worktree"` にする。読むだけの子は既定の `shared` でよい。
1. `target` は省略して親と同じモデルにする。t3-pstack の models.md で役割ごとのモデルを決めている場合は、子の `poteto-mode` がそれに従う。
1. 返ってきた `taskId` を作業一覧に書く。止めるときは `task_cancel` を使う。

## t3_thread_launch

1. `projectId` は課題の対象リポジトリのプロジェクトにする。`t3_project_list` で探す。
1. 対象リポジトリが T3 のプロジェクトとして登録されていなければ、利用者に登録を頼む。プロジェクトの登録には full-access のスレッドが要り、権限が足りないと `capability_denied` で拒否される。
1. `workspaceStrategy` は `type: "worktree"` にし、ブランチ名を付ける。
1. 基準は次のように決める。
   - 独立した課題: `baseRef` に既定ブランチ（例: `origin/main`）を指定し、`startFromOrigin: true` にする。
   - 未 push のコミットに依存する課題や、積み重ねる課題: その手元のブランチを `baseRef` にし、`startFromOrigin: false` にする。
1. 指示は `message` に書く。チェックアウトの準備手順は書かない。`workspaceStrategy` が用意する。
1. 返ってきた `link` を作業一覧に書く。

## 振り分けたあと

1. 利用者には、どこに振り分けたかと子のリンクだけを短く返す。
1. 作業一覧を書き換える（[ledger.md](ledger.md)）。
