#!/usr/bin/env bash
set -euo pipefail

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/common.sh"

require_vars PROJECT_NAME JETSON_HOST JETSON_USER REMOTE_WORKSPACE
has_git_repo "${REPO_DIR}" || die "主仓库不是 Git 仓库: ${REPO_DIR}"

run_ssh "mkdir -p '${REMOTE_WORKSPACE}'"

run_rsync -rlptDz --delete \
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
  --exclude='.pytest_cache/***' \
  --exclude='.mypy_cache/***' \
  --exclude='.ruff_cache/***' \
  --exclude='node_modules/***' \
  --exclude='dist/***' \
  --exclude='build/***' \
  --exclude='install/***' \
  --exclude='log/***' \
  --exclude='__pycache__/***' \
  --exclude='*.pyc' \
  "${REPO_DIR}/" \
  "${SSH_TARGET}:${REMOTE_WORKSPACE}/"

log "push 已完成：${REPO_DIR} -> ${SSH_TARGET}:${REMOTE_WORKSPACE}"
