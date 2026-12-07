#!/usr/bin/env bash
set -euo pipefail

APP_NAME="exchange-mobile-investor-hub"

json_escape() {
  local s="$1"
  s="${s//\\/\\\\}"
  s="${s//\"/\\\"}"
  printf '%s' "$s"
}

resolve_python_bin() {
  local candidate
  for candidate in python3 python; do
    if command -v "${candidate}" >/dev/null 2>&1; then
      if "${candidate}" -c "import sys; sys.exit(0)" >/dev/null 2>&1; then
        printf '%s' "${candidate}"
        return 0
      fi
    fi
  done
  return 1
}

to_os_path() {
  local p="$1"
  if command -v cygpath >/dev/null 2>&1; then
    cygpath -w "${p}"
  else
    printf '%s' "${p}"
  fi
}

build_label_filter() {
  local env_name="$1"
  printf 'labels.env=%s AND labels.app=%s' "${env_name}" "${APP_NAME}"
}

validate_scoped_labels() {
  local env_name="$1"
  local labels="$2"
  local expected_env="env=${env_name}"
  local expected_app="app=${APP_NAME}"
  local has_env=false
  local has_app=false
  local token
  local old_ifs="${IFS}"
  IFS=','
  for token in ${labels}; do
    token="${token#"${token%%[![:space:]]*}"}"
    token="${token%"${token##*[![:space:]]}"}"
    if [[ "${token}" == "${expected_env}" ]]; then
      has_env=true
    elif [[ "${token}" == "${expected_app}" ]]; then
      has_app=true
    else
      IFS="${old_ifs}"
      return 1
    fi
  done
  IFS="${old_ifs}"
  if [[ "${has_env}" == "true" && "${has_app}" == "true" ]]; then
    return 0
  fi
  return 1
}

init_common_state() {
  SCRIPT_NAME="${1:-deploy}"
  VERB="preview"
  PLANE="all"
  ENV_NAME="offline"
  CONFIRM_LIVE=false
  AS_JSON=false
  SHOW_HELP=false
  MOCK_QUERY_FAIL=false
  MOCK_LEFTOVER_COUNT="0"
  RESOURCE_LABELS=""
  RESOURCE_LABELS_SET=false
  QUERY_OK=true
  LEFTOVER_COUNT_JSON="0"
  ERROR_CODE="null"
  STATUS="planned"
  EXIT_CODE=0
  ERR_MSG=""
  PARSE_ERROR=false
}

emit_lifecycle_result() {
  local deletion_protection="false"
  if [[ "${ENV_NAME}" == "prod" ]]; then
    deletion_protection="true"
  fi

  local mode="offline_zero_cost"
  if [[ "${ENV_NAME}" != "offline" && "${VERB}" != "preview" ]]; then
    mode="live_wif_guarded"
  fi

  local label_filter
  label_filter="$(build_label_filter "${ENV_NAME}")"

  local err_json="null"
  if [[ "${ERROR_CODE}" != "null" ]]; then
    err_json="\"$(json_escape "${ERROR_CODE}")\""
  fi

  if [[ -n "${ERR_MSG}" ]]; then
    printf '%s\n' "${ERR_MSG}" >&2
  fi

  if [[ "${AS_JSON}" == "true" ]]; then
    printf '{"script":"%s","verb":"%s","env":"%s","plane":"%s","mode":"%s","confirm_live":%s,"label_filter":"%s","deletion_protection":%s,"query_ok":%s,"leftover_count":%s,"status":"%s","error_code":%s}\n' \
      "$(json_escape "${SCRIPT_NAME}")" \
      "$(json_escape "${VERB}")" \
      "$(json_escape "${ENV_NAME}")" \
      "$(json_escape "${PLANE}")" \
      "$(json_escape "${mode}")" \
      "${CONFIRM_LIVE}" \
      "$(json_escape "${label_filter}")" \
      "${deletion_protection}" \
      "${QUERY_OK}" \
      "${LEFTOVER_COUNT_JSON}" \
      "$(json_escape "${STATUS}")" \
      "${err_json}"
  else
    printf '%s verb=%s env=%s plane=%s mode=%s status=%s leftover_count=%s\n' \
      "${SCRIPT_NAME}" "${VERB}" "${ENV_NAME}" "${PLANE}" "${mode}" "${STATUS}" "${LEFTOVER_COUNT_JSON}"
  fi
}

parse_common_args() {
  local arg
  for arg in "$@"; do
    if [[ "${arg}" == "--json" ]]; then
      AS_JSON=true
    fi
  done

  while [[ $# -gt 0 ]]; do
    case "$1" in
      --verb)
        if [[ $# -lt 2 ]]; then
          ERROR_CODE="ERR_INVALID_ARGUMENT"
          STATUS="invalid_argument"
          ERR_MSG="ERR_INVALID_ARGUMENT: --verb requires a value"
          EXIT_CODE=2
          PARSE_ERROR=true
          return 0
        fi
        VERB="$2"
        shift 2
        ;;
      --verb=*)
        VERB="${1#*=}"
        shift
        ;;
      --env)
        if [[ $# -lt 2 ]]; then
          ERROR_CODE="ERR_INVALID_ARGUMENT"
          STATUS="invalid_argument"
          ERR_MSG="ERR_INVALID_ARGUMENT: --env requires a value"
          EXIT_CODE=2
          PARSE_ERROR=true
          return 0
        fi
        ENV_NAME="$2"
        shift 2
        ;;
      --env=*)
        ENV_NAME="${1#*=}"
        shift
        ;;
      --plane)
        if [[ $# -lt 2 ]]; then
          ERROR_CODE="ERR_INVALID_ARGUMENT"
          STATUS="invalid_argument"
          ERR_MSG="ERR_INVALID_ARGUMENT: --plane requires a value"
          EXIT_CODE=2
          PARSE_ERROR=true
          return 0
        fi
        PLANE="$2"
        shift 2
        ;;
      --plane=*)
        PLANE="${1#*=}"
        shift
        ;;
      --confirm-live)
        CONFIRM_LIVE=true
        shift
        ;;
      --json)
        AS_JSON=true
        shift
        ;;
      --mock-query-fail)
        MOCK_QUERY_FAIL=true
        shift
        ;;
      --mock-leftover-count)
        if [[ $# -lt 2 ]]; then
          ERROR_CODE="ERR_INVALID_ARGUMENT"
          STATUS="invalid_argument"
          ERR_MSG="ERR_INVALID_ARGUMENT: --mock-leftover-count requires a value"
          EXIT_CODE=2
          PARSE_ERROR=true
          return 0
        fi
        MOCK_LEFTOVER_COUNT="$2"
        shift 2
        ;;
      --mock-leftover-count=*)
        MOCK_LEFTOVER_COUNT="${1#*=}"
        shift
        ;;
      --resource-labels)
        if [[ $# -lt 2 ]]; then
          ERROR_CODE="ERR_INVALID_ARGUMENT"
          STATUS="invalid_argument"
          ERR_MSG="ERR_INVALID_ARGUMENT: --resource-labels requires a value"
          EXIT_CODE=2
          PARSE_ERROR=true
          return 0
        fi
        RESOURCE_LABELS="$2"
        RESOURCE_LABELS_SET=true
        shift 2
        ;;
      --resource-labels=*)
        RESOURCE_LABELS="${1#*=}"
        RESOURCE_LABELS_SET=true
        shift
        ;;
      --help|-h)
        SHOW_HELP=true
        return 0
        ;;
      *)
        ERROR_CODE="ERR_INVALID_ARGUMENT"
        STATUS="invalid_argument"
        ERR_MSG="ERR_INVALID_ARGUMENT: unknown flag '$1'"
        EXIT_CODE=2
        PARSE_ERROR=true
        return 0
        ;;
    esac
  done
}

validate_common_args() {
  case "${VERB}" in
    preview|create|change|destroy) ;;
    *)
      ERROR_CODE="ERR_INVALID_ARGUMENT"
      STATUS="invalid_argument"
      ERR_MSG="ERR_INVALID_ARGUMENT: invalid --verb '${VERB}'"
      EXIT_CODE=2
      return 1
      ;;
  esac

  case "${ENV_NAME}" in
    offline|sandbox|prod) ;;
    *)
      ERROR_CODE="ERR_INVALID_ARGUMENT"
      STATUS="invalid_argument"
      ERR_MSG="ERR_INVALID_ARGUMENT: invalid --env '${ENV_NAME}'"
      EXIT_CODE=2
      return 1
      ;;
  esac

  case "${PLANE}" in
    all|gcp|ecosystem|onprem) ;;
    *)
      ERROR_CODE="ERR_INVALID_ARGUMENT"
      STATUS="invalid_argument"
      ERR_MSG="ERR_INVALID_ARGUMENT: invalid --plane '${PLANE}'"
      EXIT_CODE=2
      return 1
      ;;
  esac

  if ! [[ "${MOCK_LEFTOVER_COUNT}" =~ ^[0-9]+$ ]]; then
    ERROR_CODE="ERR_INVALID_ARGUMENT"
    STATUS="invalid_argument"
    ERR_MSG="ERR_INVALID_ARGUMENT: --mock-leftover-count must be a non-negative integer"
    EXIT_CODE=2
    return 1
  fi

  return 0
}

check_fail_closed_mocks() {
  if [[ "${MOCK_QUERY_FAIL}" == "true" ]]; then
    QUERY_OK=false
    LEFTOVER_COUNT_JSON="null"
    ERROR_CODE="ERR_RESOURCE_QUERY_FAILED"
    STATUS="failed"
    ERR_MSG="ERR_RESOURCE_QUERY_FAILED: resource-listing query failed for filter $(build_label_filter "${ENV_NAME}")"
    EXIT_CODE=1
    return 1
  fi

  if [[ "${MOCK_LEFTOVER_COUNT}" -gt 0 ]]; then
    QUERY_OK=true
    LEFTOVER_COUNT_JSON="${MOCK_LEFTOVER_COUNT}"
    ERROR_CODE="ERR_LEFTOVER_RESOURCES"
    STATUS="failed"
    ERR_MSG="ERR_LEFTOVER_RESOURCES: ${MOCK_LEFTOVER_COUNT} leftover resource(s) remain matching $(build_label_filter "${ENV_NAME}")"
    EXIT_CODE=1
    return 1
  fi

  QUERY_OK=true
  LEFTOVER_COUNT_JSON="0"
  return 0
}
