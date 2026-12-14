#!/usr/bin/env bash
# runner 専用ユーザから、ログインユーザの物と他のリポジトリの runner に届かないことを確かめる。何も変えない。
# 正本: melumuccu/ai の .agents/skills/#kf-global/kf-g-github-actions-selfhosted-runner/scripts/verify.sh
#
# ログインユーザで打つ(sudo を付けない)。gh にログインしていること。
# 使い方: bash verify.sh <owner>/<repo>
#   専用ユーザはいつも既定の _ghrunner-<repo> を見る(上書きできない)。名前が違えば ❌ になる。
#   RUNNER_NAME だけは install.sh と同じく環境変数で上書きできる。
#   VERIFY_DENY_PATHS: 専用ユーザから届いてはいけないパスを : 区切りで足す(例 /Volumes/1TB_Immich:/Volumes/1TB_Immich/Vault)。
#     ログインユーザからは読めることも確かめる。
set -uo pipefail

[ $# -eq 1 ] || { echo "使い方: bash verify.sh <owner>/<repo>" >&2; exit 2; }
REPO=$1
NAME=${REPO#*/}
: "${RUNNER_NAME:=macstudio-$NAME}"
SVC_USER=_ghrunner-$NAME
SVC_HOME=/Users/$SVC_USER
RUNNER_DIR=$SVC_HOME/$NAME
: "${VERIFY_DENY_PATHS:=}"
LABEL=actions.runner.${REPO%%/*}-${REPO#*/}.$RUNNER_NAME
LOGIN_HOME=$HOME
fail=0
ok() { printf '✅ %s\n' "$1"; }
ng() { printf '❌ %s\n' "$1"; fail=1; }
# 専用ユーザで打って、失敗すれば(届かなければ)よい
denied() { if sudo -u "$SVC_USER" env HOME="$SVC_HOME" "${@:2}" >/dev/null 2>&1; then ng "$1 に届く"; else ok "$1 に届かない"; fi; }

sudo -v || exit 1
cd /

echo "== repo"
visibility=$(gh api "repos/$REPO" --jq .visibility 2>/dev/null || echo 不明)
if [ "$visibility" = private ]; then ok "$REPO は private"; else ng "$REPO は $visibility(self-hosted runner は private の repo だけ。すぐ runner を止め、ubuntu-latest にする)"; fi

echo "== 専用ユーザ($REPO)"
# 専用ユーザが無いと、下の「届かない」確認は sudo -u が失敗するだけで、中身を見ずに ✅ になる。ここで止める
if ! id "$SVC_USER" >/dev/null 2>&1; then
  ng "$SVC_USER が無い"
  printf '\n%s\n' "専用ユーザは $SVC_USER の名前にそろえます。別の名前で作ってあるなら、install.sh $REPO で入れ直し、retire-user.sh <古いユーザ> で片付けてください(references/host-install-verify.md「専用ユーザの名前を変える・外す」)。ここで止めます"
  exit 1
fi
ok "$SVC_USER がある($(id "$SVC_USER"))"
if id -Gn "$SVC_USER" | tr ' ' '\n' | grep -qx -e staff -e admin; then ng "$SVC_USER が staff か admin に入っている"; else ok "$SVC_USER は staff にも admin にも入っていない"; fi

echo "== runner"
sudo launchctl print "system/$LABEL" >/dev/null 2>&1 && ok "LaunchDaemon $LABEL が読み込まれている" || ng "LaunchDaemon $LABEL が無い"
# ps のユーザ名は長いと切れるので、UID で比べる
svc_uid=$(id -u "$SVC_USER" 2>/dev/null || echo none)
listener_uids=$(ps -axo uid=,command= | grep '[R]unner.Listener' | grep -F "$RUNNER_DIR/" | awk '{print $1}')
if [ -n "$listener_uids" ] && ! printf '%s\n' "$listener_uids" | grep -vqx "$svc_uid"; then ok "Runner.Listener が $SVC_USER で動いている"; else ng "$NAME の Runner.Listener が $SVC_USER で動いていない"; fi
if launchctl list 2>/dev/null | grep -qF "$LABEL"; then ng "前の LaunchAgent($LABEL)がログインユーザに残っている"; else ok "前の LaunchAgent は無い"; fi
[ -e "$LOGIN_HOME/Library/LaunchAgents/$LABEL.plist" ] && ng "前の LaunchAgent の plist が残っている" || ok "前の LaunchAgent の plist は無い"

echo "== ログインユーザの物に届かないこと"
denied "ログインユーザのホーム($LOGIN_HOME)" ls "$LOGIN_HOME"
denied "$LOGIN_HOME/projects" ls "$LOGIN_HOME/projects"
denied "Keychain(login.keychain-db)" head -c 1 "$LOGIN_HOME/Library/Keychains/login.keychain-db"
denied "$LOGIN_HOME/.ssh" ls "$LOGIN_HOME/.ssh"
if [ -S /var/run/docker.sock ] || [ -L /var/run/docker.sock ]; then
  denied "Docker(/var/run/docker.sock)" /usr/local/bin/docker -H unix:///var/run/docker.sock version
fi

if [ -n "$VERIFY_DENY_PATHS" ]; then
  echo "== 足したパス(VERIFY_DENY_PATHS)"
  IFS=: read -r -a extra <<<"$VERIFY_DENY_PATHS"
  for p in "${extra[@]}"; do
    [ -n "$p" ] || continue
    if [ ! -e "$p" ]; then ng "$p が無い(確かめられない)"; continue; fi
    denied "$p" ls "$p"
    ls "$p" >/dev/null 2>&1 && ok "ログインユーザから $p が読める" || ng "ログインユーザから $p が読めない"
  done
fi

echo "== 他のリポジトリの runner に届かないこと"
others=0
for u in $(dscl . -list /Users | grep -E '^_ghrunner(-|$)'); do
  [ "$u" = "$SVC_USER" ] && continue
  others=1
  other_home=$(dscl . -read "/Users/$u" NFSHomeDirectory 2>/dev/null | awk '{print $2}')
  [ -n "$other_home" ] && denied "$u のホーム($other_home)" ls "$other_home"
done
[ "$others" -eq 1 ] || echo "(他の runner 専用ユーザはまだ無い)"

echo
if [ "$fail" -eq 0 ]; then echo "すべて ✅"; else echo "❌ があります"; fi
exit "$fail"
