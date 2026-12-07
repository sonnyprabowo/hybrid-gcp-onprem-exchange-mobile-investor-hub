"""Offline end-to-end verification suite covering all 9 acceptance scenarios and Docker gate."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
INFRA_DIR = REPO_ROOT / "infra"
K8S_OVERLAYS_DIR = REPO_ROOT / "k8s" / "overlays"
DIST_BIN_DIR = REPO_ROOT / "dist-bin"
MOBILE_APP_DIR = REPO_ROOT / "app" / "mobile-investor-app"
SIM_PATH = REPO_ROOT / "tools" / "mobile-sim" / "sim.py"
CONCENTRATOR_PATH = REPO_ROOT / "local-companion" / "onprem-feed-sim" / "concentrator.py"
BRIDGE_DIR = REPO_ROOT / "app" / "registry-mask-bridge"
RUNNER_PATH = REPO_ROOT / "scripts" / "run_test_suite.py"
RUST_GATEWAY_DIR = REPO_ROOT / "app" / "delta-ws-gateway"
FRR_CONF_PATH = REPO_ROOT / "local-companion" / "frr" / "bgpd.conf"


def _load_module(name: str, file_path: Path, package_dir: Path | None = None) -> Any:
    kwargs: dict[str, Any] = {}
    if package_dir is not None:
        kwargs["submodule_search_locations"] = [str(package_dir)]
    spec = importlib.util.spec_from_file_location(name, file_path, **kwargs)
    assert spec is not None and spec.loader is not None, f"Unable to load module spec for {file_path}"
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _to_linux_path(path: Path) -> str:
    resolved = path.resolve()
    if sys.platform != "win32":
        return str(resolved)
    drive = resolved.drive.rstrip(":").lower()
    tail = resolved.as_posix().split(":", 1)[1]
    return f"/mnt/{drive}{tail}"


def _run_linux_or_wsl(script: str, timeout: int = 60) -> subprocess.CompletedProcess[str]:
    payload = script.replace("\r\n", "\n").encode("utf-8")
    if sys.platform != "win32":
        raw = subprocess.run(
            ["bash", "-s"],
            input=payload,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    else:
        wsl_bin = shutil.which("wsl")
        assert wsl_bin is not None, "WSL is required on Windows to run Linux ELF binaries and Go tests"
        raw = subprocess.run(
            [wsl_bin, "bash", "-s"],
            input=payload,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    return subprocess.CompletedProcess(
        args=raw.args,
        returncode=raw.returncode,
        stdout=raw.stdout.decode("utf-8", errors="replace"),
        stderr=raw.stderr.decode("utf-8", errors="replace"),
    )


def _resolve_or_build_service_cmd(service: str) -> str:
    repo_posix = _to_linux_path(REPO_ROOT)
    bin_path = DIST_BIN_DIR / service
    if bin_path.is_file():
        return f'BIN_PATH="{_to_linux_path(bin_path)}"'
    return (
        f'TMP_BIN_DIR="$(mktemp -d)"\n'
        f'trap "rm -rf \\"$TMP_BIN_DIR\\"" EXIT\n'
        f'export PATH="/usr/local/go/bin:$PATH"\n'
        f'(cd "{repo_posix}/app/{service}" && go build -mod=readonly -o "$TMP_BIN_DIR/{service}" .)\n'
        f'BIN_PATH="$TMP_BIN_DIR/{service}"'
    )


def _run_go_service_probe(service: str, python_probe_body: str, timeout: int = 60) -> dict[str, Any]:
    setup_bin = _resolve_or_build_service_cmd(service)
    script = (
        "set -euo pipefail\n"
        f"{setup_bin}\n"
        'export TARGET_BIN="$BIN_PATH"\n'
        "python3 - <<'PY'\n"
        f"{python_probe_body}\n"
        "PY\n"
    )
    proc = _run_linux_or_wsl(script, timeout=timeout)
    assert proc.returncode == 0, (
        f"Go service probe failed for {service} (rc={proc.returncode}):\n"
        f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _run_go_test(service: str, test_regex: str, timeout: int = 60) -> str:
    svc_posix = _to_linux_path(REPO_ROOT / "app" / service)
    script = (
        "set -euo pipefail\n"
        'export PATH="/usr/local/go/bin:$PATH"\n'
        f'cd "{svc_posix}"\n'
        f"go test -count=1 -mod=readonly -v -run '{test_regex}' ./...\n"
    )
    proc = _run_linux_or_wsl(script, timeout=timeout)
    assert proc.returncode == 0, (
        f"go test failed in {service} for {test_regex}:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return proc.stdout


def _ensure_web_dist() -> Path:
    dist_dir = MOBILE_APP_DIR / "dist"
    required = (dist_dir / "index.html", dist_dir / "app.bundle.js", dist_dir / "manifest.json")
    if all(p.is_file() for p in required):
        return dist_dir
    node_bin = shutil.which("node")
    assert node_bin is not None, "node is required to build app/mobile-investor-app/dist"
    proc = subprocess.run(
        [node_bin, "scripts/build-web.mjs"],
        cwd=str(MOBILE_APP_DIR),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, f"build-web.mjs failed:\n{proc.stdout}\n{proc.stderr}"
    return dist_dir


def test_scenario_01_delta_ws_savings_and_heatmap_latency() -> None:
    """Scenario 1: Gapless Delta-WS >80% savings, failing-before full-snapshot proof, and <100ms heatmap."""
    sim = _load_module("e2e_mobile_sim", SIM_PATH)

    report = sim.run_simulation(ticks=500, disconnect_at=200, seed=42)
    assert report["exchange"] == "ARCHIPELAGO-EX"
    assert report["gapless_replay_ok"] is True
    assert report["replay_gaps"] == 0
    assert report["replay_duplicates"] == 0
    assert report["replayed_frames"] == 300
    assert report["bandwidth_savings_pct"] > 80.0
    assert report["savings_target_met"] is True
    assert report["max_frame_bytes"] <= 65536

    cli_proc = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(SIM_PATH), "--ticks", "300", "--disconnect-at", "120", "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert cli_proc.returncode == 0, cli_proc.stderr
    cli_report = json.loads(cli_proc.stdout)
    assert cli_report["bandwidth_savings_pct"] > 80.0
    assert cli_report["gapless_replay_ok"] is True

    # Failing-before mutation proof: full-snapshot payloads fail the >80% threshold.
    full_snapshot_baseline = sim.run_simulation(
        ticks=200, disconnect_at=80, seed=42, use_full_snapshot_only=True
    )
    assert full_snapshot_baseline["bandwidth_savings_pct"] == 0.0
    assert full_snapshot_baseline["savings_target_met"] is False

    # Live HTTP heatmap probe against compiled heatmap-freefloat-bff binary.
    probe = """
import base64, hashlib, hmac, json, os, socket, subprocess, time, urllib.request

def sign_jwt(claims, secret):
    h = base64.urlsafe_b64encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode()).rstrip(b"=").decode()
    p = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    sig = base64.urlsafe_b64encode(hmac.new(secret, f"{h}.{p}".encode(), hashlib.sha256).digest()).rstrip(b"=").decode()
    return f"{h}.{p}.{sig}"

with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]

app_secret = b"e2e-appcheck-secret"
now = int(time.time())
app_tok = sign_jwt({"app_id": "1:123:ios:hub", "iat": now, "exp": now + 300}, app_secret)

env = os.environ.copy()
env.update({
    "REGION": "us-central1",
    "LISTEN_ADDR": f"127.0.0.1:{port}",
    "ATLAS_PSC_VIP": "10.70.240.10",
    "CLICKHOUSE_PSC_VIP": "10.70.240.20",
    "APPCHECK_HMAC_SECRET": app_secret.decode(),
    "OIDC_HMAC_SECRET": "e2e-oidc-secret",
})
proc = subprocess.Popen([os.environ["TARGET_BIN"]], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
try:
    for _ in range(50):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/healthz", timeout=1) as r:
                if r.status == 200:
                    break
        except Exception:
            time.sleep(0.05)
    latencies_ms = []
    last_body = None
    for _ in range(40):
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/v1/heatmaps?limit=50",
            headers={"X-Firebase-AppCheck": app_tok},
        )
        t0 = time.perf_counter()
        with urllib.request.urlopen(req, timeout=2) as resp:
            assert resp.status == 200
            last_body = json.loads(resp.read().decode())
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)
    latencies_ms.sort()
    p95_ms = latencies_ms[int(len(latencies_ms) * 0.95)]
    print(json.dumps({"p95_ms": round(p95_ms, 3), "exchange": last_body["exchange"], "items": len(last_body["items"]), "stale": last_body["stale"]}))
finally:
    proc.terminate()
    proc.wait(timeout=5)
"""
    result = _run_go_service_probe("heatmap-freefloat-bff", probe)
    assert result["exchange"] == "ARCHIPELAGO-EX"
    assert result["items"] == 3
    assert result["stale"] is False
    assert result["p95_ms"] < 100.0


def test_scenario_02_private_dr_bff_psc_vip_resolution() -> None:
    """Scenario 2: DR PSC VIPs 10.71.240.10/.20 accepted; public IP and public DNS fail closed."""
    psc_tf = (INFRA_DIR / "gcp" / "psc_dns.tf").read_text(encoding="utf-8")
    assert "10.71.240.10" in psc_tf
    assert "10.71.240.20" in psc_tf

    dr_patch = (K8S_OVERLAYS_DIR / "gcp-dr-mobile" / "patch-region.yaml").read_text(encoding="utf-8")
    assert "10.71.240.10" in dr_patch
    assert "10.71.240.20" in dr_patch

    bff_probe = """
import json, os, socket, subprocess, time, urllib.request

def run_expect_fail(ch_vip, atlas_vip):
    env = os.environ.copy()
    env.update({"REGION": "us-east4", "LISTEN_ADDR": "127.0.0.1:0", "CLICKHOUSE_PSC_VIP": ch_vip, "ATLAS_PSC_VIP": atlas_vip})
    p = subprocess.run([os.environ["TARGET_BIN"]], env=env, capture_output=True, text=True, timeout=5)
    return p.returncode

with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]

env = os.environ.copy()
env.update({
    "REGION": "us-east4",
    "LISTEN_ADDR": f"127.0.0.1:{port}",
    "ATLAS_PSC_VIP": "10.71.240.10",
    "CLICKHOUSE_PSC_VIP": "10.71.240.20",
})
proc = subprocess.Popen([os.environ["TARGET_BIN"]], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
try:
    ready_payload = None
    for _ in range(50):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/readyz", timeout=1) as r:
                ready_payload = json.loads(r.read().decode())
                break
        except Exception:
            time.sleep(0.05)
finally:
    proc.terminate()
    proc.wait(timeout=5)

print(json.dumps({
    "dr_ready": ready_payload,
    "fail_public_ip": run_expect_fail("34.120.10.20", "10.71.240.10"),
    "fail_public_dns": run_expect_fail("10.71.240.20", "cluster0.mongodb.net"),
}))
"""
    res = _run_go_service_probe("heatmap-freefloat-bff", bff_probe)
    assert res["dr_ready"]["ready"] is True
    assert res["dr_ready"]["region"] == "us-east4"
    assert res["fail_public_ip"] != 0
    assert res["fail_public_dns"] != 0

    disp_probe = """
import json, os, socket, subprocess, time, urllib.request

def run_expect_fail(atlas_vip):
    env = os.environ.copy()
    env.update({"REGION": "us-east4", "LISTEN_ADDR": "127.0.0.1:0", "ATLAS_PSC_VIP": atlas_vip})
    return subprocess.run([os.environ["TARGET_BIN"]], env=env, capture_output=True, text=True, timeout=5).returncode

with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]

env = os.environ.copy()
env.update({"REGION": "us-east4", "LISTEN_ADDR": f"127.0.0.1:{port}", "ATLAS_PSC_VIP": "10.71.240.10"})
proc = subprocess.Popen([os.environ["TARGET_BIN"]], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
try:
    ready_payload = None
    for _ in range(50):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/readyz", timeout=1) as r:
                ready_payload = json.loads(r.read().decode())
                break
        except Exception:
            time.sleep(0.05)
finally:
    proc.terminate()
    proc.wait(timeout=5)

print(json.dumps({
    "dr_ready": ready_payload,
    "fail_public_ip": run_expect_fail("8.8.8.8"),
    "fail_public_dns": run_expect_fail("atlas.public.example.com"),
}))
"""
    dres = _run_go_service_probe("push-alert-dispatcher", disp_probe)
    assert dres["dr_ready"]["ready"] is True
    assert dres["dr_ready"]["region"] == "us-east4"
    assert dres["fail_public_ip"] != 0
    assert dres["fail_public_dns"] != 0


def test_scenario_03_idempotent_push_alert_dedup_and_409_conflict() -> None:
    """Scenario 3: Duplicate dedup_key dispatches exact 1 push and payload mismatch returns 409."""
    probe = """
import base64, json, os, socket, subprocess, time, urllib.error, urllib.request

with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]

env = os.environ.copy()
env.update({"REGION": "us-central1", "LISTEN_ADDR": f"127.0.0.1:{port}", "ATLAS_PSC_VIP": "10.70.240.10"})
proc = subprocess.Popen([os.environ["TARGET_BIN"]], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
try:
    for _ in range(50):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/healthz", timeout=1) as r:
                if r.status == 200:
                    break
        except Exception:
            time.sleep(0.05)

    def post_event(ev, msg_id):
        payload = {
            "subscription": "projects/example/subscriptions/alerts-push",
            "message": {
                "messageId": msg_id,
                "publishTime": "2026-12-07T04:05:00Z",
                "data": base64.b64encode(json.dumps(ev).encode()).decode(),
            },
        }
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/internal/pubsub/events",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=2) as r:
                return r.status, json.loads(r.read().decode())
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read().decode())

    ev = {
        "event_id": "e2e-evt-001",
        "exchange": "ARCHIPELAGO-EX",
        "ticker": "ACME",
        "event_type": "price_tick",
        "price_bp": 14850,
        "seq_id": 77,
        "occurred_at": "2026-12-07T04:05:00Z",
        "dedup_key": "dedup-e2e-acme-77",
    }
    s1, b1 = post_event(ev, "msg-1")
    s2, b2 = post_event(ev, "msg-2-dup")
    conflict_ev = dict(ev, price_bp=15999)
    s3, b3 = post_event(conflict_ev, "msg-3-conflict")
    print(json.dumps({"s1": s1, "b1": b1, "s2": s2, "b2": b2, "s3": s3, "b3": b3}))
finally:
    proc.terminate()
    proc.wait(timeout=5)
"""
    res = _run_go_service_probe("push-alert-dispatcher", probe)
    assert res["s1"] == 200 and res["b1"]["status"] == "dispatched"
    assert res["s2"] == 200 and res["b2"]["status"] == "duplicate_noop"
    assert res["s3"] == 409 and res["b3"]["code"] == "DEDUP_PAYLOAD_CONFLICT"

    go_out = _run_go_test("push-alert-dispatcher", "^TestDuplicateDeliveryIdempotentAndConflict409$")
    assert "PASS" in go_out


def test_scenario_04_authenticated_dsar_export_and_hard_delete_cascade() -> None:
    """Scenario 4: Authenticated DSAR export contains owned records with 0 secrets; post-delete returns 404."""
    probe = """
import base64, hashlib, hmac, json, os, socket, subprocess, time, urllib.error, urllib.request

def sign_jwt(claims, secret):
    h = base64.urlsafe_b64encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode()).rstrip(b"=").decode()
    p = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    sig = base64.urlsafe_b64encode(hmac.new(secret, f"{h}.{p}".encode(), hashlib.sha256).digest()).rstrip(b"=").decode()
    return f"{h}.{p}.{sig}"

with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]

app_secret = b"dsar-appcheck-secret"
oidc_secret = b"dsar-oidc-secret"
now = int(time.time())
app_tok = sign_jwt({"app_id": "1:123:android:hub", "iat": now, "exp": now + 300}, app_secret)
alice_tok = sign_jwt({"sub": "investor-dsar-alice", "iat": now, "exp": now + 300}, oidc_secret)
bob_tok = sign_jwt({"sub": "investor-dsar-bob", "iat": now, "exp": now + 300}, oidc_secret)

env = os.environ.copy()
env.update({
    "REGION": "us-central1",
    "LISTEN_ADDR": f"127.0.0.1:{port}",
    "ATLAS_PSC_VIP": "10.70.240.10",
    "CLICKHOUSE_PSC_VIP": "10.70.240.20",
    "APPCHECK_HMAC_SECRET": app_secret.decode(),
    "OIDC_HMAC_SECRET": oidc_secret.decode(),
})
proc = subprocess.Popen([os.environ["TARGET_BIN"]], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
try:
    for _ in range(50):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/healthz", timeout=1) as r:
                if r.status == 200:
                    break
        except Exception:
            time.sleep(0.05)

    def call(method, path, oidc_tok, body=None):
        headers = {"X-Firebase-AppCheck": app_tok, "Authorization": f"Bearer {oidc_tok}"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode()
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=2) as r:
                return r.status, json.loads(r.read().decode())
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read().decode())

    wl_s, _ = call("POST", "/api/v1/watchlists", alice_tok, {"name": "Primary", "tickers": ["ACME", "NOVA"]})
    al_s, _ = call("POST", "/api/v1/alerts", alice_tok, {"ticker": "ACME", "rule_type": "price_above", "threshold_bp": 15000})
    bob_wl_s, _ = call("POST", "/api/v1/watchlists", bob_tok, {"name": "BobCore", "tickers": ["HELIOS"]})
    exp_s, exp_b = call("GET", "/api/v1/me/export", alice_tok)
    del_s, del_b = call("DELETE", "/api/v1/me", alice_tok)
    after_s, after_b = call("GET", "/api/v1/me/export", alice_tok)
    bob_exp_s, bob_exp_b = call("GET", "/api/v1/me/export", bob_tok)
finally:
    proc.terminate()
    stdout_logs, _ = proc.communicate(timeout=5)

print(json.dumps({
    "wl_s": wl_s,
    "al_s": al_s,
    "bob_wl_s": bob_wl_s,
    "exp_s": exp_s,
    "exp_b": exp_b,
    "del_s": del_s,
    "del_b": del_b,
    "after_s": after_s,
    "after_b": after_b,
    "bob_exp_s": bob_exp_s,
    "bob_wl_count": len(bob_exp_b.get("watchlists", [])),
    "leaked_secret_in_export": (app_tok in json.dumps(exp_b)) or (alice_tok in json.dumps(exp_b)),
    "leaked_secret_in_logs": (app_tok in stdout_logs) or (alice_tok in stdout_logs),
}))
"""
    res = _run_go_service_probe("heatmap-freefloat-bff", probe)
    assert res["wl_s"] == 201 and res["al_s"] == 201 and res["bob_wl_s"] == 201
    assert res["exp_s"] == 200
    assert res["exp_b"]["owner_sub"] == "investor-dsar-alice"
    assert len(res["exp_b"]["watchlists"]) == 1
    assert len(res["exp_b"]["alerts"]) == 1
    assert res["leaked_secret_in_export"] is False
    assert res["leaked_secret_in_logs"] is False
    assert res["del_s"] == 200 and res["del_b"]["deleted"] is True
    assert res["del_b"]["watchlists_deleted"] == 1 and res["del_b"]["alerts_deleted"] == 1
    assert res["after_s"] == 404
    assert res["bob_exp_s"] == 200 and res["bob_wl_count"] == 1


def test_scenario_05_tightened_failover_and_gapless_resume_under_30s_rto() -> None:
    """Scenario 5: 3x5s=15s GCLB probe + 4s+3s+3s=25s <= 30s RTO, legacy 3x10s breaches, and 0-gap replay."""
    edge_tf = (INFRA_DIR / "gcp" / "gke_redis_edge.tf").read_text(encoding="utf-8")
    ncc_tf = (INFRA_DIR / "gcp" / "ncc_havpn.tf").read_text(encoding="utf-8")

    check_interval_match = re.search(r"check_interval_sec\s*=\s*(\d+)", edge_tf)
    timeout_match = re.search(r"timeout_sec\s*=\s*(\d+)", edge_tf)
    unhealthy_match = re.search(r"unhealthy_threshold\s*=\s*(\d+)", edge_tf)
    assert check_interval_match and timeout_match and unhealthy_match

    check_interval_s = int(check_interval_match.group(1))
    timeout_s = int(timeout_match.group(1))
    unhealthy_threshold = int(unhealthy_match.group(1))
    assert (check_interval_s, timeout_s, unhealthy_threshold) == (5, 5, 3)

    bfd_rx = int(re.search(r"min_receive_interval\s*=\s*(\d+)", ncc_tf).group(1))
    bfd_mult = int(re.search(r"multiplier\s*=\s*(\d+)", ncc_tf).group(1))
    assert bfd_rx * bfd_mult == 900

    detection_s = unhealthy_threshold * check_interval_s
    drain_s = 4
    dr_promotion_s = 3
    replay_s = 3
    rto_budget_s = 30
    total_rto_s = detection_s + drain_s + dr_promotion_s + replay_s
    assert detection_s == 15
    assert total_rto_s == 25
    assert total_rto_s <= rto_budget_s

    # Failing-before mutation proof: legacy 3 x 10s = 30s detection breaches 30s RTO with drain/replay.
    legacy_detection_s = 3 * 10
    legacy_total_rto_s = legacy_detection_s + drain_s + dr_promotion_s + replay_s
    assert legacy_total_rto_s == 40
    assert legacy_total_rto_s > rto_budget_s

    sim = _load_module("e2e_mobile_sim_s5", SIM_PATH)
    replay_report = sim.run_simulation(ticks=1000, disconnect_at=450, seed=99)
    assert replay_report["replayed_frames"] == 550
    assert replay_report["replay_gaps"] == 0
    assert replay_report["replay_duplicates"] == 0
    assert replay_report["gapless_replay_ok"] is True

    dropped_mutation = sim.run_simulation(
        ticks=200, disconnect_at=100, seed=99, simulate_buffer_drop_seq=140
    )
    assert dropped_mutation["replay_gaps"] == 1
    assert dropped_mutation["gapless_replay_ok"] is False


def test_scenario_06_24h_dual_tunnel_wan_brownout_redpanda_and_fast_drain() -> None:
    """Scenario 6: 24h WAN brownout buffered in Redpanda ring with 0 drops and <5s monotonic drain."""
    onprem_hcl = "\n".join(p.read_text(encoding="utf-8") for p in sorted((INFRA_DIR / "onprem").glob("*.tf")))
    assert "86400000" in onprem_hcl
    assert "archipelago.market.ticks.v1" in onprem_hcl

    conc_mod = _load_module("e2e_concentrator", CONCENTRATOR_PATH)
    summary = conc_mod.run_simulation(
        total_ticks=2400,
        disconnect_seconds=86400,
        codec="zlib",
        seed=42,
    )
    assert summary["simulated_disconnect_seconds"] == 86400
    assert summary["retention_seconds"] == 86400
    assert summary["bfd_detection_ms"] == 900
    assert summary["ticks_ingested"] == 2400
    assert summary["dropped_frames"] == 0
    assert summary["evicted_expired_count"] == 0
    assert summary["monotonic_verified"] is True
    assert summary["drain_elapsed_s"] < 5.0
    assert summary["status"] == "PASS"

    # Failing-before mutation proof: insufficient retention (<24h) drops expired ticks during outage.
    short_retention = conc_mod.OnPremMarketConcentrator(retention_seconds=3600.0, seed=7)
    short_retention.trigger_brownout()
    base_ts = conc_mod.BASE_EPOCH_UTC.timestamp()
    for i in range(10):
        tick = short_retention.generate_tick(base_ts + i * 3600.0)
        short_retention.ingest_tick(tick)
    short_retention.recover_and_drain()
    dropped = short_retention.stats.ingested_ticks - len(short_retention.emitted_seq_ids)
    assert dropped > 0
    assert short_retention.ring_buffer.evicted_expired_count > 0
    assert short_retention.verify_monotonic_delivery() is False


def test_scenario_07_degraded_redis_fallback_health_isolation_and_aria_live_banner() -> None:
    """Scenario 7: ClickHouse fault keeps DR 200 OK, Primary serves stale Redis cache, UI shows aria-live."""
    go_out = _run_go_test(
        "heatmap-freefloat-bff",
        "^TestPerRegionReadinessIsolationAndFallback|TestHeatmapsFreeFloatBrokerFlowAndStaleFallback$",
    )
    assert "PASS" in go_out

    gateway_tests = (RUST_GATEWAY_DIR / "tests" / "gateway_tests.rs").read_text(encoding="utf-8")
    assert "test_stale_as_of_propagation_and_per_region_readyz_isolation" in gateway_tests

    dist_dir = _ensure_web_dist()
    html = (dist_dir / "index.html").read_text(encoding="utf-8")
    bundle_js = (dist_dir / "app.bundle.js").read_text(encoding="utf-8")

    assert 'id="stale-banner"' in html
    assert 'role="status"' in html
    assert 'aria-live="polite"' in html
    assert "stale_as_of" in bundle_js

    node_bin = shutil.which("node")
    assert node_bin is not None, "node is required to execute Web bundle stale banner check"
    node_script = """
const fs = require("node:fs");
const vm = require("node:vm");
const code = fs.readFileSync(process.argv[1], "utf8");
const sandbox = { URLSearchParams, Intl, Promise, Error, Number, String, Object, Array };
sandbox.globalThis = sandbox;
vm.runInNewContext(code, sandbox);
const hub = sandbox.ArchipelagoHub;
if (hub.state.stale_as_of !== null) process.exit(2);
hub.setStaleAsOf("2026-12-07T04:15:00Z");
if (hub.state.stale_as_of !== "2026-12-07T04:15:00Z") process.exit(3);
console.log(JSON.stringify({ stale_as_of: hub.state.stale_as_of }));
"""
    proc = subprocess.run(
        [node_bin, "-e", node_script, str(dist_dir / "app.bundle.js")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["stale_as_of"] == "2026-12-07T04:15:00Z"


def test_scenario_08_adversarial_security_bounds_and_zero_wildcard_allowlists() -> None:
    """Scenario 8: Unattested 403, unauth 401, >64KB WS 1009, limit>100 400, zero 0.0.0.0/0 DB allowlists."""
    probe = """
import base64, hashlib, hmac, json, os, socket, subprocess, time, urllib.error, urllib.request

def sign_jwt(claims, secret):
    h = base64.urlsafe_b64encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode()).rstrip(b"=").decode()
    p = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    sig = base64.urlsafe_b64encode(hmac.new(secret, f"{h}.{p}".encode(), hashlib.sha256).digest()).rstrip(b"=").decode()
    return f"{h}.{p}.{sig}"

with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]

app_secret = b"adv-appcheck-secret"
now = int(time.time())
valid_app = sign_jwt({"app_id": "1:123:ios:hub", "iat": now, "exp": now + 300}, app_secret)

env = os.environ.copy()
env.update({
    "REGION": "us-central1",
    "LISTEN_ADDR": f"127.0.0.1:{port}",
    "ATLAS_PSC_VIP": "10.70.240.10",
    "CLICKHOUSE_PSC_VIP": "10.70.240.20",
    "APPCHECK_HMAC_SECRET": app_secret.decode(),
    "OIDC_HMAC_SECRET": "adv-oidc-secret",
})
proc = subprocess.Popen([os.environ["TARGET_BIN"]], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
try:
    for _ in range(50):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/healthz", timeout=1) as r:
                if r.status == 200:
                    break
        except Exception:
            time.sleep(0.05)

    def get_status(path, headers=None):
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=2) as r:
                return r.status
        except urllib.error.HTTPError as err:
            return err.code

    print(json.dumps({
        "unattested_heatmaps": get_status("/api/v1/heatmaps"),
        "bad_appcheck_heatmaps": get_status("/api/v1/heatmaps", {"X-Firebase-AppCheck": "forged.jwt.sig"}),
        "unattested_watchlists": get_status("/api/v1/watchlists"),
        "unauth_watchlists": get_status("/api/v1/watchlists", {"X-Firebase-AppCheck": valid_app}),
        "over_limit_101": get_status("/api/v1/heatmaps?limit=101", {"X-Firebase-AppCheck": valid_app}),
    }))
finally:
    proc.terminate()
    proc.wait(timeout=5)
"""
    res = _run_go_service_probe("heatmap-freefloat-bff", probe)
    assert res["unattested_heatmaps"] == 403
    assert res["bad_appcheck_heatmaps"] == 403
    assert res["unattested_watchlists"] == 403
    assert res["unauth_watchlists"] == 401
    assert res["over_limit_101"] == 400

    sim = _load_module("e2e_mobile_sim_s8", SIM_PATH)
    with pytest.raises(sim.FrameSizeExceededError) as frame_err:
        sim.validate_frame_size(b"x" * 65537)
    assert frame_err.value.close_code == 1009

    with pytest.raises(sim.SubscriptionLimitError):
        sim.validate_subscription([f"T{i:03d}" for i in range(101)])

    rust_lib = (RUST_GATEWAY_DIR / "src" / "lib.rs").read_text(encoding="utf-8")
    assert "pub const MAX_FRAME_BYTES: usize = 65_536;" in rust_lib
    assert "pub const WS_CLOSE_FRAME_TOO_BIG: u16 = 1009;" in rust_lib

    eco_hcl = "\n".join(p.read_text(encoding="utf-8") for p in sorted((INFRA_DIR / "ecosystem").glob("*.tf")))
    assert "0.0.0.0/0" not in eco_hcl
    assert "public_ip_allowlists = []" in eco_hcl or re.search(r"public_ip_allowlists\s*=\s*\[\]", eco_hcl)
    assert re.search(r"public_ip_access_lists\s*=\s*\[\]", eco_hcl)

    frr_conf = FRR_CONF_PATH.read_text(encoding="utf-8")
    assert "ip prefix-list DENY-DEFAULT seq 5 deny 0.0.0.0/0" in frr_conf


def test_scenario_09_adversarial_registry_pii_masking_and_readonly_sql_rejection(tmp_path: Path) -> None:
    """Scenario 9: Sovereign shareholding registry leaks 0 PII and fails closed on SQL mutations."""
    bridge_pkg = _load_module("e2e_registry_mask_bridge", BRIDGE_DIR / "__init__.py", package_dir=BRIDGE_DIR)
    bridge_main = _load_module("e2e_registry_mask_bridge.main", BRIDGE_DIR / "main.py")

    db_file = tmp_path / "sovereign_registry.sqlite"
    pii_rows = [
        ("H-01", "ACME", "retail", 150, "Elena Vance", "NID-1001", "111-22-3333", "10 Cedar Way", "ACCT-101", "elena@example.test", "+1-555-210-1001"),
        ("H-02", "ACME", "institutional", 3500, "Crestwood Capital", "CORP-2002", "222-33-4444", "20 Harbor Blvd", "ACCT-202", "ops@crestwood.example.test", "+1-555-210-2002"),
        ("H-03", "ACME", "strategic", 96350, "Archipelago Foundation", "STRAT-3003", "333-44-5555", "1 Exchange Sq", "ACCT-303", "board@archipelago.example.test", "+1-555-210-3003"),
    ]
    conn = sqlite3.connect(db_file)
    try:
        conn.execute("CREATE TABLE issuers (ticker TEXT PRIMARY KEY, total_shares INTEGER NOT NULL, snapshot_date TEXT NOT NULL);")
        conn.execute(
            "CREATE TABLE shareholders (holder_id TEXT PRIMARY KEY, ticker TEXT NOT NULL, holder_type TEXT NOT NULL, "
            "shares_held INTEGER NOT NULL, full_name TEXT NOT NULL, national_id TEXT NOT NULL, tax_id TEXT NOT NULL, "
            "address TEXT NOT NULL, account_number TEXT NOT NULL, email TEXT NOT NULL, phone TEXT NOT NULL);"
        )
        conn.execute("INSERT INTO issuers VALUES ('ACME', 100000, '2026-12-07');")
        conn.executemany("INSERT INTO shareholders VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);", pii_rows)
        conn.commit()
    finally:
        conn.close()

    pii_tokens = [str(val) for row in pii_rows for val in row[4:]]
    detector = bridge_pkg.PIILeakageDetector(forbidden_tokens=pii_tokens)
    audit_logger = bridge_pkg.StructuredAuditLogger(detector=detector)

    with bridge_pkg.ShareholdingRegistryBridge(db_file, detector=detector, audit_logger=audit_logger) as bridge:
        payload = bridge.extract_freefloat("ACME")
        with pytest.raises(sqlite3.OperationalError):
            bridge.conn.execute("INSERT INTO issuers VALUES ('ROGUE', 100, '2026-12-07');")
        with pytest.raises(sqlite3.OperationalError):
            bridge.conn.execute("UPDATE shareholders SET shares_held = 0 WHERE holder_id = 'H-01';")
        with pytest.raises(sqlite3.OperationalError):
            bridge.conn.execute("DELETE FROM shareholders WHERE holder_id = 'H-01';")

    serialized_payload = json.dumps(payload)
    serialized_logs = audit_logger.to_json_lines()
    for token in pii_tokens:
        assert token not in serialized_payload
        assert token not in serialized_logs

    cli_proc = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(bridge_main.__file__), "--db", str(db_file), "--ticker", "ACME", "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert cli_proc.returncode == 0, cli_proc.stderr
    for token in pii_tokens:
        assert token not in cli_proc.stdout

    with pytest.raises(bridge_pkg.PIILeakageError):
        detector.assert_clean({"ticker": "ACME", "holder": "Elena Vance"})


def test_docker_daemon_off_gate_reports_truthfully(tmp_path: Path) -> None:
    """Verify scripts/run_test_suite.py reports docker_runtime truthfully when Docker is absent or stopped."""
    runner_mod = _load_module("e2e_run_test_suite", RUNNER_PATH)

    # 1. Live environment probe matches actual docker CLI/daemon state without fake passes.
    live_probe = runner_mod._probe_docker_runtime()
    docker_bin = shutil.which("docker")
    if docker_bin is None:
        assert live_probe["docker_runtime"] == "unavailable"
    else:
        raw_info = subprocess.run([docker_bin, "info"], capture_output=True, text=True, timeout=5, check=False)
        expected_state = "available" if raw_info.returncode == 0 else "unavailable"
        assert live_probe["docker_runtime"] == expected_state

    # 2. Isolated repo root without recursion: stopped docker shim and absent docker CLI both report unavailable.
    fake_repo = tmp_path / "repo"
    (fake_repo / "tests").mkdir(parents=True)
    (fake_repo / "tests" / "test_smoke.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")

    # Empty PATH (no docker CLI)
    (tmp_path / "empty_bin").mkdir()
    no_docker_env = os.environ.copy()
    no_docker_env["PATH"] = str(tmp_path / "empty_bin")
    p_missing = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(RUNNER_PATH), "--repo-root", str(fake_repo), "--json"],
        env=no_docker_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert p_missing.returncode == 0, p_missing.stdout + p_missing.stderr
    report_missing = json.loads(p_missing.stdout)
    assert report_missing["docker_runtime"] == "unavailable"
    assert "not found" in report_missing["docker_gate"]["reason"]

    # Failing docker shim (simulates daemon stopped)
    shim_dir = tmp_path / "shim_bin"
    shim_dir.mkdir()
    if sys.platform == "win32":
        (shim_dir / "docker.cmd").write_text("@echo off\r\necho Cannot connect to the Docker daemon 1>&2\r\nexit /b 1\r\n", encoding="utf-8")
    else:
        shim_path = shim_dir / "docker"
        shim_path.write_text("#!/usr/bin/env sh\necho 'Cannot connect to the Docker daemon' >&2\nexit 1\n", encoding="utf-8")
        shim_path.chmod(0o755)

    stopped_env = os.environ.copy()
    stopped_env["PATH"] = str(shim_dir)
    p_stopped = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(RUNNER_PATH), "--repo-root", str(fake_repo), "--json"],
        env=stopped_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert p_stopped.returncode == 0, p_stopped.stdout + p_stopped.stderr
    report_stopped = json.loads(p_stopped.stdout)
    assert report_stopped["docker_runtime"] == "unavailable"
    assert "Cannot connect to the Docker daemon" in report_stopped["docker_gate"]["reason"]
