#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
WORKFLOW_ROOT="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
PROJECT_ROOT="$(cd -- "${WORKFLOW_ROOT}/.." && pwd)"
LOAD_ENV_SCRIPT="${SCRIPT_DIR}/load_env.sh"
REQUIREMENTS_FILE="${PROJECT_ROOT}/requirements-ubuntu.txt"
DEFAULT_EXTRA="${XR_DEPLOY_EXTRA:-feetech,dataset,training}"

if [[ ! -f "${LOAD_ENV_SCRIPT}" ]]; then
  echo "Missing environment loader: ${LOAD_ENV_SCRIPT}"
  exit 1
fi

if [[ ! -f "${REQUIREMENTS_FILE}" ]]; then
  echo "Missing requirements file: ${REQUIREMENTS_FILE}"
  exit 1
fi

source "${LOAD_ENV_SCRIPT}"

PYTHON_BIN="${LEROBOT_ENV_PREFIX}/bin/python"
PIP_TARGET="${PROJECT_ROOT}[${DEFAULT_EXTRA}]"
ALLOW_REQUIREMENTS_FAILURE="${XR_ALLOW_REQUIREMENTS_FAILURE:-1}"

echo
echo "Installing XR workflow dependencies..."
echo "  Project : ${PROJECT_ROOT}"
echo "  Env     : ${LEROBOT_ENV_PREFIX}"
echo "  Extra   : ${DEFAULT_EXTRA}"
echo

"${PYTHON_BIN}" -m pip install --upgrade pip
if ! "${PYTHON_BIN}" -m pip install -r "${REQUIREMENTS_FILE}"; then
  if [[ "${ALLOW_REQUIREMENTS_FAILURE}" == "1" ]]; then
    echo
    echo "Warning: requirements-ubuntu.txt 安装失败，继续补齐 XR 工作流必需依赖。"
    echo "如需严格模式，可设置 XR_ALLOW_REQUIREMENTS_FAILURE=0。"
    echo
  else
    echo "requirements-ubuntu.txt 安装失败，已按严格模式退出。"
    exit 1
  fi
fi
"${PYTHON_BIN}" -m pip install -e "${PIP_TARGET}"

"${PYTHON_BIN}" - <<'PY'
from importlib.util import find_spec

checks = {
    "serial": "pyserial",
    "deepdiff": "deepdiff",
    "scservo_sdk": "feetech-servo-sdk",
    "datasets": "datasets",
    "jsonlines": "jsonlines",
    "accelerate": "accelerate",
    "wandb": "wandb",
}
missing = [pkg for module, pkg in checks.items() if find_spec(module) is None]
if missing:
    raise SystemExit(f"Missing packages after install: {', '.join(missing)}")
PY

echo "XR workflow dependencies are ready."
echo "You can now run device detect / teleop / record / train on this environment."
