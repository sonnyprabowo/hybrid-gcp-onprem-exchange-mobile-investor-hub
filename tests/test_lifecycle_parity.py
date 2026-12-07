"""Lifecycle parity, packaging, and GitHub Actions workflow security tests."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"
CI_WORKFLOW = WORKFLOWS_DIR / "ci-validate-lint.yml"
CD_WORKFLOW = WORKFLOWS_DIR / "cd-oidc-wif-deploy.yml"

SH_TWINS = ("verify_local", "deploy", "teardown")
HEX40_RE = re.compile(r"^[0-9a-f]{40}$")

VERIFIED_ACTION_SHAS = {
    "actions/checkout": "11bd71901bbe5b1630ceea73d27597364c9af683",
    "actions/setup-go": "f111f3307d8850f501ac008e886eec1fd1932a34",
    "actions/setup-python": "8d9ed9ac5c53483de85588cdf95a591a75ab9f55",
    "actions/setup-node": "cdca7365b2dabc8aad0a88e767d98e1f56c35622",
    "hashicorp/setup-terraform": "b9cd54a3c349d3f38e8881555d616ced269862dd",
    "dtolnay/rust-toolchain": "b273c1738b0a170a83f039d705e1a036c675055f",
    "google-github-actions/auth": "71f986410dfbc7added4569d411d040a91dc6935",
}


def _read_lf_no_bom(path: Path) -> str:
    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), f"{path.name} must not have UTF-8 BOM"
    assert b"\r" not in raw, f"{path.name} must use LF line endings only"
    return raw.decode("utf-8")


def _read_crlf_no_bom(path: Path) -> str:
    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), f"{path.name} must not have UTF-8 BOM"
    assert b"\r\n" in raw, f"{path.name} must use CRLF line endings"
    stripped = raw.replace(b"\r\n", b"")
    assert b"\n" not in stripped, f"{path.name} contains bare LF without CR"
    assert b"\r" not in stripped, f"{path.name} contains bare CR without LF"
    return raw.decode("utf-8")


def _resolve_bash() -> str:
    if sys.platform.startswith("win") or os.name == "nt":
        git_bin = shutil.which("git")
        if git_bin:
            git_bash = Path(git_bin).resolve().parent.parent / "bin" / "bash.exe"
            if git_bash.is_file():
                return str(git_bash)
        bash_bin = shutil.which("bash")
        assert bash_bin is not None, "Git Bash or WSL bash is required on Windows"
        return bash_bin
    bash_bin = shutil.which("bash")
    assert bash_bin is not None, "bash is required on POSIX"
    return bash_bin


def _to_bash_arg(path: Path) -> str:
    if sys.platform.startswith("win") or os.name == "nt":
        resolved = path.resolve()
        drive = resolved.drive.rstrip(":").lower()
        tail = resolved.as_posix().split(":", 1)[-1]
        return f"/{drive}{tail}"
    return str(path.resolve())


def _clean_env(extra_env: dict[str, str] | None = None) -> dict[str, str]:
    env = os.environ.copy()
    for key in (
        "ENABLE_WIF_DEPLOY",
        "ENABLE_LIVE_INFRA",
        "VERIFY_LOCAL_ACTIVE",
        "GOOGLE_APPLICATION_CREDENTIALS",
    ):
        env.pop(key, None)
    if extra_env:
        env.update(extra_env)
    return env


def _run_sh(
    script_base: str,
    args: list[str],
    extra_env: dict[str, str] | None = None,
    timeout: int = 30,
) -> subprocess.CompletedProcess[str]:
    bash_bin = _resolve_bash()
    sh_path = SCRIPTS_DIR / f"{script_base}.sh"
    return subprocess.run(
        [bash_bin, _to_bash_arg(sh_path), *args],
        cwd=str(REPO_ROOT),
        env=_clean_env(extra_env),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
        check=False,
    )


def _run_ps1_windows(
    script_base: str,
    args: list[str],
    extra_env: dict[str, str] | None = None,
    timeout: int = 30,
) -> subprocess.CompletedProcess[str] | None:
    if not (sys.platform.startswith("win") or os.name == "nt"):
        return None
    ps_bin = shutil.which("powershell.exe")
    assert ps_bin is not None, "powershell.exe must be available on Windows"
    ps_path = SCRIPTS_DIR / f"{script_base}.ps1"
    return subprocess.run(
        [ps_bin, "-NoProfile", "-NonInteractive", "-File", str(ps_path), *args],
        cwd=str(REPO_ROOT),
        env=_clean_env(extra_env),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
        check=False,
    )


def _parse_json(proc: subprocess.CompletedProcess[str], label: str) -> dict[str, Any]:
    try:
        obj = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise AssertionError(
            f"{label} invalid JSON (rc={proc.returncode}): stdout={proc.stdout!r} stderr={proc.stderr!r}"
        ) from exc
    assert isinstance(obj, dict), f"{label} JSON must be an object"
    return obj


def _assert_twin_parity(
    script_base: str,
    args: list[str],
    *,
    expected_rc: int,
    extra_env: dict[str, str] | None = None,
    timeout: int = 30,
) -> dict[str, Any]:
    sh_proc = _run_sh(script_base, args, extra_env=extra_env, timeout=timeout)
    assert sh_proc.returncode == expected_rc, (
        f"{script_base}.sh {args} expected rc={expected_rc}, got {sh_proc.returncode}: "
        f"stdout={sh_proc.stdout!r} stderr={sh_proc.stderr!r}"
    )
    sh_data = _parse_json(sh_proc, f"{script_base}.sh {args}")

    ps_proc = _run_ps1_windows(script_base, args, extra_env=extra_env, timeout=timeout)
    if ps_proc is not None:
        assert ps_proc.returncode == sh_proc.returncode, (
            f"{script_base}.ps1 rc={ps_proc.returncode} != .sh rc={sh_proc.returncode}: "
            f"stderr={ps_proc.stderr!r}"
        )
        ps_data = _parse_json(ps_proc, f"{script_base}.ps1 {args}")
        assert set(sh_data.keys()) == set(ps_data.keys())
        assert sh_data == ps_data

    return sh_data


def test_license_gitattributes_and_makefile_contracts() -> None:
    license_path = REPO_ROOT / "LICENSE"
    assert license_path.is_file()
    license_text = _read_lf_no_bom(license_path)
    assert "Apache License" in license_text
    assert "Version 2.0, January 2004" in license_text
    assert "http://www.apache.org/licenses/" in license_text
    extra_licenses = [
        p.name
        for p in REPO_ROOT.iterdir()
        if p.is_file() and p.name != "LICENSE" and (p.name.startswith("LICENSE") or p.name.startswith("COPYING"))
    ]
    assert extra_licenses == [], f"Unexpected extra license files: {extra_licenses}"

    gitattr_path = REPO_ROOT / ".gitattributes"
    assert gitattr_path.is_file()
    gitattr_text = _read_lf_no_bom(gitattr_path)
    lines = gitattr_text.splitlines()
    assert lines == [
        "* text=auto eol=lf",
        "*.ps1 text eol=crlf",
        "*.sh text eol=lf",
        "**/.terraform.lock.hcl linguist-generated=true",
    ]

    makefile_path = REPO_ROOT / "Makefile"
    assert makefile_path.is_file()
    makefile_text = _read_lf_no_bom(makefile_path)
    assert ".PHONY: fmt lint test verify plan deploy teardown" in makefile_text
    for target in ("fmt:", "lint:", "test:", "verify:", "plan:", "deploy:", "teardown:"):
        assert target in makefile_text
    assert "python3 -B -X utf8 scripts/run_test_suite.py" in makefile_text
    assert "scripts/deploy.sh" in makefile_text
    assert "scripts/teardown.sh" in makefile_text


def test_scripts_encoding_git_mode_and_ps51_safety() -> None:
    for sh_name in ("common.sh", "verify_local.sh", "deploy.sh", "teardown.sh"):
        sh_path = SCRIPTS_DIR / sh_name
        assert sh_path.is_file()
        sh_text = _read_lf_no_bom(sh_path)
        assert sh_text.startswith("#!/usr/bin/env bash\n")
        assert "set -euo pipefail" in sh_text

    runner_path = SCRIPTS_DIR / "run_test_suite.py"
    assert runner_path.is_file()
    _read_lf_no_bom(runner_path)

    git_proc = subprocess.run(
        ["git", "ls-files", "--stage", "scripts/"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert git_proc.returncode == 0
    mode_by_path: dict[str, str] = {}
    for row in git_proc.stdout.strip().splitlines():
        meta, rel_path = row.split("\t", 1)
        mode_by_path[rel_path] = meta.split()[0]
    for sh_name in ("common.sh", "verify_local.sh", "deploy.sh", "teardown.sh"):
        assert mode_by_path.get(f"scripts/{sh_name}") == "100755", (
            f"scripts/{sh_name} must be tracked as executable 100755"
        )

    for twin in SH_TWINS:
        ps_path = SCRIPTS_DIR / f"{twin}.ps1"
        assert ps_path.is_file()
        ps_text = _read_crlf_no_bom(ps_path)
        assert "&&" not in ps_text
        assert "||" not in ps_text
        assert "??" not in ps_text
        assert re.search(r"-ExecutionPolicy\s+Bypass", ps_text, re.IGNORECASE) is None
        assert re.search(r"\?\s+[^:\r\n]+\s+:", ps_text) is None


@pytest.mark.parametrize("script_base", SH_TWINS)
def test_twin_preview_parity(script_base: str) -> None:
    data = _assert_twin_parity(
        script_base,
        ["--verb", "preview", "--env", "offline", "--plane", "all", "--json"],
        expected_rc=0,
    )
    assert data["script"] == script_base
    assert data["verb"] == "preview"
    assert data["status"] == "planned"
    assert data["mode"] == "offline_zero_cost"
    assert data["error_code"] is None


def test_twin_destroy_and_create_parity() -> None:
    dep_destroy = _assert_twin_parity(
        "deploy",
        ["--verb", "destroy", "--env", "offline", "--json"],
        expected_rc=0,
    )
    assert dep_destroy["status"] == "destroyed_offline"
    assert dep_destroy["leftover_count"] == 0

    td_destroy = _assert_twin_parity(
        "teardown",
        ["--verb", "destroy", "--env", "offline", "--json"],
        expected_rc=0,
    )
    assert td_destroy["status"] == "destroyed_offline"
    assert td_destroy["leftover_count"] == 0

    dep_create = _assert_twin_parity(
        "deploy",
        ["--verb", "create", "--env", "offline", "--plane", "gcp", "--json"],
        expected_rc=0,
    )
    assert dep_create["status"] == "simulated_offline"
    assert dep_create["plane"] == "gcp"

    td_create = _assert_twin_parity(
        "teardown",
        ["--verb", "create", "--json"],
        expected_rc=2,
    )
    assert td_create["error_code"] == "ERR_UNSUPPORTED_VERB"

    vl_create = _assert_twin_parity(
        "verify_local",
        ["--verb", "create", "--env", "offline", "--json"],
        expected_rc=0,
        timeout=120,
    )
    assert vl_create["status"] == "passed"


@pytest.mark.parametrize(
    "bad_args",
    [
        ["--verb", "invalid_verb", "--json"],
        ["--env", "staging", "--json"],
        ["--plane", "aws", "--json"],
        ["--mock-leftover-count", "not_a_number", "--json"],
        ["--unknown-flag", "--json"],
    ],
)
def test_invalid_arguments_rejected_identically(bad_args: list[str]) -> None:
    for script_base in ("deploy", "teardown"):
        data = _assert_twin_parity(script_base, bad_args, expected_rc=2)
        assert data["error_code"] == "ERR_INVALID_ARGUMENT"
        assert data["status"] == "invalid_argument"


def test_scoped_labeled_teardown_and_live_guards() -> None:
    sandbox_preview = _assert_twin_parity(
        "teardown",
        ["--verb", "preview", "--env", "sandbox", "--json"],
        expected_rc=0,
    )
    assert (
        sandbox_preview["label_filter"]
        == "labels.env=sandbox AND labels.app=exchange-mobile-investor-hub"
    )

    for foreign in ("app=other-service", "unlabeled", "env=sandbox"):
        blocked = _assert_twin_parity(
            "teardown",
            ["--verb", "destroy", "--env", "sandbox", "--resource-labels", foreign, "--json"],
            expected_rc=1,
        )
        assert blocked["error_code"] == "ERR_FOREIGN_OR_UNLABELED_RESOURCE"
        assert blocked["status"] == "blocked"

    for script_base in ("deploy", "teardown"):
        prod_blk = _assert_twin_parity(
            script_base,
            ["--verb", "destroy", "--env", "prod", "--confirm-live", "--json"],
            expected_rc=1,
            extra_env={"ENABLE_WIF_DEPLOY": "true", "ENABLE_LIVE_INFRA": "1"},
        )
        assert prod_blk["error_code"] == "ERR_PROD_DELETION_PROTECTED"
        assert prod_blk["deletion_protection"] is True

    live_guard = _assert_twin_parity(
        "deploy",
        ["--verb", "create", "--env", "sandbox", "--plane", "all", "--json"],
        expected_rc=1,
    )
    assert live_guard["error_code"] == "ERR_LIVE_GUARD_REQUIRED"

    live_infra = _assert_twin_parity(
        "deploy",
        ["--verb", "create", "--env", "sandbox", "--confirm-live", "--json"],
        expected_rc=1,
        extra_env={"ENABLE_WIF_DEPLOY": "true"},
    )
    assert live_infra["error_code"] == "ERR_LIVE_INFRA_DISABLED"


def test_fail_closed_mock_query_fail_and_leftover_count() -> None:
    for script_base in ("teardown", "deploy"):
        qfail = _assert_twin_parity(
            script_base,
            ["--verb", "destroy", "--env", "offline", "--mock-query-fail", "--json"],
            expected_rc=1,
        )
        assert qfail["query_ok"] is False
        assert qfail["leftover_count"] is None
        assert qfail["status"] == "failed"
        assert qfail["error_code"] == "ERR_RESOURCE_QUERY_FAILED"

        leftover = _assert_twin_parity(
            script_base,
            ["--verb", "destroy", "--env", "offline", "--mock-leftover-count", "1", "--json"],
            expected_rc=1,
        )
        assert leftover["query_ok"] is True
        assert leftover["leftover_count"] == 1
        assert leftover["status"] == "failed"
        assert leftover["error_code"] == "ERR_LEFTOVER_RESOURCES"


def test_run_test_suite_docker_gate_reporting() -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-B",
            "-X",
            "utf8",
            str(SCRIPTS_DIR / "run_test_suite.py"),
            "--skip-parity",
            "--json",
        ],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, f"run_test_suite.py failed: stdout={proc.stdout} stderr={proc.stderr}"
    report = json.loads(proc.stdout)
    assert report["docker_runtime"] in {"available", "unavailable"}
    assert report["pytest"]["status"] == "passed"


def test_github_workflows_pinning_permissions_and_wif_security() -> None:
    assert CI_WORKFLOW.is_file()
    assert CD_WORKFLOW.is_file()

    ci_text = _read_lf_no_bom(CI_WORKFLOW)
    cd_text = _read_lf_no_bom(CD_WORKFLOW)

    ci_doc = yaml.safe_load(ci_text)
    cd_doc = yaml.safe_load(cd_text)

    assert ci_doc["permissions"] == {"contents": "read"}
    assert cd_doc["permissions"] == {"contents": "read", "id-token": "write"}

    for wf_path, wf_text, wf_doc in (
        (CI_WORKFLOW, ci_text, ci_doc),
        (CD_WORKFLOW, cd_text, cd_doc),
    ):
        assert ":latest" not in wf_text, f"{wf_path.name} must not use :latest tags"
        assert "credentials_json:" not in wf_text, f"{wf_path.name} must not use static credentials_json"
        assert "aws-actions/" not in wf_text, f"{wf_path.name} must not reference AWS actions"
        assert "infra/aws" not in wf_text, f"{wf_path.name} must remain strictly single-cloud GCP"

        jobs = wf_doc["jobs"]
        assert jobs, f"{wf_path.name} must define jobs"
        for job_name, job_cfg in jobs.items():
            assert job_cfg["runs-on"] == "ubuntu-latest", f"{wf_path.name} job {job_name} must use ubuntu-latest"
            for step in job_cfg.get("steps", []):
                uses_val = step.get("uses")
                if not uses_val:
                    continue
                assert "@" in uses_val, f"{wf_path.name} unpinned action {uses_val}"
                action_name, sha = uses_val.rsplit("@", 1)
                assert HEX40_RE.fullmatch(sha), f"{wf_path.name} non-40-char SHA {uses_val}"
                assert VERIFIED_ACTION_SHAS.get(action_name) == sha, (
                    f"{wf_path.name} unexpected SHA for {action_name}: {sha}"
                )
                if action_name == "actions/checkout":
                    assert step.get("with", {}).get("persist-credentials") is False, (
                        f"{wf_path.name} checkout missing persist-credentials: false"
                    )

    # Verify CI covers Rust, Go, Expo/Playwright, Terraform, Kustomize, pytest, and Bash twins
    for marker in (
        "cargo test",
        "go vet",
        "go test",
        "npm test",
        "playwright",
        "terraform",
        "tflint",
        "checkov",
        "kubectl kustomize",
        "pytest",
        "scripts/verify_local.sh",
        "scripts/deploy.sh",
        "scripts/teardown.sh",
    ):
        assert marker in ci_text, f"CI workflow missing {marker}"

    # Verify CD workflow structure, fork-safe guard, real plan/apply/destroy, WIF auth, and cron
    on_cfg = cd_doc["on"] if "on" in cd_doc else cd_doc[True]
    dispatch_inputs = on_cfg["workflow_dispatch"]["inputs"]
    assert dispatch_inputs["environment"]["options"] == ["sandbox", "prod"]
    assert dispatch_inputs["action"]["options"] == ["plan", "apply", "destroy"]
    assert "schedule" in on_cfg

    cd_jobs = cd_doc["jobs"]
    assert "offline-preview-guard" in cd_jobs
    assert "vars.ENABLE_WIF_DEPLOY != 'true'" in cd_jobs["offline-preview-guard"]["if"]
    assert "vars.ENABLE_WIF_DEPLOY == 'true'" in cd_jobs["wif-terraform-deploy"]["if"]
    assert "vars.ENABLE_WIF_DEPLOY == 'true'" in cd_jobs["nightly-sandbox-teardown"]["if"]

    assert "workload_identity_provider:" in cd_text
    assert "plan" in cd_text and "-input=false" in cd_text
    assert "apply -auto-approve" in cd_text
    assert "scripts/teardown.sh --verb destroy" in cd_text
    assert "destroy -auto-approve" in (SCRIPTS_DIR / "teardown.sh").read_text(encoding="utf-8")
