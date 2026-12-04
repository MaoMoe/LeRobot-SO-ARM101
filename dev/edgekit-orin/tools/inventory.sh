#!/usr/bin/env bash
set -euo pipefail

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/common.sh"

require_vars PROJECT_NAME JETSON_HOST JETSON_USER REMOTE_WORKSPACE

echo "[local] project: ${PROJECT_NAME}"
echo "[local] repo_dir: ${REPO_DIR}"
echo "[local] branch: $(git -C "${REPO_DIR}" branch --show-current || true)"
echo "[local] head: $(git -C "${REPO_DIR}" rev-parse --short HEAD || true)"
echo "[local] remote_workspace: ${REMOTE_WORKSPACE}"
echo

run_ssh "
set -e
repo='${REMOTE_WORKSPACE}'
echo '[remote] host:' \"\$(hostname)\"
echo '[remote] user:' \"\$(whoami)\"
echo '[remote] home:' \"\${HOME}\"
if [ -d \"\${repo}\" ]; then
  echo '[remote] workspace exists:' \"\${repo}\"
  find \"\${repo}\" -maxdepth 2 -mindepth 1 | head -n 80
else
  echo '[remote] workspace missing:' \"\${repo}\"
fi
"
