"""Static validation and policy compliance tests for Terraform IaC stacks."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
INFRA_DIR = REPO_ROOT / "infra"
GCP_DIR = INFRA_DIR / "gcp"
ECOSYSTEM_DIR = INFRA_DIR / "ecosystem"
ONPREM_DIR = INFRA_DIR / "onprem"


def _to_wsl_path(win_path: Path) -> str:
    resolved = win_path.resolve()
    drive = resolved.drive.rstrip(":").lower()
    rel = resolved.as_posix().split(":", 1)[1]
    return f"/mnt/{drive}{rel}"


def _run_wsl_bash(script: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["wsl", "bash", "-s"],
        input=script.encode("utf-8"),
        capture_output=True,
        check=False,
    )


def _wsl_available() -> bool:
    if sys.platform != "win32" or shutil.which("wsl") is None:
        return False
    probe = _run_wsl_bash("command -v terraform >/dev/null 2>&1\n")
    return probe.returncode == 0


def _read_stack_hcl(stack_dir: Path) -> str:
    parts = [p.read_text(encoding="utf-8") for p in sorted(stack_dir.glob("*.tf"))]
    return "\n".join(parts)


def test_terraform_fmt_check_recursive() -> None:
    """All Terraform HCL files across infra/ must match canonical formatting."""
    terraform_bin = shutil.which("terraform")
    assert terraform_bin is not None, "terraform binary not found in PATH"
    proc = subprocess.run(
        [terraform_bin, "fmt", "-check", "-recursive", str(INFRA_DIR)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"terraform fmt failed:\n{proc.stdout}\n{proc.stderr}"


@pytest.mark.parametrize("stack_name", ["gcp", "ecosystem", "onprem"])
def test_terraform_validate_in_temp_copy(stack_name: str) -> None:
    """Each Terraform stack must pass init -backend=false and validate cleanly."""
    src_dir = INFRA_DIR / stack_name
    assert src_dir.is_dir(), f"Missing stack directory: {src_dir}"

    with tempfile.TemporaryDirectory(prefix=f"tf-val-{stack_name}-") as tmp:
        work_dir = Path(tmp) / stack_name
        shutil.copytree(
            src_dir,
            work_dir,
            ignore=shutil.ignore_patterns(".terraform"),
        )
        terraform_bin = shutil.which("terraform")
        assert terraform_bin is not None, "terraform binary not found in PATH"

        init_proc = subprocess.run(
            [terraform_bin, "init", "-backend=false", "-input=false"],
            cwd=work_dir,
            capture_output=True,
            text=True,
            check=False,
        )

        # Handle Windows local proxy TLS store limitations by running the same
        # real terraform init + validate inside WSL when available.
        if (
            init_proc.returncode != 0
            and "x509:" in init_proc.stderr
            and _wsl_available()
        ):
            wsl_src = _to_wsl_path(src_dir)
            script = (
                "set -e\n"
                "TMPDIR=$(mktemp -d)\n"
                'trap "rm -rf $TMPDIR" EXIT\n'
                f'cp -r "{wsl_src}" "$TMPDIR/stack"\n'
                'rm -rf "$TMPDIR/stack/.terraform"\n'
                'cd "$TMPDIR/stack"\n'
                "terraform init -backend=false -input=false >/dev/null\n"
                "terraform validate\n"
            )
            wsl_proc = _run_wsl_bash(script)
            stdout = wsl_proc.stdout.decode("utf-8", errors="replace")
            stderr = wsl_proc.stderr.decode("utf-8", errors="replace")
            assert wsl_proc.returncode == 0, (
                f"WSL terraform validate failed for {stack_name}:\n{stdout}\n{stderr}"
            )
            return

        assert init_proc.returncode == 0, (
            f"terraform init failed for {stack_name}:\n{init_proc.stdout}\n{init_proc.stderr}"
        )
        val_proc = subprocess.run(
            [terraform_bin, "validate"],
            cwd=work_dir,
            capture_output=True,
            text=True,
            check=False,
        )
        assert val_proc.returncode == 0, (
            f"terraform validate failed for {stack_name}:\n{val_proc.stdout}\n{val_proc.stderr}"
        )


def test_gcp_lockfile_multi_os_checksums() -> None:
    """infra/gcp/.terraform.lock.hcl must pin multi-OS checksums for all 3 providers."""
    lockfile = GCP_DIR / ".terraform.lock.hcl"
    assert lockfile.is_file(), "Missing infra/gcp/.terraform.lock.hcl"
    content = lockfile.read_text(encoding="utf-8")

    expected_providers = [
        'provider "registry.terraform.io/hashicorp/google"',
        'provider "registry.terraform.io/hashicorp/google-beta"',
        'provider "registry.terraform.io/hashicorp/random"',
    ]
    blocks = content.split('provider "')[1:]
    assert len(blocks) >= 3, "Expected at least 3 locked providers in .terraform.lock.hcl"

    for prov in expected_providers:
        assert prov in content, f"Missing provider block: {prov}"

    for block in blocks:
        h1_hashes = re.findall(r'"h1:[^"]+"', block)
        zh_hashes = re.findall(r'"zh:[0-9a-f]{64}"', block)
        assert len(h1_hashes) >= 5, (
            f"Expected >= 5 platform h1 checksums (linux/windows/darwin), got {len(h1_hashes)}"
        )
        assert len(zh_hashes) >= 5, (
            f"Expected >= 5 platform zh checksums, got {len(zh_hashes)}"
        )


def test_havpn_4_tunnel_toggle_and_bfd_timers() -> None:
    """Verify baseline 2-tunnel HA VPN, 4-tunnel full-mesh toggle, and BFD 300ms x 3."""
    gcp_hcl = _read_stack_hcl(GCP_DIR)
    assert 'variable "enable_4_tunnel_full_mesh"' in gcp_hcl
    assert "169.254.61.1/30" in gcp_hcl
    assert "169.254.62.1/30" in gcp_hcl
    assert "169.254.63.1/30" in gcp_hcl
    assert "169.254.64.1/30" in gcp_hcl
    assert "var.enable_4_tunnel_full_mesh ? 1 : 0" in gcp_hcl
    assert "min_receive_interval        = 300" in gcp_hcl
    assert "min_transmit_interval       = 300" in gcp_hcl
    assert "multiplier                  = 3" in gcp_hcl
    assert 'session_initialization_mode = "ACTIVE"' in gcp_hcl


def test_global_lb_health_probe_3x5s_and_finops_budgets() -> None:
    """Verify 3x5s Global LB probes, $10/$25/$50 FinOps budgets, and 30d BigQuery TTL."""
    gcp_hcl = _read_stack_hcl(GCP_DIR)

    # Tightened 3 x 5s = 15s detection probes for < 30s failover RTO
    assert "check_interval_sec  = 5" in gcp_hcl
    assert "timeout_sec         = 5" in gcp_hcl
    assert "unhealthy_threshold = 3" in gcp_hcl

    # FinOps $10 / $25 / $50 thresholds (20%, 50%, 100% of $50 sandbox cap)
    assert "threshold_percent = 0.20" in gcp_hcl
    assert "threshold_percent = 0.50" in gcp_hcl
    assert "threshold_percent = 1.00" in gcp_hcl
    assert "default     = 50" in gcp_hcl

    # 30-day BigQuery hard TTL (2,592,000,000 ms)
    assert "default_table_expiration_ms     = 2592000000" in gcp_hcl
    assert "expiration_ms = 2592000000" in gcp_hcl


def test_single_cloud_gcp_and_zero_public_db_allowlists() -> None:
    """Verify strictly single-cloud GCP + sovereign on-prem and zero 0.0.0.0/0 DB allowlists."""
    all_hcl = "\n".join(
        [
            _read_stack_hcl(GCP_DIR),
            _read_stack_hcl(ECOSYSTEM_DIR),
            _read_stack_hcl(ONPREM_DIR),
        ]
    )

    forbidden_cloud_patterns = [
        r"\baws_[a-z0-9_]+\b",
        r"\bazurerm_[a-z0-9_]+\b",
        r"\boci_[a-z0-9_]+\b",
        r"\bcloudflare_[a-z0-9_]+\b",
        r"\balicloud_[a-z0-9_]+\b",
        r"(?i)\blocalstack\b",
        r"(?i)\bprivatelink\b",
    ]
    for pattern in forbidden_cloud_patterns:
        match = re.search(pattern, all_hcl)
        assert match is None, f"Forbidden multi-cloud or emulator construct found: {match.group(0)}"

    # Ecosystem DB stacks must never contain 0.0.0.0/0 public allowlists
    eco_hcl = _read_stack_hcl(ECOSYSTEM_DIR)
    assert "0.0.0.0/0" not in eco_hcl, "Public 0.0.0.0/0 allowlist detected in infra/ecosystem/"
    assert re.search(r"public_ip_access_lists\s*=\s*\[\]", eco_hcl)
    assert re.search(r"public_ip_allowlists\s*=\s*\[\]", eco_hcl)

    # GCP PSC forwarding rules must use allow_psc_global_access and private /24 VIPs
    gcp_hcl = _read_stack_hcl(GCP_DIR)
    assert "allow_psc_global_access = true" in gcp_hcl
    assert "10.70.240.10" in gcp_hcl
    assert "10.71.240.10" in gcp_hcl
    assert "10.70.240.20" in gcp_hcl
    assert "10.71.240.20" in gcp_hcl


def test_no_leftover_dot_terraform_directories() -> None:
    """Repository must not retain temporary .terraform/ provider cache directories."""
    leftovers = [p for p in INFRA_DIR.rglob(".terraform") if p.is_dir()]
    assert leftovers == [], f"Found leftover .terraform directories: {leftovers}"


def test_tflint_and_checkov_security_gates() -> None:
    """Run TFLint and Checkov against infra/gcp when available natively or via WSL."""
    native_tflint = shutil.which("tflint")
    native_checkov = shutil.which("checkov")

    if native_tflint and native_checkov:
        tf_proc = subprocess.run(
            [native_tflint, "--format", "compact"],
            cwd=GCP_DIR,
            capture_output=True,
            text=True,
            check=False,
        )
        assert tf_proc.returncode == 0, f"tflint failed:\n{tf_proc.stdout}\n{tf_proc.stderr}"

        ck_proc = subprocess.run(
            [native_checkov, "-d", str(GCP_DIR), "--framework", "terraform", "--compact", "--quiet"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert ck_proc.returncode == 0, f"checkov failed:\n{ck_proc.stdout}\n{ck_proc.stderr}"
        return

    if _wsl_available():
        wsl_gcp = _to_wsl_path(GCP_DIR)
        script = (
            "set -e\n"
            f'cd "{wsl_gcp}"\n'
            "if command -v tflint >/dev/null 2>&1; then tflint --format compact; fi\n"
            'if command -v checkov >/dev/null 2>&1; then checkov -d . --framework terraform --compact --quiet; fi\n'
        )
        proc = _run_wsl_bash(script)
        stdout = proc.stdout.decode("utf-8", errors="replace")
        stderr = proc.stderr.decode("utf-8", errors="replace")
        assert proc.returncode == 0, f"WSL tflint/checkov failed:\n{stdout}\n{stderr}"
