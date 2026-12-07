"""CLI entrypoint for the sovereign read-only shareholding registry PII-masking bridge."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from typing import Sequence

try:
    from . import masker
    from .masker import (
        PIILeakageDetector,
        ShareholdingRegistryBridge,
        StructuredAuditLogger,
        open_readonly_registry,
    )
except ImportError:
    import masker
    from masker import (
        PIILeakageDetector,
        ShareholdingRegistryBridge,
        StructuredAuditLogger,
        open_readonly_registry,
    )


def _run_healthcheck(emit_json: bool) -> int:
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_file = Path(tmp_dir) / "health.sqlite"
        rw_conn = sqlite3.connect(db_file)
        try:
            rw_conn.execute(
                """
                CREATE TABLE shareholders (
                    holder_id TEXT PRIMARY KEY,
                    ticker TEXT NOT NULL,
                    holder_type TEXT NOT NULL,
                    shares_held INTEGER NOT NULL,
                    full_name TEXT NOT NULL,
                    national_id TEXT NOT NULL,
                    tax_id TEXT NOT NULL,
                    address TEXT NOT NULL,
                    account_number TEXT NOT NULL,
                    email TEXT NOT NULL,
                    phone TEXT NOT NULL
                );
                """
            )
            rw_conn.execute(
                """
                INSERT INTO shareholders VALUES (
                    'H-1', 'ACME', 'retail', 500,
                    'Synthetic Holder', 'NID-0001', '123-45-6789',
                    '100 Demo St', 'ACCT-9901', 'holder@example.test', '+1-555-010-9901'
                );
                """
            )
            rw_conn.commit()
        finally:
            rw_conn.close()

        detector = PIILeakageDetector(
            forbidden_tokens=[
                "Synthetic Holder",
                "NID-0001",
                "123-45-6789",
                "100 Demo St",
                "ACCT-9901",
                "holder@example.test",
                "+1-555-010-9901",
            ]
        )
        with ShareholdingRegistryBridge(db_file, detector=detector) as bridge:
            result = bridge.extract_freefloat("ACME")
            if result["exchange"] != masker.EXCHANGE_NAME:
                return 1
        if emit_json:
            print(json.dumps({"status": "healthy", "read_only": True}))
        else:
            print("healthy")
        return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Sovereign read-only shareholding registry PII-masking bridge"
    )
    parser.add_argument("--db", type=Path, help="Path to SQLite shareholding registry DB")
    parser.add_argument("--ticker", type=str, help="Single ticker symbol to extract")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    parser.add_argument(
        "--healthcheck",
        action="store_true",
        help="Run self-contained read-only masking check",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.healthcheck:
        return _run_healthcheck(emit_json=args.json)

    if args.db is None:
        parser.error("--db is required unless --healthcheck is specified")

    logger = StructuredAuditLogger()
    with ShareholdingRegistryBridge(args.db, audit_logger=logger) as bridge:
        if args.ticker:
            output: object = bridge.extract_freefloat(args.ticker)
        else:
            output = bridge.extract_all()

    if args.json:
        print(json.dumps(output, indent=2))
    else:
        print(json.dumps(output))
    return 0


if __name__ == "__main__":
    sys.exit(main())
