#!/usr/bin/env bash
# ~/.agents/skills (npx skills add -g の正本) の各 skill を ~/.claude/skills へ symlink する。
# 冪等。既存の実体フォルダと、別の場所を指す symlink は上書きせず報告だけする。
# 正本側から消えた skill を指す壊れた symlink は消す。

set -euo pipefail

SOURCE_DIR="${SKILLS_SOURCE_DIR:-${HOME}/.agents/skills}"
TARGET_DIR="${CLAUDE_SKILLS_DIR:-${HOME}/.claude/skills}"
DRY_RUN=0

usage() {
  cat <<EOF
usage: $(basename "$0") [--dry-run]

  ${SOURCE_DIR}/<skill> を ${TARGET_DIR}/<skill> へ symlink する。
  --dry-run  変更せず、行う操作だけを表示する

  環境変数 SKILLS_SOURCE_DIR / CLAUDE_SKILLS_DIR で場所を変えられる。
EOF
}

for arg in "$@"; do
  case "${arg}" in
    --dry-run) DRY_RUN=1 ;;
    -h | --help)
      usage
      exit 0
      ;;
    *)
      usage >&2
      exit 2
      ;;
  esac
done

if [[ ! -d "${SOURCE_DIR}" ]]; then
  echo "source directory not found: ${SOURCE_DIR}" >&2
  exit 1
fi

run() {
  ((DRY_RUN)) || "$@"
}

prefix=""
((DRY_RUN)) && prefix="[dry-run] "

if [[ ! -d "${TARGET_DIR}" ]]; then
  echo "${prefix}mkdir ${TARGET_DIR}"
  run mkdir -p "${TARGET_DIR}"
fi

linked=0
ok=0
skipped=0
pruned=0

shopt -s nullglob
for src in "${SOURCE_DIR}"/*/; do
  src="${src%/}"
  name="$(basename "${src}")"
  [[ -f "${src}/SKILL.md" ]] || continue
  dest="${TARGET_DIR}/${name}"

  if [[ -L "${dest}" ]]; then
    current="$(readlink "${dest}")"
    # npx skills add -a claude-code は相対 symlink を張るので、解決後の実体で比べる。
    if [[ -e "${dest}" && "$(cd "${dest}" && pwd -P)" == "$(cd "${src}" && pwd -P)" ]]; then
      ok=$((ok + 1))
      continue
    fi
    echo "skip   ${dest} -> ${current} (別の場所を指す symlink)"
    skipped=$((skipped + 1))
    continue
  fi

  if [[ -e "${dest}" ]]; then
    echo "skip   ${dest} (実体のフォルダ。手で退避してから再実行する)"
    skipped=$((skipped + 1))
    continue
  fi

  echo "${prefix}link   ${dest} -> ${src}"
  run ln -s "${src}" "${dest}"
  linked=$((linked + 1))
done

# 正本側から消えた skill を指す壊れた symlink だけを消す。
for dest in "${TARGET_DIR}"/*; do
  [[ -L "${dest}" && ! -e "${dest}" ]] || continue
  current="$(readlink "${dest}")"
  case "${current}" in
    "${SOURCE_DIR}"/* | */.agents/skills/*) ;;
    *) continue ;;
  esac
  echo "${prefix}prune  ${dest} -> ${current} (リンク先がない)"
  run rm "${dest}"
  pruned=$((pruned + 1))
done

echo "${prefix}linked=${linked} ok=${ok} skipped=${skipped} pruned=${pruned}"
