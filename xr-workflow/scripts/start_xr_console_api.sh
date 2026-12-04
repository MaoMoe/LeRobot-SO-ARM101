#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
WORKFLOW_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
LOAD_ENV_SCRIPT="${SCRIPT_DIR}/load_env.sh"
SAFE_RUN_SCRIPT="${SCRIPT_DIR}/xr_safe_run.sh"
CONSOLE_DIR="${WORKFLOW_DIR}/web"

XR_CONSOLE_API_PORT="${XR_CONSOLE_API_PORT:-8002}"
XR_CONSOLE_API_HOST="${XR_CONSOLE_API_HOST:-0.0.0.0}"

if [[ ! -f "${LOAD_ENV_SCRIPT}" ]]; then
  echo "Missing environment loader: ${LOAD_ENV_SCRIPT}"
  exit 1
fi

if [[ ! -f "${SAFE_RUN_SCRIPT}" ]]; then
  echo "Missing XR safe-run helper: ${SAFE_RUN_SCRIPT}"
  exit 1
fi

if [[ ! -d "${CONSOLE_DIR}" ]]; then
  echo "Missing XR console directory: ${CONSOLE_DIR}"
  exit 1
fi

source "${LOAD_ENV_SCRIPT}"
source "${SAFE_RUN_SCRIPT}"

trap 'xr_hold_on_error $? "start_xr_console_api.sh"' EXIT

echo
echo "Starting XR SO101 Console API..."
echo "  XR_CONSOLE_API_HOST=${XR_CONSOLE_API_HOST}"
echo "  XR_CONSOLE_API_PORT=${XR_CONSOLE_API_PORT}"
echo "  URL=http://${XR_CONSOLE_API_HOST}:${XR_CONSOLE_API_PORT}"
echo "  Docs=http://127.0.0.1:${XR_CONSOLE_API_PORT}/docs"
echo

cd "${CONSOLE_DIR}"

XR_HOLD_ON_ERROR=0 \
XR_CONSOLE_API_HOST="${XR_CONSOLE_API_HOST}" \
XR_CONSOLE_API_PORT="${XR_CONSOLE_API_PORT}" \
xr_run_and_report "XR Console API" python -m api.main
