"""Protocol, security, and static verification suite for the Rust delta-ws-gateway."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import re
import shutil
import subprocess
import tomllib

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
GATEWAY_DIR = REPO_ROOT / "app" / "delta-ws-gateway"
CARGO_TOML = GATEWAY_DIR / "Cargo.toml"
CARGO_LOCK = GATEWAY_DIR / "Cargo.lock"
LIB_RS = GATEWAY_DIR / "src" / "lib.rs"
MAIN_RS = GATEWAY_DIR / "src" / "main.rs"
GATEWAY_TESTS_RS = GATEWAY_DIR / "tests" / "gateway_tests.rs"
DOCKERFILE = GATEWAY_DIR / "Dockerfile"
PROTO_FILE = REPO_ROOT / "contracts" / "delta-ws-v1.proto"
SIM_FILE = REPO_ROOT / "tools" / "mobile-sim" / "sim.py"


def _load_sim_module():
    spec = importlib.util.spec_from_file_location("mobile_sim", SIM_FILE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_gateway_files_exist_utf8_lf() -> None:
    required_files = [
        CARGO_TOML,
        CARGO_LOCK,
        LIB_RS,
        MAIN_RS,
        GATEWAY_TESTS_RS,
        DOCKERFILE,
    ]
    for path in required_files:
        assert path.is_file(), f"missing required gateway file: {path}"
        raw = path.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf"), f"UTF-8 BOM found in {path}"
        assert b"\r\n" not in raw, f"CRLF line endings found in {path}"
        raw.decode("utf-8")


def test_cargo_manifest_and_lockfile_are_valid() -> None:
    manifest = tomllib.loads(CARGO_TOML.read_text(encoding="utf-8"))
    pkg = manifest["package"]
    assert pkg["name"] == "delta-ws-gateway"
    assert pkg["version"] == "1.0.0"
    assert pkg["edition"] == "2021"

    deps = manifest["dependencies"]
    expected_deps = {
        "axum",
        "base64",
        "ed25519-dalek",
        "serde",
        "serde_json",
        "tokio",
        "tracing",
        "tracing-subscriber",
    }
    assert expected_deps.issubset(set(deps.keys()))

    lock = tomllib.loads(CARGO_LOCK.read_text(encoding="utf-8"))
    assert lock["version"] in (3, 4)
    lock_packages = {entry["name"]: entry for entry in lock["package"]}
    assert "delta-ws-gateway" in lock_packages
    assert lock_packages["delta-ws-gateway"]["version"] == "1.0.0"
    for dep in expected_deps:
        assert dep in lock_packages, f"Cargo.lock missing package entry for {dep}"


def test_real_ed25519_verification_without_stubs() -> None:
    lib_src = LIB_RS.read_text(encoding="utf-8")
    main_src = MAIN_RS.read_text(encoding="utf-8")

    assert "use ed25519_dalek::{" in lib_src
    assert "VerifyingKey" in lib_src
    assert "Signature" in lib_src
    assert ".verify_strict(" in lib_src
    assert "StatusCode::FORBIDDEN" in lib_src
    assert "x-firebase-appcheck" in lib_src
    assert "X-Firebase-AppCheck" in lib_src
    assert "VerifyingKey" in main_src

    # Ensure zero non-cryptographic placeholder byte-loop verification stubs exist.
    stub_patterns = [
        r"\.iter\(\)\.any\(\|&?\w+\|\s*\w+\s*!=\s*0\)",
        r"non_zero_check",
        r"fake_verify",
        r"skip_verify",
    ]
    for path in (LIB_RS, MAIN_RS, GATEWAY_TESTS_RS):
        text = path.read_text(encoding="utf-8")
        for pattern in stub_patterns:
            assert re.search(pattern, text) is None, f"disallowed stub pattern {pattern} in {path}"


def test_protocol_constants_routes_and_log_scrubbing() -> None:
    lib_src = LIB_RS.read_text(encoding="utf-8")

    required_tokens = [
        "pub const MAX_FRAME_BYTES: usize = 65_536;",
        "pub const WS_CLOSE_FRAME_TOO_BIG: u16 = 1009;",
        "pub const MAX_TICKERS_PER_SOCKET: usize = 100;",
        'pub const SCHEMA_VERSION: &str = "v1";',
        'pub const EXCHANGE_ID: &str = "ARCHIPELAGO-EX";',
        "pub const REDIS_TIMEOUT_MS: u64 = 2_000;",
        "pub struct SequenceRingBuffer",
        "pub enum ShedPolicy",
        "pub struct DeltaEnvelope",
        "pub struct DeltaPayload",
        "pub stale_as_of: Option<String>",
        "ResumeFromSeq",
        "/api/v1/healthz",
        "/api/v1/readyz",
        "/ws/v1/quotes",
        "pub fn scrub_headers",
        "pub fn scrub_log_line",
        "authorization",
    ]
    for token in required_tokens:
        assert token in lib_src, f"missing required gateway symbol/constant: {token}"


def test_rust_integration_test_coverage() -> None:
    tests_src = GATEWAY_TESTS_RS.read_text(encoding="utf-8")
    expected_tests = [
        "fn test_resume_from_seq_replay_is_gapless",
        "fn test_ring_buffer_bounded_capacity_and_shed_policy",
        "fn test_ed25519_app_check_verification_strict",
        "async fn test_ws_quotes_rejects_missing_or_invalid_app_check_with_403",
        "fn test_frame_size_bound_enforces_close_code_1009",
        "fn test_ticker_subscription_bounds",
        "async fn test_stale_as_of_propagation_and_per_region_readyz_isolation",
        "fn test_delta_egress_savings_exceeds_80_percent",
        "fn test_structured_log_scrubbing_redacts_secrets",
    ]
    for test_fn in expected_tests:
        assert test_fn in tests_src, f"missing Rust integration test: {test_fn}"


def test_dockerfile_multistage_nonroot_hardening() -> None:
    dockerfile = DOCKERFILE.read_text(encoding="utf-8")

    assert "FROM rust:1.83-slim-bookworm AS builder" in dockerfile
    assert "FROM gcr.io/distroless/cc-debian12:nonroot" in dockerfile
    assert "USER 65532:65532" in dockerfile
    assert "relocation-model=pie" in dockerfile
    assert "-Wl,-z,relro,-z,now" in dockerfile
    assert "_FORTIFY_SOURCE=2" in dockerfile
    assert "strip " in dockerfile
    assert "ENTRYPOINT [\"/app/delta-ws-gateway\"]" in dockerfile

    # Reject fabricated sequential or repeated sha256 image digests.
    for digest in re.findall(r"@sha256:([0-9a-fA-F]+)", dockerfile):
        assert len(set(digest.lower())) > 4, f"fabricated repeated digest detected: {digest}"
        assert "0123456789abcdef" not in digest.lower(), f"fabricated sequential digest: {digest}"


def test_wire_contract_field_parity_across_proto_rust_and_sim() -> None:
    proto_src = PROTO_FILE.read_text(encoding="utf-8")
    lib_src = LIB_RS.read_text(encoding="utf-8")
    sim = _load_sim_module()

    envelope_fields = [
        "schema_version",
        "seq_id",
        "exchange",
        "ticker",
        "delta",
        "stale_as_of",
        "resume_from_seq",
        "ts_utc",
    ]
    delta_fields = ["last_bp", "bid_bp", "ask_bp", "vol_delta"]

    for field in envelope_fields + delta_fields:
        assert field in proto_src, f"proto missing field {field}"
        assert f"pub {field}:" in lib_src, f"Rust struct missing field {field}"

    sample_tick = sim.generate_synthetic_ticks(num_ticks=1, seed=42)[0]
    sim_envelope = sim.build_delta_envelope(sample_tick, resume_from_seq=0)
    assert set(sim_envelope.keys()) == set(envelope_fields)
    assert set(sim_envelope["delta"].keys()) == set(delta_fields)


def test_cargo_or_wire_contract_conformance() -> None:
    """Run native `cargo test` when cargo is installed, otherwise verify wire conformance via mobile-sim."""
    cargo_bin = shutil.which("cargo")
    if cargo_bin is not None:
        proc = subprocess.run(
            [cargo_bin, "test", "--manifest-path", str(CARGO_TOML)],
            cwd=str(GATEWAY_DIR),
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"cargo test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        return

    sim = _load_sim_module()
    report = sim.run_simulation(ticks=500, disconnect_at=200, seed=42, stale_from_seq=450)
    assert report["exchange"] == "ARCHIPELAGO-EX"
    assert report["schema_version"] == "v1"
    assert report["replayed_frames"] == 300
    assert report["replay_gaps"] == 0
    assert report["replay_duplicates"] == 0
    assert report["gapless_replay_ok"] is True
    assert report["bandwidth_savings_pct"] > 80.0
    assert report["savings_target_met"] is True
    assert report["frame_limit_bytes"] == 65_536
    assert report["max_tickers_per_socket"] == 100
    assert report["close_code_on_oversize"] == 1009

    # Verify exact boundary enforcement matching Rust gateway constants.
    assert sim.validate_frame_bytes(b"a" * 65_536) == 65_536 if hasattr(sim, "validate_frame_bytes") else sim.validate_frame_size(b"a" * 65_536) == 65_536
    with pytest.raises(sim.FrameSizeExceededError) as frame_exc:
        sim.validate_frame_size(b"a" * 65_537)
    assert frame_exc.value.close_code == 1009

    valid_100 = [f"TKR{i:03d}" for i in range(1, 101)]
    assert len(sim.validate_subscription(valid_100)) == 100
    with pytest.raises(sim.SubscriptionLimitError):
        sim.validate_subscription(valid_100 + ["TKR101"])

    stale_ticks = sim.generate_synthetic_ticks(num_ticks=10, seed=7, stale_from_seq=8)
    assert stale_ticks[6]["stale_as_of"] is None
    assert stale_ticks[7]["stale_as_of"] is not None
    assert stale_ticks[9]["stale_as_of"] == stale_ticks[7]["stale_as_of"]
