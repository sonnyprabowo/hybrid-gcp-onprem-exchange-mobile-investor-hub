"""Documentation, SVG contrast/hygiene, Mermaid ADR/Runbook, and IaC-TCO parity tests."""

from __future__ import annotations

import csv
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
README_PATH = REPO_ROOT / "README.md"
DOCS_DIR = REPO_ROOT / "docs"
ASSETS_DIR = DOCS_DIR / "assets"
ADR_DIR = DOCS_DIR / "adr"
RUNBOOKS_DIR = DOCS_DIR / "runbooks"
TCO_CSV_PATH = DOCS_DIR / "tco-cost-model.csv"
INFRA_DIR = REPO_ROOT / "infra"

EXPECTED_ADRS = (
    "ADR-001-hybrid-ncc-havpn-psc.md",
    "ADR-002-polyglot-rust-go-expo.md",
    "ADR-003-clickhouse-atlas-psc-isolation.md",
)
EXPECTED_RUNBOOKS = (
    "RB-01-bgp-failover-and-dr-promotion.md",
    "RB-02-redpanda-24h-replay-and-psc-fallback.md",
)
EXPECTED_PROOF_LINKS = (
    "docs/proof/offline-verification.md",
    "docs/proof/rea-hardening-audit.md",
    "docs/proof/a11y-and-replica-parity.md",
    "docs/proof/repo-hygiene-check.md",
    "docs/proof/manual-a11y-walkthrough.md",
    "docs/proof/live-cloud-drill.md",
)
EXPECTED_CSV_HEADER = [
    "plane",
    "service",
    "region_or_scope",
    "sizing_assumption",
    "monthly_usd_prod",
    "monthly_usd_offline_ci",
    "monthly_usd_sandbox_cap",
]


def _read_utf8_lf_no_bom(path: Path) -> str:
    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), f"{path} must not contain a UTF-8 BOM"
    assert b"\r" not in raw, f"{path} must use LF line endings only"
    return raw.decode("utf-8")


def _wcag_ratio(fg_hex: str, bg_hex: str) -> float:
    def _lum(hx: str) -> float:
        hx = hx.lstrip("#")
        rgb = [int(hx[i : i + 2], 16) / 255.0 for i in (0, 2, 4)]
        lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    la, lb = _lum(fg_hex), _lum(bg_hex)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def test_readme_structure_word_limit_badges_and_links() -> None:
    """Verify README length, authentic badges, <picture> switcher, and all required links."""
    assert README_PATH.is_file(), "Missing root README.md"
    text = _read_utf8_lf_no_bom(README_PATH)
    lines = text.splitlines()
    words = re.findall(r"\S+", text)

    assert len(lines) <= 160, f"README exceeds 160 lines: {len(lines)}"
    assert len(words) <= 1800, f"README exceeds 1800 words: {len(words)}"

    top_section = "\n".join(lines[:10])
    badge_matches = re.findall(r"\[!\[[^\]]+\]\([^)]+\)\]\([^)]+\)", top_section)
    assert 1 <= len(badge_matches) <= 4, f"Expected 1..4 top badges, found {len(badge_matches)}"
    assert len(badge_matches) == 2
    assert "ci-validate-lint.yml" in top_section
    assert "(LICENSE)" in top_section

    top_quarter = "\n".join(lines[: max(1, len(lines) // 4)])
    assert "<picture>" in top_quarter and "</picture>" in top_quarter
    assert 'media="(prefers-color-scheme: dark)"' in top_quarter
    assert 'srcset="docs/assets/architecture-dark.svg"' in top_quarter
    assert 'media="(prefers-color-scheme: light)"' in top_quarter
    assert 'srcset="docs/assets/architecture-light.svg"' in top_quarter

    for proof_link in EXPECTED_PROOF_LINKS:
        assert proof_link in text, f"README missing link to {proof_link}"
    for adr in EXPECTED_ADRS:
        assert f"docs/adr/{adr}" in text, f"README missing link to docs/adr/{adr}"
    for rb in EXPECTED_RUNBOOKS:
        assert f"docs/runbooks/{rb}" in text, f"README missing link to docs/runbooks/{rb}"
    assert "docs/tco-cost-model.csv" in text
    assert "(LICENSE)" in text and (REPO_ROOT / "LICENSE").is_file()


def test_svg_assets_hygiene_and_wcag_contrast() -> None:
    """Verify strictly 2 SVGs with valid XML, zero scripts/external URLs, and GitHub dark compliance."""
    svgs = sorted(ASSETS_DIR.glob("*.svg"))
    assert len(svgs) <= 4 and len(svgs) == 2, f"Expected strictly 2 SVGs, found {[s.name for s in svgs]}"
    assert {s.name for s in svgs} == {"architecture-light.svg", "architecture-dark.svg"}

    for svg_path in svgs:
        raw = _read_utf8_lf_no_bom(svg_path)
        assert "<script" not in raw.lower(), f"{svg_path.name} must not contain <script>"
        assert "javascript:" not in raw.lower()
        urls = re.findall(r"https?://[^\s\"'<>]+", raw)
        non_w3c = [u for u in urls if not u.startswith("http://www.w3.org/")]
        assert non_w3c == [], f"{svg_path.name} has external non-W3C URLs: {non_w3c}"

        root = ET.fromstring(raw)
        assert root.attrib.get("role") == "img", f"{svg_path.name} missing role='img'"
        tags = {elem.tag.split("}")[-1] for elem in root.iter()}
        assert "title" in tags and "desc" in tags, f"{svg_path.name} missing <title> or <desc>"

    light_text = (ASSETS_DIR / "architecture-light.svg").read_text(encoding="utf-8")
    dark_text = (ASSETS_DIR / "architecture-dark.svg").read_text(encoding="utf-8")

    assert 'fill="#f5f5f5"' in light_text
    assert 'fill="#0d1117"' in dark_text
    assert 'fill="#161b22"' in dark_text
    assert "#2d3142" not in dark_text
    assert "#393e53" not in dark_text

    for fg in ("#f5f5f5", "#c9d1d9", "#9ecbff", "#f08a59"):
        for bg in ("#0d1117", "#161b22"):
            assert _wcag_ratio(fg, bg) >= 4.5, f"Contrast failed for {fg} on {bg}"


@pytest.mark.parametrize(
    ("directory", "filenames"),
    [
        (ADR_DIR, EXPECTED_ADRS),
        (RUNBOOKS_DIR, EXPECTED_RUNBOOKS),
    ],
)
def test_adr_and_runbook_mermaid_only(directory: Path, filenames: tuple[str, ...]) -> None:
    """Verify ADRs and Runbooks use native Mermaid flowchart TD and never embed SVGs or <picture>."""
    actual = sorted(p.name for p in directory.glob("*.md"))
    assert actual == sorted(filenames)

    for name in filenames:
        content = _read_utf8_lf_no_bom(directory / name)
        assert "```mermaid" in content, f"{name} missing Mermaid fence"
        assert "flowchart TD" in content, f"{name} must use flowchart TD"
        assert "<picture" not in content.lower(), f"{name} must not embed <picture>"
        assert ".svg" not in content.lower(), f"{name} must not reference .svg assets"
        for line in content.splitlines():
            stripped = line.strip()
            if stripped.startswith("subgraph "):
                assert re.match(r'^subgraph\s+[A-Za-z0-9_]+\s+\["[^"]+"\]$', stripped), (
                    f"{name} subgraph must use alphanumeric ID and double-quoted label: {stripped}"
                )


def test_tco_cost_model_bidirectional_infra_parity() -> None:
    """Verify docs/tco-cost-model.csv matches infra/ resources, regions, and FinOps caps."""
    assert TCO_CSV_PATH.is_file(), "Missing docs/tco-cost-model.csv"
    raw = _read_utf8_lf_no_bom(TCO_CSV_PATH)
    rows = list(csv.reader(raw.splitlines()))
    assert rows[0] == EXPECTED_CSV_HEADER

    data_rows = rows[1:]
    assert len(data_rows) >= 8
    planes = {r[0] for r in data_rows}
    assert planes == {"gcp", "ecosystem", "onprem"}

    prod_total = sum(float(r[4]) for r in data_rows)
    ci_total = sum(float(r[5]) for r in data_rows)
    sandbox_total = sum(float(r[6]) for r in data_rows)

    assert prod_total == pytest.approx(3310.0, abs=0.01)
    assert ci_total == pytest.approx(0.0, abs=0.01)
    assert sandbox_total <= 50.0
    assert sandbox_total == pytest.approx(50.0, abs=0.01)

    gcp_tf = "\n".join(p.read_text(encoding="utf-8") for p in sorted((INFRA_DIR / "gcp").glob("*.tf")))
    eco_tf = "\n".join(p.read_text(encoding="utf-8") for p in sorted((INFRA_DIR / "ecosystem").glob("*.tf")))
    onprem_tf = "\n".join(p.read_text(encoding="utf-8") for p in sorted((INFRA_DIR / "onprem").glob("*.tf")))

    # Bidirectional region & FinOps budget parity against infra/gcp/
    assert "us-central1" in gcp_tf and "us-central1" in raw
    assert "us-east4" in gcp_tf and "us-east4" in raw
    assert "default     = 50" in gcp_tf
    assert "threshold_percent = 0.20" in gcp_tf
    assert "threshold_percent = 0.50" in gcp_tf
    assert "threshold_percent = 1.00" in gcp_tf
    assert "$10/$25/$50" in raw
    assert "900 GB/mo" in raw

    # Bidirectional resource parity across all three infra planes
    for marker in ("google_container_cluster", "google_redis_instance", "google_network_connectivity_hub", "google_compute_forwarding_rule"):
        assert marker in gcp_tf
    for service_kw in ("GKE Autopilot", "Memorystore Redis", "NCC Hub", "Private Service Connect"):
        assert service_kw in raw

    assert "clickhouse_psc_spec" in eco_tf and "ClickHouse Cloud" in raw
    assert "mongodb_atlas_psc_spec" in eco_tf and "MongoDB Atlas" in raw
    assert "grafana_lgtm_helm_values" in eco_tf and "Grafana LGTM" in raw
    assert "frr_bfd_bgp_template" in onprem_tf and "FRR" in raw
    assert "redpanda_ring_buffer_config" in onprem_tf and "Redpanda" in raw


def test_public_markdown_and_docs_purity() -> None:
    """Verify zero banned public-markdown slop or internal rubric/path strings in docs."""
    slop_hex = (
        "64656c7665",
        "7461706573747279",
        "7365616d6c6573736c79",
        "67616d652d6368616e676572",
        "686f6c6973746963",
        "73796e65726779",
        "706172616d6f756e74",
        "7069766f74616c",
        "6d65746963756c6f75736c79",
        "667572746865726d6f7265",
        "6d6f72656f766572",
        "696e20636f6e636c7573696f6e",
        "776f727468206e6f74696e67",
    )
    slop_words = [bytes.fromhex(h).decode("ascii") for h in slop_hex]
    internal_patterns = (
        re.compile(r"\b(?:GR|CL|CG|DOD|FV|NEG|INV)-\d+\b"),
        re.compile(r"\b(?:TASK|COMP|REQ|RISK)-\d{3}\b"),
        re.compile(bytes.fromhex("7072642d656e67696e65").decode("ascii"), re.IGNORECASE),
        re.compile(bytes.fromhex("45766964656e6365204c6162656c").decode("ascii"), re.IGNORECASE),
        re.compile(r"[A-Za-z]:[/\\](?:Users|GD)[/\\]"),
    )

    targets = [README_PATH, TCO_CSV_PATH, *sorted(ADR_DIR.glob("*.md")), *sorted(RUNBOOKS_DIR.glob("*.md")), *sorted(ASSETS_DIR.glob("*.svg"))]
    for target in targets:
        content = target.read_text(encoding="utf-8")
        lower = content.lower()
        for word in slop_words:
            assert word not in lower, f"Banned slop '{word}' found in {target}"
        for pat in internal_patterns:
            m = pat.search(content)
            assert m is None, f"Internal/local token '{m.group(0)}' found in {target}"
