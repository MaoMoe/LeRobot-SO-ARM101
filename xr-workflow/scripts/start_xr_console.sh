#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
WORKFLOW_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
API_SCRIPT="${SCRIPT_DIR}/start_xr_console_api.sh"
WEB_SCRIPT="${SCRIPT_DIR}/start_xr_console_web.sh"
RUNTIME_DIR="${WORKFLOW_DIR}/runtime/console"
API_LOG="${RUNTIME_DIR}/launcher-api.log"
WEB_LOG="${RUNTIME_DIR}/launcher-web.log"
API_PID_FILE="${RUNTIME_DIR}/launcher-api.pid"
WEB_PID_FILE="${RUNTIME_DIR}/launcher-web.pid"

XR_CONSOLE_API_PORT="${XR_CONSOLE_API_PORT:-8002}"
XR_CONSOLE_WEB_PORT="${XR_CONSOLE_WEB_PORT:-4173}"

if [[ ! -f "${API_SCRIPT}" ]]; then
  echo "Missing API launcher: ${API_SCRIPT}"
  exit 1
fi

if [[ ! -f "${WEB_SCRIPT}" ]]; then
  echo "Missing Web launcher: ${WEB_SCRIPT}"
  exit 1
fi

mkdir -p "${RUNTIME_DIR}"

is_pid_alive() {
  local pid="${1:-}"
  [[ -n "${pid}" ]] || return 1
  kill -0 "${pid}" 2>/dev/null
}

read_pid_file() {
  local pid_file="$1"
  if [[ -f "${pid_file}" ]]; then
    tr -d '[:space:]' < "${pid_file}"
  fi
}

start_background_job() {
  local name="$1"
  local script_path="$2"
  local log_path="$3"
  local pid_file="$4"

  local existing_pid
  existing_pid="$(read_pid_file "${pid_file}")"
  if is_pid_alive "${existing_pid}"; then
    echo "${name} already running: pid=${existing_pid}"
    return 0
  fi

  echo "Starting ${name}..."
  nohup bash "${script_path}" > "${log_path}" 2>&1 &
  local new_pid=$!
  echo "${new_pid}" > "${pid_file}"
  sleep 1

  if ! is_pid_alive "${new_pid}"; then
    echo "Failed to start ${name}. Check log: ${log_path}"
    tail -n 60 "${log_path}" 2>/dev/null || true
    exit 1
  fi

  echo "${name} started: pid=${new_pid}"
  echo "  log=${log_path}"
}

echo
echo "Starting XR SO101 Console (API + Web)..."
echo "  API port : ${XR_CONSOLE_API_PORT}"
echo "  Web port : ${XR_CONSOLE_WEB_PORT}"
echo

start_background_job "XR Console API" "${API_SCRIPT}" "${API_LOG}" "${API_PID_FILE}"
start_background_job "XR Console Web" "${WEB_SCRIPT}" "${WEB_LOG}" "${WEB_PID_FILE}"

echo
echo "Console URLs:"
echo "  Web : http://127.0.0.1:${XR_CONSOLE_WEB_PORT}"
echo "  API : http://127.0.0.1:${XR_CONSOLE_API_PORT}"
echo "  Docs: http://127.0.0.1:${XR_CONSOLE_API_PORT}/docs"
echo
echo "PID files:"
echo "  ${API_PID_FILE}"
echo "  ${WEB_PID_FILE}"
echo
echo "Logs:"
echo "  ${API_LOG}"
echo "  ${WEB_LOG}"
echo
