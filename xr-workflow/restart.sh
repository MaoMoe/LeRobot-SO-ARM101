#!/usr/bin/env bash

set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
SCRIPTS_DIR="${ROOT_DIR}/scripts"
RUNTIME_DIR="${ROOT_DIR}/runtime/console"

STOP_SCRIPT="${SCRIPTS_DIR}/stop_xr_console.sh"
API_SCRIPT="${SCRIPTS_DIR}/start_xr_console_api.sh"
WEB_SCRIPT="${SCRIPTS_DIR}/start_xr_console_web.sh"

API_LOG="${RUNTIME_DIR}/launcher-api.log"
WEB_LOG="${RUNTIME_DIR}/launcher-web.log"
API_PID_FILE="${RUNTIME_DIR}/launcher-api.pid"
WEB_PID_FILE="${RUNTIME_DIR}/launcher-web.pid"

XR_CONSOLE_API_PORT="${XR_CONSOLE_API_PORT:-8002}"
XR_CONSOLE_WEB_PORT="${XR_CONSOLE_WEB_PORT:-4173}"

is_wsl() {
  grep -qiE '(microsoft|wsl)' /proc/version 2>/dev/null
}

require_file() {
  local path="$1"
  if [[ ! -f "${path}" ]]; then
    echo "Missing required file: ${path}"
    exit 1
  fi
}

wait_for_http() {
  local url="$1"
  local name="$2"
  local attempts="${3:-20}"
  for ((i=1; i<=attempts; i++)); do
    if curl --silent --fail --max-time 2 "${url}" >/dev/null 2>&1; then
      echo "${name} ready: ${url}"
      return 0
    fi
    sleep 1
  done
  echo "${name} failed to become ready: ${url}"
  return 1
}

start_background_job() {
  local name="$1"
  local script_path="$2"
  local log_path="$3"
  local pid_file="$4"

  echo "Starting ${name}..."
  nohup bash "${script_path}" > "${log_path}" 2>&1 &
  local new_pid=$!
  echo "${new_pid}" > "${pid_file}"
  sleep 1

  if ! kill -0 "${new_pid}" 2>/dev/null; then
    echo "${name} failed to start. Recent log:"
    tail -n 80 "${log_path}" 2>/dev/null || true
    exit 1
  fi

  echo "${name} started: pid=${new_pid}"
  echo "  log=${log_path}"
}

print_network_urls() {
  local ips
  ips="$(hostname -I 2>/dev/null || true)"
  for ip in ${ips}; do
    [[ -n "${ip}" ]] || continue
    if [[ "${ip}" == 127.* ]]; then
      continue
    fi
    echo "  Web: http://${ip}:${XR_CONSOLE_WEB_PORT}/"
    echo "  API: http://${ip}:${XR_CONSOLE_API_PORT}/docs"
  done
}

print_access_help() {
  echo "Local URLs:"
  echo "  Web : http://127.0.0.1:${XR_CONSOLE_WEB_PORT}/"
  echo "  API : http://127.0.0.1:${XR_CONSOLE_API_PORT}/docs"
  echo
  if is_wsl; then
    echo "WSL internal address:"
    print_network_urls
    echo
    echo "Note:"
    echo "  The address above is the WSL internal IP, not a LAN URL."
    echo "  To allow LAN access, run enable_windows_portproxy.ps1 in an elevated Windows PowerShell window,"
    echo "  then open the page with your Windows host LAN IP."
  else
    echo "LAN URLs:"
    print_network_urls
  fi
}

require_file "${STOP_SCRIPT}"
require_file "${API_SCRIPT}"
require_file "${WEB_SCRIPT}"

mkdir -p "${RUNTIME_DIR}"

echo
echo "Restarting XR SO101 Console..."
echo "  API port : ${XR_CONSOLE_API_PORT}"
echo "  Web port : ${XR_CONSOLE_WEB_PORT}"
echo

bash "${STOP_SCRIPT}"
rm -f "${API_PID_FILE}" "${WEB_PID_FILE}"

start_background_job "XR Console API" "${API_SCRIPT}" "${API_LOG}" "${API_PID_FILE}"
wait_for_http "http://127.0.0.1:${XR_CONSOLE_API_PORT}/docs" "XR Console API"

start_background_job "XR Console Web" "${WEB_SCRIPT}" "${WEB_LOG}" "${WEB_PID_FILE}"
wait_for_http "http://127.0.0.1:${XR_CONSOLE_WEB_PORT}/" "XR Console Web"

echo
echo "Restart complete."
print_access_help
echo
