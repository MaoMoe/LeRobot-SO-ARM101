#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
WORKFLOW_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
LOAD_ENV_SCRIPT="${SCRIPT_DIR}/load_env.sh"
SAFE_RUN_SCRIPT="${SCRIPT_DIR}/xr_safe_run.sh"
CONSOLE_DIR="${WORKFLOW_DIR}/web"
PROJECT_NODEJS_DIR="${WORKFLOW_DIR}/runtime/nodejs"

XR_CONSOLE_API_PORT="${XR_CONSOLE_API_PORT:-8002}"
XR_CONSOLE_API_PROXY_TARGET="${XR_CONSOLE_API_PROXY_TARGET:-http://127.0.0.1:${XR_CONSOLE_API_PORT}}"
XR_CONSOLE_WEB_HOST="${XR_CONSOLE_WEB_HOST:-0.0.0.0}"
XR_CONSOLE_WEB_PORT="${XR_CONSOLE_WEB_PORT:-4173}"
NPM_CACHE_DIR="${NPM_CACHE_DIR:-${WORKFLOW_DIR}/.npm-cache}"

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

trap 'xr_hold_on_error $? "start_xr_console_web.sh"' EXIT

NPM_BIN="${PROJECT_NODEJS_DIR}/bin/npm"
if [[ ! -x "${NPM_BIN}" ]]; then
  NPM_BIN="${LEROBOT_ENV_PREFIX}/bin/npm"
fi
if [[ ! -x "${NPM_BIN}" && -x "${LEROBOT_ROOT}/env/bin/npm" ]]; then
  NPM_BIN="${LEROBOT_ROOT}/env/bin/npm"
elif [[ ! -x "${NPM_BIN}" ]] && command -v npm >/dev/null 2>&1; then
  NPM_BIN="$(command -v npm)"
fi

if [[ ! -x "${NPM_BIN}" ]]; then
  echo "npm not found in ${PROJECT_NODEJS_DIR}/bin, ${LEROBOT_ENV_PREFIX}/bin, ${LEROBOT_ROOT}/env/bin, or PATH"
  exit 1
fi

mkdir -p "${NPM_CACHE_DIR}"

echo
echo "Starting XR SO101 Console Web..."
echo "  XR_CONSOLE_API_PROXY_TARGET=${XR_CONSOLE_API_PROXY_TARGET}"
echo "  XR_CONSOLE_WEB_HOST=${XR_CONSOLE_WEB_HOST}"
echo "  XR_CONSOLE_WEB_PORT=${XR_CONSOLE_WEB_PORT}"
echo "  URL=http://127.0.0.1:${XR_CONSOLE_WEB_PORT}"
echo "  NPM_BIN=${NPM_BIN}"
echo

cd "${CONSOLE_DIR}"

XR_HOLD_ON_ERROR=0 \
XR_CONSOLE_API_PROXY_TARGET="${XR_CONSOLE_API_PROXY_TARGET}" \
PATH="$(dirname "${NPM_BIN}"):${LEROBOT_ENV_PREFIX}/bin:${PATH}" \
HOME="${LEROBOT_ROOT}" \
npm_config_cache="${NPM_CACHE_DIR}" \
xr_run_and_report "XR Console Web" \
  "${NPM_BIN}" run dev -- --host "${XR_CONSOLE_WEB_HOST}" --port "${XR_CONSOLE_WEB_PORT}"
