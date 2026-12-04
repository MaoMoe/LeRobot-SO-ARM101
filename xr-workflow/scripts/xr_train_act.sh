#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
WORKFLOW_ROOT="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
PROJECT_ROOT="$(cd -- "${WORKFLOW_ROOT}/.." && pwd)"
LOAD_ENV_SCRIPT="${SCRIPT_DIR}/load_env.sh"
SAFE_RUN_SCRIPT="${SCRIPT_DIR}/xr_safe_run.sh"

DATASET_REPO_ID="${DATASET_REPO_ID:-local/s01_visual}"
DATASET_ROOT="${DATASET_ROOT:-}"
POLICY_REPO_ID="${POLICY_REPO_ID:-local/s01_visual_act}"
POLICY_DEVICE="${POLICY_DEVICE:-cuda}"
OUTPUT_DIR="${OUTPUT_DIR:-}"
JOB_NAME="${JOB_NAME:-$(basename "${OUTPUT_DIR}")}"
POLICY_TYPE="${POLICY_TYPE:-act}"
RENAME_MAP_JSON="${RENAME_MAP_JSON:-}"
BATCH_SIZE="${BATCH_SIZE:-8}"
STEPS="${STEPS:-50000}"
WANDB_ENABLE="${WANDB_ENABLE:-false}"
PUSH_TO_HUB="${PUSH_TO_HUB:-false}"

if [[ ! -f "${LOAD_ENV_SCRIPT}" ]]; then
  echo "Missing environment loader: ${LOAD_ENV_SCRIPT}"
  exit 1
fi

if [[ ! -f "${SAFE_RUN_SCRIPT}" ]]; then
  echo "Missing XR safe-run helper: ${SAFE_RUN_SCRIPT}"
  exit 1
fi

source "${LOAD_ENV_SCRIPT}"
source "${SAFE_RUN_SCRIPT}"

OUTPUT_DIR="${OUTPUT_DIR:-${LEROBOT_OUTPUT_ROOT:-${PROJECT_ROOT}/outputs/${XR_DEVICE_PROFILE_ID:-xr_so101}}/train/act_s01_visual}"
JOB_NAME="${JOB_NAME:-$(basename "${OUTPUT_DIR}")}"

trap 'xr_hold_on_error $? "xr_train_act.sh"' EXIT

if ! WANDB_ENABLE_VALUE="${WANDB_ENABLE}" python - <<'PY'
from importlib.util import find_spec
import os

mods = ["accelerate"]
if os.environ.get("WANDB_ENABLE_VALUE", "false").strip().lower() == "true":
    mods.append("wandb")
missing = [m for m in mods if find_spec(m) is None]
if missing:
    raise SystemExit(",".join(missing))
PY
then
  echo "Training dependencies are missing in ${LEROBOT_ENV_PREFIX}"
  echo "Install them with:"
  echo "  bash ./xr-workflow/scripts/install_xr_workflow_deps.sh"
  echo "or:"
  echo "  ${LEROBOT_ENV_PREFIX}/bin/python -m pip install -e \".[training]\""
  exit 1
fi

mkdir -p "$(dirname "${OUTPUT_DIR}")"

echo
echo "Starting SO101 ACT training..."
echo "  DATASET_REPO_ID=${DATASET_REPO_ID}"
if [[ -n "${DATASET_ROOT}" ]]; then
  echo "  DATASET_ROOT=${DATASET_ROOT}"
fi
echo "  POLICY_REPO_ID=${POLICY_REPO_ID}"
echo "  POLICY_TYPE=${POLICY_TYPE}"
echo "  POLICY_DEVICE=${POLICY_DEVICE}"
echo "  OUTPUT_DIR=${OUTPUT_DIR}"
echo "  JOB_NAME=${JOB_NAME}"
echo "  BATCH_SIZE=${BATCH_SIZE}"
echo "  STEPS=${STEPS}"
echo "  WANDB_ENABLE=${WANDB_ENABLE}"
echo "  PUSH_TO_HUB=${PUSH_TO_HUB}"
if [[ -n "${RENAME_MAP_JSON}" ]]; then
  echo "  RENAME_MAP_JSON=${RENAME_MAP_JSON}"
fi
echo "This training only uses the dataset on disk and does not require a live camera connection."
echo "Set XR_HOLD_ON_ERROR=0 if you want the script to exit immediately on failures."
echo

TRAIN_ARGS=(
  --dataset.repo_id="${DATASET_REPO_ID}"
  --policy.type="${POLICY_TYPE}"
  --output_dir="${OUTPUT_DIR}"
  --job_name="${JOB_NAME}"
  --policy.device="${POLICY_DEVICE}"
  --batch_size="${BATCH_SIZE}"
  --steps="${STEPS}"
  --wandb.enable="${WANDB_ENABLE}"
  --policy.push_to_hub="${PUSH_TO_HUB}"
  --policy.repo_id="${POLICY_REPO_ID}"
)

if [[ -n "${DATASET_ROOT}" ]]; then
  TRAIN_ARGS+=(--dataset.root="${DATASET_ROOT}")
fi

if [[ -n "${RENAME_MAP_JSON}" ]]; then
  TRAIN_ARGS+=(--rename_map="${RENAME_MAP_JSON}")
fi

xr_run_and_report "SO101 ACT training" lerobot-train "${TRAIN_ARGS[@]}"
