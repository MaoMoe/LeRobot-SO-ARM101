#!/usr/bin/env bash
set -euo pipefail

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/common.sh"

require_vars PROJECT_NAME REMOTE_WORKSPACE

echo "[local] repo: ${REPO_DIR}"
echo "[local] branch:"
git -C "${REPO_DIR}" branch --show-current || true
echo "[local] head:"
git -C "${REPO_DIR}" rev-parse HEAD || true
echo "[local] status:"
git -C "${REPO_DIR}" status --short --ignore-submodules=all | head -n 100 || true
echo

run_ssh "
set -e
repo='${REMOTE_WORKSPACE}'
if [ -d \"\${repo}\" ]; then
  echo '[remote] workspace exists:'
  find \"\${repo}\" -maxdepth 2 -mindepth 1 | head -n 80
else
  echo '[remote] workspace missing'
fi
"
