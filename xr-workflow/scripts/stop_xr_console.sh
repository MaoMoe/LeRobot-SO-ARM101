#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
WORKFLOW_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
RUNTIME_DIR="${WORKFLOW_DIR}/runtime/console"

XR_CONSOLE_API_PORT="${XR_CONSOLE_API_PORT:-8002}"
XR_CONSOLE_WEB_PORT="${XR_CONSOLE_WEB_PORT:-4173}"

API_PID_FILE="${RUNTIME_DIR}/launcher-api.pid"
WEB_PID_FILE="${RUNTIME_DIR}/launcher-web.pid"

find_port_pids() {
  local port="$1"
  ss -ltnp 2>/dev/null | awk -v target=":${port}" '$4 ~ target {print $NF}' | sed -n 's/.*pid=\([0-9]\+\).*/\1/p' | sort -u
}

is_pid_alive() {
  local pid="${1:-}"
  [[ -n "${pid}" ]] || return 1
  kill -0 "${pid}" 2>/dev/null
}

stop_pid() {
  local pid="$1"
  local name="$2"

  if ! is_pid_alive "${pid}"; then
    return 0
  fi

  echo "Stopping ${name}: pid=${pid}"
  kill "${pid}" 2>/dev/null || true

  for _ in 1 2 3 4 5; do
    if ! is_pid_alive "${pid}"; then
      return 0
    fi
    sleep 1
  done

  if is_pid_alive "${pid}"; then
    echo "Force stopping ${name}: pid=${pid}"
    kill -9 "${pid}" 2>/dev/null || true
  fi
}

remove_pid_file_if_stale() {
  local pid_file="$1"
  [[ -f "${pid_file}" ]] || return 0

  local pid
  pid="$(tr -d '[:space:]' < "${pid_file}")"
  if [[ -z "${pid}" ]] || ! is_pid_alive "${pid}"; then
    rm -f "${pid_file}"
  fi
}

echo
echo "Stopping XR SO101 Console..."
echo "  API port : ${XR_CONSOLE_API_PORT}"
echo "  Web port : ${XR_CONSOLE_WEB_PORT}"
echo

api_pids="$(find_port_pids "${XR_CONSOLE_API_PORT}")"
web_pids="$(find_port_pids "${XR_CONSOLE_WEB_PORT}")"

if [[ -n "${api_pids}" ]]; then
  while IFS= read -r pid; do
    [[ -n "${pid}" ]] || continue
    stop_pid "${pid}" "XR Console API"
  done <<< "${api_pids}"
else
  echo "XR Console API not listening on :${XR_CONSOLE_API_PORT}"
fi

if [[ -n "${web_pids}" ]]; then
  while IFS= read -r pid; do
    [[ -n "${pid}" ]] || continue
    stop_pid "${pid}" "XR Console Web"
  done <<< "${web_pids}"
else
  echo "XR Console Web not listening on :${XR_CONSOLE_WEB_PORT}"
fi

remove_pid_file_if_stale "${API_PID_FILE}"
remove_pid_file_if_stale "${WEB_PID_FILE}"

echo
echo "Done."
