#!/usr/bin/env bash
# Mac の self-hosted runner を、ログインユーザから runner 専用のユーザへ移す(または新しく入れる)。
# 正本: melumuccu/ai の .agents/skills/#kf-global/kf-g-github-actions-selfhosted-runner/scripts/install.sh
# 手順と理由: 同じ skill の references/host-isolation.md・host-install-verify.md
#
# - ログインユーザで打つ(sudo で打たない)。管理者の操作は中で sudo する。gh はログインユーザのログインを使う。
# - 何度打ってもよい。できている所は飛ばす。
# - 前の runner(~/projects/_github-selfhosted-actions-runner/<repo>)は止めて、~/projects/_back/ へ移す(消さない)。
# - リポジトリごとに別のユーザを作る(既定 _ghrunner-<repo>)。1 つのユーザに同居させると、
#   あるリポジトリの PR が別のリポジトリの runner の登録情報(.credentials)やキャッシュを書き換えられるため。
#
# 使い方: bash install.sh <owner>/<repo>
#   例: bash install.sh melumuccu/hacksaw-shop
#   環境変数で上書きできる: RUNNER_NAME・RUNNER_LABELS・OLD_DIR・BACKUP_ROOT
#   専用ユーザ(_ghrunner-<repo>)とその置き場は上書きできない。名前のずれを作らないため
set -euo pipefail

die() { printf '\n❌ %s\n' "$*" >&2; exit 1; }
[ $# -eq 1 ] || die "使い方: bash install.sh <owner>/<repo>"
REPO=$1
printf '%s' "$REPO" | grep -qE '^[A-Za-z0-9_.-]+/[a-z0-9][a-z0-9-]*$' || die "<owner>/<repo> の形で、repo は英小文字・数字・- だけにしてください: $REPO"
NAME=${REPO#*/}
: "${RUNNER_NAME:=macstudio-$NAME}"
: "${RUNNER_LABELS:=self-hosted,macOS,ARM64,$NAME}"
SVC_USER=_ghrunner-$NAME
SVC_HOME=/Users/$SVC_USER
RUNNER_DIR=$SVC_HOME/$NAME
: "${OLD_DIR:=$HOME/projects/_github-selfhosted-actions-runner/$NAME}"
: "${BACKUP_ROOT:=$HOME/projects/_back}"
RUNNER_VERSION=2.338.2
RUNNER_SHA256=25a065af409ffa317ab4d5a3b614dd15fc9c40f2172bc1b35a1b1258e919a388
LABEL=actions.runner.${REPO%%/*}-${REPO#*/}.$RUNNER_NAME
PLIST=/Library/LaunchDaemons/$LABEL.plist

say() { printf '\n== %s\n' "$*"; }

[ "$(uname -s)" = Darwin ] || die "Mac で打ってください"
[ "$(id -u)" -ne 0 ] || die "sudo を付けずに打ってください(中で sudo します)"
[ "${#SVC_USER}" -le 31 ] || die "ユーザ名が長すぎます(31 文字まで): $SVC_USER"
command -v gh >/dev/null || die "gh がありません"
gh auth status >/dev/null 2>&1 || die "gh にログインしていません(gh auth login)"
# public の repo には self-hosted runner を絶対につながない(だれでも fork から PR を出し、この Mac でコードを動かせるため)
visibility=$(gh api "repos/$REPO" --jq .visibility) || die "$REPO の公開範囲を読めません"
[ "$visibility" = private ] || die "$REPO は $visibility です。self-hosted runner は private の repo だけで使います(ubuntu-latest にしてください)"

say "対象: $REPO → runner $RUNNER_NAME を $SVC_USER($RUNNER_DIR)へ"
# runner ごとにキャッシュ(mise・pnpm)が増えるので、起動ディスクの空きを先に見せる
df -h / | awk 'NR==2 {print "起動ディスクの空き: " $4}'

say "管理者のパスワードを聞きます(sudo)"
sudo -v
# 専用ユーザで打つコマンドが、ログインユーザのホーム(届かない)を cwd にして getcwd の警告を出さないようにする
cd /

# 1. 専用のユーザとグループ。staff には入れない(ログインユーザのホームは staff に読める 750 のため)
say "1. ユーザ $SVC_USER"
if dscl . -read "/Users/$SVC_USER" UniqueID >/dev/null 2>&1; then
  echo "もうある: $(id "$SVC_USER")"
else
  id_free() { ! dscl . -list /Users UniqueID | awk '{print $2}' | grep -qx "$1" && ! dscl . -list /Groups PrimaryGroupID | awk '{print $2}' | grep -qx "$1"; }
  uid=""
  for n in $(seq 450 499); do if id_free "$n"; then uid=$n; break; fi; done
  [ -n "$uid" ] || die "450〜499 に空いている ID がありません"
  sudo dscl . -create "/Groups/$SVC_USER"
  sudo dscl . -create "/Groups/$SVC_USER" PrimaryGroupID "$uid"
  sudo dscl . -create "/Groups/$SVC_USER" RealName "GitHub Actions runner ($NAME)"
  sudo dscl . -create "/Groups/$SVC_USER" Password '*'
  sudo dscl . -create "/Users/$SVC_USER"
  sudo dscl . -create "/Users/$SVC_USER" UniqueID "$uid"
  sudo dscl . -create "/Users/$SVC_USER" PrimaryGroupID "$uid"
  sudo dscl . -create "/Users/$SVC_USER" RealName "GitHub Actions runner ($NAME)"
  sudo dscl . -create "/Users/$SVC_USER" NFSHomeDirectory "$SVC_HOME"
  # ログインさせない(パスワードなし・シェルなし・ログイン画面に出さない)
  sudo dscl . -create "/Users/$SVC_USER" UserShell /usr/bin/false
  sudo dscl . -create "/Users/$SVC_USER" Password '*'
  sudo dscl . -create "/Users/$SVC_USER" IsHidden 1
  echo "作った: $(id "$SVC_USER")"
fi
if id -Gn "$SVC_USER" | tr ' ' '\n' | grep -qx -e staff -e admin; then
  die "$SVC_USER が staff か admin に入っています: $(id -Gn "$SVC_USER")"
fi
sudo mkdir -p "$SVC_HOME"
sudo chown "$SVC_USER:$SVC_USER" "$SVC_HOME"
sudo chmod 700 "$SVC_HOME"

# 2. 前の runner を止める(LaunchAgent)。登録は 4 の --replace で置き換わる
say "2. 前の runner を止める"
if [ -f "$OLD_DIR/.service" ]; then
  # uninstall が止めてから外す。先に stop すると uninstall の unload が「Input/output error」になる
  (cd "$OLD_DIR" && ./svc.sh uninstall || true)
else
  echo "前の runner の常駐はもうない"
fi

# 3. runner を専用ユーザのホームに置く
say "3. runner $RUNNER_VERSION を $RUNNER_DIR に置く"
# ログインユーザからは専用ユーザのホーム(700)の中が見えないので、確かめるのも専用ユーザで行う
as_svc() { sudo -u "$SVC_USER" env HOME="$SVC_HOME" "$@"; }
if as_svc test -x "$RUNNER_DIR/config.sh"; then
  echo "もうある"
else
  tmp=$(mktemp -d)
  curl -fsSL -o "$tmp/runner.tar.gz" "https://github.com/actions/runner/releases/download/v$RUNNER_VERSION/actions-runner-osx-arm64-$RUNNER_VERSION.tar.gz"
  echo "$RUNNER_SHA256  $tmp/runner.tar.gz" | shasum -a 256 -c -
  as_svc mkdir -p "$RUNNER_DIR"
  sudo tar -xzf "$tmp/runner.tar.gz" -C "$RUNNER_DIR"
  sudo chown -R "$SVC_USER:$SVC_USER" "$RUNNER_DIR"
  rm -rf "$tmp"
fi

# 4. GitHub に登録する(同じ名前の前の runner を置き換える。同じ名前・label なので workflow は変えなくてよい)
say "4. GitHub に $RUNNER_NAME を登録"
if as_svc test -f "$RUNNER_DIR/.runner"; then
  echo "もう登録してある"
else
  token=$(gh api -X POST "repos/$REPO/actions/runners/registration-token" --jq .token)
  as_svc bash -c 'cd "$1" && shift && ./config.sh "$@"' _ "$RUNNER_DIR" \
    --url "https://github.com/$REPO" --token "$token" \
    --name "$RUNNER_NAME" --labels "$RUNNER_LABELS" --work _work \
    --unattended --replace
fi
# job の環境。config.sh が書いた .path・.env を上書きする。
# ログインユーザのホームの中(~/.local・mise の shims・nvm・~/.cache)は PATH に入れない。
# 前の .env にあった MISE_DATA_DIR・PNPM_CONFIG_STORE_DIR(ログインユーザの ~/.cache/<repo>)は引き継がない。
# workflow が RUNNER_TOOL_CACHE の下を指定する。
printf '%s\n' "/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin" | as_svc tee "$RUNNER_DIR/.path" >/dev/null
printf '%s\n' "LANG=ja_JP.UTF-8" "HOME=$SVC_HOME" | as_svc tee "$RUNNER_DIR/.env" >/dev/null
as_svc cp "$RUNNER_DIR/bin/runsvc.sh" "$RUNNER_DIR/runsvc.sh"
as_svc chmod u+x "$RUNNER_DIR/runsvc.sh"

# 5. LaunchDaemon で常駐(ログインしていなくても動く。UserName で専用ユーザとして動かす)
say "5. LaunchDaemon $PLIST"
sudo tee "$PLIST" >/dev/null <<PLISTEOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array><string>$RUNNER_DIR/runsvc.sh</string></array>
  <key>UserName</key><string>$SVC_USER</string>
  <key>GroupName</key><string>$SVC_USER</string>
  <key>WorkingDirectory</key><string>$RUNNER_DIR</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>SessionCreate</key><true/>
  <key>ProcessType</key><string>Interactive</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>ACTIONS_RUNNER_SVC</key><string>1</string>
    <key>HOME</key><string>$SVC_HOME</string>
    <key>LANG</key><string>ja_JP.UTF-8</string>
  </dict>
  <key>StandardOutPath</key><string>$SVC_HOME/runner.stdout.log</string>
  <key>StandardErrorPath</key><string>$SVC_HOME/runner.stderr.log</string>
</dict>
</plist>
PLISTEOF
sudo chown root:wheel "$PLIST"
sudo chmod 644 "$PLIST"
# 同じ Label が動いていれば止める(専用ユーザの名前を変えるときなど)。
# bootout は止まり切る前に戻ることがあり、すぐ bootstrap すると「Bootstrap failed: 5: Input/output error」になるので、消えるまで待つ
if sudo launchctl print "system/$LABEL" >/dev/null 2>&1; then
  sudo launchctl bootout "system/$LABEL" 2>/dev/null || true
  for _ in $(seq 1 30); do
    sudo launchctl print "system/$LABEL" >/dev/null 2>&1 || break
    sleep 1
  done
  ! sudo launchctl print "system/$LABEL" >/dev/null 2>&1 || die "前の $LABEL が 30 秒たっても止まりません"
fi
sudo launchctl enable "system/$LABEL"
# bootstrap も一度は失敗することがあるので、少し待って 3 回まで試す
for n in 1 2 3; do
  if sudo launchctl bootstrap system "$PLIST"; then break; fi
  [ "$n" -lt 3 ] || die "LaunchDaemon を読み込めません。少し待ってから install.sh を打ち直してください"
  echo "読み込みに失敗したので、5 秒待ってもう一度試します($n/3)"
  sleep 5
done
sudo launchctl print "system/$LABEL" >/dev/null 2>&1 || die "LaunchDaemon $LABEL が読み込まれていません"
echo "✅ LaunchDaemon を読み込んだ"

# 6. 前の runner のフォルダを控えへ移す(消さない。中の認証情報は 4 で無効になっている)
say "6. 前の runner を控えへ移す"
if [ -d "$OLD_DIR" ]; then
  mkdir -p "$BACKUP_ROOT"
  dest="$BACKUP_ROOT/github-runner-$NAME-$(date +%Y%m%d-%H%M%S)"
  mv "$OLD_DIR" "$dest"
  echo "移した: $dest(要らなければ後で消してよい)"
else
  echo "もう移してある"
fi

say "できました。続けて verify.sh $REPO を打ってください"
