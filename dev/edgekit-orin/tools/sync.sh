#!/usr/bin/env bash
set -euo pipefail

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/common.sh"

require_vars PROJECT_NAME JETSON_HOST JETSON_USER REMOTE_WORKSPACE
has_git_repo "${REPO_DIR}" || die "主仓库不是 Git 仓库: ${REPO_DIR}"

timestamp="$(date +%Y%m%d-%H%M%S)"
snapshot_root="${SYNC_STATE_DIR}/remote-${timestamp}"

mkdir -p "${snapshot_root}"

if ! run_ssh "test -d '${REMOTE_WORKSPACE}'"; then
  die "远端工作区不存在: ${REMOTE_WORKSPACE}。请先执行 make push。"
fi

run_rsync -az --delete \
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
  --exclude='xr-workflow/runtime/nodejs' \
  --exclude='xr-workflow/runtime/nodejs/***' \
  --exclude='.npm-cache' \
  --exclude='.npm-cache/***' \
  --exclude='.trae' \
  --exclude='.trae/***' \
  --exclude='.dbg' \
  --exclude='.dbg/***' \
  --exclude='dev/edgekit-orin/config.mk' \
  --exclude='dev/edgekit-orin/.venv-sync/***' \
  --exclude='dev/edgekit-orin/.edgekit-sync/***' \
  "${SSH_TARGET}:${REMOTE_WORKSPACE}/" \
  "${snapshot_root}/"

merge_remote_snapshot_into_repo "${REPO_DIR}" "${snapshot_root}" "main" "${timestamp}"
log "sync 已完成：远端快照已合并回 ${REPO_DIR}"
