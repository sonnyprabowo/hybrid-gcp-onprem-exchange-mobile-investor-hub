"""Read-only SQLite shareholding registry extractor and in-situ PII masker."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
from typing import Any, Iterable

EXCHANGE_NAME = "ARCHIPELAGO-EX"
ONPREM_BRIDGE_CIDR = "10.140.10.0/24"
TICKER_PATTERN = re.compile(r"^[A-Z0-9]{1,8}$")

TIER_RETAIL_UNDER_1PCT = "retail_under_1pct"
TIER_INSTITUTIONAL_1_TO_5PCT = "institutional_1_to_5pct"
TIER_STRATEGIC_OVER_5PCT = "strategic_over_5pct"

BUCKET_ORDER: tuple[str, ...] = (
    TIER_RETAIL_UNDER_1PCT,
    TIER_INSTITUTIONAL_1_TO_5PCT,
    TIER_STRATEGIC_OVER_5PCT,
)

PII_FIELD_NAMES: frozenset[str] = frozenset(
    {
        "full_name",
        "national_id",
        "tax_id",
        "address",
        "account_number",
        "email",
        "phone",
        "ssn",
        "passport_number",
        "date_of_birth",
    }
)

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_TAX_ID_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_PHONE_RE = re.compile(r"(?:\+\d{1,3}[\s-]?)?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}\b")


class PIILeakageError(ValueError):
    """Raised when forbidden PII keys or raw PII tokens appear in outbound payloads or logs."""


class PIILeakageDetector:
    """Scans outbound JSON structures and audit logs for forbidden PII keys or tokens."""

    def __init__(self, forbidden_tokens: Iterable[str] = ()) -> None:
        self.forbidden_tokens: tuple[str, ...] = tuple(
            sorted({str(tok).strip() for tok in forbidden_tokens if str(tok).strip()})
        )

    def scan(self, payload: Any, path: str = "$") -> list[str]:
        """Return descriptive violations for any detected PII fields or raw PII strings."""
        findings: list[str] = []
        if isinstance(payload, dict):
            for key, value in payload.items():
                key_str = str(key)
                child_path = f"{path}.{key_str}"
                if key_str.lower() in PII_FIELD_NAMES:
                    findings.append(f"forbidden PII key at {child_path}")
                findings.extend(self.scan(value, child_path))
        elif isinstance(payload, (list, tuple)):
            for idx, item in enumerate(payload):
                findings.extend(self.scan(item, f"{path}[{idx}]"))
        elif isinstance(payload, str):
            text = payload.strip()
            if _EMAIL_RE.search(text):
                findings.append(f"email pattern detected at {path}")
            if _TAX_ID_RE.search(text):
                findings.append(f"tax/ssn pattern detected at {path}")
            if _PHONE_RE.search(text):
                findings.append(f"phone pattern detected at {path}")
            lowered = text.lower()
            for token in self.forbidden_tokens:
                if token.lower() in lowered:
                    findings.append(f"raw PII token detected at {path}")
        return findings

    def assert_clean(self, payload: Any, context: str = "payload") -> None:
        """Fail closed if any PII leakage vector is detected."""
        findings = self.scan(payload)
        if findings:
            joined = "; ".join(findings[:5])
            raise PIILeakageError(f"PII leakage blocked in {context}: {joined}")


class StructuredAuditLogger:
    """Structured JSON logger enforcing zero-PII guarantees on every emitted record."""

    def __init__(self, detector: PIILeakageDetector | None = None) -> None:
        self.detector = detector or PIILeakageDetector()
        self.records: list[dict[str, Any]] = []

    def emit(
        self,
        event: str,
        ticker: str,
        bucket_count: int,
        total_holders: int,
        status: str = "OK",
    ) -> dict[str, Any]:
        """Validate and record a sanitized structured audit log event."""
        record: dict[str, Any] = {
            "ts_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "service": "registry-mask-bridge",
            "source_subnet": ONPREM_BRIDGE_CIDR,
            "event": event,
            "exchange": EXCHANGE_NAME,
            "ticker": ticker,
            "bucket_count": int(bucket_count),
            "total_holders": int(total_holders),
            "status": status,
        }
        self.detector.assert_clean(record, context="structured_log")
        self.records.append(record)
        return record

    def to_json_lines(self) -> str:
        """Serialize all audit records as newline-delimited JSON."""
        return "\n".join(json.dumps(rec, separators=(",", ":")) for rec in self.records)


def open_readonly_registry(db_path: str | Path) -> sqlite3.Connection:
    """Open an existing SQLite registry database strictly in read-only mode."""
    resolved = Path(db_path).resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"registry database not found: {resolved}")
    uri = f"{resolved.as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON;")
    mode_row = conn.execute("PRAGMA query_only;").fetchone()
    if mode_row is None or int(mode_row[0]) != 1:
        conn.close()
        raise RuntimeError("failed to enforce SQLite PRAGMA query_only = ON")
    return conn


def _classify_bucket(ownership_pct: float) -> str:
    if ownership_pct > 5.0:
        return TIER_STRATEGIC_OVER_5PCT
    if ownership_pct >= 1.0:
        return TIER_INSTITUTIONAL_1_TO_5PCT
    return TIER_RETAIL_UNDER_1PCT


class ShareholdingRegistryBridge:
    """Extracts aggregated free-float concentration buckets without exposing retail PII."""

    def __init__(
        self,
        db_path: str | Path,
        detector: PIILeakageDetector | None = None,
        audit_logger: StructuredAuditLogger | None = None,
    ) -> None:
        self.db_path = Path(db_path).resolve()
        self.conn = open_readonly_registry(self.db_path)
        self.detector = detector or PIILeakageDetector()
        self.audit_logger = audit_logger or StructuredAuditLogger(detector=self.detector)

    def close(self) -> None:
        """Close the read-only SQLite connection."""
        if self.conn is not None:
            self.conn.close()

    def __enter__(self) -> ShareholdingRegistryBridge:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def _resolve_issuer_meta(self, ticker: str) -> tuple[int | None, str]:
        default_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        table_row = self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='issuers';"
        ).fetchone()
        if table_row is None:
            return None, default_date
        issuer_row = self.conn.execute(
            "SELECT total_shares, snapshot_date FROM issuers WHERE ticker = ?;",
            (ticker,),
        ).fetchone()
        if issuer_row is None:
            return None, default_date
        total_shares = int(issuer_row["total_shares"]) if issuer_row["total_shares"] else None
        snapshot_date = str(issuer_row["snapshot_date"] or default_date)
        return total_shares, snapshot_date

    def extract_freefloat(self, ticker: str) -> dict[str, Any]:
        """Aggregate shareholding buckets for a ticker and verify zero PII leakage."""
        symbol = ticker.strip().upper()
        if not TICKER_PATTERN.match(symbol):
            raise ValueError(f"invalid ticker symbol {ticker!r}")

        rows = self.conn.execute(
            "SELECT holder_type, shares_held FROM shareholders WHERE ticker = ?;",
            (symbol,),
        ).fetchall()
        if not rows:
            raise LookupError(f"ticker {symbol!r} not found in shareholding registry")

        issuer_total, snapshot_date = self._resolve_issuer_meta(symbol)
        summed_shares = sum(int(r["shares_held"]) for r in rows)
        total_shares = issuer_total if (issuer_total is not None and issuer_total > 0) else summed_shares
        if total_shares <= 0:
            raise ValueError(f"total_shares must be positive for ticker {symbol!r}")

        counts: dict[str, int] = {bucket: 0 for bucket in BUCKET_ORDER}
        shares_by_bucket: dict[str, int] = {bucket: 0 for bucket in BUCKET_ORDER}

        for row in rows:
            shares = int(row["shares_held"])
            if shares < 0:
                raise ValueError("negative shares_held encountered in registry")
            pct = (shares / float(total_shares)) * 100.0
            bucket = _classify_bucket(pct)
            counts[bucket] += 1
            shares_by_bucket[bucket] += shares

        buckets: list[dict[str, Any]] = []
        for bucket in BUCKET_ORDER:
            share_pct = round((shares_by_bucket[bucket] / float(total_shares)) * 100.0, 4)
            buckets.append(
                {
                    "tier_bucket": bucket,
                    "holder_count": counts[bucket],
                    "share_pct": share_pct,
                }
            )

        payload: dict[str, Any] = {
            "exchange": EXCHANGE_NAME,
            "ticker": symbol,
            "snapshot_date": snapshot_date,
            "stale": False,
            "stale_as_of": None,
            "buckets": buckets,
        }

        self.detector.assert_clean(payload, context="outbound_freefloat_payload")
        self.audit_logger.emit(
            event="freefloat_masked_extract",
            ticker=symbol,
            bucket_count=len(buckets),
            total_holders=sum(counts.values()),
            status="MASKED_OK",
        )
        return payload

    def extract_all(self) -> list[dict[str, Any]]:
        """Extract masked free-float buckets for every ticker present in the registry."""
        ticker_rows = self.conn.execute(
            "SELECT DISTINCT ticker FROM shareholders ORDER BY ticker ASC;"
        ).fetchall()
        return [self.extract_freefloat(str(r["ticker"])) for r in ticker_rows]
