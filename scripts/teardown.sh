#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=common.sh
source "${SCRIPT_DIR}/common.sh"

init_common_state "teardown"
parse_common_args "$@"

if [[ "${SHOW_HELP}" == "true" ]]; then
  printf 'Usage: teardown.sh [--verb preview|create|change|destroy] [--env offline|sandbox|prod] [--plane all|gcp|ecosystem|onprem] [--confirm-live] [--mock-query-fail] [--mock-leftover-count N] [--resource-labels k=v,...] [--json]\n'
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

if [[ "${VERB}" == "create" || "${VERB}" == "change" ]]; then
  ERROR_CODE="ERR_UNSUPPORTED_VERB"
  STATUS="unsupported_verb"
  ERR_MSG="ERR_UNSUPPORTED_VERB: teardown only supports preview and destroy"
  EXIT_CODE=2
  emit_lifecycle_result
  exit "${EXIT_CODE}"
fi

if [[ "${VERB}" == "destroy" && "${ENV_NAME}" == "prod" ]]; then
  ERROR_CODE="ERR_PROD_DELETION_PROTECTED"
  STATUS="blocked"
  ERR_MSG="ERR_PROD_DELETION_PROTECTED: prod teardown destroy is blocked by deletion_protection"
  EXIT_CODE=1
  emit_lifecycle_result
  exit "${EXIT_CODE}"
fi

if [[ "${RESOURCE_LABELS_SET}" == "true" ]]; then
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

if [[ "${VERB}" == "destroy" ]]; then
  if [[ "${ENV_NAME}" == "sandbox" ]]; then
    if [[ "${CONFIRM_LIVE}" != "true" || "${ENABLE_WIF_DEPLOY:-}" != "true" ]]; then
      ERROR_CODE="ERR_LIVE_GUARD_REQUIRED"
      STATUS="blocked"
      ERR_MSG="ERR_LIVE_GUARD_REQUIRED: live destroy in sandbox requires --confirm-live, ENABLE_WIF_DEPLOY=true, and ENABLE_LIVE_INFRA=1"
      EXIT_CODE=1
      emit_lifecycle_result
      exit "${EXIT_CODE}"
    fi
    if ! command -v terraform >/dev/null 2>&1; then
      ERROR_CODE="ERR_LIVE_TOOLCHAIN_MISSING"
      STATUS="blocked"
      ERR_MSG="ERR_LIVE_TOOLCHAIN_MISSING: live destroy requires terraform on PATH"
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
      terraform -chdir="${stack}" destroy -auto-approve -input=false -var="environment=${ENV_NAME}" >/dev/null || {
        ERROR_CODE="ERR_LIVE_EXECUTION_FAILED"
        STATUS="failed"
        ERR_MSG="ERR_LIVE_EXECUTION_FAILED: terraform destroy failed for ${stack}"
        EXIT_CODE=1
        emit_lifecycle_result
        exit "${EXIT_CODE}"
      }
    done

    if command -v gcloud >/dev/null 2>&1; then
      filter_expr="$(build_label_filter "${ENV_NAME}")"
      project_id="${GCP_PROJECT_ID:-${TF_VAR_project_id:-}}"
      gcloud_args=(asset search-all-resources --query="${filter_expr}" --format="value(name)")
      if [[ -n "${project_id}" ]]; then
        gcloud_args+=(--scope="projects/${project_id}")
      fi
      if ! asset_out="$(gcloud "${gcloud_args[@]}" 2>/dev/null)"; then
        QUERY_OK=false
        LEFTOVER_COUNT_JSON="null"
        ERROR_CODE="ERR_RESOURCE_QUERY_FAILED"
        STATUS="failed"
        ERR_MSG="ERR_RESOURCE_QUERY_FAILED: live gcloud resource query failed for ${filter_expr}"
        EXIT_CODE=1
        emit_lifecycle_result
        exit "${EXIT_CODE}"
      fi
      remaining=0
      if [[ -n "${asset_out}" ]]; then
        remaining="$(printf '%s\n' "${asset_out}" | grep -c . || true)"
      fi
      if [[ "${remaining}" -gt 0 ]]; then
        QUERY_OK=true
        LEFTOVER_COUNT_JSON="${remaining}"
        ERROR_CODE="ERR_LEFTOVER_RESOURCES"
        STATUS="failed"
        ERR_MSG="ERR_LEFTOVER_RESOURCES: ${remaining} live leftover resource(s) remain matching ${filter_expr}"
        EXIT_CODE=1
        emit_lifecycle_result
        exit "${EXIT_CODE}"
      fi
    fi

    STATUS="destroyed_live"
  else
    STATUS="destroyed_offline"
  fi
else
  STATUS="planned"
fi

emit_lifecycle_result
exit "${EXIT_CODE}"
