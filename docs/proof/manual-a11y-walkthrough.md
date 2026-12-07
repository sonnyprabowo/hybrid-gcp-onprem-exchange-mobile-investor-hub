# Manual Accessibility & Screen-Reader Walkthrough

- **Execution Status**: **Partial — Chrome CDP Keyboard & AX-Tree Executed (`10/10` PASS); Human AT Vocalization (`NVDA` / `VoiceOver` / `TalkBack`) Pending**
- **Target Application**: `app/mobile-investor-app/` (`Web/PWA` static build `dist/index.html`, `iOS` VoiceOver, `Android` TalkBack)
- **Accessibility Baseline**: WCAG 2.2 Level AA (`<= 0` critical/serious `@axe-core/playwright` violations, `>= 4.5:1` text contrast, `>= 3.0:1` UI/focus contrast, `>= 44x44` px target size, zero positive `tabindex` keyboard traps)
- **Related Automated Pre-Checks**: `tests/test_replica_and_a11y.py` (`5 / 5` passed), `tests/e2e/investor-hub.spec.ts` (Playwright + `@axe-core/playwright` wired in `ci-validate-lint.yml`), Chrome/158.0.8127.108 CDP keyboard + `Accessibility.getFullAXTree` verification (`2026-12-07T05:30:45Z`)

## Purpose

Automated DOM checks, `axe-core` rules, and Chrome CDP keyboard/AX-tree traversals confirm landmark structure, color contrast tokens, focus retention, target sizing, and `aria-live="polite"` markup, but cannot substitute for human listening checks of screen-reader phrasing cadence, rotor/swipe ergonomics, or touch exploration across real assistive technologies (`NVDA`, `VoiceOver`, `TalkBack`). This record captures both the executed browser keyboard/AX-tree walkthrough and the remaining manual AT sign-off checklist.

## Prerequisites

1. Build the static Web/PWA bundle and verify `dist/index.html` exists:
   ```bash
   cd app/mobile-investor-app && node scripts/build-web.mjs
   ```
   Serve locally over HTTP on `127.0.0.1:4173` (or open a staging build):
   ```bash
   python3 -m http.server 4173 --directory app/mobile-investor-app/dist
   ```
2. Prepare test environments:
   - **Desktop Keyboard + NVDA**: Windows or Chromium/Firefox with NVDA active.
   - **Desktop Keyboard + VoiceOver**: macOS Safari with VoiceOver (`Cmd+F5`).
   - **Mobile Touch + Screen Reader**: iOS VoiceOver (`iPhone`) and Android TalkBack (`Pixel` / Android emulator or device).
3. Test degraded stale banner URL query parameter (`?stale_as_of=2026-12-07T04:15:00Z`) and runtime toggle via browser console (`window.ArchipelagoHub.setStaleAsOf("2026-12-07T04:15:00Z")`).

## Walkthrough Protocol & Checklist

### 1. Keyboard-Only Navigation (Zero Traps & Visible Focus)

| Check ID | User Action | Expected Result | Observed Result | Pass/Fail |
|---|---|---|---|---|
| `KB-01` | Press `Tab` from initial page load | First focus lands on `#skip-link` ("Skip to main content") and becomes visibly outlined (`3px solid` `--focus-ring`) | Executed (`Chrome/158.0.8127.108` CDP): `#skip-link` focused at `left: 16px, top: 16px`, `188.94x48` px, `outline: 3px solid rgb(121, 192, 255)` (`--focus-ring`) | `[x]` |
| `KB-02` | Press `Enter` on `#skip-link` | Focus moves cleanly to `#main-content` without page scroll glitch | Executed (`Chrome/158.0.8127.108` CDP): `document.activeElement.id === "main-content"`, `scrollY === 0` | `[x]` |
| `KB-03` | `Tab` through header controls (`#theme-toggle`, `#locale-toggle`) and press `Space`/`Enter` | Theme toggles `#0d1117` Dark / `#f5f5f5` Light; locale toggles `en-US` / `pseudo-en` without clipping or horizontal overflow | Executed (`Chrome/158.0.8127.108` CDP): `rgb(13,17,23)` <-> `rgb(245,245,245)`, `en-US` <-> `pseudo-en`; `0` horizontal overflow at `1280x800` and `375x812` | `[x]` |
| `KB-04` | Focus `#primary-nav` `role="tablist"` and press `ArrowRight`, `ArrowLeft`, `Home`, `End` | Active tab updates `aria-selected="true"` and switches `#panel-view` across all 7 tabs (`Running Tape`, `Sector Heatmap`, `Free Float`, `Broker Flow`, `Watchlists`, `Alerts`, `Privacy`) | Executed (`Chrome/158.0.8127.108` CDP): all 7 tabs cycled cleanly with exclusive `aria-selected="true"` and updated `#panel-heading` | `[x]` |
| `KB-05` | `Tab` and `Shift+Tab` through Watchlists form (`#ticker-input`, `#add-ticker-btn`, `#save-watchlist-btn`, remove buttons) | Every interactive element receives a visible `:focus-visible` indicator and focus never loops or traps on any control | Executed (`Chrome/158.0.8127.108` CDP): zero traps, `3px solid` `:focus-visible` ring; post-fix focus restores to `#ticker-input` on add and next/prev `[data-remove-ticker]` on remove (`0` drops to `BODY`) | `[x]` |
| `KB-06` | `Tab` through Alerts & Privacy tabs (`#alert-rule-select`, `#alert-threshold-input`, `#create-alert-btn`, `#dsar-export-btn`, `#dsar-delete-btn`) | Native `<label>` associations announce clearly and controls meet `>= 44x44` px target size | Executed (`Chrome/158.0.8127.108` CDP): native `<label for>` AX names verified (`combobox "Rule type"`, `spinbutton "Threshold (bp)"`); `89 / 89` audited controls across all 7 tabs `>= 44x44` px (`0` undersized) | `[x]` |

### 2. Screen-Reader Landmarks & Live-Region Announcements

| Check ID | Assistive Technology | Action & Verification Target | Expected Announcement | Observed Result | Pass/Fail |
|---|---|---|---|---|---|
| `SR-01` | NVDA / VoiceOver | Open Landmarks / Elements rotor | Announces `<header>`, `<nav aria-label="Primary sections">`, and `<main aria-label="Investor analytics workspace">` | Chrome AX Tree PASS (`banner`, `navigation "Primary sections"`, `tablist`, `main "Investor analytics workspace"`); human NVDA/VoiceOver listening _Pending_ | `[ ]` |
| `SR-02` | NVDA / VoiceOver | Trigger degraded fallback (`?stale_as_of=2026-12-07T04:15:00Z` or `ArchipelagoHub.setStaleAsOf(...)`) | `#stale-banner` (`role="status"`, `aria-live="polite"`) announces `"Degraded cache active"` and formatted UTC timestamp without stealing keyboard focus | Chrome AX Tree PASS (`role="status"`, `live="polite"`, `"Dec 07, 2026, 04:15:00 UTC"`, focus stayed on `#tab-heatmap`); human NVDA/VoiceOver listening _Pending_ | `[ ]` |
| `SR-03` | NVDA / VoiceOver | Submit invalid ticker (`bad!`) or exceed 50-ticker watchlist cap | `#status-live` (`role="status"`, `aria-live="polite"`) announces validation error politely without interrupting mid-word | Chrome AX Tree PASS (`"Ticker must be 1 to 8 uppercase letters or digits."` & `"Watchlist cannot exceed 50 tickers."` in `role="status"` `live="polite"`); human AT listening _Pending_ | `[ ]` |
| `SR-04` | NVDA / VoiceOver | Navigate Sector Heatmap tile (`ACME`, `NOVA`, `HELIOS`) and press `Enter` | Announces ticker, sector, last price, percentage change, and switches cleanly to Free-Float table (`<th>` column headers read per cell) | Chrome AX Tree PASS (`"ACME in Technology, last price $146.85, change +3.42%"`, 3 `<th>` columnheaders, post-fix focus moves cleanly to `h2#panel-heading`); human AT listening _Pending_ | `[ ]` |
| `SR-05` | iOS VoiceOver | Swipe right/left across Running Tape, Heatmap, and Watchlists on Expo iOS build | Logical top-to-bottom reading order; all `Pressable` buttons expose `accessibilityRole` and `accessibilityLabel` | _Pending physical iOS device execution_ | `[ ]` |
| `SR-06` | Android TalkBack | Swipe right/left across Alert Manager and Privacy DSAR controls on Expo Android build | All touch targets `>= 44x44` dp; `accessibilityLiveRegion="polite"` announces stale banner and status changes | _Pending physical Android device execution_ | `[ ]` |

## Sign-Off Receipt

- **Browser Keyboard & AX-Tree Pre-Verification**: Executed `2026-12-07T05:30:45Z` on `Chrome/158.0.8127.108` (`10/10` structural/keyboard/AX-tree checks PASS, `89/89` controls `>= 44x44` px, `3` focus-retention defects caught and fixed: Heatmap drilldown -> `#panel-heading`, Watchlist add -> `#ticker-input`, Watchlist remove -> adjacent remove control)
- **Human AT Reviewer / QA Operator (`NVDA` / `VoiceOver` / `TalkBack`)**: `_Pending_`
- **Human AT Execution Date (UTC)**: `_Pending_`
- **Physical Device / AT Versions**: `_Pending_`
- **Overall Result**: `Partial — Keyboard & Chrome AX-Tree Verified; Human NVDA/VoiceOver/TalkBack Sign-Off Pending`
- **Blocking Defects Found**: `0 open (3 initial focus-drop-to-BODY defects remediated and re-verified on Chrome/158.0.8127.108)`
