"""Tests for the sovereign read-only shareholding registry PII-masking bridge."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
BRIDGE_DIR = REPO_ROOT / "app" / "registry-mask-bridge"
INIT_PATH = BRIDGE_DIR / "__init__.py"
MASKER_PATH = BRIDGE_DIR / "masker.py"
MAIN_PATH = BRIDGE_DIR / "main.py"
DOCKERFILE_PATH = BRIDGE_DIR / "Dockerfile"

PKG_SPEC = importlib.util.spec_from_file_location(
    "registry_mask_bridge",
    INIT_PATH,
    submodule_search_locations=[str(BRIDGE_DIR)],
)
assert PKG_SPEC is not None and PKG_SPEC.loader is not None
bridge_pkg = importlib.util.module_from_spec(PKG_SPEC)
sys.modules["registry_mask_bridge"] = bridge_pkg
PKG_SPEC.loader.exec_module(bridge_pkg)

MAIN_SPEC = importlib.util.spec_from_file_location("registry_mask_bridge.main", MAIN_PATH)
assert MAIN_SPEC is not None and MAIN_SPEC.loader is not None
bridge_main = importlib.util.module_from_spec(MAIN_SPEC)
sys.modules["registry_mask_bridge.main"] = bridge_main
MAIN_SPEC.loader.exec_module(bridge_main)


SYNTHETIC_SHAREHOLDERS = [
    # ACME: 100,000 total shares
    # Retail (<1% each): 100 + 250 + 400 + 250 = 1,000 shares -> 1.0% across 4 holders
    (
        "H-001",
        "ACME",
        "retail",
        100,
        "Alice Mercer",
        "NID-8841201",
        "111-22-3333",
        "14 Oak Lane, Metro",
        "ACCT-770011",
        "alice.mercer@example.test",
        "+1-555-201-4401",
    ),
    (
        "H-002",
        "ACME",
        "retail",
        250,
        "Bruno Castellano",
        "NID-8841202",
        "222-33-4444",
        "88 Pine Ave, Metro",
        "ACCT-770012",
        "bruno.c@example.test",
        "+1-555-201-4402",
    ),
    (
        "H-003",
        "ACME",
        "retail",
        400,
        "Chandra Patel",
        "NID-8841203",
        "333-44-5555",
        "9 Cedar Rd, Harbor",
        "ACCT-770013",
        "chandra.p@example.test",
        "+1-555-201-4403",
    ),
    (
        "H-004",
        "ACME",
        "retail",
        250,
        "Dina Kowalski",
        "NID-8841204",
        "444-55-6666",
        "302 Birch Blvd, Harbor",
        "ACCT-770014",
        "dina.k@example.test",
        "+1-555-201-4404",
    ),
    # Institutional (1%..5% each): 2,000 (2%) + 4,000 (4%) = 6,000 shares -> 6.0% across 2 holders
    (
        "H-005",
        "ACME",
        "institutional",
        2000,
        "Northstar Asset Mgmt",
        "CORP-9901",
        "555-66-7777",
        "500 Finance Plaza",
        "ACCT-880001",
        "ops@northstar.example.test",
        "+1-555-301-8801",
    ),
    (
        "H-006",
        "ACME",
        "institutional",
        4000,
        "Meridian Index Fund",
        "CORP-9902",
        "666-77-8888",
        "700 Exchange Tower",
        "ACCT-880002",
        "custody@meridian.example.test",
        "+1-555-301-8802",
    ),
    # Strategic (>5% each): 23,000 (23%) + 70,000 (70%) = 93,000 shares -> 93.0% across 2 holders
    (
        "H-007",
        "ACME",
        "strategic",
        23000,
        "Archipelago Holdings Corp",
        "STRAT-101",
        "777-88-9999",
        "1 Sovereign Way",
        "ACCT-990001",
        "treasury@archipelago.example.test",
        "+1-555-401-9901",
    ),
    (
        "H-008",
        "ACME",
        "strategic",
        70000,
        "Helios Sovereign Trust",
        "STRAT-102",
        "888-99-0000",
        "2 Sovereign Way",
        "ACCT-990002",
        "trust@helios.example.test",
        "+1-555-401-9902",
    ),
]


def _build_temp_registry_db(db_path: Path) -> list[str]:
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            """
            CREATE TABLE issuers (
                ticker TEXT PRIMARY KEY,
                total_shares INTEGER NOT NULL,
                snapshot_date TEXT NOT NULL
            );
            """
        )
        conn.execute(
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
        conn.execute("INSERT INTO issuers VALUES ('ACME', 100000, '2026-12-07');")
        conn.executemany(
            "INSERT INTO shareholders VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);",
            SYNTHETIC_SHAREHOLDERS,
        )
        conn.commit()
    finally:
        conn.close()

    pii_tokens: list[str] = []
    for row in SYNTHETIC_SHAREHOLDERS:
        pii_tokens.extend(str(val) for val in row[4:])
    return pii_tokens


@pytest.mark.parametrize(
    "artifact_path",
    [INIT_PATH, MASKER_PATH, MAIN_PATH, DOCKERFILE_PATH, Path(__file__).resolve()],
)
def test_file_encoding_utf8_no_bom_and_lf(artifact_path: Path) -> None:
    """All registry-mask-bridge files use UTF-8 without BOM and LF endings."""
    raw = artifact_path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert b"\r\n" not in raw


def test_dockerfile_non_root_and_stdlib_healthcheck() -> None:
    """Dockerfile runs as non-root UID 10001 with zero curl/wget and stdlib healthcheck."""
    text = DOCKERFILE_PATH.read_text(encoding="utf-8")
    lower = text.lower()
    assert "from python:3.12-slim" in lower
    assert "10001" in text
    assert "user 10001" in lower
    assert "curl" not in lower
    assert "wget" not in lower
    assert "healthcheck" in lower
    assert "--healthcheck" in text


def test_masking_aggregates_buckets_with_zero_pii_leakage(tmp_path: Path) -> None:
    """Extractor aggregates free-float buckets accurately with zero PII in payload or logs."""
    db_file = tmp_path / "registry.sqlite"
    pii_tokens = _build_temp_registry_db(db_file)
    detector = bridge_pkg.PIILeakageDetector(forbidden_tokens=pii_tokens)
    audit_logger = bridge_pkg.StructuredAuditLogger(detector=detector)

    with bridge_pkg.ShareholdingRegistryBridge(
        db_file, detector=detector, audit_logger=audit_logger
    ) as bridge:
        result = bridge.extract_freefloat("ACME")

    assert result["exchange"] == "ARCHIPELAGO-EX"
    assert result["ticker"] == "ACME"
    assert result["snapshot_date"] == "2026-12-07"
    assert result["stale"] is False
    assert result["stale_as_of"] is None

    buckets_by_name = {b["tier_bucket"]: b for b in result["buckets"]}
    assert set(buckets_by_name.keys()) == {
        "retail_under_1pct",
        "institutional_1_to_5pct",
        "strategic_over_5pct",
    }
    assert buckets_by_name["retail_under_1pct"] == {
        "tier_bucket": "retail_under_1pct",
        "holder_count": 4,
        "share_pct": 1.0,
    }
    assert buckets_by_name["institutional_1_to_5pct"] == {
        "tier_bucket": "institutional_1_to_5pct",
        "holder_count": 2,
        "share_pct": 6.0,
    }
    assert buckets_by_name["strategic_over_5pct"] == {
        "tier_bucket": "strategic_over_5pct",
        "holder_count": 2,
        "share_pct": 93.0,
    }
    assert sum(b["share_pct"] for b in result["buckets"]) == pytest.approx(100.0)

    serialized_payload = json.dumps(result)
    serialized_logs = audit_logger.to_json_lines()
    assert len(audit_logger.records) == 1
    assert audit_logger.records[0]["total_holders"] == 8

    for token in pii_tokens:
        assert token not in serialized_payload
        assert token not in serialized_logs
    for pii_key in bridge_pkg.PII_FIELD_NAMES:
        assert pii_key not in serialized_payload
        assert pii_key not in serialized_logs


def test_readonly_sqlite_rejects_insert_update_delete(tmp_path: Path) -> None:
    """Read-only SQLite connection fails closed with OperationalError on any mutation."""
    db_file = tmp_path / "readonly_registry.sqlite"
    _build_temp_registry_db(db_file)

    with bridge_pkg.ShareholdingRegistryBridge(db_file) as bridge:
        with pytest.raises(sqlite3.OperationalError):
            bridge.conn.execute(
                """
                INSERT INTO shareholders VALUES (
                    'H-999', 'ACME', 'retail', 1, 'Rogue', 'X', '000-00-0000',
                    'Nowhere', 'ACCT-0', 'rogue@example.test', '+1-555-000-0000'
                );
                """
            )
        with pytest.raises(sqlite3.OperationalError):
            bridge.conn.execute(
                "UPDATE shareholders SET shares_held = 999999 WHERE holder_id = 'H-001';"
            )
        with pytest.raises(sqlite3.OperationalError):
            bridge.conn.execute("DELETE FROM shareholders WHERE holder_id = 'H-001';")


def test_pii_leakage_detector_blocks_keys_and_raw_tokens() -> None:
    """Detector fails closed when either PII field keys or raw PII strings appear."""
    detector = bridge_pkg.PIILeakageDetector(forbidden_tokens=["Alice Mercer", "ACCT-770011"])

    with pytest.raises(bridge_pkg.PIILeakageError, match="forbidden PII key"):
        detector.assert_clean({"ticker": "ACME", "national_id": "REDACTED"})

    with pytest.raises(bridge_pkg.PIILeakageError, match="email pattern"):
        detector.assert_clean({"note": "contact alice.mercer@example.test"})

    with pytest.raises(bridge_pkg.PIILeakageError, match="raw PII token"):
        detector.assert_clean({"note": "holder Alice Mercer"})


def test_cli_json_and_healthcheck(tmp_path: Path) -> None:
    """CLI extracts masked JSON from temp SQLite DB and passes self-healthcheck."""
    hc = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(MAIN_PATH), "--healthcheck", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert hc.returncode == 0
    assert json.loads(hc.stdout)["read_only"] is True

    db_file = tmp_path / "cli_registry.sqlite"
    pii_tokens = _build_temp_registry_db(db_file)

    proc = subprocess.run(
        [
            sys.executable,
            "-B",
            "-X",
            "utf8",
            str(MAIN_PATH),
            "--db",
            str(db_file),
            "--ticker",
            "ACME",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    parsed = json.loads(proc.stdout)
    assert parsed["ticker"] == "ACME"
    assert len(parsed["buckets"]) == 3
    for token in pii_tokens:
        assert token not in proc.stdout
