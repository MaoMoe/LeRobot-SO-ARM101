#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
WORKFLOW_ROOT="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
PROJECT_ROOT="$(cd -- "${WORKFLOW_ROOT}/.." && pwd)"
LOAD_ENV_SCRIPT="${SCRIPT_DIR}/load_env.sh"
PY_SCRIPT="${SCRIPT_DIR}/record_visual_so101_local_calibration.py"
SAFE_RUN_SCRIPT="${SCRIPT_DIR}/xr_safe_run.sh"
RUNTIME_ENV_FILE="${PROJECT_ROOT}/.runtime/current_device_env.sh"

FOLLOWER_ID="${FOLLOWER_ID:-my_so101_follower}"
LEADER_ID="${LEADER_ID:-my_so101_leader}"
FPS="${FPS:-15}"
READ_RETRIES="${READ_RETRIES:-3}"
WRITE_RETRIES="${WRITE_RETRIES:-3}"
NUM_EPISODES="${NUM_EPISODES:-30}"
EPISODE_TIME_S="${EPISODE_TIME_S:-0}"
DATASET_REPO_ID="${DATASET_REPO_ID:-local/s01_visual}"
DATASET_ROOT="${DATASET_ROOT:-}"
TASK="${TASK:-pick and place}"
TASK_CLASS="${TASK_CLASS:-pick_and_place}"
RECORD_MODE="${RECORD_MODE:-wrist}"
FORCE_CAMERA_FPS="${FORCE_CAMERA_FPS:-0}"

if [[ ! -f "${LOAD_ENV_SCRIPT}" ]]; then
  echo "Missing environment loader: ${LOAD_ENV_SCRIPT}"
  exit 1
fi

if [[ ! -f "${PY_SCRIPT}" ]]; then
  echo "Missing visual record script: ${PY_SCRIPT}"
  exit 1
fi

if [[ ! -f "${SAFE_RUN_SCRIPT}" ]]; then
  echo "Missing XR safe-run helper: ${SAFE_RUN_SCRIPT}"
  exit 1
fi

source "${LOAD_ENV_SCRIPT}"
source "${SAFE_RUN_SCRIPT}"

DATASET_ROOT="${DATASET_ROOT:-${LEROBOT_DATA_ROOT:-${PROJECT_ROOT}/data/${XR_DEVICE_PROFILE_ID:-xr_so101}}}"

trap 'xr_hold_on_error $? "xr_record_visual.sh"' EXIT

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

PRIMARY_CAMERA_NAME=""
PRIMARY_CAMERA_TYPE="none"
PRIMARY_CAMERA_INDEX_OR_PATH=""
PRIMARY_CAMERA_WIDTH="640"
PRIMARY_CAMERA_HEIGHT="480"
PRIMARY_CAMERA_FPS="30"
PRIMARY_CAMERA_MAX_AGE_MS="500"

SECONDARY_CAMERA_NAME=""
SECONDARY_CAMERA_TYPE="none"
SECONDARY_CAMERA_INDEX_OR_PATH=""
SECONDARY_CAMERA_WIDTH="640"
SECONDARY_CAMERA_HEIGHT="480"
SECONDARY_CAMERA_FPS="30"
SECONDARY_CAMERA_MAX_AGE_MS="500"

MODE_LABEL=""
case "${RECORD_MODE}" in
  wrist)
    MODE_LABEL="腕部摄像头"
    PRIMARY_CAMERA_NAME="${WRIST_CAMERA_NAME:-wrist}"
    PRIMARY_CAMERA_TYPE="${WRIST_CAMERA_TYPE:-none}"
    PRIMARY_CAMERA_INDEX_OR_PATH="${WRIST_CAMERA_INDEX_OR_PATH:-}"
    PRIMARY_CAMERA_WIDTH="${WRIST_CAMERA_WIDTH:-640}"
    PRIMARY_CAMERA_HEIGHT="${WRIST_CAMERA_HEIGHT:-480}"
    PRIMARY_CAMERA_FPS="${WRIST_CAMERA_FPS:-30}"
    PRIMARY_CAMERA_MAX_AGE_MS="${WRIST_CAMERA_MAX_AGE_MS:-500}"
    ;;
  external)
    MODE_LABEL="外部摄像头"
    PRIMARY_CAMERA_NAME="${EXTERNAL_CAMERA_NAME:-external}"
    PRIMARY_CAMERA_TYPE="${EXTERNAL_CAMERA_TYPE:-none}"
    PRIMARY_CAMERA_INDEX_OR_PATH="${EXTERNAL_CAMERA_INDEX_OR_PATH:-}"
    PRIMARY_CAMERA_WIDTH="${EXTERNAL_CAMERA_WIDTH:-640}"
    PRIMARY_CAMERA_HEIGHT="${EXTERNAL_CAMERA_HEIGHT:-480}"
    PRIMARY_CAMERA_FPS="${EXTERNAL_CAMERA_FPS:-30}"
    PRIMARY_CAMERA_MAX_AGE_MS="${EXTERNAL_CAMERA_MAX_AGE_MS:-500}"
    ;;
  dual)
    MODE_LABEL="双摄像头"
    PRIMARY_CAMERA_NAME="${WRIST_CAMERA_NAME:-wrist}"
    PRIMARY_CAMERA_TYPE="${WRIST_CAMERA_TYPE:-none}"
    PRIMARY_CAMERA_INDEX_OR_PATH="${WRIST_CAMERA_INDEX_OR_PATH:-}"
    PRIMARY_CAMERA_WIDTH="${WRIST_CAMERA_WIDTH:-640}"
    PRIMARY_CAMERA_HEIGHT="${WRIST_CAMERA_HEIGHT:-480}"
    PRIMARY_CAMERA_FPS="${WRIST_CAMERA_FPS:-30}"
    PRIMARY_CAMERA_MAX_AGE_MS="${WRIST_CAMERA_MAX_AGE_MS:-500}"
    SECONDARY_CAMERA_NAME="${EXTERNAL_CAMERA_NAME:-external}"
    SECONDARY_CAMERA_TYPE="${EXTERNAL_CAMERA_TYPE:-none}"
    SECONDARY_CAMERA_INDEX_OR_PATH="${EXTERNAL_CAMERA_INDEX_OR_PATH:-}"
    SECONDARY_CAMERA_WIDTH="${EXTERNAL_CAMERA_WIDTH:-640}"
    SECONDARY_CAMERA_HEIGHT="${EXTERNAL_CAMERA_HEIGHT:-480}"
    SECONDARY_CAMERA_FPS="${EXTERNAL_CAMERA_FPS:-30}"
    SECONDARY_CAMERA_MAX_AGE_MS="${EXTERNAL_CAMERA_MAX_AGE_MS:-500}"
    ;;
  *)
    echo "Unsupported RECORD_MODE=${RECORD_MODE}"
    exit 1
    ;;
esac

if [[ "${PRIMARY_CAMERA_TYPE}" == "none" || -z "${PRIMARY_CAMERA_INDEX_OR_PATH}" ]]; then
  echo "${MODE_LABEL}未配置，无法开始录制。"
  exit 1
fi

if [[ "${PRIMARY_CAMERA_TYPE}" != "opencv" ]]; then
  echo "Unsupported primary camera type: ${PRIMARY_CAMERA_TYPE}"
  exit 1
fi

xr_require_device_path "PRIMARY_CAMERA_INDEX_OR_PATH" "${PRIMARY_CAMERA_INDEX_OR_PATH}" || exit 1

if [[ "${RECORD_MODE}" == "dual" ]]; then
  if [[ "${SECONDARY_CAMERA_TYPE}" == "none" || -z "${SECONDARY_CAMERA_INDEX_OR_PATH}" ]]; then
    echo "双摄像头录制需要同时配置腕部与外部摄像头。"
    exit 1
  fi
  if [[ "${SECONDARY_CAMERA_TYPE}" != "opencv" ]]; then
    echo "Unsupported secondary camera type: ${SECONDARY_CAMERA_TYPE}"
    exit 1
  fi
  xr_require_device_path "SECONDARY_CAMERA_INDEX_OR_PATH" "${SECONDARY_CAMERA_INDEX_OR_PATH}" || exit 1
fi

mkdir -p "${DATASET_ROOT}"

DATASET_TARGET_PATH="${DATASET_ROOT}/${DATASET_REPO_ID}"
if [[ -e "${DATASET_TARGET_PATH}" ]]; then
  DATASET_REPO_ID_BASE="${DATASET_REPO_ID}"
  DATASET_SUFFIX="$(date +%Y%m%d_%H%M%S)"
  DATASET_REPO_ID="${DATASET_REPO_ID_BASE}_${DATASET_SUFFIX}"
  DATASET_TARGET_PATH="${DATASET_ROOT}/${DATASET_REPO_ID}"

  while [[ -e "${DATASET_TARGET_PATH}" ]]; do
    DATASET_REPO_ID="${DATASET_REPO_ID_BASE}_${DATASET_SUFFIX}_$RANDOM"
    DATASET_TARGET_PATH="${DATASET_ROOT}/${DATASET_REPO_ID}"
  done

  echo "Dataset path already exists, auto-renamed output:"
  echo "  ${DATASET_REPO_ID}"
fi

echo
echo "Starting SO101 ${MODE_LABEL} recording..."
echo "  FOLLOWER_PORT=${FOLLOWER_PORT}"
echo "  FOLLOWER_ID=${FOLLOWER_ID}"
echo "  LEADER_PORT=${LEADER_PORT}"
echo "  LEADER_ID=${LEADER_ID}"
echo "  RECORD_MODE=${RECORD_MODE}"
echo "  FPS=${FPS}"
echo "  READ_RETRIES=${READ_RETRIES}"
echo "  WRITE_RETRIES=${WRITE_RETRIES}"
echo "  FORCE_CAMERA_FPS=${FORCE_CAMERA_FPS}"
echo "  NUM_EPISODES=${NUM_EPISODES}"
echo "  EPISODE_TIME_S=${EPISODE_TIME_S}"
echo "  DATASET_REPO_ID=${DATASET_REPO_ID}"
echo "  DATASET_ROOT=${DATASET_ROOT}"
echo "  DATASET_PATH=${DATASET_TARGET_PATH}"
echo "  TASK=${TASK}"
echo "  TASK_CLASS=${TASK_CLASS}"
echo "  PRIMARY_CAMERA_NAME=${PRIMARY_CAMERA_NAME}"
echo "  PRIMARY_CAMERA_INDEX_OR_PATH=${PRIMARY_CAMERA_INDEX_OR_PATH}"
if [[ "${RECORD_MODE}" == "dual" ]]; then
  echo "  SECONDARY_CAMERA_NAME=${SECONDARY_CAMERA_NAME}"
  echo "  SECONDARY_CAMERA_INDEX_OR_PATH=${SECONDARY_CAMERA_INDEX_OR_PATH}"
fi
echo
echo "This XR recorder stores:"
echo "  observation.images.<camera>"
echo "  observation.state"
echo "  action"
echo
echo "Set XR_HOLD_ON_ERROR=0 if you want the script to exit immediately on failures."
echo

CMD=(
  python "${PY_SCRIPT}"
  --leader-port "${LEADER_PORT}"
  --leader-id "${LEADER_ID}"
  --follower-port "${FOLLOWER_PORT}"
  --follower-id "${FOLLOWER_ID}"
  --record-mode "${RECORD_MODE}"
  --primary-camera-name "${PRIMARY_CAMERA_NAME}"
  --primary-camera-index-or-path "${PRIMARY_CAMERA_INDEX_OR_PATH}"
  --primary-camera-width "${PRIMARY_CAMERA_WIDTH}"
  --primary-camera-height "${PRIMARY_CAMERA_HEIGHT}"
  --primary-camera-fps "${PRIMARY_CAMERA_FPS}"
  --primary-camera-max-age-ms "${PRIMARY_CAMERA_MAX_AGE_MS}"
  --fps "${FPS}"
  --read-retries "${READ_RETRIES}"
  --write-retries "${WRITE_RETRIES}"
  --num-episodes "${NUM_EPISODES}"
  --episode-time-s "${EPISODE_TIME_S}"
  --dataset-repo-id "${DATASET_REPO_ID}"
  --dataset-root "${DATASET_ROOT}"
  --task "${TASK}"
  --task-class "${TASK_CLASS}"
)

if [[ "${RECORD_MODE}" == "dual" ]]; then
  CMD+=(
    --secondary-camera-name "${SECONDARY_CAMERA_NAME}"
    --secondary-camera-index-or-path "${SECONDARY_CAMERA_INDEX_OR_PATH}"
    --secondary-camera-width "${SECONDARY_CAMERA_WIDTH}"
    --secondary-camera-height "${SECONDARY_CAMERA_HEIGHT}"
    --secondary-camera-fps "${SECONDARY_CAMERA_FPS}"
    --secondary-camera-max-age-ms "${SECONDARY_CAMERA_MAX_AGE_MS}"
  )
fi

if [[ "${FORCE_CAMERA_FPS}" == "1" ]]; then
  CMD+=(--force-camera-fps)
fi

xr_run_and_report "SO101 ${MODE_LABEL}录制" "${CMD[@]}"
