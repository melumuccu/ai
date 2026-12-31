# skills

## Setup

`mise install` で `pre-commit` と `gitleaks` も入る。先に `mise` を使える状態にしてから進める。

```sh
mise install
mise run hooks-install
```

`hooks-install` は `pre-commit install` と `pre-commit install --hook-type pre-push` をまとめて実行する。

## Tasks

フック設定を確認する:

```sh
mise run hooks-validate
```

## @kf/lint

スキル規約を静的 lint 化した CLI。詳細は [packages/kf-lint/README.md](packages/kf-lint/README.md)。

```sh
pnpm --dir packages/kf-lint install
pnpm --dir packages/kf-lint test
```

## グローバル skill を Claude Code・Antigravity へ届ける

main にマージしたあと、この Mac で次を実行する:

```sh
scripts/sync-global-skills-for-home.sh
```

スクリプトは `npx skills add melumuccu/ai -g -a claude-code antigravity -s '*' -y` で入れ、各 agent が読む場所が `origin/main` と一致するかを確かめる。
無人でも動くため、`skills` の版はスクリプトの `SKILLS_CLI` で固定する。版を上げるときは、[scripts/t3-workflows/skill-drift-check.ts](scripts/t3-workflows/skill-drift-check.ts) の AI への指示文にある版も合わせる。
確認だけなら `--check` を付ける。不一致があれば `NG:` を出して exit 1 で終わる。

| agent | 読む場所 | 中身 |
| --- | --- | --- |
| 正本 | `~/.agents/skills/<skill>` | 実体 |
| Claude Code | `~/.claude/skills/<skill>` | 正本への symlink |
| Antigravity（`agy`） | `~/.gemini/config/skills/<skill>` | 正本への symlink |
| T3 Code の Antigravity | `~/.t3/userdata/providers/antigravity/<hash>/config/` の `skills` か `skills.json` | `~/.gemini/config/skills` への symlink、または `skills.json` の `entries[].path`（どちらもないときはスクリプトが symlink を張る） |

1. agent は必ず `claude-code` と `antigravity` の 2 つを指定する。配布先が 1 か所だと、CLI は symlink ではなくコピーを置き、正本の `~/.agents/skills` を更新しない。
1. Codex は使っていないので指定しない。
1. `npx skills update -g` と `--discover` は使わない。agent（Claude Code など）の中で実行すると、`-a` を付けない操作はその agent と `~/.agents/skills` を直接読む agent にしかリンクしないので、新しい skill が Antigravity へ届かない。スクリプトを流し直す。
1. skill を消した・改名したときは、スクリプトが `WARN:` で古い名前を出す。`npx skills remove -g <古い skill 名> -y` で外す。
1. `~/.gemini/antigravity/skills`（CLI 1.4 系の配置先）と `~/.gemini/skills`（Gemini CLI）は配布先にしない。

## 配布 skill のずれを毎日検査して直す

T3 workflow（T3 Code の Labs 機能）の `skill-drift-check` が毎日 9:30 に動く。

1. `scripts/sync-global-skills-for-home.sh --check` で検査する。`origin/main` と一致しなければ 15 分後に再検査する
1. それでもずれていれば、`scripts/sync-global-skills-for-home.sh` で同期する
1. 同期で直らない、または検査できないときは、T3 の `hq` プロジェクト（`~/hq`）で AI を 1 回起動して直す。モデルは Claude と Gemini のうち週の残量が多いほうを選ぶ。どちらも使えなければ起動しない
1. workflow が検査し直す。一致しなければ T3 Code の Workflows 画面に質問を出す。AI も `ai` のオーケストレーターへ `[要確認]` を送る

直った日は知らせない。

AI は全権限（`full-access`）で動く。してよい操作は指示文（`skill-drift-check.ts` の `REPAIR_BRIEF`）で絞るだけで、技術的な制限ではない。
使うモデルは同じファイルの `MODELS` に書く。種類ごとの最新から一番安いものを選び、新しいモデルが出たら手で替える（Haiku は、`check_model_availability.py` の許可一覧に新しい版が載るとテストが落ちる）。

正本は [scripts/t3-workflows/skill-drift-check.ts](scripts/t3-workflows/skill-drift-check.ts)。`~/projects/ai` の checkout を検査と同期に使う。

置く・更新する（symlink にしない。編集途中の内容が自動実行に入るため）:

```sh
git -C ~/projects/ai pull --ff-only
mkdir -p ~/.t3/workflows
cp ~/projects/ai/scripts/t3-workflows/skill-drift-check.ts ~/.t3/workflows/
```

本体を変えたときは `version` を上げる。未完了の実行が残っている間は、古い `version` の定義も残す。

手動で動かす（`--key` は毎回変える）:

```sh
t3 workflow start skill-drift-check --input "{\"scheduledAt\":\"$(date -u +%Y-%m-%dT%H:%M:%SZ)\"}" --key "manual-$(date +%Y%m%d-%H%M%S)"
```

- 「ずれ N 件を自動で直せなかった」と出たとき: `scripts/sync-global-skills-for-home.sh` を実行し、残った `NG:`・`WARN:` を直してから、質問で再検査を選ぶ
- 「検査スクリプトが古い、または編集中」と出たとき: `git -C ~/projects/ai diff origin/main -- scripts/sync-global-skills-for-home.sh` で差分を確かめてから `pull --ff-only` する
- 止めるとき: 未完了の実行を `t3 workflow cancel <run>` で止め、`~/.t3/workflows/skill-drift-check.ts` を消す

## プラグインを決めた版だけ入れる

全部の会話で自動で動くプラグインは、点検した commit だけを入れる。使う commit は [plugins/marketplace.json](plugins/marketplace.json) に書く。

| プラグイン | 使う所 | 版の決め方 |
| --- | --- | --- |
| `cc-safety-net`（危険なコマンドの見張り） | Claude Code・Antigravity | `plugins/marketplace.json` の `sha` |
| `t3-pstack` | 同上 | 同上 |
| `agy-fast` | Antigravity | `0.3.4` のまま更新しない。中身の指紋を `scripts/sync-plugins-for-home.sh` に書く |

main にマージしたあと、この Mac で次を実行する:

```sh
scripts/sync-plugins-for-home.sh
```

- 本家を取ってきて Antigravity 用にフックの設定を直し、見張りに見本のコマンドを渡す。`ls` が通り、`git reset --hard`・`.git` の消去・壊れた入力が止まることを確かめてから、Claude Code・Antigravity の順に入れ替える。見本のとおりに動かなければ、何も入れ替えない
- `--check` は、入っている中身・設定・見本を確かめるだけ。`--try <commit>` は、マージ前の一覧を入れずに試す。`--from <commit>` は、その commit の一覧に戻す
- 途中で止まったら、もう一度実行する
- Claude Code は次に始める会話から、Antigravity は動いている会話でもすぐに新しい版になる

スクリプトが変えない、手で 1 回だけ入れる設定（`--check` が確かめる）:

- `~/.claude/settings.json` の `env` に `"CC_SAFETY_NET_BLOCK_ON_HOOK_FAILURE": "1"`。`cc-safety-net` 2.10.0 から、見張りが自分の失敗で判定できないときの既定が「通す」になった。それを「止める」に戻す
- `~/.gemini/cache/agy-fast/config.json` に `{"autoUpdate":"off"}`
- `cc-safety-net` と `t3-pstack` を、本家の配布元（`@cc-marketplace`・`@t3-pstack`）から入れたままにしない。同じプラグインが 2 つあると、片方のフックしか動かない

見張りの不具合で AI の道具が全部止まったら、ターミナルで `~/projects/ai/scripts/sync-plugins-for-home.sh --from <前の commit>` を実行して戻す。

テスト（macOS だけ。使い捨てのホームで動かす）:

```sh
mise run test-sync-plugins
```

## 定期の用事を T3 workflow で動かす

[scripts/t3-workflows/routines.ts](scripts/t3-workflows/routines.ts) に、決まった時刻に動く用事をまとめている。確認はコードだけで行い、要るときだけ AI を起動する。

| workflow | いつ | すること |
| --- | --- | --- |
| `due-task-check` | 毎日 9:00 | 期日の来た用事を台帳から探し、`due-task-ask` を始める |
| `due-task-ask` | 上から | 軽いモデルの AI が、担当のオーケストレーターへ `[要確認]` を 1 回送る |
| `due-task-answer` | 返事を受けた AI から | 済んだ・延期・やめるを台帳に書く |
| `dependency-check` | 毎日 8:00 | `my-assistants` と `coding-ai` の Dependabot の通知と PR を番号だけ調べ、見るものがあれば `dependency-fix` を始める |
| `dependency-fix` | 上から | 作業用モデルの AI が、確認・修正・マージ・報告まで進める |
| `mem0-upstream-check` | 毎週月曜 9:00 | Mem0 の公式更新を調べ、候補があるときだけ作業用モデルの AI が影響を調べて `[判断]` を上げる |
| `skill-update-check` | 毎週水曜 10:00 | 借りた指示書とプラグイン（下の表）を本家と見比べ、取り込める版があれば `skill-update-import` を始める。入っているプラグインと、`agy-fast` の脆弱性の情報も確かめる |
| `skill-update-import` | 上から | 作業用モデルの AI が、本家のまま写した PR をレビュー・監査・マージ・配布・報告まで進める。プラグインは、マージの前に必ず聞く。最後にコードが、入った中身が本家と同じかを確かめる |

- 期日のある用事の登録と、AI の報告の決まりは、`kf-g-command-do-t3-orchestrator` の `references/unattended-report.md` にある
- 期日の用事に返事がなくても催促しない。知らせて 14 日たったものは、`due-task-check` の結果の `unanswered` に出る
- AI は全権限（`full-access`）で動く。してよいことは指示文で絞るだけで、技術的な制限ではない
- 軽いモデルは `LIGHT_MODELS` に書く（`skill-drift-check.ts` とそろえる）。作業用モデルは、`coding-ai` のダッシュボードの設定の `worker` から使えるものを上から選ぶ
- 失敗は、軽いモデルの AI が担当へ知らせる。送れなければ Workflows 画面に質問を出す。同じ失敗は 7 日に 1 回だけ知らせる
- 借りた指示書は手で写さない。公開か、初めて見た日から 7 日以上たった版だけを取り込む。本家のリリースのタグを版とみなし、リリースのない `skill-creator` だけは、フォルダを変えた commit を版とみなす（名前は `v0.0.<本流の最初から何番目か>`。初回も見つけた日から待つ）。`gh-stack` は、この Mac の `gh stack` コマンドの版までしか上げない（コマンドは更新しない）
- 取り込みは、レビューと監査に通れば聞かずに進む。新しいプログラムや通信が増えたなど、更新の性質が変わった目印（`routines.ts` の `MARKS`）が 1 つでもあれば、新しい版を動かす前に `[判断]` で聞く
- プラグインは、点検に通っても毎回 `[判断]` で聞く。聞くのは 1 つにつき月に 1 回まで。見比べは毎週する。途中で失敗して聞くところまで進まなければ、次の週にやり直す
- `cc-safety-net` は、本家がタグのソースから作って `plugin` ブランチに出した配布物を使う。commit の題と `Source:` の行でタグと結び付け、決められなければ取り込まずに知らせる

見ている借りた指示書とプラグイン（定義は `routines.ts` の `BORROWED` と `PLACES`）:

| 名前 | 本家 | 置き場所 | 版の記録 | 入れたあと |
| --- | --- | --- | --- | --- |
| `gh-stack` | `github/gh-stack` | `.agents/skills/`・`.agents-external-skills/` | `skills-lock.json` | `scripts/sync-global-skills-for-home.sh` で配る |
| `yomiyasu` | `nanaism/yomiyasu` | 同上 | 同上 | 同上 |
| `obsidian-skills`（4 つで 1 件） | `obsidianmd/obsidian-skills` | `my-assistants` の `.claude/skills/` | `my-assistants` の `skills-lock.json` | なし。知らせは `my-assistants` の担当へ |
| `diagram-design` | `cathrynlavery/diagram-design` | `.agents/on-demand-skills/` | `.agents/on-demand-skills/sources.json` | `~/projects/ai` を `pull --ff-only` |
| `skill-creator` | `anthropics/skills` | 同上 | 同上 | 同上 |
| `t3-pstack` | `chhoumann/t3-pstack` | 写さない（commit だけを書く） | `plugins/marketplace.json` | `~/projects/ai` を `pull --ff-only` し、`scripts/sync-plugins-for-home.sh` で入れる |
| `cc-safety-net` | `kenryu42/cc-safety-net` | 同上 | 同上 | 同上 |

台帳は T3 の `store` にある。

| キー | 中身 |
| --- | --- |
| `due-task/` | 期日のある用事 |
| `dependency/` | 後回しにした通知・PR と、次に見る日 |
| `mem0-upstream/reported` | 報告済みの Mem0 の候補の commit |
| `skill-update/<名前>/seen` | 借りた指示書の、見た版・commit・初めて見た日 |
| `skill-update/<名前>/hold` | 止めている版。その版以下は取り込まない |
| `skill-update/<名前>/month` | プラグインで、最後に聞いた月（`2027-01` の形）。消すと、その月にもう一度聞く |
| `routine-alert/`・`routine-failure/` | 失敗を最後に知らせた日と、続けて失敗した回数 |

置く・更新する（symlink にしない。`version` の扱いは `skill-drift-check` と同じ）:

```sh
git -C ~/projects/ai pull --ff-only
cp ~/projects/ai/scripts/t3-workflows/routines.ts ~/.t3/workflows/
```

手動で動かす（`--key` は毎回変える。`due-task-check`・`mem0-upstream-check`・`skill-update-check` も同じ）:

```sh
t3 workflow start dependency-check --input "{\"scheduledAt\":\"$(date -u +%Y-%m-%dT%H:%M:%SZ)\"}" --key "manual-$(date +%Y%m%d-%H%M%S)"
```

借りた指示書を止める・戻すとき:

- 1 つだけ止める: `t3 workflow store set "skill-update/<名前>/hold" '{"tag":"*"}'`。再開するときは、この行を消す
- 取り込んだ版を戻す: **先に** `t3 workflow store set "skill-update/<名前>/hold" '{"tag":"v1.2.3"}'` で、その版を書く（`obsidian-skills` は `1.2.3` の形。もっと新しい版か `*` の行があれば書き換えない）。そのあと取り込みの PR を revert し、上の表の「入れたあと」をする。先に書かないと、次の水曜にまた入る
- プラグインをすぐ戻すときは、先に `scripts/sync-plugins-for-home.sh --from <前の commit>` を実行し、そのあと上の手順で `hold` と revert をする
- 「入っているプラグインの検査」と出た: `scripts/sync-plugins-for-home.sh --check` の `NG:` を見る。入れ直すなら `--check` を外して実行する
- 「中身が、本家と違う」「ほかのファイルにも触っている」と出た: PR と main を調べて直す。`hold` の行があれば、直すか消すまで、その指示書は取り込まれない
- 「この Mac の ~/projects/ai に入っていない」と出た: `~/projects/ai` を `main` に戻し、変更を片付けてから `pull --ff-only` する。`hold` の行がなければ、次の週には知らせない
- 「台帳（seen）の形が違う」と出た: 行を消すと待つ日数を公開日から数え直すので、中身を直す

止めるとき:

1. 未完了の実行を `t3 workflow list` で探し、`t3 workflow cancel <run>` で止める
1. `t3 workflow store list due-task/` を控える。`asked`（返事待ち）の用事は、`due-task-ask` の実行を `t3 workflow show <run>` で見て、AI のスレッドも控える
1. `~/.t3/workflows/routines.ts` を消す
1. `waiting` の用事は予定タスクに作り直す。`asked` の AI のスレッドへ、次の文を送る
   > workflow は止めた。`due-task-answer` は呼ばない。返事が延期なら、その日付の予定タスクを作ってから担当へ `[完成]` を送る。済んだ・やめるなら、そのまま `[完成]` を送って終える。この連絡は返事ではないので、返事が来るまで待つ
1. 移し終えた行を `t3 workflow store delete <キー>` で消す（残すと、次に置いたときにまた知らせる）
1. 借りた指示書の `skill-update/` の行も消す（`t3 workflow store list skill-update/`）。止めている版（`hold`）を残したいときは、その行だけ残す
1. Dependabot と Mem0 の確認を予定タスクに戻す。期日のある用事の決まりも、予定タスクを使う形へ戻す

## 止まった作業スレッドを自動で再開する

T3 workflow の `quota-resume`（正本: [scripts/t3-workflows/quota-resume.ts](scripts/t3-workflows/quota-resume.ts)）が 15 分ごとに動く。AI が立てた未完了の作業スレッドのうち、エラーで止まって 15 分以上たったものを検知し、固定の文を送って続きを始めさせる。

- 利用枠切れ（`usage_limit`）: 枠のリセットまで 15 分超あるとき、承認済み定額枠内の使える別モデル（残り 20% 超）へ切り替えて再開文を送る。同じスレッドは 24 時間で 2 回まで
- 一時エラー（`provider_error`・`transport_error`）: 更新から 15 分以上 6 時間以内のとき、モデルを変えずに同じモデルへ再実行文を送る。同じスレッドは 24 時間で 2 回まで
- 1 回の実行で送るのは、切り替えを先に処理して合わせて 3 本まで。送れた失敗（`latestRunId`）へは二度送らない。再実行は、送信に失敗しても同じ失敗へ送り直さない（切り替えは 3 回まで送り直す）。上限超過・送信失敗・検知の 3 回連続失敗は `quota-resume-alert` が Workflows 画面に質問カードを出す（同じ理由・スレッドは 7 日に 1 回まで）

設定と台帳は T3 の `store` に置く。

| キー | 中身 |
| --- | --- |
| `quota-resume/mode` | 全体の動作（`on`・`record`・`off`。未設定は `off` 扱い） |
| `quota-resume/targets` | 見る repo 名（`~/projects/<名前>`）と、除外するオーケストレーターの `threadId` の対応 |
| `quota-resume/retry-mode` | 一時エラー再実行の動作（`on`・`record`・`off`。未設定は `off` 扱い。`mode` が `off` なら動かず、片方が `record` なら記録だけ） |
| `quota-resume/thread/<threadId>`・`quota-resume/retry/<threadId>` | 切り替え・再実行の履歴（7 日で消える） |
| `quota-resume/alert/`・`quota-resume/detect-failures` | 質問カードの 7 日抑止と、検知の連続失敗回数 |

置く・更新する（symlink にしない。`version` の扱いは `skill-drift-check` と同じ。配置しただけでは `quota-resume/retry-mode` が未設定のため一時エラーの再実行は動かない。`cp` の前に、`t3 workflow list` で `quota-resume` の未完了の実行がないことを確かめる。戻すときも同じ）:

```sh
git -C ~/projects/ai pull --ff-only
mkdir -p ~/.t3/workflows
cp ~/projects/ai/scripts/t3-workflows/quota-resume.ts ~/.t3/workflows/
```

一時エラー再実行の止め入れ。値は JSON の文字列で渡す（`'"on"'`: 送信、`'"record"'`: 記録だけ、`'"off"'`: 停止）:

```sh
t3 workflow store set quota-resume/retry-mode '"on"'
```

戻し方:

- 一時エラーの再実行だけ止める: `t3 workflow store set quota-resume/retry-mode '"off"'`（workflow 全体を止めるなら `t3 workflow store set quota-resume/mode '"off"'`）
- 前の版へ戻す: 先に `t3 workflow store set quota-resume/retry-mode '"off"'` で止め、1 つ前の commit の `scripts/t3-workflows/quota-resume.ts` を `~/.t3/workflows/quota-resume.ts` へ `cp` し直す

## サブエージェント 設定の sync 方法

### Cursor

以下を実行 -> ~/.cursor/.agents ディレクトリに sync される

```
scripts/sync-agents-for-cursor.sh
```

## Cursor hooks

日本語校正 hook の手順は [.agents/hooks/ai-ja-readability/README.md](.agents/hooks/ai-ja-readability/README.md) にある。

## (PJ ごとに要対応) marketingskills カスタマイズ

グローバル skills として入れた coreyhaines31/marketingskills 向け。
正本は `.agents/custom/coreyhaines31/marketingskills/`。
コピー先は skill が読むパス（プロジェクトの `.agents/` と `~/marketing-plans/`）。

```
scripts/sync-marketingskills-custom-for-local.sh --project /path/to/product-repo
```
