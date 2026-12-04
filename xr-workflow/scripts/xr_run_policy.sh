#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
WORKFLOW_ROOT="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
PROJECT_ROOT="$(cd -- "${WORKFLOW_ROOT}/.." && pwd)"
LOAD_ENV_SCRIPT="${SCRIPT_DIR}/load_env.sh"
SAFE_RUN_SCRIPT="${SCRIPT_DIR}/xr_safe_run.sh"
RUNTIME_ENV_FILE="${PROJECT_ROOT}/.runtime/current_device_env.sh"
ROLLOUT_WRAPPER_SCRIPT="${SCRIPT_DIR}/xr_rollout.py"
PREALIGN_SCRIPT="${SCRIPT_DIR}/xr_prealign_to_dataset_start.py"
CAPTURE_SAFE_POSE_SCRIPT="${SCRIPT_DIR}/xr_capture_safe_pose.py"
MOVE_TO_POSE_SCRIPT="${SCRIPT_DIR}/xr_move_so101_to_pose.py"
DISABLE_TORQUE_SCRIPT="${SCRIPT_DIR}/xr_disable_follower_torque.py"
EXECUTE_RUNTIME_DIR="${WORKFLOW_ROOT}/runtime/execute"
SAFE_POSE_PATH="${XR_SAFE_POSE_PATH:-${EXECUTE_RUNTIME_DIR}/safe_pose.json}"
PREPARE_POSE_PATH="${XR_PREPARE_POSE_PATH:-${EXECUTE_RUNTIME_DIR}/prepare_pose.json}"

POLICY_PATH="${POLICY_PATH:-}"
POLICY_DEVICE="${POLICY_DEVICE:-cuda}"
TASK="${TASK:-pick and place}"
EXECUTE_DURATION_S="${EXECUTE_DURATION_S:-30}"
EXECUTE_FPS="${EXECUTE_FPS:-30}"
MODEL_HAS_IMAGES="${MODEL_HAS_IMAGES:-0}"
EXECUTE_CAMERA_ROLE="${EXECUTE_CAMERA_ROLE:-}"
EXECUTE_CAMERA_NAME="${EXECUTE_CAMERA_NAME:-}"
RENAME_MAP_JSON="${RENAME_MAP_JSON:-}"
FOLLOWER_ID="${FOLLOWER_ID:-my_so101_follower}"
DATASET_REPO_ID="${DATASET_REPO_ID:-}"
DATASET_ROOT="${DATASET_ROOT:-}"
XR_AUTO_USE_CALIBRATION="${XR_AUTO_USE_CALIBRATION:-1}"
XR_LOCAL_CALIBRATION_ONLY="${XR_LOCAL_CALIBRATION_ONLY:-1}"
XR_SO101_READ_RETRIES="${XR_SO101_READ_RETRIES:-3}"
XR_SO101_WRITE_RETRIES="${XR_SO101_WRITE_RETRIES:-3}"
XR_PREALIGN_TO_DATASET_START="${XR_PREALIGN_TO_DATASET_START:-1}"
XR_SO101_CONFIGURE_ON_CONNECT="${XR_SO101_CONFIGURE_ON_CONNECT:-0}"
XR_EXECUTE_USE_SHARED_CAMERA_STREAM="${XR_EXECUTE_USE_SHARED_CAMERA_STREAM:-0}"
XR_EXECUTE_SHARED_CAMERA_ROOT="${XR_EXECUTE_SHARED_CAMERA_ROOT:-}"
XR_RELEASE_TORQUE_ON_EXIT="${XR_RELEASE_TORQUE_ON_EXIT:-1}"

if [[ ! -f "${LOAD_ENV_SCRIPT}" ]]; then
  echo "Missing environment loader: ${LOAD_ENV_SCRIPT}"
  exit 1
fi

if [[ ! -f "${SAFE_RUN_SCRIPT}" ]]; then
  echo "Missing XR safe-run helper: ${SAFE_RUN_SCRIPT}"
  exit 1
fi

if [[ ! -f "${ROLLOUT_WRAPPER_SCRIPT}" ]]; then
  echo "Missing XR rollout wrapper: ${ROLLOUT_WRAPPER_SCRIPT}"
  exit 1
fi

if [[ ! -f "${PREALIGN_SCRIPT}" ]]; then
  echo "Missing XR pre-align helper: ${PREALIGN_SCRIPT}"
  exit 1
fi

if [[ ! -f "${CAPTURE_SAFE_POSE_SCRIPT}" ]]; then
  echo "Missing XR safe-pose helper: ${CAPTURE_SAFE_POSE_SCRIPT}"
  exit 1
fi

if [[ ! -f "${MOVE_TO_POSE_SCRIPT}" ]]; then
  echo "Missing XR move-to-pose helper: ${MOVE_TO_POSE_SCRIPT}"
  exit 1
fi

if [[ ! -f "${DISABLE_TORQUE_SCRIPT}" ]]; then
  echo "Missing XR torque-release helper: ${DISABLE_TORQUE_SCRIPT}"
  exit 1
fi

source "${LOAD_ENV_SCRIPT}"
source "${SAFE_RUN_SCRIPT}"

mkdir -p "${EXECUTE_RUNTIME_DIR}"

trap 'xr_hold_on_error $? "xr_run_policy.sh"' EXIT

if [[ -f "${RUNTIME_ENV_FILE}" ]]; then
  source "${RUNTIME_ENV_FILE}"
fi

video_device_physical_path() {
  local device="$1"
  local sysfs="/sys/class/video4linux/$(basename "${device}")"
  local resolved=""

  if [[ ! -e "${sysfs}" ]]; then
    return 1
  fi

  resolved="$(readlink -f "${sysfs}" 2>/dev/null || true)"
  if [[ -z "${resolved}" ]]; then
    return 1
  fi

  dirname "${resolved}"
}

video_device_index() {
  local device="$1"
  local sysfs="/sys/class/video4linux/$(basename "${device}")"
  local index_path="${sysfs}/index"

  if [[ -r "${index_path}" ]]; then
    local value
    value="$(tr -d '[:space:]' < "${index_path}")"
    if [[ "${value}" =~ ^[0-9]+$ ]]; then
      echo "${value}"
      return 0
    fi
  fi

  echo "9999"
}

pick_primary_device_for_physical_path() {
  local physical_path="$1"
  local best_device=""
  local best_index="999999"

  for device in /dev/video*; do
    [[ -e "${device}" ]] || continue
    local candidate_physical_path
    candidate_physical_path="$(video_device_physical_path "${device}" 2>/dev/null || true)"
    [[ -n "${candidate_physical_path}" ]] || continue
    [[ "${candidate_physical_path}" == "${physical_path}" ]] || continue

    local candidate_index
    candidate_index="$(video_device_index "${device}")"
    if [[ -z "${best_device}" || "${candidate_index}" -lt "${best_index}" ]]; then
      best_device="${device}"
      best_index="${candidate_index}"
    fi
  done

  if [[ -n "${best_device}" ]]; then
    echo "${best_device}"
    return 0
  fi

  return 1
}

resolve_camera_binding() {
  local prefix="$1"
  local type_var="${prefix}_CAMERA_TYPE"
  local name_var="${prefix}_CAMERA_NAME"
  local index_var="${prefix}_CAMERA_INDEX_OR_PATH"
  local physical_var="${prefix}_CAMERA_PHYSICAL_PATH"
  local width_var="${prefix}_CAMERA_WIDTH"
  local height_var="${prefix}_CAMERA_HEIGHT"
  local fps_var="${prefix}_CAMERA_FPS"

  CAMERA_TYPE="${!type_var:-none}"
  CAMERA_NAME="${EXECUTE_CAMERA_NAME:-${!name_var:-}}"
  CAMERA_INDEX_OR_PATH="${!index_var:-}"
  CAMERA_PHYSICAL_PATH="${!physical_var:-}"
  CAMERA_WIDTH="${!width_var:-640}"
  CAMERA_HEIGHT="${!height_var:-480}"
  CAMERA_FPS="${!fps_var:-30}"

  if [[ -n "${CAMERA_INDEX_OR_PATH}" && "${CAMERA_INDEX_OR_PATH}" == /dev/* && ! -e "${CAMERA_INDEX_OR_PATH}" ]]; then
    CAMERA_INDEX_OR_PATH=""
  fi

  if [[ -z "${CAMERA_INDEX_OR_PATH}" && -n "${CAMERA_PHYSICAL_PATH}" ]]; then
    CAMERA_INDEX_OR_PATH="$(pick_primary_device_for_physical_path "${CAMERA_PHYSICAL_PATH}" || true)"
  fi

  if [[ -n "${CAMERA_INDEX_OR_PATH}" && "${CAMERA_INDEX_OR_PATH}" == /dev/* && -n "${CAMERA_PHYSICAL_PATH}" ]]; then
    local detected_physical_path
    detected_physical_path="$(video_device_physical_path "${CAMERA_INDEX_OR_PATH}" 2>/dev/null || true)"
    if [[ -n "${detected_physical_path}" && "${detected_physical_path}" != "${CAMERA_PHYSICAL_PATH}" ]]; then
      CAMERA_INDEX_OR_PATH="$(pick_primary_device_for_physical_path "${CAMERA_PHYSICAL_PATH}" || true)"
    fi
  fi
}

if [[ -z "${POLICY_PATH}" ]]; then
  echo "POLICY_PATH is not set."
  exit 1
fi

if [[ ! -d "${POLICY_PATH}" ]]; then
  echo "Policy path does not exist: ${POLICY_PATH}"
  exit 1
fi

if [[ -z "${FOLLOWER_PORT:-}" ]]; then
  echo "FOLLOWER_PORT is not set."
  echo "请先在网页首页完成主从机检测。"
  exit 1
fi

xr_require_device_path "FOLLOWER_PORT" "${FOLLOWER_PORT}" || exit 1

CAMERA_TYPE="none"
CAMERA_NAME="${EXECUTE_CAMERA_NAME:-}"
CAMERA_INDEX_OR_PATH=""
CAMERA_PHYSICAL_PATH=""
CAMERA_WIDTH="640"
CAMERA_HEIGHT="480"
CAMERA_FPS="30"
CAMERA_FPS_INT="30"
CAMERA_LABEL="相机"

if xr_bool_true "${MODEL_HAS_IMAGES}"; then
  case "${EXECUTE_CAMERA_ROLE}" in
    wrist)
      CAMERA_LABEL="腕部摄像头"
      resolve_camera_binding "WRIST"
      ;;
    external)
      CAMERA_LABEL="外部摄像头"
      resolve_camera_binding "EXTERNAL"
      ;;
    *)
      echo "Unsupported EXECUTE_CAMERA_ROLE=${EXECUTE_CAMERA_ROLE}"
      exit 1
      ;;
  esac

  if [[ "${CAMERA_TYPE}" == "none" || -z "${CAMERA_INDEX_OR_PATH}" ]]; then
    echo "${CAMERA_LABEL}未配置，无法开始执行。"
    echo "请先在网页首页确认相机配置仍然有效。"
    exit 1
  fi

  if [[ "${CAMERA_TYPE}" != "opencv" ]]; then
    echo "Unsupported ${CAMERA_LABEL} type: ${CAMERA_TYPE}"
    exit 1
  fi

  if ! xr_bool_true "${XR_EXECUTE_USE_SHARED_CAMERA_STREAM}"; then
    xr_require_device_path "CAMERA_INDEX_OR_PATH" "${CAMERA_INDEX_OR_PATH}" || exit 1
  fi

  CAMERA_FPS_INT="$(python3 - "${CAMERA_FPS}" <<'PY'
import sys

value = (sys.argv[1] if len(sys.argv) > 1 else "").strip()
try:
    numeric = float(value)
except ValueError:
    print(f"invalid:{value}")
    raise SystemExit(0)
print(int(round(numeric)))
PY
)"
  if [[ "${CAMERA_FPS_INT}" == invalid:* || -z "${CAMERA_FPS_INT}" ]]; then
    echo "Invalid ${CAMERA_LABEL} FPS=${CAMERA_FPS}"
    exit 1
  fi
fi

ROLLOUT_ARGS=(
  "--strategy.type=base"
  "--policy.path=${POLICY_PATH}"
  "--robot.type=so101_follower"
  "--robot.id=${FOLLOWER_ID}"
  "--robot.port=${FOLLOWER_PORT}"
  "--robot.disable_torque_on_disconnect=false"
  "--robot.configure_on_connect=$(xr_bool_true "${XR_SO101_CONFIGURE_ON_CONNECT}" && echo true || echo false)"
  "--device=${POLICY_DEVICE}"
  "--fps=${EXECUTE_FPS}"
  "--duration=${EXECUTE_DURATION_S}"
  "--task=${TASK}"
  "--play_sounds=false"
  "--return_to_initial_position=false"
)

if [[ -n "${RENAME_MAP_JSON}" ]]; then
  ROLLOUT_ARGS+=("--rename_map=${RENAME_MAP_JSON}")
fi

if xr_bool_true "${MODEL_HAS_IMAGES}"; then
  if xr_bool_true "${XR_EXECUTE_USE_SHARED_CAMERA_STREAM}"; then
    CAMERA_CONFIG=$(printf '{"%s":{"type":"opencv","index_or_path":"shared:%s","width":%s,"height":%s,"fps":%s,"color_mode":"rgb"}}' \
      "${CAMERA_NAME}" "${CAMERA_NAME}" "${CAMERA_WIDTH}" "${CAMERA_HEIGHT}" "${CAMERA_FPS_INT}")
  elif [[ "${CAMERA_INDEX_OR_PATH}" == /dev/video* ]]; then
    CAMERA_CONFIG=$(printf '{"%s":{"type":"opencv","index_or_path":"%s","width":%s,"height":%s,"fps":%s,"color_mode":"rgb","fourcc":"MJPG","backend":200}}' \
      "${CAMERA_NAME}" "${CAMERA_INDEX_OR_PATH}" "${CAMERA_WIDTH}" "${CAMERA_HEIGHT}" "${CAMERA_FPS_INT}")
  else
    CAMERA_CONFIG=$(printf '{"%s":{"type":"opencv","index_or_path":"%s","width":%s,"height":%s,"fps":%s,"color_mode":"rgb"}}' \
      "${CAMERA_NAME}" "${CAMERA_INDEX_OR_PATH}" "${CAMERA_WIDTH}" "${CAMERA_HEIGHT}" "${CAMERA_FPS_INT}")
  fi
  ROLLOUT_ARGS+=("--robot.cameras=${CAMERA_CONFIG}")
fi

echo
echo "Starting SO101 policy rollout..."
echo "  POLICY_PATH=${POLICY_PATH}"
echo "  FOLLOWER_PORT=${FOLLOWER_PORT}"
echo "  FOLLOWER_ID=${FOLLOWER_ID}"
echo "  POLICY_DEVICE=${POLICY_DEVICE}"
echo "  EXECUTE_DURATION_S=${EXECUTE_DURATION_S}"
echo "  EXECUTE_FPS=${EXECUTE_FPS}"
echo "  TASK=${TASK}"
echo "  DATASET_REPO_ID=${DATASET_REPO_ID}"
echo "  DATASET_ROOT=${DATASET_ROOT}"
echo "  MODEL_HAS_IMAGES=${MODEL_HAS_IMAGES}"
echo "  EXECUTE_CAMERA_ROLE=${EXECUTE_CAMERA_ROLE}"
echo "  XR_PREALIGN_TO_DATASET_START=${XR_PREALIGN_TO_DATASET_START}"
echo "  XR_AUTO_USE_CALIBRATION=${XR_AUTO_USE_CALIBRATION}"
echo "  XR_LOCAL_CALIBRATION_ONLY=${XR_LOCAL_CALIBRATION_ONLY}"
echo "  XR_SO101_READ_RETRIES=${XR_SO101_READ_RETRIES}"
echo "  XR_SO101_WRITE_RETRIES=${XR_SO101_WRITE_RETRIES}"
echo "  XR_SO101_CONFIGURE_ON_CONNECT=${XR_SO101_CONFIGURE_ON_CONNECT}"
echo "  XR_EXECUTE_USE_SHARED_CAMERA_STREAM=${XR_EXECUTE_USE_SHARED_CAMERA_STREAM}"
echo "  XR_EXECUTE_SHARED_CAMERA_ROOT=${XR_EXECUTE_SHARED_CAMERA_ROOT}"
echo "  XR_RELEASE_TORQUE_ON_EXIT=${XR_RELEASE_TORQUE_ON_EXIT}"
echo "  SAFE_POSE_PATH=${SAFE_POSE_PATH}"
echo "  PREPARE_POSE_PATH=${PREPARE_POSE_PATH}"
if [[ -n "${RENAME_MAP_JSON}" ]]; then
  echo "  RENAME_MAP_JSON=${RENAME_MAP_JSON}"
fi
if xr_bool_true "${MODEL_HAS_IMAGES}"; then
  echo "  CAMERA_NAME=${CAMERA_NAME}"
  echo "  CAMERA_TYPE=${CAMERA_TYPE}"
  echo "  CAMERA_INDEX_OR_PATH=${CAMERA_INDEX_OR_PATH}"
  echo "  CAMERA_PHYSICAL_PATH=${CAMERA_PHYSICAL_PATH}"
  echo "  CAMERA_WIDTH=${CAMERA_WIDTH}"
  echo "  CAMERA_HEIGHT=${CAMERA_HEIGHT}"
  echo "  CAMERA_FPS=${CAMERA_FPS}"
  echo "  CAMERA_FPS_INT=${CAMERA_FPS_INT}"
fi
echo
echo "This command runs the trained policy directly on the follower arm."
echo "Use the XR Console stop button or Ctrl+C to stop early."
echo "Set XR_HOLD_ON_ERROR=0 if you want the script to exit immediately on failures."
echo

if [[ -f "${SAFE_POSE_PATH}" ]]; then
  echo "Loaded saved safe pose: ${SAFE_POSE_PATH}"
else
  echo "No saved safe pose yet. Capture one first if you want automatic return-to-safe."
fi
echo

if xr_bool_true "${XR_PREALIGN_TO_DATASET_START}" && [[ -n "${DATASET_ROOT}" && -d "${DATASET_ROOT}" ]]; then
  xr_run_and_report \
    "SO101 预对齐到训练起始位" \
    python "${PREALIGN_SCRIPT}" \
      --dataset-root "${DATASET_ROOT}" \
      --follower-port "${FOLLOWER_PORT}" \
      --follower-id "${FOLLOWER_ID}" \
      --save-pose-path "${PREPARE_POSE_PATH}"
  echo
fi

ROLLOUT_CMD=(python "${ROLLOUT_WRAPPER_SCRIPT}" "${ROLLOUT_ARGS[@]}")

rollout_status=0
if ! xr_run_and_report "SO101 policy rollout" env XR_LOCAL_CALIBRATION_ONLY="${XR_LOCAL_CALIBRATION_ONLY}" XR_SO101_READ_RETRIES="${XR_SO101_READ_RETRIES}" XR_SO101_WRITE_RETRIES="${XR_SO101_WRITE_RETRIES}" "${ROLLOUT_CMD[@]}"; then
  rollout_status=$?
fi

echo
if [[ -f "${PREPARE_POSE_PATH}" ]]; then
  xr_run_and_report \
    "SO101 回预备姿势" \
    python "${MOVE_TO_POSE_SCRIPT}" \
      --follower-port "${FOLLOWER_PORT}" \
      --follower-id "${FOLLOWER_ID}" \
      --pose-path "${PREPARE_POSE_PATH}" \
      --label "XR_RETURN_PREPARE" || true
  echo
fi

if [[ -f "${SAFE_POSE_PATH}" ]]; then
  xr_run_and_report \
    "SO101 回安全姿势" \
    python "${MOVE_TO_POSE_SCRIPT}" \
      --follower-port "${FOLLOWER_PORT}" \
      --follower-id "${FOLLOWER_ID}" \
      --pose-path "${SAFE_POSE_PATH}" \
      --label "XR_RETURN_SAFE" || true
  echo
fi

if xr_bool_true "${XR_RELEASE_TORQUE_ON_EXIT}"; then
  xr_run_and_report \
    "SO101 执行结束后释放力矩" \
    python "${DISABLE_TORQUE_SCRIPT}" \
      --follower-port "${FOLLOWER_PORT}" \
      --follower-id "${FOLLOWER_ID}" \
      --label "XR_RELEASE_TORQUE" || true
  echo
fi

exit "${rollout_status}"
