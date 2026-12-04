#!/usr/bin/env bash

# Source this file from the repository root:
#   source ./xr-workflow/scripts/load_env.sh

if [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
  echo "Please source this script instead of executing it:"
  echo "  source ./xr-workflow/scripts/load_env.sh"
  exit 1
fi

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
WORKFLOW_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
DEFAULT_LEROBOT_ROOT="$(cd -- "${WORKFLOW_DIR}/.." && pwd)"
DEFAULT_MICROMAMBA_BIN="${HOME}/.local/bin/micromamba"
MINIFORGE_MICROMAMBA_BIN="${HOME}/miniforge3/micromamba"
DEFAULT_VENV_ENV_PREFIX="${DEFAULT_LEROBOT_ROOT}/.venv"

export XR_WORKFLOW_ROOT="${XR_WORKFLOW_ROOT:-${WORKFLOW_DIR}}"
export LEROBOT_ROOT="${LEROBOT_ROOT:-${DEFAULT_LEROBOT_ROOT}}"
if [[ -n "${LEROBOT_ENV_PREFIX:-}" ]]; then
  export LEROBOT_ENV_PREFIX
elif [[ -d "${DEFAULT_VENV_ENV_PREFIX}" ]]; then
  export LEROBOT_ENV_PREFIX="${DEFAULT_VENV_ENV_PREFIX}"
else
  export LEROBOT_ENV_PREFIX="${LEROBOT_ROOT}/env"
fi
export XR_DEVICE_PROFILE_ID="${XR_DEVICE_PROFILE_ID:-xr_so101}"
if [[ "${XR_DEVICE_PROFILE_ID}" == "so101_xr" ]]; then
  export XR_DEVICE_PROFILE_ID="xr_so101"
fi

LEGACY_LEROBOT_DATA_ROOT="${LEROBOT_ROOT}/data"
LEGACY_LEROBOT_OUTPUT_ROOT="${LEROBOT_ROOT}/outputs"
DEFAULT_PROFILE_DATA_ROOT="${LEROBOT_ROOT}/data/${XR_DEVICE_PROFILE_ID}"
DEFAULT_PROFILE_OUTPUT_ROOT="${LEROBOT_ROOT}/outputs/${XR_DEVICE_PROFILE_ID}"

if [[ -z "${LEROBOT_DATA_ROOT:-}" || "${LEROBOT_DATA_ROOT}" == "${LEGACY_LEROBOT_DATA_ROOT}" ]]; then
  export LEROBOT_DATA_ROOT="${DEFAULT_PROFILE_DATA_ROOT}"
else
  export LEROBOT_DATA_ROOT
fi

if [[ -z "${LEROBOT_OUTPUT_ROOT:-}" || "${LEROBOT_OUTPUT_ROOT}" == "${LEGACY_LEROBOT_OUTPUT_ROOT}" ]]; then
  export LEROBOT_OUTPUT_ROOT="${DEFAULT_PROFILE_OUTPUT_ROOT}"
else
  export LEROBOT_OUTPUT_ROOT
fi

if [[ -n "${MICROMAMBA_BIN:-}" ]]; then
  export MICROMAMBA_BIN
elif command -v micromamba >/dev/null 2>&1; then
  export MICROMAMBA_BIN="$(command -v micromamba)"
elif [[ -x "${MINIFORGE_MICROMAMBA_BIN}" ]]; then
  export MICROMAMBA_BIN="${MINIFORGE_MICROMAMBA_BIN}"
else
  export MICROMAMBA_BIN="${DEFAULT_MICROMAMBA_BIN}"
fi

if [[ ! -d "${LEROBOT_ENV_PREFIX}" ]]; then
  echo "LeRobot environment not found: ${LEROBOT_ENV_PREFIX}"
  echo "Create it first, or export LEROBOT_ENV_PREFIX to an existing env path."
  return 1
fi

cd "${LEROBOT_ROOT}" || return 1

if [[ ! -x "${MICROMAMBA_BIN}" ]]; then
  if [[ ! -x "${LEROBOT_ENV_PREFIX}/bin/python" ]]; then
    echo "micromamba not found: ${MICROMAMBA_BIN}"
    echo "Searched PATH and the Miniforge fallback at ${MINIFORGE_MICROMAMBA_BIN}."
    echo "Set MICROMAMBA_BIN first if your binary is installed elsewhere."
    return 1
  fi

  export PATH="${LEROBOT_ENV_PREFIX}/bin:${PATH}"
  export VIRTUAL_ENV="${LEROBOT_ENV_PREFIX}"
  echo "LeRobot environment loaded."
  echo "Project: ${LEROBOT_ROOT}"
  echo "Env    : ${LEROBOT_ENV_PREFIX}"
  echo "Data   : ${LEROBOT_DATA_ROOT}"
  echo "Python : $(python --version 2>/dev/null)"
  return 0
fi

# `micromamba shell hook` is not robust when the caller enabled `set -u`.
# Temporarily disable nounset so numbered helper scripts can safely source this
# file under strict shell mode, then restore the original shell state.
restore_nounset=0
case $- in
  *u*)
    restore_nounset=1
    set +u
    ;;
esac

eval "$("${MICROMAMBA_BIN}" shell hook --shell bash)"
micromamba activate "${LEROBOT_ENV_PREFIX}"

if [[ "${restore_nounset}" -eq 1 ]]; then
  set -u
fi

echo "LeRobot environment loaded."
echo "Project: ${LEROBOT_ROOT}"
echo "Env    : ${LEROBOT_ENV_PREFIX}"
echo "Data   : ${LEROBOT_DATA_ROOT}"
echo "Python : $(python --version 2>/dev/null)"
