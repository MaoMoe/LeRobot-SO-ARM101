#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
WORKFLOW_ROOT="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
PROJECT_ROOT="$(cd -- "${WORKFLOW_ROOT}/.." && pwd)"
LOAD_ENV_SCRIPT="${SCRIPT_DIR}/load_env.sh"
PY_SCRIPT="${SCRIPT_DIR}/teleop_so101_local_calibration.py"
SAFE_RUN_SCRIPT="${SCRIPT_DIR}/xr_safe_run.sh"
RUNTIME_ENV_FILE="${PROJECT_ROOT}/.runtime/current_device_env.sh"

FOLLOWER_ID="${FOLLOWER_ID:-my_so101_follower}"
LEADER_ID="${LEADER_ID:-my_so101_leader}"
FPS="${FPS:-30}"
READ_RETRIES="${READ_RETRIES:-3}"
WRITE_RETRIES="${WRITE_RETRIES:-3}"

if [[ ! -f "${LOAD_ENV_SCRIPT}" ]]; then
  echo "Missing environment loader: ${LOAD_ENV_SCRIPT}"
  exit 1
fi

if [[ ! -f "${PY_SCRIPT}" ]]; then
  echo "Missing teleoperation script: ${PY_SCRIPT}"
  exit 1
fi

if [[ ! -f "${SAFE_RUN_SCRIPT}" ]]; then
  echo "Missing XR safe-run helper: ${SAFE_RUN_SCRIPT}"
  exit 1
fi

source "${LOAD_ENV_SCRIPT}"
source "${SAFE_RUN_SCRIPT}"

trap 'xr_hold_on_error $? "xr_teleop.sh"' EXIT

if [[ -f "${RUNTIME_ENV_FILE}" ]]; then
  source "${RUNTIME_ENV_FILE}"
fi

if [[ -z "${FOLLOWER_PORT:-}" ]]; then
  echo "FOLLOWER_PORT is not set."
  echo "请先在网页首页完成主从机检测。"
  exit 1
fi

if [[ -z "${LEADER_PORT:-}" ]]; then
  echo "LEADER_PORT is not set."
  echo "请先在网页首页完成主从机检测。"
  exit 1
fi

xr_require_device_path "FOLLOWER_PORT" "${FOLLOWER_PORT}" || exit 1
xr_require_device_path "LEADER_PORT" "${LEADER_PORT}" || exit 1

echo
echo "Starting SO101 teleoperation..."
echo "  FOLLOWER_PORT=${FOLLOWER_PORT}"
echo "  FOLLOWER_ID=${FOLLOWER_ID}"
echo "  LEADER_PORT=${LEADER_PORT}"
echo "  LEADER_ID=${LEADER_ID}"
echo "  FPS=${FPS}"
echo "  READ_RETRIES=${READ_RETRIES}"
echo "  WRITE_RETRIES=${WRITE_RETRIES}"
echo
echo "This XR flow uses existing local calibration files only."
echo "It does NOT rewrite Homing_Offset or joint range data to the motors."
echo "Use Ctrl+C to stop."
echo "Set XR_HOLD_ON_ERROR=0 if you want the script to exit immediately on failures."
echo

xr_run_and_report "SO101 遥操作" python "${PY_SCRIPT}" \
  --follower-port "${FOLLOWER_PORT}" \
  --follower-id "${FOLLOWER_ID}" \
  --leader-port "${LEADER_PORT}" \
  --leader-id "${LEADER_ID}" \
  --fps "${FPS}" \
  --read-retries "${READ_RETRIES}" \
  --write-retries "${WRITE_RETRIES}"
