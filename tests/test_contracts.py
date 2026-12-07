"""Contract validation and mobile simulator tests for ARCHIPELAGO-EX Mobile Investor Hub."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
OPENAPI_PATH = REPO_ROOT / "contracts" / "openapi-v1.yaml"
PROTO_PATH = REPO_ROOT / "contracts" / "delta-ws-v1.proto"
SIM_PATH = REPO_ROOT / "tools" / "mobile-sim" / "sim.py"

SPEC = importlib.util.spec_from_file_location("mobile_sim", SIM_PATH)
assert SPEC is not None and SPEC.loader is not None
mobile_sim = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mobile_sim)


def _load_openapi() -> dict[str, Any]:
    raw = OPENAPI_PATH.read_text(encoding="utf-8")
    doc = yaml.safe_load(raw)
    assert isinstance(doc, dict)
    return doc


def _resolve_json_pointer(doc: dict[str, Any], ref: str) -> Any:
    assert ref.startswith("#/"), f"expected local JSON pointer, got {ref!r}"
    cur: Any = doc
    for part in ref[2:].split("/"):
        key = part.replace("~1", "/").replace("~0", "~")
        assert isinstance(cur, dict) and key in cur, f"unresolved $ref {ref!r} at {key!r}"
        cur = cur[key]
    return cur


def _collect_refs(node: Any) -> list[str]:
    refs: list[str] = []
    if isinstance(node, dict):
        if "$ref" in node and isinstance(node["$ref"], str):
            refs.append(node["$ref"])
        for val in node.values():
            refs.extend(_collect_refs(val))
    elif isinstance(node, list):
        for item in node:
            refs.extend(_collect_refs(item))
    return refs


def _parse_proto_messages(proto_text: str) -> dict[str, list[tuple[str, str, int]]]:
    """Parse proto3 message blocks and validate field declarations and tag numbers."""
    messages: dict[str, list[tuple[str, str, int]]] = {}
    msg_pattern = re.compile(r"message\s+([A-Za-z_][A-Za-z0-9_]*)\s*\{(.*?)\n\}", re.DOTALL)
    field_pattern = re.compile(
        r"^\s*(?:repeated\s+)?([A-Za-z0-9_.]+)\s+([a-z][a-z0-9_]*)\s*=\s*(\d+)\s*;\s*$"
    )
    oneof_pattern = re.compile(r"oneof\s+[a-z][a-z0-9_]*\s*\{(.*?)\}", re.DOTALL)

    for match in msg_pattern.finditer(proto_text):
        msg_name = match.group(1)
        body = match.group(2)
        seen_tags: set[int] = set()
        fields: list[tuple[str, str, int]] = []

        # Collect fields inside any nested oneof blocks as well.
        flat_lines: list[str] = []
        cleaned_body = body
        for oneof_match in oneof_pattern.finditer(body):
            flat_lines.extend(oneof_match.group(1).splitlines())
        cleaned_body = oneof_pattern.sub("", cleaned_body)
        flat_lines.extend(cleaned_body.splitlines())

        for raw_line in flat_lines:
            line = raw_line.split("//", 1)[0].strip()
            if not line:
                continue
            f_match = field_pattern.match(line)
            assert f_match is not None, f"invalid proto3 field line in {msg_name}: {line!r}"
            ftype, fname, ftag = f_match.group(1), f_match.group(2), int(f_match.group(3))
            assert ftag >= 1, f"invalid non-positive tag {ftag} in {msg_name}.{fname}"
            assert not (19000 <= ftag <= 19999), f"reserved protobuf tag {ftag} in {msg_name}"
            assert ftag not in seen_tags, f"duplicate tag {ftag} in {msg_name}"
            seen_tags.add(ftag)
            fields.append((ftype, fname, ftag))
        messages[msg_name] = fields
    return messages


@pytest.mark.parametrize(
    "artifact_path",
    [OPENAPI_PATH, PROTO_PATH, SIM_PATH, Path(__file__).resolve()],
)
def test_file_encoding_utf8_no_bom_and_lf(artifact_path: Path) -> None:
    """All contract, simulator, and test files use UTF-8 without BOM and LF endings."""
    raw = artifact_path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), f"UTF-8 BOM detected in {artifact_path.name}"
    assert b"\r\n" not in raw, f"CRLF line endings detected in {artifact_path.name}"


def test_openapi_version_and_refs_valid() -> None:
    """OpenAPI document declares 3.1.0 and every internal $ref resolves."""
    doc = _load_openapi()
    assert doc["openapi"] == "3.1.0"
    assert doc["info"]["title"]
    assert doc["info"]["version"]
    server_urls = {srv["url"] for srv in doc["servers"]}
    assert "https://mobile.example.com" in server_urls
    assert "https://mobile.example.internal" in server_urls
    for ref in _collect_refs(doc):
        _resolve_json_pointer(doc, ref)


def test_openapi_security_schemes_and_auth_matrix() -> None:
    """Security schemes define X-Firebase-AppCheck and BearerOIDC and apply them per route."""
    doc = _load_openapi()
    schemes = doc["components"]["securitySchemes"]
    assert schemes["FirebaseAppCheck"]["type"] == "apiKey"
    assert schemes["FirebaseAppCheck"]["in"] == "header"
    assert schemes["FirebaseAppCheck"]["name"] == "X-Firebase-AppCheck"
    assert schemes["BearerOIDC"]["type"] == "http"
    assert schemes["BearerOIDC"]["scheme"] == "bearer"

    paths = doc["paths"]
    assert paths["/api/v1/healthz"]["get"]["security"] == []
    assert paths["/api/v1/readyz"]["get"]["security"] == []

    for public_attested in (
        "/api/v1/heatmaps",
        "/api/v1/freefloat/{ticker}",
        "/api/v1/broker-flow/{ticker}",
    ):
        assert paths[public_attested]["get"]["security"] == [{"FirebaseAppCheck": []}]

    for protected_path, methods in (
        ("/api/v1/watchlists", ("get", "post", "put", "delete")),
        ("/api/v1/alerts", ("get", "post", "put", "delete")),
        ("/api/v1/me/export", ("get",)),
        ("/api/v1/me", ("delete",)),
    ):
        for method in methods:
            sec = paths[protected_path][method]["security"]
            assert sec == [{"FirebaseAppCheck": [], "BearerOIDC": []}], (
                f"{method.upper()} {protected_path} must require both AppCheck and BearerOIDC"
            )


def test_openapi_required_routes_bounds_and_occ() -> None:
    """Required routes enforce limit <= 100, ticker regex, <= 50 tickers, OCC, and stale metadata."""
    doc = _load_openapi()
    paths = doc["paths"]
    schemas = doc["components"]["schemas"]

    # Heatmaps bounds and stale markers
    heatmaps_get = paths["/api/v1/heatmaps"]["get"]
    param_map = {p["name"]: p for p in heatmaps_get["parameters"]}
    assert "sector" in param_map
    assert param_map["limit"]["schema"]["maximum"] == 100
    hm_props = schemas["HeatmapResponse"]["properties"]
    assert "stale" in hm_props
    assert "stale_as_of" in hm_props
    assert "null" in hm_props["stale_as_of"]["type"]

    # Ticker regex on freefloat and broker-flow
    ticker_param = doc["components"]["parameters"]["TickerPath"]
    assert ticker_param["schema"]["pattern"] == "^[A-Z0-9]{1,8}$"
    assert schemas["TickerSymbol"]["pattern"] == "^[A-Z0-9]{1,8}$"

    # Watchlists <= 50 tickers and OCC version + 409 conflict
    assert schemas["Watchlist"]["properties"]["tickers"]["maxItems"] == 50
    assert schemas["WatchlistCreateRequest"]["properties"]["tickers"]["maxItems"] == 50
    assert schemas["WatchlistUpdateRequest"]["properties"]["tickers"]["maxItems"] == 50
    assert "version" in schemas["WatchlistUpdateRequest"]["required"]
    assert "409" in paths["/api/v1/watchlists"]["put"]["responses"]
    assert "409" in paths["/api/v1/watchlists"]["delete"]["responses"]

    # Alerts OCC version + 409 conflict
    assert "version" in schemas["AlertRuleUpdateRequest"]["required"]
    assert "409" in paths["/api/v1/alerts"]["put"]["responses"]
    assert "409" in paths["/api/v1/alerts"]["delete"]["responses"]

    # DSAR export and hard-delete cascade
    assert "watchlists" in schemas["DsarExportResponse"]["required"]
    assert "alerts" in schemas["DsarExportResponse"]["required"]
    assert "watchlists_deleted" in schemas["DsarDeleteResponse"]["required"]
    assert "alerts_deleted" in schemas["DsarDeleteResponse"]["required"]
    assert "push_tokens_deleted" in schemas["DsarDeleteResponse"]["required"]


def test_openapi_forbids_trading_custody_and_payment_routes() -> None:
    """No order entry, trade execution, custody, or payment endpoints may exist."""
    doc = _load_openapi()
    forbidden_fragments = ("/orders", "/trades/execute", "/trades", "/custody", "/payments")
    for path_key in doc["paths"]:
        lower_path = path_key.lower()
        for fragment in forbidden_fragments:
            assert fragment not in lower_path, f"forbidden route fragment {fragment} in {path_key}"


def test_proto3_schema_syntax_and_required_fields() -> None:
    """Delta-WS proto3 contract defines valid messages, field numbers, and invariants."""
    proto_text = PROTO_PATH.read_text(encoding="utf-8")
    assert 'syntax = "proto3";' in proto_text
    assert re.search(r"^package\s+[a-z][a-z0-9_.]*;\s*$", proto_text, re.MULTILINE)
    assert proto_text.count("{") == proto_text.count("}")
    assert "ARCHIPELAGO-EX" in proto_text

    messages = _parse_proto_messages(proto_text)
    assert {"DeltaPayload", "DeltaEnvelope", "SubscribeRequest", "ResumeFromSeqRequest", "Heartbeat"} <= set(
        messages
    )

    payload_fields = {name: ftype for ftype, name, _ in messages["DeltaPayload"]}
    assert payload_fields == {
        "last_bp": "int64",
        "bid_bp": "int64",
        "ask_bp": "int64",
        "vol_delta": "int64",
    }

    envelope_fields = {name: ftype for ftype, name, _ in messages["DeltaEnvelope"]}
    assert envelope_fields == {
        "schema_version": "string",
        "seq_id": "uint64",
        "exchange": "string",
        "ticker": "string",
        "delta": "DeltaPayload",
        "stale_as_of": "string",
        "resume_from_seq": "uint64",
        "ts_utc": "string",
    }

    sub_fields = {name for _, name, _ in messages["SubscribeRequest"]}
    assert {"schema_version", "tickers", "resume_from_seq"} <= sub_fields

    resume_fields = {name for _, name, _ in messages["ResumeFromSeqRequest"]}
    assert {"schema_version", "resume_from_seq"} <= resume_fields

    hb_fields = {name for _, name, _ in messages["Heartbeat"]}
    assert {"schema_version", "latest_seq_id", "ts_utc", "stale", "stale_as_of"} <= hb_fields


def test_mobile_sim_deterministic_replay_and_savings() -> None:
    """Simulator runs deterministically with >80% delta savings and 0 replay gaps."""
    run_a = mobile_sim.run_simulation(ticks=500, disconnect_at=200, seed=42)
    run_b = mobile_sim.run_simulation(ticks=500, disconnect_at=200, seed=42)
    assert run_a == run_b
    assert run_a["exchange"] == "ARCHIPELAGO-EX"
    assert run_a["tickers"] == ["ACME", "NOVA", "HELIOS"]
    assert run_a["pre_disconnect_frames"] == 200
    assert run_a["replayed_frames"] == 300
    assert run_a["expected_replayed_frames"] == 300
    assert run_a["replay_gaps"] == 0
    assert run_a["replay_duplicates"] == 0
    assert run_a["gapless_replay_ok"] is True
    assert run_a["bandwidth_savings_pct"] > 80.0
    assert run_a["savings_target_met"] is True
    assert run_a["max_frame_bytes"] <= 65536


def test_mobile_sim_boundary_disconnect_zero_and_end() -> None:
    """Disconnect at seq 0 replays all frames; disconnect at final tick replays 0 frames."""
    from_zero = mobile_sim.run_simulation(ticks=50, disconnect_at=0, seed=7)
    assert from_zero["pre_disconnect_frames"] == 0
    assert from_zero["replayed_frames"] == 50
    assert from_zero["gapless_replay_ok"] is True

    at_end = mobile_sim.run_simulation(ticks=50, disconnect_at=50, seed=7)
    assert at_end["pre_disconnect_frames"] == 50
    assert at_end["replayed_frames"] == 0
    assert at_end["gapless_replay_ok"] is True


def test_mobile_sim_frame_size_and_subscription_bounds() -> None:
    """Frame size >64 KB raises close code 1009; >100 tickers raises SubscriptionLimitError."""
    assert mobile_sim.validate_frame_size(b"x" * 65536) == 65536
    with pytest.raises(mobile_sim.FrameSizeExceededError) as frame_exc:
        mobile_sim.validate_frame_size(b"x" * 65537)
    assert frame_exc.value.close_code == 1009

    tickers_100 = [f"T{i:03d}" for i in range(100)]
    assert len(mobile_sim.validate_subscription(tickers_100)) == 100

    tickers_101 = [f"T{i:03d}" for i in range(101)]
    with pytest.raises(mobile_sim.SubscriptionLimitError):
        mobile_sim.validate_subscription(tickers_101)


def test_mobile_sim_stale_as_of_propagation() -> None:
    """Stale timestamp propagates cleanly on degraded ticks and stays null prior."""
    ticks = mobile_sim.generate_synthetic_ticks(num_ticks=10, seed=9, stale_from_seq=6)
    assert all(t["stale_as_of"] is None for t in ticks[:5])
    assert all(isinstance(t["stale_as_of"], str) and t["stale_as_of"].endswith("Z") for t in ticks[5:])


def test_adversarial_invalid_tickers_rejected() -> None:
    """Lowercase, overlong, empty, and SQL-like ticker inputs fail validation."""
    for bad_ticker in ("", "acme", "TOOLONG99", "ACME;DROP", "AC-ME"):
        with pytest.raises(ValueError):
            mobile_sim.validate_ticker(bad_ticker)


def test_failing_before_mutation_delta_savings_and_replay_gaps() -> None:
    """Known-bad baseline mutations fail the >80% delta savings and gapless replay gates."""
    no_delta = mobile_sim.run_simulation(
        ticks=100, disconnect_at=40, seed=42, use_full_snapshot_only=True
    )
    assert no_delta["bandwidth_savings_pct"] == 0.0
    assert no_delta["savings_target_met"] is False

    dropped_seq = mobile_sim.run_simulation(
        ticks=100, disconnect_at=40, seed=42, simulate_buffer_drop_seq=55
    )
    assert dropped_seq["replay_gaps"] == 1
    assert dropped_seq["gapless_replay_ok"] is False


def test_mobile_sim_cli_json_invocation() -> None:
    """Simulator CLI runs cleanly with --ticks 500 --disconnect-at 200 --json."""
    proc = subprocess.run(
        [
            sys.executable,
            "-B",
            "-X",
            "utf8",
            str(SIM_PATH),
            "--ticks",
            "500",
            "--disconnect-at",
            "200",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["total_ticks"] == 500
    assert payload["disconnect_at"] == 200
    assert payload["replay_gaps"] == 0
    assert payload["gapless_replay_ok"] is True
    assert payload["bandwidth_savings_pct"] > 80.0
    assert payload["savings_target_met"] is True
