#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
SOURCE="melumuccu/ai"
# 無人でも実行するため、乗っ取られた新しい版を自動で取り込まないよう固定する
SKILLS_CLI="skills@1.12.2"
AGENTS=(claude-code antigravity)
CANONICAL_DIR="${HOME}/.agents/skills"
# agent ごとに実際に読むディレクトリ。AGENTS と同じ順に並べる
AGENT_DIRS=("${HOME}/.claude/skills" "${HOME}/.gemini/config/skills")
ANTIGRAVITY_DIR="${HOME}/.gemini/config/skills"
T3_ANTIGRAVITY_PROFILES="${HOME}/.t3/userdata/providers/antigravity"

show_help() {
  cat <<EOF
Usage:
  ./scripts/sync-global-skills-for-home.sh [--check]

Install every distributed skill of ${SOURCE} (latest main) into this Mac for
Claude Code and Antigravity, then verify each place the agents read:

  - ${CANONICAL_DIR}/<skill> matches origin/main
  - ~/.claude/skills/<skill> and ~/.gemini/config/skills/<skill> are symlinks to it
  - every T3 Antigravity profile reaches ~/.gemini/config/skills, through its
    config/skills link or an entry of config/skills.json
    (a link is created when neither exists)

Options:
  --check  Verify only. Skip install and link creation.
  --help   Show this help message.
EOF
}

check_only=false
for arg in "$@"; do
  case "${arg}" in
    --check) check_only=true ;;
    --help) show_help; exit 0 ;;
    *) echo "Unknown option: ${arg}" >&2; show_help >&2; exit 2 ;;
  esac
done

errors=0
fail() {
  echo "NG: $*" >&2
  errors=$((errors + 1))
}

real_dir() {
  (cd -P "$1" 2>/dev/null && pwd) || true
}

# T3 は skill の場所を config/skills の symlink か config/skills.json の entries[].path で渡す
t3_profile_reaches_skills() {
  local config="$1" target path
  target="$(real_dir "${ANTIGRAVITY_DIR}")"
  [[ -n "${target}" ]] || return 1
  [[ "$(real_dir "${config}/skills")" == "${target}" ]] && return 0
  [[ -f "${config}/skills.json" ]] || return 1
  while IFS= read -r -d '' path; do
    [[ "${path}" == /* && "$(real_dir "${path}")" == "${target}" ]] && return 0
  done < <(/usr/bin/jq -j '.entries | arrays | .[] | objects | .path | strings | . + "\u0000"' "${config}/skills.json" 2>/dev/null)
  return 1
}

link_t3_profiles() {
  local config
  for config in "${T3_ANTIGRAVITY_PROFILES}"/*/config; do
    [[ -d "${config}" ]] || continue
    t3_profile_reaches_skills "${config}" && continue
    if [[ ! -e "${config}/skills" && ! -L "${config}/skills" ]]; then
      ln -s "${ANTIGRAVITY_DIR}" "${config}/skills"
      echo "linked: ${config}/skills -> ${ANTIGRAVITY_DIR}"
    fi
  done
}

if [[ "${check_only}" == false ]]; then
  # SSH の鍵は下の git fetch だけに使わせる
  env -u SSH_AUTH_SOCK npx -y "${SKILLS_CLI}" add "${SOURCE}" -g -a "${AGENTS[@]}" -s '*' -y
  link_t3_profiles
fi

main_tree="$(mktemp -d)"
trap 'rm -rf "${main_tree}"' EXIT
git -C "${REPO_ROOT}" fetch -q origin main
git -C "${REPO_ROOT}" archive origin/main | tar -x -C "${main_tree}"
main_sha="$(git -C "${REPO_ROOT}" rev-parse --short origin/main)"

distributed=()
for skill_md in \
  "${main_tree}/.agents/skills/#kf-global"/*/SKILL.md \
  "${main_tree}/.agents/skills/#kf-global-commands"/*/SKILL.md \
  "${main_tree}/.agents-external-skills"/*/SKILL.md; do
  [[ -f "${skill_md}" ]] && distributed+=("$(dirname "${skill_md}")")
done
if [[ ${#distributed[@]} -eq 0 ]]; then
  echo "NG: origin/main に配布対象の skill が見つからない" >&2
  exit 1
fi

for src in "${distributed[@]}"; do
  name="$(basename "${src}")"
  canonical="${CANONICAL_DIR}/${name}"
  if [[ ! -d "${canonical}" ]]; then
    fail "${canonical} がない"
    continue
  fi
  if ! diff -rq -x .DS_Store "${src}" "${canonical}" >/dev/null; then
    fail "${canonical} が origin/main (${main_sha}) と違う"
  fi
  canonical_real="$(real_dir "${canonical}")"
  for i in "${!AGENTS[@]}"; do
    link="${AGENT_DIRS[$i]}/${name}"
    if [[ ! -L "${link}" || -z "${canonical_real}" ]]; then
      fail "${link} が symlink でない（${AGENTS[$i]}）"
    elif [[ "$(real_dir "${link}")" != "${canonical_real}" ]]; then
      fail "${link} が ${canonical} を指していない（${AGENTS[$i]}）"
    fi
  done
done

for config in "${T3_ANTIGRAVITY_PROFILES}"/*/config; do
  [[ -d "${config}" ]] || continue
  if ! t3_profile_reaches_skills "${config}"; then
    fail "${config} の skills と skills.json のどちらも ${ANTIGRAVITY_DIR} を指していない（T3 の Antigravity プロファイル）"
  fi
done

# main から消えた・改名された skill の残りを知らせる（remove は人が名前を確かめて行う）
for installed in "${CANONICAL_DIR}"/*/; do
  [[ -d "${installed}" ]] || continue
  name="$(basename "${installed}")"
  found=false
  for src in "${distributed[@]}"; do
    [[ "$(basename "${src}")" == "${name}" ]] && found=true && break
  done
  if [[ "${found}" == false ]]; then
    echo "WARN: ${name} は origin/main の配布対象にない。不要なら npx ${SKILLS_CLI} remove -g ${name} -y" >&2
  fi
done

if [[ ${errors} -gt 0 ]]; then
  echo "${errors} 件の不一致（origin/main ${main_sha}）" >&2
  exit 1
fi
echo "OK: ${#distributed[@]} skill が origin/main ${main_sha} と一致（Claude Code・Antigravity・T3 の Antigravity プロファイル）"
