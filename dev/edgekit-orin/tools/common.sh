#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
SYNC_STATE_DIR="${PROJECT_DIR}/.edgekit-sync"
SSH_TARGET="${SSH_ALIAS:-${JETSON_USER}@${JETSON_HOST}}"

log() {
  printf '[edgekit-orin] %s\n' "$*"
}

die() {
  printf '[edgekit-orin] 错误: %s\n' "$*" >&2
  exit 1
}

require_vars() {
  local var_name=""
  for var_name in "$@"; do
    [ -n "${!var_name:-}" ] || die "缺少配置项: ${var_name}"
  done
}

run_ssh() {
  local remote_cmd="$1"
  ssh "${SSH_TARGET}" "${remote_cmd}"
}

run_ssh_login() {
  exec ssh -tt "${SSH_TARGET}"
}

run_rsync() {
  rsync "$@"
}

has_git_repo() {
  local repo_dir="$1"
  [ -e "${repo_dir}/.git" ]
}

git_is_dirty() {
  local repo_dir="$1"
  if ! git -C "${repo_dir}" diff --quiet; then
    return 0
  fi
  if ! git -C "${repo_dir}" diff --cached --quiet; then
    return 0
  fi
  if [ -n "$(git -C "${repo_dir}" ls-files --others --exclude-standard)" ]; then
    return 0
  fi
  return 1
}

sanitize_label() {
  printf '%s' "$1" | tr '/: ' '___' | tr -cd '[:alnum:]_.-'
}

merge_remote_snapshot_into_repo() {
  local repo_dir="$1"
  local snapshot_dir="$2"
  local label="$3"
  local timestamp="$4"
  local current_ref=""
  local snapshot_branch=""
  local stash_created="false"

  has_git_repo "${repo_dir}" || die "${label} 不是 Git 仓库: ${repo_dir}"
  [ -d "${snapshot_dir}" ] || die "${label} 的远端快照目录不存在: ${snapshot_dir}"

  current_ref="$(git -C "${repo_dir}" rev-parse --abbrev-ref HEAD 2>/dev/null || git -C "${repo_dir}" rev-parse HEAD)"
  if [ "${current_ref}" = "HEAD" ]; then
    current_ref="$(git -C "${repo_dir}" rev-parse HEAD)"
  fi

  if git_is_dirty "${repo_dir}"; then
    git -C "${repo_dir}" stash push -u -m "edgekit-orin-sync-pre-${label}-${timestamp}" >/dev/null
    stash_created="true"
    log "${label} 存在本地修改，已自动 stash"
  fi

  snapshot_branch="edgekit-orin/remote-sync-${timestamp}-$(sanitize_label "${label}")"
  git -C "${repo_dir}" branch -D "${snapshot_branch}" >/dev/null 2>&1 || true
  git -C "${repo_dir}" checkout -q -b "${snapshot_branch}" >/dev/null 2>&1

  rsync -a --delete \
    --exclude='.git' \
    --exclude='.git/***' \
    --exclude='.venv/***' \
    --exclude='.venv-sync/***' \
    --exclude='.edgekit-sync/***' \
    --exclude='data' \
    --exclude='data/***' \
    --exclude='env' \
    --exclude='env/***' \
    --exclude='outputs' \
    --exclude='outputs/***' \
    --exclude='xr-workflow/runtime' \
    --exclude='xr-workflow/runtime/***' \
    --exclude='.runtime' \
    --exclude='.runtime/***' \
    --exclude='.npm-cache' \
    --exclude='.npm-cache/***' \
    --exclude='.trae' \
    --exclude='.trae/***' \
    --exclude='.dbg' \
    --exclude='.dbg/***' \
    --exclude='dev/edgekit-orin/config.mk' \
    --exclude='dev/edgekit-orin/.venv-sync/***' \
    --exclude='dev/edgekit-orin/.edgekit-sync/***' \
    "${snapshot_dir}/" \
    "${repo_dir}/"

  git -C "${repo_dir}" add -A
  if git -C "${repo_dir}" diff --cached --quiet; then
    git -C "${repo_dir}" checkout -q "${current_ref}"
    git -C "${repo_dir}" branch -D "${snapshot_branch}" >/dev/null 2>&1 || true
    if [ "${stash_created}" = "true" ]; then
      git -C "${repo_dir}" stash pop >/dev/null || true
    fi
    log "${label} 没有远端变更"
    return 0
  fi

  git -C "${repo_dir}" commit -qm "edgekit-orin sync remote snapshot ${label} ${timestamp}"
  git -C "${repo_dir}" checkout -q "${current_ref}"

  if git -C "${repo_dir}" merge --no-ff --no-edit "${snapshot_branch}"; then
    log "${label} 已完成远端合并"
    if [ "${stash_created}" = "true" ]; then
      if git -C "${repo_dir}" stash pop; then
        log "${label} 已恢复本地 stash"
      else
        log "${label} 恢复本地 stash 时出现冲突，请手动处理"
        return 1
      fi
    fi
    git -C "${repo_dir}" branch -D "${snapshot_branch}" >/dev/null 2>&1 || true
    return 0
  fi

  log "${label} 合并远端快照时发生冲突，已保留分支 ${snapshot_branch}"
  if [ "${stash_created}" = "true" ]; then
    log "${label} 的本地修改仍保存在 stash 中，请在解决冲突后手动恢复"
  fi
  return 1
}
