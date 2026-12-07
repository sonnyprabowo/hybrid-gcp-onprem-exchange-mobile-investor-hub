"""Tests for the on-premises market-data concentrator and 24-hour Redpanda buffer."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
CONCENTRATOR_PATH = REPO_ROOT / "local-companion" / "onprem-feed-sim" / "concentrator.py"
DOCKERFILE_PATH = REPO_ROOT / "local-companion" / "onprem-feed-sim" / "Dockerfile"

SPEC = importlib.util.spec_from_file_location("onprem_concentrator", CONCENTRATOR_PATH)
assert SPEC is not None and SPEC.loader is not None
concentrator = importlib.util.module_from_spec(SPEC)
sys.modules["onprem_concentrator"] = concentrator
SPEC.loader.exec_module(concentrator)


@pytest.mark.parametrize(
    "artifact_path",
    [CONCENTRATOR_PATH, DOCKERFILE_PATH, Path(__file__).resolve()],
)
def test_file_encoding_utf8_no_bom_and_lf(artifact_path: Path) -> None:
    """All concentrator artifacts use UTF-8 without BOM and LF endings."""
    raw = artifact_path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert b"\r\n" not in raw


def test_dockerfile_non_root_and_stdlib_healthcheck() -> None:
    """Dockerfile runs as UID 10001 with zero curl/wget and a stdlib healthcheck."""
    text = DOCKERFILE_PATH.read_text(encoding="utf-8")
    lower = text.lower()
    assert "from python:3.12-slim" in lower
    assert "10001" in text
    assert "user 10001" in lower
    assert "curl" not in lower
    assert "wget" not in lower
    assert "healthcheck" in lower
    assert "--healthcheck" in text


def test_monotonic_seq_id_and_l1_l2_fields() -> None:
    """Ingested ACME, NOVA, HELIOS ticks carry monotonic seq_id and L1/L2 structure."""
    conc = concentrator.OnPremMarketConcentrator(seed=7)
    base_ts = concentrator.BASE_EPOCH_UTC.timestamp()
    seen_tickers: set[str] = set()
    seq_ids: list[int] = []

    for idx in range(12):
        tick = conc.generate_tick(base_ts + idx * 0.1)
        seen_tickers.add(tick["ticker"])
        assert tick["exchange"] == "ARCHIPELAGO-EX"
        assert tick["source_subnet"] == "10.140.10.0/24"
        assert {"last_bp", "bid_bp", "ask_bp", "vol_delta"} <= set(tick["l1"].keys())
        assert len(tick["l2"]["bids"]) == 5
        assert len(tick["l2"]["asks"]) == 5
        entry = conc.ingest_tick(tick)
        seq_ids.append(entry.seq_id)

    assert seen_tickers == {"ACME", "NOVA", "HELIOS"}
    assert seq_ids == list(range(1, 13))
    assert conc.verify_monotonic_delivery()

    duplicate_tick = conc.generate_tick(base_ts + 2.0)
    duplicate_tick["seq_id"] = 12
    with pytest.raises(ValueError, match="non-monotonic"):
        conc.ingest_tick(duplicate_tick)


def test_framed_codec_compression_and_integrity_checks() -> None:
    """Framed codec compresses ticks, reports ratio metrics, and rejects corruption."""
    codec = concentrator.FramedCodec(codec="zlib", level=3)
    conc = concentrator.OnPremMarketConcentrator(seed=11)
    tick = conc.generate_tick(concentrator.BASE_EPOCH_UTC.timestamp())

    frame, metrics = codec.encode_json(tick)
    assert metrics.raw_bytes > metrics.compressed_bytes
    assert metrics.compression_ratio > 1.0
    assert metrics.savings_pct > 0.0

    decoded = json.loads(codec.decode(frame).decode("utf-8"))
    assert decoded == tick

    corrupted = bytearray(frame)
    corrupted[-1] ^= 0xFF
    with pytest.raises(Exception):
        codec.decode(bytes(corrupted))

    oversized = b"x" * (concentrator.MAX_FRAME_BYTES + 1)
    with pytest.raises(ValueError, match="exceeds"):
        codec.encode(oversized)


def test_24h_wan_disconnect_zero_drops_and_fast_monotonic_drain() -> None:
    """Simulated 24h dual-tunnel HA VPN disconnect drops 0 ticks and drains in < 5s."""
    conc = concentrator.OnPremMarketConcentrator(seed=99)
    base_ts = concentrator.BASE_EPOCH_UTC.timestamp()

    assert conc.vpn.bfd_detection_ms == 900

    for i in range(100):
        conc.ingest_tick(conc.generate_tick(base_ts + i * 0.05))

    active_tunnel = conc.trigger_single_tunnel_failover()
    assert active_tunnel == "tunnel-1-secondary"
    for i in range(100, 200):
        conc.ingest_tick(conc.generate_tick(base_ts + i * 0.05))

    conc.trigger_brownout()
    assert not conc.vpn.link_up

    outage_start = base_ts + 200 * 0.05
    buffered_count = 4800
    step_s = float(concentrator.RETENTION_24H_SECONDS) / float(buffered_count - 1)
    for i in range(buffered_count):
        ts = outage_start + i * step_s
        if i == buffered_count - 1:
            ts = outage_start + concentrator.RETENTION_24H_SECONDS
        conc.ingest_tick(conc.generate_tick(ts))

    assert len(conc.ring_buffer) == buffered_count
    assert conc.ring_buffer.evicted_expired_count == 0

    drained = conc.recover_and_drain()
    assert len(drained) == buffered_count
    assert [d["seq_id"] for d in drained] == list(range(201, 201 + buffered_count))
    assert conc.verify_monotonic_delivery()
    assert conc.stats.drain_elapsed_s < 5.0
    assert len(conc.ring_buffer) == 0


def test_ring_buffer_retention_expiry_past_24h() -> None:
    """Frames older than 86,400s are expired once retention window elapses."""
    buf = concentrator.RetentionRingBuffer(retention_seconds=86400, max_frames=1000)
    codec = concentrator.FramedCodec()
    t0 = 1_700_000_000.0

    for seq_id, offset_s in ((1, 0.0), (2, 43200.0), (3, 86400.0)):
        payload = {"seq_id": seq_id, "ticker": "ACME"}
        frame, metrics = codec.encode_json(payload)
        buf.append(
            concentrator.BufferedFrame(
                seq_id=seq_id,
                ticker="ACME",
                event_ts_s=t0 + offset_s,
                raw_bytes=metrics.raw_bytes,
                compressed_bytes=metrics.compressed_bytes,
                frame=frame,
            )
        )

    assert len(buf) == 3
    assert buf.evicted_expired_count == 0

    frame4, m4 = codec.encode_json({"seq_id": 4, "ticker": "ACME"})
    evicted = buf.append(
        concentrator.BufferedFrame(
            seq_id=4,
            ticker="ACME",
            event_ts_s=t0 + 86401.0,
            raw_bytes=m4.raw_bytes,
            compressed_bytes=m4.compressed_bytes,
            frame=frame4,
        )
    )
    assert evicted == 1
    assert buf.evicted_expired_count == 1
    assert buf.peek_range() == (2, 4)

    more_evicted = buf.evict_expired(t0 + 130000.0)
    assert more_evicted == 1
    assert buf.peek_range() == (3, 4)


def test_cli_json_and_healthcheck() -> None:
    """CLI emits valid JSON metrics for 24h disconnect and passes healthcheck."""
    hc = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(CONCENTRATOR_PATH), "--healthcheck", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert hc.returncode == 0
    assert json.loads(hc.stdout)["status"] == "healthy"

    proc = subprocess.run(
        [
            sys.executable,
            "-B",
            "-X",
            "utf8",
            str(CONCENTRATOR_PATH),
            "--ticks",
            "600",
            "--disconnect-seconds",
            "86400",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    payload = json.loads(proc.stdout)
    assert payload["status"] == "PASS"
    assert payload["exchange"] == "ARCHIPELAGO-EX"
    assert payload["bfd_detection_ms"] == 900
    assert payload["retention_seconds"] == 86400
    assert payload["dropped_frames"] == 0
    assert payload["monotonic_verified"] is True
    assert payload["drain_elapsed_s"] < 5.0
    assert payload["compression_ratio"] > 1.0
