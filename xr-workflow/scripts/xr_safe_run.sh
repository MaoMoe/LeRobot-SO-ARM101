#!/usr/bin/env bash

xr_bool_true() {
  case "${1:-}" in
    1|true|TRUE|yes|YES|on|ON)
      return 0
      ;;
    *)
      return 1
      ;;
  esac
}

xr_hold_on_error() {
  local status="${1:-0}"
  local label="${2:-script}"

  if [[ "${status}" -eq 0 ]]; then
    return 0
  fi

  echo
  echo "[XR] ${label} exited with status ${status}."
  echo "[XR] Fix the error above and rerun the same command."

  if xr_bool_true "${XR_HOLD_ON_ERROR:-1}" && [[ -t 0 && -t 1 ]]; then
    echo "[XR] Press ENTER to close this script."
    read -r _ || true
  fi

  return 0
}

xr_require_device_path() {
  local name="$1"
  local path="$2"

  if [[ -z "${path}" ]]; then
    echo "[XR] ${name} is empty."
    return 1
  fi

  if [[ "${path}" == /dev/* && ! -e "${path}" ]]; then
    echo "[XR] ${name} device path is not available: ${path}"
    echo "[XR] 请回到网页首页重新执行主从机检测，并确认设备仍然在线。"
    return 1
  fi

  return 0
}

xr_run_and_report() {
  local label="$1"
  shift

  set +e
  "$@"
  local status=$?
  set -e

  if [[ "${status}" -ne 0 ]]; then
    echo
    echo "[XR] ${label} failed with exit code ${status}."
  fi

  return "${status}"
}
