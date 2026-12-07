"""On-premises market-data concentrator and 24-hour Redpanda-compatible ring buffer."""

from __future__ import annotations

import argparse
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import json
import random
import struct
import sys
import time
from typing import Any, Sequence
import zlib

try:
    from compression import zstd as _stdlib_zstd  # Python 3.14+ stdlib
except ImportError:
    _stdlib_zstd = None

EXCHANGE_NAME = "ARCHIPELAGO-EX"
SCHEMA_VERSION = "v1"
DEFAULT_TICKERS: tuple[str, ...] = ("ACME", "NOVA", "HELIOS")
ONPREM_CONCENTRATOR_CIDR = "10.140.10.0/24"
ONPREM_REDPANDA_CIDR = "10.140.20.0/24"
REDPANDA_TOPIC_TICKS = "archipelago.market.ticks.v1"

BFD_MIN_RECEIVE_MS = 300
BFD_MIN_TRANSMIT_MS = 300
BFD_DETECT_MULTIPLIER = 3
BFD_DETECTION_MS = BFD_MIN_RECEIVE_MS * BFD_DETECT_MULTIPLIER  # 900ms

RETENTION_24H_SECONDS = 86400
MAX_FRAME_BYTES = 65536
CODEC_MAGIC = b"ARCH"
CODEC_VERSION = 1
CODEC_ID_ZLIB = 1
CODEC_ID_ZSTD = 2
HEADER_STRUCT = struct.Struct(">4sBBII")

BASE_EPOCH_UTC = datetime(2026, 12, 7, 3, 0, 0, tzinfo=timezone.utc)


def _iso_utc(epoch_s: float) -> str:
    dt = datetime.fromtimestamp(epoch_s, tz=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


@dataclass(frozen=True)
class CodecMetrics:
    """Compression statistics for framed market-data encoding."""

    codec: str
    raw_bytes: int
    compressed_bytes: int
    compression_ratio: float
    savings_pct: float


class FramedCodec:
    """Bounded framed compression codec supporting zlib and optional stdlib zstd."""

    def __init__(self, codec: str = "zlib", level: int = 3) -> None:
        normalized = codec.lower()
        if normalized not in ("zlib", "zstd"):
            raise ValueError(f"unsupported codec {codec!r}; expected 'zlib' or 'zstd'")
        if normalized == "zstd" and _stdlib_zstd is None:
            normalized = "zlib"
        self.codec = normalized
        self.level = max(1, min(9, int(level)))

    def encode(self, payload: bytes) -> bytes:
        """Compress payload into a CRC32-verified binary frame."""
        if len(payload) > MAX_FRAME_BYTES:
            raise ValueError(
                f"uncompressed frame {len(payload)} bytes exceeds {MAX_FRAME_BYTES} byte limit"
            )
        if self.codec == "zstd" and _stdlib_zstd is not None:
            compressed = _stdlib_zstd.compress(payload)
            codec_id = CODEC_ID_ZSTD
        else:
            compressed = zlib.compress(payload, level=self.level)
            codec_id = CODEC_ID_ZLIB

        crc = zlib.crc32(payload) & 0xFFFFFFFF
        header = HEADER_STRUCT.pack(
            CODEC_MAGIC,
            CODEC_VERSION,
            codec_id,
            len(payload),
            crc,
        )
        frame = header + compressed
        if len(frame) > MAX_FRAME_BYTES:
            raise ValueError(
                f"encoded frame {len(frame)} bytes exceeds {MAX_FRAME_BYTES} byte limit"
            )
        return frame

    def decode(self, frame: bytes) -> bytes:
        """Validate header/CRC32 and decompress a binary frame."""
        if len(frame) < HEADER_STRUCT.size:
            raise ValueError("truncated framed payload")
        magic, version, codec_id, raw_len, expected_crc = HEADER_STRUCT.unpack_from(frame, 0)
        if magic != CODEC_MAGIC:
            raise ValueError(f"invalid codec magic {magic!r}")
        if version != CODEC_VERSION:
            raise ValueError(f"unsupported frame version {version}")
        if raw_len > MAX_FRAME_BYTES:
            raise ValueError(f"declared raw length {raw_len} exceeds {MAX_FRAME_BYTES}")

        body = frame[HEADER_STRUCT.size :]
        if codec_id == CODEC_ID_ZSTD:
            if _stdlib_zstd is None:
                raise ValueError("zstd frame cannot be decoded without stdlib zstd support")
            payload = _stdlib_zstd.decompress(body)
        elif codec_id == CODEC_ID_ZLIB:
            payload = zlib.decompress(body)
        else:
            raise ValueError(f"unknown codec id {codec_id}")

        if len(payload) != raw_len:
            raise ValueError(f"decoded length {len(payload)} != header length {raw_len}")
        actual_crc = zlib.crc32(payload) & 0xFFFFFFFF
        if actual_crc != expected_crc:
            raise ValueError(f"CRC32 mismatch: expected {expected_crc:#x}, got {actual_crc:#x}")
        return payload

    def encode_json(self, record: dict[str, Any]) -> tuple[bytes, CodecMetrics]:
        """Serialize a JSON record, compress it, and compute compression metrics."""
        raw = json.dumps(record, separators=(",", ":")).encode("utf-8")
        frame = self.encode(raw)
        raw_len = len(raw)
        comp_len = len(frame)
        ratio = round(raw_len / comp_len, 4) if comp_len else 0.0
        savings_pct = round((1.0 - (comp_len / raw_len)) * 100.0, 2) if raw_len else 0.0
        metrics = CodecMetrics(
            codec=self.codec,
            raw_bytes=raw_len,
            compressed_bytes=comp_len,
            compression_ratio=ratio,
            savings_pct=savings_pct,
        )
        return frame, metrics


@dataclass(frozen=True)
class BufferedFrame:
    """Single compressed tick frame stored inside the 24-hour retention ring buffer."""

    seq_id: int
    ticker: str
    event_ts_s: float
    raw_bytes: int
    compressed_bytes: int
    frame: bytes


class RetentionRingBuffer:
    """Bounded 24-hour retention ring buffer guaranteeing monotonic replay on recovery."""

    def __init__(
        self,
        retention_seconds: float = RETENTION_24H_SECONDS,
        max_frames: int = 1_000_000,
    ) -> None:
        if retention_seconds <= 0:
            raise ValueError("retention_seconds must be > 0")
        if max_frames < 1:
            raise ValueError("max_frames must be >= 1")
        self.retention_seconds = float(retention_seconds)
        self.max_frames = max_frames
        self._items: deque[BufferedFrame] = deque()
        self._last_seq_id = 0
        self.evicted_expired_count = 0
        self.evicted_capacity_count = 0
        self.total_appended = 0

    def __len__(self) -> int:
        return len(self._items)

    def append(self, entry: BufferedFrame) -> int:
        """Append a compressed frame, enforcing monotonic seq_id and 24h retention."""
        if entry.seq_id <= self._last_seq_id:
            raise ValueError(
                f"non-monotonic seq_id {entry.seq_id}; last buffered seq_id is {self._last_seq_id}"
            )
        self._last_seq_id = entry.seq_id
        expired = self.evict_expired(entry.event_ts_s)
        if len(self._items) >= self.max_frames:
            self._items.popleft()
            self.evicted_capacity_count += 1
        self._items.append(entry)
        self.total_appended += 1
        return expired

    def evict_expired(self, current_ts_s: float) -> int:
        """Evict buffered frames whose age strictly exceeds retention_seconds."""
        cutoff = float(current_ts_s) - self.retention_seconds
        evicted = 0
        while self._items and self._items[0].event_ts_s < cutoff:
            self._items.popleft()
            evicted += 1
        self.evicted_expired_count += evicted
        return evicted

    def drain_all(self) -> list[BufferedFrame]:
        """Drain all currently retained frames in monotonic seq_id order."""
        drained = list(self._items)
        self._items.clear()
        return drained

    def peek_range(self) -> tuple[int | None, int | None]:
        """Return (oldest_seq_id, newest_seq_id) currently held in the buffer."""
        if not self._items:
            return None, None
        return self._items[0].seq_id, self._items[-1].seq_id


@dataclass
class DualTunnelVpnLink:
    """Dual-tunnel HA VPN link model with BFD 300ms x 3 (900ms) brownout detection."""

    tunnel_primary_up: bool = True
    tunnel_secondary_up: bool = True
    bfd_receive_ms: int = BFD_MIN_RECEIVE_MS
    bfd_transmit_ms: int = BFD_MIN_TRANSMIT_MS
    bfd_multiplier: int = BFD_DETECT_MULTIPLIER

    @property
    def bfd_detection_ms(self) -> int:
        return self.bfd_receive_ms * self.bfd_multiplier

    @property
    def link_up(self) -> bool:
        return self.tunnel_primary_up or self.tunnel_secondary_up

    @property
    def active_tunnel(self) -> str:
        if self.tunnel_primary_up:
            return "tunnel-0-primary"
        if self.tunnel_secondary_up:
            return "tunnel-1-secondary"
        return "none"

    def fail_primary(self) -> None:
        self.tunnel_primary_up = False

    def fail_both(self) -> None:
        self.tunnel_primary_up = False
        self.tunnel_secondary_up = False

    def restore(self) -> None:
        self.tunnel_primary_up = True
        self.tunnel_secondary_up = True


@dataclass
class ConcentratorStats:
    """Operational telemetry collected by the on-premises market-data concentrator."""

    ingested_ticks: int = 0
    streamed_live_frames: int = 0
    buffered_frames_peak: int = 0
    drained_frames: int = 0
    dropped_frames: int = 0
    raw_bytes_total: int = 0
    compressed_bytes_total: int = 0
    last_seq_id: int = 0
    drain_elapsed_s: float = 0.0
    failover_events: int = 0
    brownout_events: int = 0
    recovery_events: int = 0

    @property
    def compression_ratio(self) -> float:
        if self.compressed_bytes_total == 0:
            return 0.0
        return round(self.raw_bytes_total / self.compressed_bytes_total, 4)

    @property
    def savings_pct(self) -> float:
        if self.raw_bytes_total == 0:
            return 0.0
        return round((1.0 - (self.compressed_bytes_total / self.raw_bytes_total)) * 100.0, 2)


class OnPremMarketConcentrator:
    """Ingests L1/L2 exchange ticks, compresses frames, and buffers across WAN outages."""

    def __init__(
        self,
        tickers: Sequence[str] = DEFAULT_TICKERS,
        codec: str = "zlib",
        compression_level: int = 3,
        retention_seconds: float = RETENTION_24H_SECONDS,
        max_buffer_frames: int = 1_000_000,
        seed: int = 42,
    ) -> None:
        self.tickers = tuple(tickers)
        self.codec = FramedCodec(codec=codec, level=compression_level)
        self.ring_buffer = RetentionRingBuffer(
            retention_seconds=retention_seconds,
            max_frames=max_buffer_frames,
        )
        self.vpn = DualTunnelVpnLink()
        self.stats = ConcentratorStats()
        self._rng = random.Random(seed)
        self._prices: dict[str, int] = {
            sym: {"ACME": 14250, "NOVA": 28400, "HELIOS": 9150}.get(sym, 10000)
            for sym in self.tickers
        }
        self._seq_id = 0
        self._emitted_seq_ids: list[int] = []

    def generate_tick(self, event_ts_s: float, ticker: str | None = None) -> dict[str, Any]:
        """Generate a deterministic ARCHIPELAGO-EX L1/L2 market tick."""
        self._seq_id += 1
        sym = ticker or self.tickers[(self._seq_id - 1) % len(self.tickers)]
        step = self._rng.choice((-15, -10, -5, 5, 10, 15))
        self._prices[sym] = max(100, self._prices.get(sym, 10000) + step)
        last_bp = self._prices[sym]
        spread = self._rng.choice((5, 10))
        bid_bp = max(50, last_bp - spread)
        ask_bp = last_bp + spread
        vol_delta = self._rng.randint(100, 2500)

        l2_bids = [[max(50, bid_bp - lvl * 5), 500 + lvl * 250] for lvl in range(5)]
        l2_asks = [[ask_bp + lvl * 5, 500 + lvl * 250] for lvl in range(5)]

        return {
            "schema_version": SCHEMA_VERSION,
            "exchange": EXCHANGE_NAME,
            "source_subnet": ONPREM_CONCENTRATOR_CIDR,
            "topic": REDPANDA_TOPIC_TICKS,
            "seq_id": self._seq_id,
            "ticker": sym,
            "l1": {
                "last_bp": last_bp,
                "bid_bp": bid_bp,
                "ask_bp": ask_bp,
                "vol_delta": vol_delta,
            },
            "l2": {
                "bids": l2_bids,
                "asks": l2_asks,
            },
            "ts_utc": _iso_utc(event_ts_s),
            "event_ts_s": round(event_ts_s, 6),
        }

    def ingest_tick(self, tick: dict[str, Any]) -> BufferedFrame:
        """Compress and either transmit live or retain in the 24h ring buffer."""
        seq_id = int(tick["seq_id"])
        if seq_id <= self.stats.last_seq_id:
            raise ValueError(
                f"non-monotonic seq_id {seq_id}; expected > {self.stats.last_seq_id}"
            )

        frame_bytes, metrics = self.codec.encode_json(tick)
        entry = BufferedFrame(
            seq_id=seq_id,
            ticker=str(tick["ticker"]),
            event_ts_s=float(tick["event_ts_s"]),
            raw_bytes=metrics.raw_bytes,
            compressed_bytes=metrics.compressed_bytes,
            frame=frame_bytes,
        )

        self.stats.ingested_ticks += 1
        self.stats.last_seq_id = seq_id
        self.stats.raw_bytes_total += metrics.raw_bytes
        self.stats.compressed_bytes_total += metrics.compressed_bytes

        if self.vpn.link_up and len(self.ring_buffer) == 0:
            self.stats.streamed_live_frames += 1
            self._emitted_seq_ids.append(seq_id)
        else:
            self.ring_buffer.append(entry)
            if len(self.ring_buffer) > self.stats.buffered_frames_peak:
                self.stats.buffered_frames_peak = len(self.ring_buffer)
        return entry

    def trigger_single_tunnel_failover(self) -> str:
        """Simulate single-tunnel failure with 900ms BFD detection to secondary tunnel."""
        self.vpn.fail_primary()
        self.stats.failover_events += 1
        return self.vpn.active_tunnel

    def trigger_brownout(self) -> None:
        """Simulate dual-tunnel HA VPN brownout forcing local Redpanda buffering."""
        self.vpn.fail_both()
        self.stats.brownout_events += 1

    def recover_and_drain(self) -> list[dict[str, Any]]:
        """Restore HA VPN and monotonically drain all buffered frames in < 5s."""
        start = time.perf_counter()
        self.vpn.restore()
        self.stats.recovery_events += 1

        buffered = self.ring_buffer.drain_all()
        decoded_frames: list[dict[str, Any]] = []
        prev_seq = self._emitted_seq_ids[-1] if self._emitted_seq_ids else 0
        for item in buffered:
            if item.seq_id <= prev_seq:
                raise ValueError(
                    f"drain sequence regression: {item.seq_id} <= {prev_seq}"
                )
            raw = self.codec.decode(item.frame)
            record = json.loads(raw.decode("utf-8"))
            decoded_frames.append(record)
            self._emitted_seq_ids.append(item.seq_id)
            prev_seq = item.seq_id

        elapsed_s = time.perf_counter() - start
        self.stats.drained_frames += len(decoded_frames)
        self.stats.drain_elapsed_s = round(elapsed_s, 6)
        return decoded_frames

    @property
    def emitted_seq_ids(self) -> list[int]:
        return list(self._emitted_seq_ids)

    def verify_monotonic_delivery(self) -> bool:
        """Verify strictly increasing 1..N delivery with zero gaps or drops."""
        expected = list(range(1, self.stats.ingested_ticks + 1))
        return self._emitted_seq_ids == expected


def run_simulation(
    total_ticks: int = 1200,
    disconnect_seconds: int = RETENTION_24H_SECONDS,
    codec: str = "zlib",
    seed: int = 42,
) -> dict[str, Any]:
    """Run deterministic pre-outage, failover, 24h disconnect, and < 5s drain simulation."""
    if total_ticks < 6:
        raise ValueError("total_ticks must be >= 6")
    conc = OnPremMarketConcentrator(codec=codec, seed=seed)
    base_ts = BASE_EPOCH_UTC.timestamp()

    pre_ticks = max(2, total_ticks // 6)
    failover_ticks = max(2, total_ticks // 6)
    disconnect_ticks = total_ticks - pre_ticks - failover_ticks

    current_ts = base_ts
    for _ in range(pre_ticks):
        current_ts += 0.05
        conc.ingest_tick(conc.generate_tick(current_ts))

    active_after_failover = conc.trigger_single_tunnel_failover()
    for _ in range(failover_ticks):
        current_ts += 0.05
        conc.ingest_tick(conc.generate_tick(current_ts))

    conc.trigger_brownout()
    step_s = float(disconnect_seconds) / float(disconnect_ticks)
    outage_start_ts = current_ts + 0.001
    for idx in range(disconnect_ticks):
        ts = outage_start_ts + (idx * step_s)
        if ts > outage_start_ts + disconnect_seconds:
            ts = outage_start_ts + disconnect_seconds
        conc.ingest_tick(conc.generate_tick(ts))

    drained = conc.recover_and_drain()
    monotonic_ok = conc.verify_monotonic_delivery()
    dropped = conc.stats.ingested_ticks - len(conc.emitted_seq_ids)
    conc.stats.dropped_frames = dropped

    return {
        "exchange": EXCHANGE_NAME,
        "schema_version": SCHEMA_VERSION,
        "concentrator_cidr": ONPREM_CONCENTRATOR_CIDR,
        "redpanda_cidr": ONPREM_REDPANDA_CIDR,
        "topic": REDPANDA_TOPIC_TICKS,
        "tickers": list(conc.tickers),
        "codec": conc.codec.codec,
        "bfd_detection_ms": conc.vpn.bfd_detection_ms,
        "failover_active_tunnel": active_after_failover,
        "retention_seconds": int(conc.ring_buffer.retention_seconds),
        "simulated_disconnect_seconds": disconnect_seconds,
        "ticks_ingested": conc.stats.ingested_ticks,
        "streamed_live_frames": conc.stats.streamed_live_frames,
        "buffered_frames_peak": conc.stats.buffered_frames_peak,
        "drained_frames": len(drained),
        "dropped_frames": dropped,
        "evicted_expired_count": conc.ring_buffer.evicted_expired_count,
        "raw_bytes_total": conc.stats.raw_bytes_total,
        "compressed_bytes_total": conc.stats.compressed_bytes_total,
        "compression_ratio": conc.stats.compression_ratio,
        "savings_pct": conc.stats.savings_pct,
        "drain_elapsed_s": conc.stats.drain_elapsed_s,
        "monotonic_verified": monotonic_ok,
        "status": (
            "PASS"
            if (monotonic_ok and dropped == 0 and conc.stats.drain_elapsed_s < 5.0)
            else "FAIL"
        ),
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="On-premises ARCHIPELAGO-EX market-data concentrator & 24h buffer"
    )
    parser.add_argument("--ticks", type=int, default=1200, help="Total synthetic ticks")
    parser.add_argument(
        "--disconnect-seconds",
        type=int,
        default=RETENTION_24H_SECONDS,
        help="Simulated dual-tunnel WAN disconnect duration in seconds",
    )
    parser.add_argument(
        "--codec",
        choices=("zlib", "zstd"),
        default="zlib",
        help="Compression codec for framed market-data payloads",
    )
    parser.add_argument("--seed", type=int, default=42, help="Deterministic RNG seed")
    parser.add_argument("--json", action="store_true", help="Emit JSON summary to stdout")
    parser.add_argument(
        "--healthcheck",
        action="store_true",
        help="Run lightweight stdlib self-check and exit 0",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.healthcheck:
        codec = FramedCodec(codec=args.codec)
        probe = codec.encode(b'{"status":"ok"}')
        decoded = json.loads(codec.decode(probe).decode("utf-8"))
        if decoded.get("status") != "ok":
            return 1
        if args.json:
            print(json.dumps({"status": "healthy", "codec": codec.codec}))
        else:
            print("healthy")
        return 0

    summary = run_simulation(
        total_ticks=args.ticks,
        disconnect_seconds=args.disconnect_seconds,
        codec=args.codec,
        seed=args.seed,
    )
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(
            f"status={summary['status']} ticks={summary['ticks_ingested']} "
            f"dropped={summary['dropped_frames']} drain_s={summary['drain_elapsed_s']}"
        )
    return 0 if summary["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
