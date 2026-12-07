"""Deterministic ARCHIPELAGO-EX Delta-WS load and failover simulator."""

from __future__ import annotations

import argparse
from collections import deque
from datetime import datetime, timedelta, timezone
import json
import random
import re
import sys
from typing import Any, Sequence

EXCHANGE_NAME = "ARCHIPELAGO-EX"
SCHEMA_VERSION = "v1"
DEFAULT_TICKERS: tuple[str, ...] = ("ACME", "NOVA", "HELIOS")
MAX_FRAME_BYTES = 65536
WS_CLOSE_TOO_BIG = 1009
MAX_TICKERS_PER_SOCKET = 100
MIN_SAVINGS_PCT = 80.0
TICKER_PATTERN = re.compile(r"^[A-Z0-9]{1,8}$")
BASE_EPOCH_UTC = datetime(2026, 12, 7, 3, 0, 0, tzinfo=timezone.utc)

SECTOR_BY_TICKER: dict[str, str] = {
    "ACME": "Industrials",
    "NOVA": "Technology",
    "HELIOS": "Energy",
}


class FrameSizeExceededError(ValueError):
    """Raised when an encoded WebSocket frame exceeds the 64 KB protocol bound."""

    def __init__(self, frame_bytes: int, limit_bytes: int = MAX_FRAME_BYTES) -> None:
        self.frame_bytes = frame_bytes
        self.limit_bytes = limit_bytes
        self.close_code = WS_CLOSE_TOO_BIG
        super().__init__(
            f"frame size {frame_bytes} bytes exceeds limit {limit_bytes} bytes (close {WS_CLOSE_TOO_BIG})"
        )


class SubscriptionLimitError(ValueError):
    """Raised when a socket subscription exceeds the 100-ticker bound."""

    def __init__(self, ticker_count: int, max_tickers: int = MAX_TICKERS_PER_SOCKET) -> None:
        self.ticker_count = ticker_count
        self.max_tickers = max_tickers
        super().__init__(
            f"subscription ticker count {ticker_count} exceeds maximum {max_tickers} per socket"
        )


def validate_ticker(ticker: str) -> str:
    """Validate a single ticker symbol against ^[A-Z0-9]{1,8}$."""
    if not isinstance(ticker, str) or not TICKER_PATTERN.match(ticker):
        raise ValueError(f"invalid ticker symbol {ticker!r}; expected ^[A-Z0-9]{{1,8}}$")
    return ticker


def validate_subscription(tickers: Sequence[str]) -> list[str]:
    """Validate socket ticker subscription count (1..100) and symbol syntax."""
    ticker_list = list(tickers)
    if not ticker_list:
        raise ValueError("subscription must include at least one ticker")
    if len(ticker_list) > MAX_TICKERS_PER_SOCKET:
        raise SubscriptionLimitError(len(ticker_list), MAX_TICKERS_PER_SOCKET)
    validated: list[str] = []
    seen: set[str] = set()
    for raw_ticker in ticker_list:
        symbol = validate_ticker(raw_ticker)
        if symbol not in seen:
            seen.add(symbol)
            validated.append(symbol)
    return validated


def validate_frame_size(frame_bytes: bytes, limit_bytes: int = MAX_FRAME_BYTES) -> int:
    """Enforce the 64 KB WebSocket frame ceiling, failing with close code 1009 metadata."""
    size = len(frame_bytes)
    if size > limit_bytes:
        raise FrameSizeExceededError(size, limit_bytes)
    return size


class SequenceRingBuffer:
    """Bounded sequence ring buffer supporting gapless ResumeFromSeq replay."""

    def __init__(self, capacity: int = 10000) -> None:
        if capacity < 1:
            raise ValueError("ring buffer capacity must be >= 1")
        self.capacity = capacity
        self._frames: deque[dict[str, Any]] = deque(maxlen=capacity)

    def append(self, envelope: dict[str, Any]) -> None:
        """Append a DeltaEnvelope dict into the ring buffer."""
        self._frames.append(envelope)

    def replay_from(
        self, resume_from_seq: int, tickers: set[str] | None = None
    ) -> list[dict[str, Any]]:
        """Return frames strictly after resume_from_seq in monotonic order."""
        if resume_from_seq < 0:
            raise ValueError("resume_from_seq must be >= 0")
        replayed: list[dict[str, Any]] = []
        for frame in self._frames:
            if frame["seq_id"] <= resume_from_seq:
                continue
            if tickers is not None and frame["ticker"] not in tickers:
                continue
            replayed.append(frame)
        return replayed


def _initial_price_bp(ticker: str) -> int:
    defaults = {"ACME": 14250, "NOVA": 28400, "HELIOS": 9150}
    if ticker in defaults:
        return defaults[ticker]
    acc = sum(ord(ch) for ch in ticker)
    return 5000 + (acc % 200) * 100


def _iso_utc(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def generate_synthetic_ticks(
    num_ticks: int,
    seed: int = 42,
    tickers: Sequence[str] = DEFAULT_TICKERS,
    stale_from_seq: int | None = None,
) -> list[dict[str, Any]]:
    """Generate deterministic ARCHIPELAGO-EX synthetic market ticks."""
    if num_ticks < 1:
        raise ValueError("num_ticks must be >= 1")
    symbols = validate_subscription(tickers)
    rng = random.Random(seed)
    prices = {sym: _initial_price_bp(sym) for sym in symbols}
    ticks: list[dict[str, Any]] = []

    stale_ts: str | None = None
    if stale_from_seq is not None:
        stale_dt = BASE_EPOCH_UTC + timedelta(milliseconds=max(1, stale_from_seq) * 25)
        stale_ts = _iso_utc(stale_dt)

    for seq_id in range(1, num_ticks + 1):
        sym = symbols[(seq_id - 1) % len(symbols)]
        step = rng.choice((-15, -10, -5, 5, 10, 15))
        prices[sym] = max(100, prices[sym] + step)
        last_bp = prices[sym]
        spread = rng.choice((5, 10))
        bid_bp = max(50, last_bp - spread)
        ask_bp = last_bp + spread
        vol_delta = rng.randint(100, 2500)
        ts_utc = _iso_utc(BASE_EPOCH_UTC + timedelta(milliseconds=seq_id * 25))
        stale_as_of = stale_ts if (stale_from_seq is not None and seq_id >= stale_from_seq) else None
        ticks.append(
            {
                "seq_id": seq_id,
                "ticker": sym,
                "last_bp": last_bp,
                "bid_bp": bid_bp,
                "ask_bp": ask_bp,
                "vol_delta": vol_delta,
                "ts_utc": ts_utc,
                "stale_as_of": stale_as_of,
            }
        )
    return ticks


def build_delta_envelope(tick: dict[str, Any], resume_from_seq: int = 0) -> dict[str, Any]:
    """Build a canonical Delta-WS v1 envelope dict from a tick record."""
    return {
        "schema_version": SCHEMA_VERSION,
        "seq_id": tick["seq_id"],
        "exchange": EXCHANGE_NAME,
        "ticker": tick["ticker"],
        "delta": {
            "last_bp": tick["last_bp"],
            "bid_bp": tick["bid_bp"],
            "ask_bp": tick["ask_bp"],
            "vol_delta": tick["vol_delta"],
        },
        "stale_as_of": tick.get("stale_as_of"),
        "resume_from_seq": resume_from_seq,
        "ts_utc": tick["ts_utc"],
    }


def encode_delta_frame(tick: dict[str, Any], resume_from_seq: int = 0) -> bytes:
    """Serialize a Delta-WS v1 envelope and enforce the 64 KB frame bound."""
    envelope = build_delta_envelope(tick, resume_from_seq=resume_from_seq)
    encoded = json.dumps(envelope, separators=(",", ":")).encode("utf-8")
    validate_frame_size(encoded)
    return encoded


def encode_full_snapshot_poll(
    market_state: dict[str, dict[str, Any]],
    seq_id: int,
    ts_utc: str,
) -> bytes:
    """Serialize a traditional full-snapshot REST poll across subscribed tickers."""
    snapshots: list[dict[str, Any]] = []
    for sym, state in market_state.items():
        bid_bp = state["bid_bp"]
        ask_bp = state["ask_bp"]
        bids = [[max(50, bid_bp - lvl * 5), 500 + lvl * 250] for lvl in range(5)]
        asks = [[ask_bp + lvl * 5, 500 + lvl * 250] for lvl in range(5)]
        snapshots.append(
            {
                "ticker": sym,
                "exchange": EXCHANGE_NAME,
                "sector": SECTOR_BY_TICKER.get(sym, "Equities"),
                "currency": "USD",
                "lot_size": 100,
                "open_bp": state["open_bp"],
                "high_bp": state["high_bp"],
                "low_bp": state["low_bp"],
                "last_bp": state["last_bp"],
                "cumulative_vol": state["cumulative_vol"],
                "bids": bids,
                "asks": asks,
                "updated_at": state["ts_utc"],
            }
        )
    payload = {
        "schema_version": SCHEMA_VERSION,
        "exchange": EXCHANGE_NAME,
        "snapshot_seq": seq_id,
        "polled_at": ts_utc,
        "stale": False,
        "stale_as_of": None,
        "instruments": snapshots,
    }
    encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    validate_frame_size(encoded)
    return encoded


def audit_replay_sequence(
    pre_disconnect: Sequence[dict[str, Any]],
    replayed: Sequence[dict[str, Any]],
    disconnect_at: int,
    total_ticks: int,
) -> dict[str, Any]:
    """Verify exact N+1..N+K gapless sequence continuity across disconnect/reconnect."""
    pre_seqs = [int(frame["seq_id"]) for frame in pre_disconnect]
    replayed_seqs = [int(frame["seq_id"]) for frame in replayed]
    combined = pre_seqs + replayed_seqs

    expected_combined = list(range(1, total_ticks + 1))
    expected_replayed = list(range(disconnect_at + 1, total_ticks + 1))

    seen: set[int] = set()
    duplicates: list[int] = []
    for seq in combined:
        if seq in seen:
            duplicates.append(seq)
        seen.add(seq)

    missing = [seq for seq in expected_combined if seq not in seen]
    exact_replay_match = replayed_seqs == expected_replayed
    gapless = len(missing) == 0 and len(duplicates) == 0 and exact_replay_match

    return {
        "expected_replayed_frames": len(expected_replayed),
        "replayed_frames": len(replayed_seqs),
        "replay_gaps": len(missing),
        "replay_duplicates": len(duplicates),
        "missing_seqs": missing,
        "duplicate_seqs": duplicates,
        "gapless_replay_ok": gapless,
    }


def run_simulation(
    ticks: int = 500,
    disconnect_at: int = 200,
    seed: int = 42,
    tickers: Sequence[str] = DEFAULT_TICKERS,
    stale_from_seq: int | None = None,
    simulate_buffer_drop_seq: int | None = None,
    use_full_snapshot_only: bool = False,
) -> dict[str, Any]:
    """Execute deterministic Delta-WS bandwidth and ResumeFromSeq failover simulation."""
    if ticks < 1:
        raise ValueError("ticks must be >= 1")
    if disconnect_at < 0 or disconnect_at > ticks:
        raise ValueError(f"disconnect_at ({disconnect_at}) must be in [0, {ticks}]")

    symbols = validate_subscription(tickers)
    tick_stream = generate_synthetic_ticks(
        num_ticks=ticks,
        seed=seed,
        tickers=symbols,
        stale_from_seq=stale_from_seq,
    )

    ring = SequenceRingBuffer(capacity=max(ticks + 16, 1024))
    market_state: dict[str, dict[str, Any]] = {}
    for sym in symbols:
        init_bp = _initial_price_bp(sym)
        market_state[sym] = {
            "open_bp": init_bp,
            "high_bp": init_bp,
            "low_bp": init_bp,
            "last_bp": init_bp,
            "bid_bp": init_bp - 5,
            "ask_bp": init_bp + 5,
            "cumulative_vol": 0,
            "ts_utc": _iso_utc(BASE_EPOCH_UTC),
        }

    pre_disconnect_frames: list[dict[str, Any]] = []
    delta_total_bytes = 0
    snapshot_total_bytes = 0
    max_frame_bytes = 0

    for tick in tick_stream:
        sym = tick["ticker"]
        st = market_state[sym]
        st["last_bp"] = tick["last_bp"]
        st["bid_bp"] = tick["bid_bp"]
        st["ask_bp"] = tick["ask_bp"]
        st["high_bp"] = max(st["high_bp"], tick["last_bp"])
        st["low_bp"] = min(st["low_bp"], tick["last_bp"])
        st["cumulative_vol"] += tick["vol_delta"]
        st["ts_utc"] = tick["ts_utc"]

        snapshot_bytes = encode_full_snapshot_poll(market_state, tick["seq_id"], tick["ts_utc"])
        snapshot_total_bytes += len(snapshot_bytes)

        if use_full_snapshot_only:
            wire_bytes = snapshot_bytes
        else:
            resume_hint = disconnect_at if tick["seq_id"] > disconnect_at else max(0, tick["seq_id"] - 1)
            wire_bytes = encode_delta_frame(tick, resume_from_seq=resume_hint)

        delta_total_bytes += len(wire_bytes)
        max_frame_bytes = max(max_frame_bytes, len(wire_bytes))

        envelope = build_delta_envelope(
            tick,
            resume_from_seq=(disconnect_at if tick["seq_id"] > disconnect_at else 0),
        )
        if simulate_buffer_drop_seq is None or tick["seq_id"] != simulate_buffer_drop_seq:
            ring.append(envelope)

        if tick["seq_id"] <= disconnect_at:
            pre_disconnect_frames.append(envelope)

    replayed_frames = ring.replay_from(disconnect_at, tickers=set(symbols))
    replay_audit = audit_replay_sequence(
        pre_disconnect=pre_disconnect_frames,
        replayed=replayed_frames,
        disconnect_at=disconnect_at,
        total_ticks=ticks,
    )

    savings_pct = (
        (1.0 - (delta_total_bytes / snapshot_total_bytes)) * 100.0
        if snapshot_total_bytes > 0
        else 0.0
    )
    savings_pct_rounded = round(savings_pct, 2)
    savings_target_met = savings_pct > MIN_SAVINGS_PCT

    return {
        "exchange": EXCHANGE_NAME,
        "schema_version": SCHEMA_VERSION,
        "seed": seed,
        "tickers": symbols,
        "total_ticks": ticks,
        "disconnect_at": disconnect_at,
        "resume_from_seq": disconnect_at,
        "pre_disconnect_frames": len(pre_disconnect_frames),
        "replayed_frames": replay_audit["replayed_frames"],
        "expected_replayed_frames": replay_audit["expected_replayed_frames"],
        "replay_gaps": replay_audit["replay_gaps"],
        "replay_duplicates": replay_audit["replay_duplicates"],
        "gapless_replay_ok": replay_audit["gapless_replay_ok"],
        "delta_total_bytes": delta_total_bytes,
        "snapshot_total_bytes": snapshot_total_bytes,
        "bandwidth_savings_pct": savings_pct_rounded,
        "savings_target_met": savings_target_met,
        "max_frame_bytes": max_frame_bytes,
        "frame_limit_bytes": MAX_FRAME_BYTES,
        "max_tickers_per_socket": MAX_TICKERS_PER_SOCKET,
        "close_code_on_oversize": WS_CLOSE_TOO_BIG,
    }


def _parse_tickers_arg(raw: str) -> list[str]:
    return [part.strip() for part in raw.split(",") if part.strip()]


def build_parser() -> argparse.ArgumentParser:
    """Create CLI argument parser for mobile-sim."""
    parser = argparse.ArgumentParser(
        description="Deterministic ARCHIPELAGO-EX Delta-WS load and ResumeFromSeq failover simulator."
    )
    parser.add_argument("--ticks", type=int, default=500, help="Total synthetic ticks to generate.")
    parser.add_argument(
        "--disconnect-at",
        type=int,
        default=200,
        help="Sequence ID at which the mobile socket disconnects and triggers ResumeFromSeq.",
    )
    parser.add_argument("--seed", type=int, default=42, help="Deterministic PRNG seed.")
    parser.add_argument(
        "--tickers",
        type=str,
        default=",".join(DEFAULT_TICKERS),
        help="Comma-separated list of subscribed tickers (max 100).",
    )
    parser.add_argument(
        "--stale-from-seq",
        type=int,
        default=None,
        help="Optional sequence ID at which stale_as_of fallback metadata begins.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON simulation telemetry.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint returning 0 when delta savings > 80%% and replay has 0 gaps."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        report = run_simulation(
            ticks=args.ticks,
            disconnect_at=args.disconnect_at,
            seed=args.seed,
            tickers=_parse_tickers_arg(args.tickers),
            stale_from_seq=args.stale_from_seq,
        )
    except ValueError as exc:
        err_payload = {"error": str(exc)}
        if args.json:
            print(json.dumps(err_payload, indent=2))
        else:
            print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(
            f"{report['exchange']} ticks={report['total_ticks']} "
            f"disconnect_at={report['disconnect_at']} replayed={report['replayed_frames']} "
            f"gaps={report['replay_gaps']} savings={report['bandwidth_savings_pct']}%"
        )

    if not (report["gapless_replay_ok"] and report["savings_target_met"]):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
