#!/usr/bin/env bash
set -euo pipefail

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/common.sh"

require_vars JETSON_HOST JETSON_USER REMOTE_WORKSPACE

log "开始将本地 outputs/ (模型) 推送到远端..."
run_ssh "mkdir -p '${REMOTE_WORKSPACE}/outputs'"
run_rsync -avzP "${REPO_DIR}/outputs/" "${SSH_TARGET}:${REMOTE_WORKSPACE}/outputs/"
log "本地 outputs/ 推送完成！"
