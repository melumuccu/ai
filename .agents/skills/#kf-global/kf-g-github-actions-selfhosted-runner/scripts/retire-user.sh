#!/usr/bin/env bash
# もう使わない runner 専用ユーザ(_ghrunner*)を、ホームの控えを取ってから消す。
# 正本: melumuccu/ai の .agents/skills/#kf-global/kf-g-github-actions-selfhosted-runner/scripts/retire-user.sh
# 手順: 同じ skill の references/host-install-verify.md「専用ユーザの名前を変える・外す」
#
# - ログインユーザで打つ(sudo で打たない)。管理者の操作は中で sudo する。
# - そのユーザで動く LaunchDaemon か、macOS の下働き(/usr/sbin・/usr/libexec・/System)以外のプロセスが残っていれば、何もせずに止まる。
#   下働きだけなら、y を打った後に止めてから消す。
# - ホームは ~/projects/_back/runner-user-<ユーザ>-<日時> へ移し、持ち主をログインユーザに変える(消さない)。
# - ユーザとグループそのものは戻せない。消す前に中身を見せ、y を打ったときだけ消す。
#
# 使い方: bash retire-user.sh <ユーザ>
#   例: bash retire-user.sh _ghrunner
set -euo pipefail

say() { printf '\n== %s\n' "$*"; }
die() { printf '\n❌ %s\n' "$*" >&2; exit 1; }

[ $# -eq 1 ] || die "使い方: bash retire-user.sh <ユーザ>"
TARGET=$1
: "${BACKUP_ROOT:=$HOME/projects/_back}"

[ "$(uname -s)" = Darwin ] || die "Mac で打ってください"
[ "$(id -u)" -ne 0 ] || die "sudo を付けずに打ってください(中で sudo します)"
# runner 専用ユーザだけを相手にする(ふつうのユーザを消さないため)
printf '%s' "$TARGET" | grep -qE '^_ghrunner(-[a-z0-9-]+)?$' || die "runner 専用ユーザ(_ghrunner か _ghrunner-<repo>)だけを消せます: $TARGET"

if ! dscl . -read "/Users/$TARGET" UniqueID >/dev/null 2>&1; then
  say "ユーザ $TARGET はもう無い"
  ls -d "$BACKUP_ROOT/runner-user-$TARGET-"* 2>/dev/null && echo "↑ 控え" || true
  exit 0
fi
uid=$(dscl . -read "/Users/$TARGET" UniqueID | awk '{print $2}')
home=$(dscl . -read "/Users/$TARGET" NFSHomeDirectory | awk '{print $2}')

say "管理者のパスワードを聞きます(sudo)"
sudo -v
cd /

say "1. まだ使われていないか"
daemons=$(grep -lE "<string>$TARGET</string>" /Library/LaunchDaemons/*.plist 2>/dev/null || true)
[ -z "$daemons" ] || die "$TARGET で動く LaunchDaemon が残っています。先に install.sh で別のユーザへ移してください:
$daemons"
# runner が動いていた間に macOS が起こした下働き(distnoted・lsd など)は、runner が止まっても残る。
# それらは消す前に止めてよい。それ以外(runner・job が起こした物)が残っていれば止まる
procs=$(ps -axo uid=,pid=,command= | awk -v u="$uid" '$1==u {$1=""; sub(/^ /,""); print}')
others=$(printf '%s\n' "$procs" | awk 'NF && $2 !~ "^(/usr/sbin/|/usr/libexec/|/System/)"')
[ -z "$others" ] || die "$TARGET(UID $uid)で、macOS の下働き以外のプロセスが動いています。止まってから打ってください:
$others"
helpers=$(printf '%s\n' "$procs" | awk 'NF')
if [ -n "$helpers" ]; then
  echo "macOS の下働きだけが残っている(消す前に止める):"
  printf '%s\n' "$helpers"
fi
echo "✅ LaunchDaemon も runner のプロセスも無い"

say "2. $TARGET の中身(読むだけ)"
id "$TARGET"
echo "ホーム: $home"
sudo du -sh "$home" 2>/dev/null || echo "(ホームが無い)"
sudo ls -la "$home" 2>/dev/null | head -20 || true

printf '\n%s を消します。ホームは %s/ へ移します。よければ y を打って Enter: ' "$TARGET" "$BACKUP_ROOT"
read -r answer
[ "$answer" = y ] || die "y 以外だったので何もしていません"

if [ -n "$helpers" ]; then
  say "3. macOS の下働きを止める"
  # 下働きは launchd のユーザの領域(user/<UID>)で動き、pkill しても起こし直される。先に領域を畳む
  sudo launchctl bootout "user/$uid" 2>/dev/null || true
  sudo pkill -u "$uid" || true
  for _ in $(seq 1 10); do pgrep -u "$uid" >/dev/null || break; sleep 1; done
  sudo pkill -9 -u "$uid" 2>/dev/null || true
  sleep 1
  ! pgrep -u "$uid" >/dev/null || die "$TARGET のプロセスが止まりません。何もせずに止めます"
  echo "止めた"
fi

say "4. ホームを控えへ移す"
if sudo test -d "$home"; then
  mkdir -p "$BACKUP_ROOT"
  dest="$BACKUP_ROOT/runner-user-$TARGET-$(date +%Y%m%d-%H%M%S)"
  sudo mv "$home" "$dest"
  # 持ち主の UID はもう誰でもなくなるので、ログインユーザが開けて消せるようにする
  sudo chown -R "$(id -un):staff" "$dest"
  echo "移した: $dest(中の runner の登録情報は --replace で無効になっている。要らなければ後で消してよい)"
else
  echo "ホームはもう無い"
fi

say "5. ユーザとグループを消す"
sudo dscl . -delete "/Users/$TARGET"
if dscl . -read "/Groups/$TARGET" >/dev/null 2>&1; then sudo dscl . -delete "/Groups/$TARGET"; fi

say "6. 確かめ"
fail=0
if dscl . -read "/Users/$TARGET" >/dev/null 2>&1; then echo "❌ ユーザ $TARGET がまだある"; fail=1; else echo "✅ ユーザ $TARGET は無い"; fi
if dscl . -read "/Groups/$TARGET" >/dev/null 2>&1; then echo "❌ グループ $TARGET がまだある"; fail=1; else echo "✅ グループ $TARGET は無い"; fi
if sudo test -e "$home"; then echo "❌ $home がまだある"; fail=1; else echo "✅ $home は無い"; fi
[ "$fail" -eq 0 ] && echo "すべて ✅" || exit 1
