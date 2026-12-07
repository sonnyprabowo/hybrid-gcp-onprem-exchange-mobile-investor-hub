# Accessibility & Visual-Parity Proof Report

## Scope
This report records the design-token contrast, clean-room brand sweep, store listing lint, weighted feature parity, synthetic screenshot layout diff, and WCAG 2.2 AA accessibility verification for **Archipelago Investor Hub**.

## 1. Design-Token WCAG 2.2 AA Contrast (`replica/tokens.json`)
- Verified **33** foreground/background color pairs across Dark (`#0d1117` / `#161b22` / `#21262d` / `#f0f6fc` / `#c9d1d9` / `#f08a59` / `#739fdf`) and Light (`#f5f5f5` / `#ffffff` / `#e5e7eb` / `#111827` / `#374151` / `#1d4ed8`) themes.
- All normal text pairs meet or exceed **4.5:1**; all UI/focus/border pairs meet or exceed **3.0:1**.
- Result: **33 pairs, 0 failing AA** (exit code `0`).

## 2. Clean-Room Brand Sweep
- Executed brand, domain, and color sweep across the repository against the avoided third-party exchange and brokerage brands/domains configured in `replica/store-listing.json`.
- All domain references use `mobile.example.com` and synthetic tickers (`ACME`, `NOVA`, `HELIOS`).
- Result: **0 hits** (exit code `0`).

## 3. Store Listing Lint (`replica/store-listing.json`)
- Verified App Store (`name`: 24/30, `subtitle`: 29/30, `promotional_text`: 114/170, `description`: 812/4000, `keywords`: 75/100, `whats_new`: 149/4000) and Google Play (`title`: 24/30, `short_description`: 70/80, `full_description`: 572/4000) metadata.
- Result: **0 errors, 0 warnings** (exit code `0`).

## 4. Feature Parity (`replica/features.csv`) & Visual Layout Diff
- Weighted feature matrix (`must` = 3, `should` = 2, `could` = 1) scored **100.0 / 100** across 12 features with **10 of 10 must-have** capabilities complete (exit code `0`).
- Synthetic layout-mode `imgdiff` verification completed with exit code `0`.

## 5. Static Web/PWA WCAG 2.2 AA & Playwright E2E Spec
- Verified `app/mobile-investor-app/dist/index.html` exposes semantic `<main>`, `<nav>`, `<button>`, `aria-live="polite"` degraded-cache/status regions, `:focus-visible` outlines, valid `lang` attribute, and zero positive `tabindex` keyboard-trap anti-patterns.
- Authored `tests/e2e/investor-hub.spec.ts` using `@playwright/test` and `@axe-core/playwright` (`wcag2a`, `wcag2aa`, `wcag21a`, `wcag21aa`, `wcag22aa`) covering Running Tape, Sector Heatmap, Free-Float Explorer, `aria-live="polite"`, keyboard `Tab` navigation, and dark/light theme toggles.
- `pytest tests/test_replica_and_a11y.py -v` passed **5 / 5** tests (0 failed, 0 skipped).
