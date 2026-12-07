#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
# shellcheck source=common.sh
source "${SCRIPT_DIR}/common.sh"

init_common_state "verify_local"
parse_common_args "$@"

if [[ "${SHOW_HELP}" == "true" ]]; then
  printf 'Usage: verify_local.sh [--verb preview|create|change|destroy] [--env offline|sandbox|prod] [--plane all|gcp|ecosystem|onprem] [--confirm-live] [--mock-query-fail] [--mock-leftover-count N] [--json]\n'
  exit 0
fi

if [[ "${PARSE_ERROR}" == "true" ]]; then
  emit_lifecycle_result
  exit "${EXIT_CODE}"
fi

if ! validate_common_args; then
  emit_lifecycle_result
  exit "${EXIT_CODE}"
fi

if ! check_fail_closed_mocks; then
  emit_lifecycle_result
  exit "${EXIT_CODE}"
fi

if [[ "${CONFIRM_LIVE}" == "true" && "${ENABLE_LIVE_INFRA:-}" != "1" ]]; then
  ERROR_CODE="ERR_LIVE_INFRA_DISABLED"
  STATUS="blocked"
  ERR_MSG="ERR_LIVE_INFRA_DISABLED: --confirm-live requires ENABLE_LIVE_INFRA=1"
  EXIT_CODE=1
  emit_lifecycle_result
  exit "${EXIT_CODE}"
fi

if [[ "${VERB}" == "preview" ]]; then
  STATUS="planned"
elif [[ "${VERB}" == "destroy" ]]; then
  STATUS="cleaned_offline"
else
  if [[ "${VERIFY_LOCAL_ACTIVE:-}" == "1" ]]; then
    STATUS="passed"
  else
    PYTHON_BIN="$(resolve_python_bin || true)"
    if [[ -z "${PYTHON_BIN}" ]]; then
      ERROR_CODE="ERR_PYTHON_NOT_FOUND"
      STATUS="failed"
      ERR_MSG="ERR_PYTHON_NOT_FOUND: python or python3 3.10+ is required"
      EXIT_CODE=1
      emit_lifecycle_result
      exit "${EXIT_CODE}"
    fi
    RUNNER_PATH="$(to_os_path "${REPO_ROOT}/scripts/run_test_suite.py")"
    if VERIFY_LOCAL_ACTIVE=1 "${PYTHON_BIN}" -B -X utf8 "${RUNNER_PATH}" --skip-parity --json >/dev/null 2>&1; then
      STATUS="passed"
    else
      ERROR_CODE="ERR_VERIFICATION_FAILED"
      STATUS="failed"
      ERR_MSG="ERR_VERIFICATION_FAILED: offline verification suite failed"
      EXIT_CODE=1
      emit_lifecycle_result
      exit "${EXIT_CODE}"
    fi
  fi
fi

emit_lifecycle_result
exit "${EXIT_CODE}"
