"""Unified offline verification runner across Python, Go, Rust, Node/Expo, and Docker gate."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from typing import Any

sys.dont_write_bytecode = True

DEFAULT_REPO_ROOT = Path(__file__).resolve().parent.parent


def _to_wsl_path(path: Path) -> str:
    resolved = path.resolve()
    drive = resolved.drive.rstrip(":").lower()
    tail = resolved.as_posix().split(":", 1)[1]
    return f"/mnt/{drive}{tail}"


def _probe_docker_runtime() -> dict[str, Any]:
    docker_bin = shutil.which("docker")
    if not docker_bin:
        return {
            "docker_runtime": "unavailable",
            "reason": "docker CLI not found on PATH",
        }
    try:
        proc = subprocess.run(
            [docker_bin, "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "docker_runtime": "unavailable",
            "reason": f"docker daemon probe failed: {exc}",
        }
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "daemon unreachable").strip().splitlines()[0]
        return {
            "docker_runtime": "unavailable",
            "reason": detail,
        }
    return {
        "docker_runtime": "available",
        "server_version": proc.stdout.strip(),
    }


def _run_pytest(repo_root: Path, skip_parity: bool) -> dict[str, Any]:
    tests_dir = repo_root / "tests"
    if not tests_dir.is_dir():
        return {"status": "no_targets", "exit_code": 0, "detail": "tests/ directory missing"}

    cmd = [sys.executable, "-B", "-X", "utf8", "-m", "pytest", "tests/", "-v"]
    if skip_parity:
        cmd.extend(["--ignore", str(tests_dir / "test_lifecycle_parity.py")])

    proc = subprocess.run(
        cmd,
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return {
        "status": "passed" if proc.returncode == 0 else "failed",
        "exit_code": proc.returncode,
        "summary_line": (proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""),
        "stderr": proc.stderr.strip(),
    }


def _find_files(repo_root: Path, filename: str) -> list[Path]:
    matches: list[Path] = []
    for path in sorted(repo_root.rglob(filename)):
        if any(part in {"node_modules", ".git", ".terraform", "target"} for part in path.parts):
            continue
        matches.append(path.parent)
    return matches


def _run_go_checks(repo_root: Path) -> dict[str, Any]:
    go_dirs = _find_files(repo_root, "go.mod")
    if not go_dirs:
        return {"status": "no_targets", "modules": [], "exit_code": 0}

    native_go = shutil.which("go")
    wsl_bin = shutil.which("wsl") if sys.platform == "win32" else None
    wsl_go = False
    if not native_go and wsl_bin:
        probe = subprocess.run(
            [wsl_bin, "bash", "-c", "test -x /usr/local/go/bin/go || command -v go >/dev/null 2>&1"],
            capture_output=True,
            check=False,
        )
        wsl_go = probe.returncode == 0

    if not native_go and not wsl_go:
        return {
            "status": "toolchain_unavailable",
            "modules": [d.relative_to(repo_root).as_posix() for d in go_dirs],
            "exit_code": 0,
        }

    results: list[dict[str, Any]] = []
    overall_exit = 0
    for mod_dir in go_dirs:
        rel = mod_dir.relative_to(repo_root).as_posix()
        if native_go:
            vet_proc = subprocess.run(
                [native_go, "vet", "./..."],
                cwd=str(mod_dir),
                capture_output=True,
                text=True,
                check=False,
            )
            test_proc = subprocess.run(
                [native_go, "test", "./..."],
                cwd=str(mod_dir),
                capture_output=True,
                text=True,
                check=False,
            )
            rc = 0 if (vet_proc.returncode == 0 and test_proc.returncode == 0) else 1
        else:
            wsl_mod = _to_wsl_path(mod_dir)
            cmd_str = (
                f'set -e; export PATH="/usr/local/go/bin:$PATH"; cd "{wsl_mod}"; '
                "go vet ./...; go test ./..."
            )
            wsl_proc = subprocess.run(
                [wsl_bin or "wsl", "bash", "-c", cmd_str],
                capture_output=True,
                text=True,
                check=False,
            )
            rc = wsl_proc.returncode
        if rc != 0:
            overall_exit = 1
        results.append({"module": rel, "status": "passed" if rc == 0 else "failed", "exit_code": rc})

    return {
        "status": "passed" if overall_exit == 0 else "failed",
        "modules": results,
        "exit_code": overall_exit,
    }


def _run_cargo_checks(repo_root: Path) -> dict[str, Any]:
    crate_dirs = _find_files(repo_root, "Cargo.toml")
    if not crate_dirs:
        return {"status": "no_targets", "crates": [], "exit_code": 0}

    cargo_bin = shutil.which("cargo")
    if not cargo_bin:
        return {
            "status": "toolchain_unavailable",
            "crates": [d.relative_to(repo_root).as_posix() for d in crate_dirs],
            "exit_code": 0,
        }

    results: list[dict[str, Any]] = []
    overall_exit = 0
    for crate_dir in crate_dirs:
        rel = crate_dir.relative_to(repo_root).as_posix()
        proc = subprocess.run(
            [cargo_bin, "test"],
            cwd=str(crate_dir),
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            overall_exit = 1
        results.append({"crate": rel, "status": "passed" if proc.returncode == 0 else "failed", "exit_code": proc.returncode})

    return {
        "status": "passed" if overall_exit == 0 else "failed",
        "crates": results,
        "exit_code": overall_exit,
    }


def _run_mobile_npm_test(repo_root: Path) -> dict[str, Any]:
    pkg_json = repo_root / "app" / "mobile-investor-app" / "package.json"
    if not pkg_json.is_file():
        return {"status": "no_targets", "exit_code": 0}

    npm_bin = shutil.which("npm")
    if not npm_bin:
        return {"status": "toolchain_unavailable", "exit_code": 0}

    node_modules = pkg_json.parent / "node_modules"
    if not node_modules.is_dir():
        return {"status": "dependencies_uninstalled", "exit_code": 0}

    proc = subprocess.run(
        [npm_bin, "test"],
        cwd=str(pkg_json.parent),
        capture_output=True,
        text=True,
        check=False,
    )
    return {
        "status": "passed" if proc.returncode == 0 else "failed",
        "exit_code": proc.returncode,
    }


def run_all(repo_root: Path, skip_parity: bool = False) -> dict[str, Any]:
    docker_gate = _probe_docker_runtime()
    pytest_res = _run_pytest(repo_root, skip_parity=skip_parity)
    go_res = _run_go_checks(repo_root)
    cargo_res = _run_cargo_checks(repo_root)
    mobile_res = _run_mobile_npm_test(repo_root)

    overall_exit = 0
    for sub in (pytest_res, go_res, cargo_res, mobile_res):
        if sub.get("exit_code", 0) != 0:
            overall_exit = 1

    return {
        "schema_version": "1.0",
        "runner": "scripts/run_test_suite.py",
        "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "platform": {"system": platform.system(), "python": platform.python_version()},
        "docker_runtime": docker_gate["docker_runtime"],
        "docker_gate": docker_gate,
        "pytest": pytest_res,
        "go": go_res,
        "cargo": cargo_res,
        "mobile_app": mobile_res,
        "exit_code": overall_exit,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Unified offline verification test runner.")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON report.")
    parser.add_argument(
        "--skip-parity",
        action="store_true",
        help="Skip test_lifecycle_parity.py when invoked from verify_local twins.",
    )
    parser.add_argument("--repo-root", default=None, help="Override repository root.")
    args = parser.parse_args(argv)

    repo_root = Path(args.repo_root).resolve() if args.repo_root else DEFAULT_REPO_ROOT
    skip_parity = args.skip_parity or (os.environ.get("VERIFY_LOCAL_ACTIVE") == "1")
    report = run_all(repo_root, skip_parity=skip_parity)

    if args.as_json:
        sys.stdout.write(json.dumps(report, indent=2) + "\n")
    else:
        sys.stdout.write(
            f"run_test_suite docker_runtime={report['docker_runtime']} "
            f"pytest={report['pytest']['status']} go={report['go']['status']} "
            f"cargo={report['cargo']['status']} mobile_app={report['mobile_app']['status']} "
            f"exit_code={report['exit_code']}\n"
        )
    return int(report["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
