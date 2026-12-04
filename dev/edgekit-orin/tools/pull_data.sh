#!/usr/bin/env bash
set -euo pipefail

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/common.sh"

require_vars JETSON_HOST JETSON_USER REMOTE_WORKSPACE

log "开始从远端拉取 data/ 到本地..."
run_rsync -avzP "${SSH_TARGET}:${REMOTE_WORKSPACE}/data/" "${REPO_DIR}/data/"
log "远端 data/ 拉取完成！"
