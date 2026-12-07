#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=common.sh
source "${SCRIPT_DIR}/common.sh"

init_common_state "deploy"
parse_common_args "$@"

if [[ "${SHOW_HELP}" == "true" ]]; then
  printf 'Usage: deploy.sh [--verb preview|create|change|destroy] [--env offline|sandbox|prod] [--plane all|gcp|ecosystem|onprem] [--confirm-live] [--mock-query-fail] [--mock-leftover-count N] [--resource-labels k=v,...] [--json]\n'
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

if [[ "${ENV_NAME}" == "prod" && "${VERB}" == "destroy" ]]; then
  ERROR_CODE="ERR_PROD_DELETION_PROTECTED"
  STATUS="blocked"
  ERR_MSG="ERR_PROD_DELETION_PROTECTED: prod destroy is blocked by deletion_protection"
  EXIT_CODE=1
  emit_lifecycle_result
  exit "${EXIT_CODE}"
fi

if [[ "${VERB}" == "destroy" && "${RESOURCE_LABELS_SET}" == "true" ]]; then
  if ! validate_scoped_labels "${ENV_NAME}" "${RESOURCE_LABELS}"; then
    ERROR_CODE="ERR_FOREIGN_OR_UNLABELED_RESOURCE"
    STATUS="blocked"
    ERR_MSG="ERR_FOREIGN_OR_UNLABELED_RESOURCE: target labels must strictly match $(build_label_filter "${ENV_NAME}")"
    EXIT_CODE=1
    emit_lifecycle_result
    exit "${EXIT_CODE}"
  fi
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

if [[ "${ENV_NAME}" != "offline" && "${VERB}" != "preview" ]]; then
  if [[ "${CONFIRM_LIVE}" != "true" || "${ENABLE_WIF_DEPLOY:-}" != "true" ]]; then
    ERROR_CODE="ERR_LIVE_GUARD_REQUIRED"
    STATUS="blocked"
    ERR_MSG="ERR_LIVE_GUARD_REQUIRED: live ${VERB} in ${ENV_NAME} requires --confirm-live, ENABLE_WIF_DEPLOY=true, and ENABLE_LIVE_INFRA=1"
    EXIT_CODE=1
    emit_lifecycle_result
    exit "${EXIT_CODE}"
  fi
  if ! command -v terraform >/dev/null 2>&1; then
    ERROR_CODE="ERR_LIVE_TOOLCHAIN_MISSING"
    STATUS="blocked"
    ERR_MSG="ERR_LIVE_TOOLCHAIN_MISSING: live ${VERB} requires terraform on PATH"
    EXIT_CODE=1
    emit_lifecycle_result
    exit "${EXIT_CODE}"
  fi

  stacks=()
  case "${PLANE}" in
    all) stacks=("infra/gcp" "infra/ecosystem" "infra/onprem") ;;
    gcp) stacks=("infra/gcp") ;;
    ecosystem) stacks=("infra/ecosystem") ;;
    onprem) stacks=("infra/onprem") ;;
  esac

  for stack in "${stacks[@]}"; do
    if [[ ! -d "${stack}/.terraform" ]]; then
      terraform -chdir="${stack}" init -input=false >/dev/null || {
        ERROR_CODE="ERR_LIVE_EXECUTION_FAILED"
        STATUS="failed"
        ERR_MSG="ERR_LIVE_EXECUTION_FAILED: terraform init failed for ${stack}"
        EXIT_CODE=1
        emit_lifecycle_result
        exit "${EXIT_CODE}"
      }
    fi
    if [[ "${VERB}" == "destroy" ]]; then
      terraform -chdir="${stack}" destroy -auto-approve -input=false -var="environment=${ENV_NAME}" >/dev/null || {
        ERROR_CODE="ERR_LIVE_EXECUTION_FAILED"
        STATUS="failed"
        ERR_MSG="ERR_LIVE_EXECUTION_FAILED: terraform destroy failed for ${stack}"
        EXIT_CODE=1
        emit_lifecycle_result
        exit "${EXIT_CODE}"
      }
    else
      terraform -chdir="${stack}" apply -auto-approve -input=false -var="environment=${ENV_NAME}" >/dev/null || {
        ERROR_CODE="ERR_LIVE_EXECUTION_FAILED"
        STATUS="failed"
        ERR_MSG="ERR_LIVE_EXECUTION_FAILED: terraform apply failed for ${stack}"
        EXIT_CODE=1
        emit_lifecycle_result
        exit "${EXIT_CODE}"
      }
    fi
  done

  if [[ "${VERB}" == "destroy" ]]; then
    STATUS="destroyed_live"
  else
    STATUS="applied_live"
  fi
elif [[ "${VERB}" == "preview" ]]; then
  STATUS="planned"
elif [[ "${VERB}" == "destroy" ]]; then
  STATUS="destroyed_offline"
else
  STATUS="simulated_offline"
fi

emit_lifecycle_result
exit "${EXIT_CODE}"
