#!/usr/bin/env bash
set -euo pipefail

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/common.sh"

require_vars JETSON_HOST JETSON_USER

log "正在登录 ${SSH_TARGET}"
run_ssh_login
