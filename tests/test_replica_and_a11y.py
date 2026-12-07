"""Replica parity, store listing, design-token contrast, and WCAG 2.2 AA checks."""

import csv
import json
import re
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
REPLICA_DIR = REPO_ROOT / "replica"
WEB_APP_DIR = REPO_ROOT / "app" / "mobile-investor-app"
DIST_HTML = WEB_APP_DIR / "dist" / "index.html"
E2E_SPEC = REPO_ROOT / "tests" / "e2e" / "investor-hub.spec.ts"

HEX_RE = re.compile(r"^#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


def _parse_hex(value: str) -> tuple[int, int, int]:
    match = HEX_RE.match(value.strip())
    assert match, f"Invalid hex color: {value!r}"
    hex_str = match.group(1)
    if len(hex_str) == 3:
        hex_str = "".join(ch * 2 for ch in hex_str)
    return tuple(int(hex_str[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def _relative_luminance(rgb: tuple[int, int, int]) -> float:
    def _channel(val: int) -> float:
        srgb = val / 255.0
        return srgb / 12.92 if srgb <= 0.04045 else ((srgb + 0.055) / 1.055) ** 2.4

    r, g, b = (_channel(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast_ratio(fg: str, bg: str) -> float:
    l1 = _relative_luminance(_parse_hex(fg))
    l2 = _relative_luminance(_parse_hex(bg))
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def _flatten_colors(obj: object, prefix: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    if isinstance(obj, dict):
        for key, val in obj.items():
            if key.startswith("$") or key.startswith("_"):
                continue
            next_key = f"{prefix}-{key}" if prefix else key
            out.update(_flatten_colors(val, next_key))
    elif isinstance(obj, str) and HEX_RE.match(obj.strip()):
        out[prefix] = obj.strip()
    return out


def test_design_tokens_wcag_aa_contrast() -> None:
    tokens_path = REPLICA_DIR / "tokens.json"
    assert tokens_path.is_file(), "replica/tokens.json must exist"
    data = json.loads(tokens_path.read_text(encoding="utf-8"))

    colors = _flatten_colors(data.get("color", {}))
    pairs = data.get("pairs", [])
    assert len(pairs) >= 10, "Expected semantic dark and light contrast pairs"

    required_tokens = {
        "dark-bg": "#0d1117",
        "dark-surface": "#161b22",
        "dark-text": "#f0f6fc",
        "dark-text-muted": "#c9d1d9",
        "dark-accent-coral": "#f08a59",
        "dark-accent-blue": "#739fdf",
        "light-bg": "#f5f5f5",
        "light-surface": "#ffffff",
        "light-text": "#111827",
        "light-text-muted": "#374151",
    }
    for token_name, expected_hex in required_tokens.items():
        assert colors.get(token_name, "").lower() == expected_hex

    for pair in pairs:
        fg_name, bg_name = pair[0], pair[1]
        kind = pair[2] if len(pair) > 2 else "normal"
        threshold = 3.0 if kind in ("large", "ui") else 4.5
        ratio = _contrast_ratio(colors[fg_name], colors[bg_name])
        assert ratio >= threshold, (
            f"Contrast pair ({fg_name} on {bg_name}, {kind}) "
            f"failed WCAG 2.2 AA: {ratio:.2f}:1 < {threshold:.1f}:1"
        )


def test_feature_matrix_must_have_parity() -> None:
    csv_path = REPLICA_DIR / "features.csv"
    assert csv_path.is_file(), "replica/features.csv must exist"

    with csv_path.open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))

    assert len(rows) >= 8
    must_rows = [r for r in rows if r["priority"].strip().lower() == "must"]
    assert len(must_rows) >= 6
    for row in must_rows:
        assert row["clone"].strip().lower() in ("yes", "done"), (
            f"Must-have feature not complete: {row['feature']!r}"
        )


def test_store_listing_limits_and_clean_room_brand() -> None:
    listing_path = REPLICA_DIR / "store-listing.json"
    assert listing_path.is_file(), "replica/store-listing.json must exist"
    listing = json.loads(listing_path.read_text(encoding="utf-8"))

    avoid = [a.lower() for a in listing.get("avoid", [])]
    app_store = listing["app_store"]
    google_play = listing["google_play"]

    assert 1 <= len(app_store["name"]) <= 30
    assert 1 <= len(app_store["subtitle"]) <= 30
    assert 1 <= len(app_store["promotional_text"]) <= 170
    assert 1 <= len(app_store["description"]) <= 4000
    assert 1 <= len(app_store["keywords"]) <= 100
    assert ", " not in app_store["keywords"]

    assert 1 <= len(google_play["title"]) <= 30
    assert 1 <= len(google_play["short_description"]) <= 80
    assert 1 <= len(google_play["full_description"]) <= 4000

    combined_text = json.dumps({"app_store": app_store, "google_play": google_play}).lower()
    for forbidden in avoid:
        assert not re.search(rf"(?<!\w){re.escape(forbidden)}(?!\w)", combined_text), (
            f"Avoided brand term found in store listing: {forbidden!r}"
        )
    assert "archipelago investor hub" in combined_text
    assert "mobile.example.com" in combined_text


def test_built_web_html_wcag_semantics() -> None:
    if not DIST_HTML.is_file():
        subprocess.run(
            ["node", "scripts/build-web.mjs"],
            cwd=WEB_APP_DIR,
            check=True,
        )
    html = DIST_HTML.read_text(encoding="utf-8")

    assert re.search(r'<html\b[^>]*\blang=["\']en(?:-US)?["\']', html), "Missing valid html lang"
    assert "<main" in html and "</main>" in html, "Missing semantic <main> landmark"
    assert "<nav" in html and "</nav>" in html, "Missing semantic <nav> landmark"
    assert "<button" in html, "Missing semantic <button> controls"
    assert 'aria-live="polite"' in html, "Missing aria-live='polite' status/stale region"
    assert ":focus-visible" in html, "Missing :focus-visible outline rule"
    assert not re.search(r'tabindex=["\']?[1-9]\d*', html, re.IGNORECASE), (
        "Positive tabindex anti-pattern detected"
    )


def test_playwright_e2e_spec_covers_axe_and_core_flows() -> None:
    assert E2E_SPEC.is_file(), "tests/e2e/investor-hub.spec.ts must exist"
    spec_text = E2E_SPEC.read_text(encoding="utf-8")

    assert "@axe-core/playwright" in spec_text
    assert "AxeBuilder" in spec_text
    assert "wcag22aa" in spec_text
    assert "Running Tape" in spec_text or "#tab-tape" in spec_text
    assert "Sector Heatmap" in spec_text or "#tab-heatmap" in spec_text
    assert "Free-Float" in spec_text or "#tab-freeFloat" in spec_text
    assert 'aria-live' in spec_text
    assert 'keyboard.press("Tab")' in spec_text
