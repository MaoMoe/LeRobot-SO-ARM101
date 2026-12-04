#!/usr/bin/env bash
set -euo pipefail

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/common.sh"

require_vars JETSON_HOST JETSON_USER REMOTE_WORKSPACE

log "开始将本地 data/ 推送到远端..."
run_ssh "mkdir -p '${REMOTE_WORKSPACE}/data'"
run_rsync -avzP "${REPO_DIR}/data/" "${SSH_TARGET}:${REMOTE_WORKSPACE}/data/"
log "本地 data/ 推送完成！"
