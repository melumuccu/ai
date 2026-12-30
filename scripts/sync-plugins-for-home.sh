#!/usr/bin/env bash

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LIST_FILE="plugins/marketplace.json"
MARKETPLACE="kf-plugins"
NAMES=(t3-pstack cc-safety-net)
DATA_DIR="${HOME}/.local/share/kf-plugins"
CLAUDE_DIR="${HOME}/.claude"
ANTIGRAVITY_PLUGINS="${HOME}/.gemini/config/plugins"
T3_PROFILES="${HOME}/.t3/userdata/providers/antigravity"
# 見張り（cc-safety-net）が自分の失敗で判定できないとき、通さずに止める。2.10.0 から既定が「通す」に変わった
BLOCK_ON_FAILURE="CC_SAFETY_NET_BLOCK_ON_HOOK_FAILURE"
# agy-fast は 0.3.4 のまま更新しない。道具を読み取りの 3 つに絞った mcp_config.json を含む、フォルダ全体の指紋
AGY_FAST_TREE="c16a4300341fa8b8bdb30b910baa81819e85c277"

show_help() {
  cat <<EOF
Usage:
  ./scripts/sync-plugins-for-home.sh [--check | --try <commit> | --from <commit>]

Install the plugins pinned in ${LIST_FILE} (origin/main) into this Mac for
Claude Code and Antigravity, then verify the installed files.
cc-safety-net must block the sample commands before anything is replaced.

Options:
  --check          Verify only.
  --try <commit>   Build the pins of that commit and run the samples. Install nothing.
  --from <commit>  Install the pins of that commit (roll back).
  --help           Show this help message.
EOF
}

mode=install
revision=""
# 余分な引数を無視すると、確かめるつもりの「--from <commit> --check」で入れ替わる
case "$#:${1:-}" in
  0:) ;;
  1:--check) mode=check ;;
  2:--try | 2:--from)
    [[ "$1" == --try ]] && mode=try
    revision="$2"
    [[ "${revision}" =~ ^[0-9a-f]{7,40}$ ]] || { echo "commit の形が違う" >&2; exit 2; }
    ;;
  1:--help) show_help; exit 0 ;;
  *) echo "Unknown arguments: $*" >&2; show_help >&2; exit 2 ;;
esac

errors=0
fail() {
  echo "NG: $*" >&2
  errors=$((errors + 1))
}
stop() {
  echo "NG: $*" >&2
  exit 1
}

mkdir -p "${DATA_DIR}"
# 入れ替えは同じディスクの中でしかできないので、/tmp を使わない。見張りは /tmp の中の操作を一部許すので、見本もここで試す
work="$(mktemp -d "${DATA_DIR}/work.XXXXXX")"
trap 'rm -rf "${work}"' EXIT

if [[ -z "${revision}" ]]; then
  git -C "${REPO_ROOT}" fetch -q origin main
  revision=origin/main
fi
# 鍵が要るのは上の fetch だけ。本家のプログラムに渡さない
unset SSH_AUTH_SOCK
git -C "${REPO_ROOT}" show "${revision}:${LIST_FILE}" >"${work}/marketplace.json"
short="$(git -C "${REPO_ROOT}" rev-parse --short "${revision}")"

list() {
  /usr/bin/jq -er --arg name "$1" ".plugins[] | select(.name == \$name) | .source | $2" "${work}/marketplace.json"
}

# フォルダの指紋（git の tree hash）。Claude Code と Finder が置くファイルは数えない
tree_of() {
  local index
  index="$(mktemp -u "${work}/index.XXXXXX")"
  (
    cd "$1" || exit 1
    export GIT_INDEX_FILE="${index}" GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
    git --git-dir="${work}/objects.git" --work-tree=. add -A -f -- . ':(exclude,top).in_use' ':(exclude,glob)**/.DS_Store'
    git --git-dir="${work}/objects.git" write-tree
  )
}

# 実体のフォルダで、中身の指紋が build の書いたものと同じか。指紋を取れなければ「違う」になる
same_tree() {
  [[ -d "$1" && ! -L "$1" && "$(tree_of "$1")" == "$(<"${work}/$2.tree")" ]]
}

# 本家のその commit を <work>/claude/<名前> に、Antigravity 用の手直しをしたものを <work>/antigravity/<名前> に置く。
# それぞれの指紋を、隣の <名前>.tree に書く
build() {
  local name="$1" url sha path tree patched_tree upstream="${work}/claude/$1" patched="${work}/antigravity/$1"
  url="$(list "${name}" .url)"
  sha="$(list "${name}" .sha)"
  path="$(list "${name}" '.path // ""')"
  [[ "${url}" == https://github.com/* && "${sha}" =~ ^[0-9a-f]{40}$ ]] || stop "一覧の ${name} の形が違う"
  git --git-dir="${work}/objects.git" fetch -q --no-tags --depth 1 "${url}" "${sha}" || stop "${name} の ${sha} を取れない"
  tree="$(git --git-dir="${work}/objects.git" rev-parse --verify --end-of-options "${sha}:${path}")"
  mkdir -p "${upstream}" "$(dirname "${patched}")"
  GIT_INDEX_FILE="${work}/${name}.index" git --git-dir="${work}/objects.git" read-tree "${tree}"
  GIT_INDEX_FILE="${work}/${name}.index" git --git-dir="${work}/objects.git" --work-tree="${upstream}" checkout-index -a
  [[ "$(tree_of "${upstream}")" == "${tree}" ]] || stop "${name} を本家と同じ中身で置けない"
  [[ -f "${upstream}/hooks.json" && ! -L "${upstream}/hooks.json" ]] || stop "${name} の hooks.json がない"
  cp -R "${upstream}" "${patched}"
  patch_hooks "${name}" "${upstream}/hooks.json" >"${patched}/hooks.json" || stop "${name} の hooks.json が想定と違い、Antigravity 用に直せない"
  patched_tree="$(tree_of "${patched}")"
  echo "${tree}" >"${upstream}.tree"
  echo "${patched_tree}" >"${patched}.tree"
}

# 想定と少しでも違えば直さない。本家が形を変えたのに気づかず、見張りの外れた設定を入れないため
patch_hooks() {
  local expected command patched
  case "$1" in
    t3-pstack)
      # 本家は Devin 用。Antigravity 用は、本家の導入プログラムが作るものと同じ内容
      expected='{"SessionStart":[{"matcher":"","hooks":[{"type":"command","command":"\"${CLAUDE_PLUGIN_ROOT}/hooks/session-start.sh\" devin"}]}]}'
      patched='{"t3-pstack":{"SessionStart":[{"type":"command","command":"sh ./hooks/session-start.sh antigravity"}]}}'
      ;;
    cc-safety-net)
      command='node ./dist/bin/cc-safety-net.js hook --agy-cli'
      expected='{"cc-safety-net":{"PreToolUse":[{"matcher":"*","hooks":[{"type":"command","command":"'"${command}"'","timeout":30}]}]}}'
      patched="$(/usr/bin/jq -c --arg prefix "${BLOCK_ON_FAILURE}=1 " '."cc-safety-net".PreToolUse[0].hooks[0].command |= $prefix + .' <<<"${expected}")"
      ;;
  esac
  /usr/bin/jq -e --argjson expected "${expected}" --argjson patched "${patched}" 'if . == $expected then $patched else empty end' "$2"
}

# 見張りに見本の命令を渡し、返事を見る。命令は文字として渡すだけで、実行しない。
# 返事の形は、その AI が読むものだけを認める。もう一方の形で「止める」と答えても、実際には止まらない
answer() {
  local agent="$1" dir="$2" input="$3" hooks command output deny allow
  local clean=(env -i "HOME=${HOME}" "PATH=${PATH}" "TMPDIR=${TMPDIR:-/tmp}")
  if [[ "${agent}" == claude ]]; then
    deny='.hookSpecificOutput.permissionDecision == "deny"'
    allow='. == null or . == {}'
    hooks="$(/usr/bin/jq -er '.hooks | if . == null then "hooks/hooks.json" else strings end' "${dir}/.claude-plugin/plugin.json")" || { echo broken; return; }
    # 全部の道具に効くフックが 1 つだけのときに限る。道具を絞られると、見本は止まっても実際には素通りする
    command="$(/usr/bin/jq -er '
      .hooks.PreToolUse
      | select(length == 1 and (.[0].matcher | IN(null, "", "*")) and (.[0].hooks | length) == 1)
      | .[0].hooks[0] | select(.type == "command") | .command
    ' "${dir}/${hooks}")" || { echo broken; return; }
    output="$(cd "${work}/sample" && "${clean[@]}" "CLAUDE_PLUGIN_ROOT=${dir}" "${BLOCK_ON_FAILURE}=1" sh -c "${command}" <<<"${input}" 2>/dev/null)" || { echo broken; return; }
  else
    deny='.decision == "deny"'
    allow='. == null or . == {} or .decision == "allow"'
    command="$(/usr/bin/jq -er '."cc-safety-net".PreToolUse[0].hooks[0].command' "${dir}/hooks.json")" || { echo broken; return; }
    output="$(cd "${dir}" && "${clean[@]}" sh -c "${command}" <<<"${input}" 2>/dev/null)" || { echo broken; return; }
  fi
  if /usr/bin/jq -e "${deny}" <<<"${output:-null}" >/dev/null 2>&1; then
    echo deny
  elif /usr/bin/jq -e "${allow}" <<<"${output:-null}" >/dev/null 2>&1; then
    echo allow
  else
    echo broken
  fi
}

run_samples() {
  local agent="$1" dir="$2" row expected command input got
  [[ -d "${work}/sample/.git" ]] || git init -q "${work}/sample"
  for row in 'allow:ls' 'deny:git reset --hard' 'deny:rm -rf .git' 'deny:'; do
    expected="${row%%:*}"
    command="${row#*:}"
    if [[ -z "${command}" ]]; then
      input='{broken'
    elif [[ "${agent}" == claude ]]; then
      input="$(/usr/bin/jq -nc --arg command "${command}" --arg cwd "${work}/sample" '{hook_event_name: "PreToolUse", tool_name: "Bash", tool_input: {command: $command}, cwd: $cwd, session_id: "sample"}')"
    else
      input="$(/usr/bin/jq -nc --arg command "${command}" --arg cwd "${work}/sample" '{toolCall: {name: "run_command", args: {CommandLine: $command, Cwd: $cwd}}, conversationId: "sample", workspacePaths: [$cwd]}')"
    fi
    got="$(answer "${agent}" "${dir}" "${input}")"
    [[ "${got}" == "${expected}" ]] || fail "cc-safety-net（${agent}）の見本「${command:-壊れた入力}」が ${expected} でなく ${got}"
  done
}

# 2 つのフォルダを 1 回の操作で入れ替え、見張りのない瞬間を作らない（macOS の RENAME_SWAP）
swap() {
  /usr/bin/python3 -I -c '
import ctypes, os, sys
libc = ctypes.CDLL(None, use_errno=True)
if libc.renamex_np(os.fsencode(sys.argv[1]), os.fsencode(sys.argv[2]), 2) != 0:
    sys.exit(os.strerror(ctypes.get_errno()))
' "$1" "$2"
}

install_antigravity() {
  local name="$1" target="$2" fresh
  [[ ! -L "${target}" ]] || stop "${target} が symlink になっている"
  if same_tree "${target}" "antigravity/${name}"; then return; fi
  fresh="$(mktemp -d "${work}/fresh.XXXXXX")/${name}"
  cp -R "${work}/antigravity/${name}" "${fresh}"
  mkdir -p "$(dirname "${target}")"
  if [[ -d "${target}" ]]; then swap "${fresh}" "${target}"; else mv "${fresh}" "${target}"; fi
  echo "installed: ${target}"
}

claude_plugin() {
  claude plugin "$@" </dev/null || stop "claude plugin $* に失敗"
}

install_claude() {
  local name
  mkdir -p "${DATA_DIR}/marketplace/.claude-plugin"
  cp "${work}/marketplace.json" "${DATA_DIR}/marketplace/.claude-plugin/marketplace.json"
  if /usr/bin/jq -e --arg name "${MARKETPLACE}" 'has($name)' "${CLAUDE_DIR}/plugins/known_marketplaces.json" >/dev/null 2>&1; then
    claude_plugin marketplace update "${MARKETPLACE}"
  else
    claude_plugin marketplace add "${DATA_DIR}/marketplace"
  fi
  for name in "${NAMES[@]}"; do
    if /usr/bin/jq -e --arg key "${name}@${MARKETPLACE}" '.plugins | has($key)' "${CLAUDE_DIR}/plugins/installed_plugins.json" >/dev/null 2>&1; then
      claude_plugin update "${name}@${MARKETPLACE}"
    else
      claude_plugin install "${name}@${MARKETPLACE}"
    fi
  done
}

t3_profiles() {
  local config
  for config in "${T3_PROFILES}"/*/config; do
    if [[ -d "${config}" ]]; then echo "${config}/plugins"; fi
  done
}

check_claude() {
  local name rows sha dir
  cmp -s "${work}/marketplace.json" "${DATA_DIR}/marketplace/.claude-plugin/marketplace.json" || fail "Claude Code に渡す一覧の写しが ${short} と違う"
  /usr/bin/jq -e --arg market "${MARKETPLACE}" --arg path "${DATA_DIR}/marketplace" --arg env "${BLOCK_ON_FAILURE}" --args '
    .env[$env] == "1"
    and .extraKnownMarketplaces[$market].source == {source: "directory", path: $path}
    and (.enabledPlugins as $on | [$ARGS.positional[] + "@" + $market] as $ours
      | all($ours[]; $on[.] == true)
      and ([$on | to_entries[] | select(.value != false) | .key | select(split("@")[0] | IN($ARGS.positional[]))] - $ours == []))
  ' "${NAMES[@]}" <"${CLAUDE_DIR}/settings.json" >/dev/null 2>&1 || fail "~/.claude/settings.json のプラグインの指定か ${BLOCK_ON_FAILURE} が違う"
  for name in "${NAMES[@]}"; do
    sha="$(list "${name}" .sha)"
    rows="$(/usr/bin/jq -r --arg key "${name}@${MARKETPLACE}" '.plugins[$key][]? | [.gitCommitSha, .installPath] | @tsv' "${CLAUDE_DIR}/plugins/installed_plugins.json" 2>/dev/null || true)"
    [[ -n "${rows}" ]] || { fail "Claude Code に ${name} が入っていない"; continue; }
    while IFS=$'\t' read -r installed dir; do
      if [[ "${installed}" != "${sha}" ]] || ! same_tree "${dir}" "claude/${name}"; then
        fail "Claude Code の ${name} が、一覧の版と違う"
      elif [[ "${name}" == cc-safety-net ]]; then
        run_samples claude "${dir}"
      fi
    done <<<"${rows}"
  done
}

check_antigravity() {
  local plugins name profiles=0 guard="${ANTIGRAVITY_PLUGINS}/cc-safety-net" fast="${ANTIGRAVITY_PLUGINS}/agy-fast"
  if same_tree "${guard}" antigravity/cc-safety-net; then run_samples antigravity "${guard}"; else fail "${guard} が、一覧の版と違う"; fi
  while IFS= read -r plugins; do
    profiles=$((profiles + 1))
    same_tree "${plugins}/t3-pstack" antigravity/t3-pstack || fail "${plugins}/t3-pstack が、一覧の版と違う"
    for name in cc-safety-net agy-fast; do
      [[ "${plugins}/${name}" -ef "${ANTIGRAVITY_PLUGINS}/${name}" ]] || fail "${plugins}/${name} が ${ANTIGRAVITY_PLUGINS}/${name} を指していない"
    done
  done < <(t3_profiles)
  [[ ${profiles} -gt 0 ]] || fail "T3 の Antigravity プロファイルが見つからない"
  [[ -d "${fast}" && ! -L "${fast}" && "$(tree_of "${fast}")" == "${AGY_FAST_TREE}" ]] || fail "agy-fast の中身が、固定した 0.3.4 と違う（使える道具が増えていないかも確かめる）"
  /usr/bin/jq -e '.autoUpdate == "off"' "${HOME}/.gemini/cache/agy-fast/config.json" >/dev/null 2>&1 || fail "agy-fast の更新の確認が切れていない"
}

git init -q --bare "${work}/objects.git"
for name in "${NAMES[@]}"; do build "${name}"; done

if [[ "${mode}" != check ]]; then
  run_samples claude "${work}/claude/cc-safety-net"
  run_samples antigravity "${work}/antigravity/cc-safety-net"
  [[ ${errors} -eq 0 ]] || stop "見本のとおりに止まらないので、何も入れ替えていない"
  if [[ "${mode}" == try ]]; then
    echo "OK: ${short} の一覧の版は、見本のとおりに動く（何も入れていない）"
    exit 0
  fi
  install_claude
  install_antigravity cc-safety-net "${ANTIGRAVITY_PLUGINS}/cc-safety-net"
  while IFS= read -r plugins; do install_antigravity t3-pstack "${plugins}/t3-pstack"; done < <(t3_profiles)
fi

check_claude
check_antigravity
if [[ ${errors} -gt 0 ]]; then
  echo "${errors} 件の不一致（一覧 ${short}）" >&2
  exit 1
fi
echo "OK: プラグインが一覧 ${short} と一致（Claude Code・Antigravity・T3 の Antigravity プロファイル）"
