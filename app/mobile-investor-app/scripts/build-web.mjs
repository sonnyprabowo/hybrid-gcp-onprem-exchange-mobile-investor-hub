import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const appRoot = path.resolve(__dirname, "..");
const distDir = path.join(appRoot, "dist");

const enUS = JSON.parse(
  fs.readFileSync(path.join(appRoot, "locales", "en-US.json"), "utf8")
);
const pseudoEn = JSON.parse(
  fs.readFileSync(path.join(appRoot, "locales", "pseudo-en.json"), "utf8")
);

fs.mkdirSync(distDir, { recursive: true });

const manifest = {
  name: "Archipelago Investor Hub",
  short_name: "Archipelago",
  description: "Read-only exchange market analytics, investor watchlists, and alerts.",
  start_url: "/",
  scope: "/",
  display: "standalone",
  theme_color: "#0d1117",
  background_color: "#0d1117",
  icons: [],
};

const indexHtml = `<!DOCTYPE html>
<html lang="en" data-theme="dark">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <meta name="theme-color" content="#0d1117" />
  <title>Archipelago Investor Hub</title>
  <link rel="manifest" href="./manifest.json" />
  <style>
    :root,
    [data-theme="dark"] {
      --bg: #0d1117;
      --fg: #f0f6fc;
      --fg-muted: #c9d1d9;
      --surface: #161b22;
      --surface-alt: #21262d;
      --border: #30363d;
      --accent: #58a6ff;
      --accent-fg: #0d1117;
      --positive: #3fb950;
      --negative: #ff7b72;
      --warn-bg: #2b2100;
      --warn-fg: #f0f6fc;
      --warn-border: #d29922;
      --focus-ring: #79c0ff;
    }

    [data-theme="light"] {
      --bg: #f5f5f5;
      --fg: #111827;
      --fg-muted: #374151;
      --surface: #ffffff;
      --surface-alt: #e5e7eb;
      --border: #6b7280;
      --accent: #1d4ed8;
      --accent-fg: #ffffff;
      --positive: #15803d;
      --negative: #b91c1c;
      --warn-bg: #fef3c7;
      --warn-fg: #111827;
      --warn-border: #b45309;
      --focus-ring: #1d4ed8;
    }

    * {
      box-sizing: border-box;
    }

    body {
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background-color: var(--bg);
      color: var(--fg);
      line-height: 1.5;
    }

    .skip-link {
      position: absolute;
      left: -9999px;
      top: 0;
      padding: 0.75rem 1rem;
      background: var(--accent);
      color: var(--accent-fg);
      font-weight: 700;
      z-index: 100;
      text-decoration: none;
      border-radius: 0.375rem;
    }

    .skip-link:focus {
      left: 1rem;
      top: 1rem;
      outline: 3px solid var(--focus-ring);
      outline-offset: 2px;
    }

    :focus-visible {
      outline: 3px solid var(--focus-ring);
      outline-offset: 2px;
    }

    .shell {
      max-width: 1040px;
      margin: 0 auto;
      padding: 1rem;
      display: grid;
      gap: 1rem;
    }

    .header-card,
    .panel {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 0.625rem;
      padding: 1rem;
    }

    .header-top {
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 0.75rem;
    }

    .subtitle {
      color: var(--fg-muted);
      margin: 0.25rem 0 0;
    }

    .toolbar {
      display: flex;
      flex-wrap: wrap;
      gap: 0.5rem;
    }

    button,
    input,
    select {
      font: inherit;
      min-height: 44px;
      min-width: 44px;
      border-radius: 0.5rem;
      border: 1px solid var(--border);
      padding: 0.5rem 0.875rem;
    }

    button {
      cursor: pointer;
      background: var(--surface-alt);
      color: var(--fg);
      font-weight: 600;
    }

    button[aria-selected="true"],
    button.primary {
      background: var(--accent);
      color: var(--accent-fg);
      border-color: var(--accent);
    }

    button.danger {
      color: var(--negative);
      border-color: var(--negative);
    }

    input,
    select {
      background: var(--bg);
      color: var(--fg);
    }

    .nav-tabs {
      display: flex;
      flex-wrap: wrap;
      gap: 0.5rem;
    }

    .stale-banner {
      background: var(--warn-bg);
      color: var(--warn-fg);
      border: 2px solid var(--warn-border);
      border-radius: 0.625rem;
      padding: 0.875rem 1rem;
    }

    .status-live {
      min-height: 1.5rem;
      color: var(--fg-muted);
    }

    .grid-list {
      display: grid;
      gap: 0.625rem;
    }

    .row-card {
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 0.75rem;
      padding: 0.75rem;
      border: 1px solid var(--border);
      border-radius: 0.5rem;
      background: var(--surface-alt);
    }

    .pos { color: var(--positive); font-weight: 700; }
    .neg { color: var(--negative); font-weight: 700; }

    table {
      width: 100%;
      border-collapse: collapse;
    }

    th,
    td {
      text-align: left;
      padding: 0.625rem;
      border-bottom: 1px solid var(--border);
    }

    .form-row {
      display: flex;
      flex-wrap: wrap;
      gap: 0.5rem;
      align-items: center;
      margin-bottom: 0.75rem;
    }
  </style>
</head>
<body>
  <a class="skip-link" href="#main-content" id="skip-link">Skip to main content</a>
  <div class="shell">
    <header class="header-card">
      <div class="header-top">
        <div>
          <h1 id="app-title" style="margin:0;font-size:1.5rem;">Archipelago Investor Hub</h1>
          <p id="app-subtitle" class="subtitle">Read-only market analytics and investor watchlists</p>
        </div>
        <div class="toolbar">
          <button type="button" id="theme-toggle" aria-label="Dark - Switch theme">Dark</button>
          <button type="button" id="locale-toggle" aria-label="en-US - Switch language">en-US</button>
        </div>
      </div>
    </header>

    <section id="stale-banner" class="stale-banner" role="status" aria-live="polite" hidden>
      <strong id="stale-title">Degraded cache active</strong>
      <p id="stale-message" style="margin:0.25rem 0 0;"></p>
    </section>

    <nav id="primary-nav" aria-label="Primary sections">
      <div class="nav-tabs" role="tablist" aria-label="Primary sections">
        <button type="button" role="tab" id="tab-tape" aria-selected="true" data-tab="tape">Running Tape</button>
        <button type="button" role="tab" id="tab-heatmap" aria-selected="false" data-tab="heatmap">Sector Heatmap</button>
        <button type="button" role="tab" id="tab-freeFloat" aria-selected="false" data-tab="freeFloat">Free Float</button>
        <button type="button" role="tab" id="tab-brokerFlow" aria-selected="false" data-tab="brokerFlow">Broker Flow</button>
        <button type="button" role="tab" id="tab-watchlists" aria-selected="false" data-tab="watchlists">Watchlists</button>
        <button type="button" role="tab" id="tab-alerts" aria-selected="false" data-tab="alerts">Alerts</button>
        <button type="button" role="tab" id="tab-privacy" aria-selected="false" data-tab="privacy">Privacy</button>
      </div>
    </nav>

    <div id="status-live" class="status-live" role="status" aria-live="polite"></div>

    <main id="main-content" tabindex="-1" aria-label="Investor analytics workspace">
      <section class="panel" id="panel-view"></section>
    </main>
  </div>
  <script src="./app.bundle.js" defer></script>
</body>
</html>
`;

const bundleJs = `(function () {
  "use strict";

  var LOCALES = ${JSON.stringify({ "en-US": enUS, "pseudo-en": pseudoEn }, null, 2)};
  var APP_CHECK_HEADER = "X-Firebase-AppCheck";
  var MAX_WATCHLIST_TICKERS = 50;
  var TICKER_PATTERN = /^[A-Z0-9]{1,8}$/;
  var API_BASE_URL = "https://mobile.example.com";

  var HEATMAP_ITEMS = [
    { ticker: "ACME", sector: "Technology", open_bp: 14200, last_bp: 14685, vol: 1842500, turnover_bp: 27057112500, updated_at: "2026-12-07T04:00:00Z" },
    { ticker: "NOVA", sector: "Energy", open_bp: 8850, last_bp: 8690, vol: 964200, turnover_bp: 8378898000, updated_at: "2026-12-07T04:00:00Z" },
    { ticker: "HELIOS", sector: "Industrials", open_bp: 21340, last_bp: 21910, vol: 512800, turnover_bp: 11235448000, updated_at: "2026-12-07T04:00:00Z" }
  ];

  var FREE_FLOAT_BY_TICKER = {
    ACME: [
      { tier_bucket: "Institutional (>5%)", holder_count: 14, share_pct: 48.5 },
      { tier_bucket: "Asset Managers (1-5%)", holder_count: 39, share_pct: 31.2 },
      { tier_bucket: "Retail Aggregated (<1%)", holder_count: 18420, share_pct: 20.3 }
    ],
    NOVA: [
      { tier_bucket: "Institutional (>5%)", holder_count: 11, share_pct: 52.0 },
      { tier_bucket: "Asset Managers (1-5%)", holder_count: 27, share_pct: 28.4 },
      { tier_bucket: "Retail Aggregated (<1%)", holder_count: 9310, share_pct: 19.6 }
    ],
    HELIOS: [
      { tier_bucket: "Institutional (>5%)", holder_count: 9, share_pct: 44.1 },
      { tier_bucket: "Asset Managers (1-5%)", holder_count: 31, share_pct: 34.7 },
      { tier_bucket: "Retail Aggregated (<1%)", holder_count: 12150, share_pct: 21.2 }
    ]
  };

  var BROKER_FLOW_BY_TICKER = {
    ACME: [
      { broker_bucket: "Tier-A Clearing", buy_vol: 642000, sell_vol: 510000, net_vol: 132000, net_value_bp: 1938420000 },
      { broker_bucket: "Regional Custody", buy_vol: 310000, sell_vol: 355000, net_vol: -45000, net_value_bp: -660825000 },
      { broker_bucket: "Retail Direct", buy_vol: 215000, sell_vol: 189000, net_vol: 26000, net_value_bp: 381810000 }
    ],
    NOVA: [
      { broker_bucket: "Tier-A Clearing", buy_vol: 280000, sell_vol: 334000, net_vol: -54000, net_value_bp: -469260000 },
      { broker_bucket: "Regional Custody", buy_vol: 195000, sell_vol: 171000, net_vol: 24000, net_value_bp: 208560000 }
    ],
    HELIOS: [
      { broker_bucket: "Tier-A Clearing", buy_vol: 221000, sell_vol: 164000, net_vol: 57000, net_value_bp: 1248870000 },
      { broker_bucket: "Retail Direct", buy_vol: 98000, sell_vol: 89000, net_vol: 9000, net_value_bp: 197190000 }
    ]
  };

  var state = {
    theme: "dark",
    locale: "en-US",
    activeTab: "tape",
    sectorFilter: "ALL",
    selectedTicker: "ACME",
    stale_as_of: null,
    watchlist: { id: "wl-core", name: "Core Watchlist", tickers: ["ACME", "NOVA", "HELIOS"], version: 1 },
    alerts: [
      { id: "al-acme-1", ticker: "ACME", rule_type: "price_above", threshold_bp: 15000, active: true, version: 1 }
    ],
    statusMessage: "",
    appCheckToken: null,
    bearerToken: null
  };

  function resolveIntlLocale(locale) {
    return locale === "pseudo-en" ? "en-US" : locale;
  }

  function t(key, params) {
    var bundle = LOCALES[state.locale] || LOCALES["en-US"];
    var template = bundle[key] || LOCALES["en-US"][key] || key;
    var values = params || {};
    return template.replace(/\\{([a-zA-Z0-9_]+)\\}/g, function (_, name) {
      return Object.prototype.hasOwnProperty.call(values, name) ? String(values[name]) : "{" + name + "}";
    });
  }

  function formatCurrencyBp(bp) {
    return new Intl.NumberFormat(resolveIntlLocale(state.locale), {
      style: "currency",
      currency: "USD",
      minimumFractionDigits: 2,
      maximumFractionDigits: 2
    }).format(bp / 100);
  }

  function formatPercent(ratio) {
    return new Intl.NumberFormat(resolveIntlLocale(state.locale), {
      style: "percent",
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
      signDisplay: "exceptZero"
    }).format(ratio);
  }

  function formatVolume(vol) {
    return new Intl.NumberFormat(resolveIntlLocale(state.locale), {
      maximumFractionDigits: 0
    }).format(vol);
  }

  function formatUtcTimestamp(isoString) {
    var date = new Date(isoString);
    if (Number.isNaN(date.getTime())) {
      return isoString;
    }
    return new Intl.DateTimeFormat(resolveIntlLocale(state.locale), {
      year: "numeric",
      month: "short",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false,
      timeZone: "UTC"
    }).format(date) + " UTC";
  }

  function buildAttestedHeaders(requireAuth) {
    var appCheckToken = typeof state.appCheckToken === "string" ? state.appCheckToken.trim() : "";
    if (!appCheckToken) {
      throw new Error(t("errors.appCheckRequired"));
    }
    var headers = { Accept: "application/json" };
    headers[APP_CHECK_HEADER] = appCheckToken;
    if (requireAuth) {
      var bearer = typeof state.bearerToken === "string" ? state.bearerToken.trim() : "";
      if (!bearer) {
        throw new Error(t("errors.authRequired"));
      }
      headers["Authorization"] = "Bearer " + bearer;
    }
    return headers;
  }

  function attestedFetch(path, options) {
    var opts = options || {};
    var headers = buildAttestedHeaders(Boolean(opts.requireAuth));
    if (opts.body) {
      headers["Content-Type"] = "application/json";
    }
    return fetch(API_BASE_URL + path, {
      method: opts.method || "GET",
      headers: headers,
      body: opts.body
    });
  }

  function escapeHtml(text) {
    return String(text)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function renderChrome() {
    document.documentElement.setAttribute("data-theme", state.theme);
    var skipLink = document.getElementById("skip-link");
    var title = document.getElementById("app-title");
    var subtitle = document.getElementById("app-subtitle");
    var themeBtn = document.getElementById("theme-toggle");
    var localeBtn = document.getElementById("locale-toggle");
    var nav = document.getElementById("primary-nav");
    var main = document.getElementById("main-content");
    var staleBanner = document.getElementById("stale-banner");
    var staleTitle = document.getElementById("stale-title");
    var staleMessage = document.getElementById("stale-message");
    var statusLive = document.getElementById("status-live");

    if (skipLink) skipLink.textContent = t("a11y.skipToMain");
    if (title) title.textContent = t("app.title");
    if (subtitle) subtitle.textContent = t("app.subtitle");
    if (themeBtn) {
      var themeLabel = t(state.theme === "dark" ? "theme.dark" : "theme.light");
      themeBtn.textContent = themeLabel;
      themeBtn.setAttribute("aria-label", themeLabel + " - " + t("theme.toggleLabel"));
    }
    if (localeBtn) {
      var localeLabel = t(state.locale === "en-US" ? "locale.enUS" : "locale.pseudoEn");
      localeBtn.textContent = localeLabel;
      localeBtn.setAttribute("aria-label", localeLabel + " - " + t("locale.toggleLabel"));
    }
    if (nav) nav.setAttribute("aria-label", t("nav.landmarkLabel"));
    if (main) main.setAttribute("aria-label", t("a11y.mainRegionLabel"));

    var tabButtons = document.querySelectorAll("[role='tab']");
    tabButtons.forEach(function (btn) {
      var tabId = btn.getAttribute("data-tab");
      btn.setAttribute("aria-selected", state.activeTab === tabId ? "true" : "false");
      btn.textContent = t("nav." + tabId);
    });

    if (staleBanner && staleTitle && staleMessage) {
      if (state.stale_as_of) {
        staleBanner.hidden = false;
        staleTitle.textContent = t("stale.bannerTitle");
        staleMessage.textContent = t("stale.bannerMessage", { timestamp: formatUtcTimestamp(state.stale_as_of) });
      } else {
        staleBanner.hidden = true;
      }
    }

    if (statusLive) {
      statusLive.textContent = state.statusMessage;
    }
  }

  function renderView() {
    var panel = document.getElementById("panel-view");
    if (!panel) return;

    if (state.activeTab === "tape") {
      var tapeRows = HEATMAP_ITEMS.map(function (item) {
        var change = (item.last_bp - item.open_bp) / item.open_bp;
        var cls = change >= 0 ? "pos" : "neg";
        return '<div class="row-card"><strong>' + escapeHtml(item.ticker) + '</strong><span>' +
          escapeHtml(formatCurrencyBp(item.last_bp)) + '</span><span class="' + cls + '">' +
          escapeHtml(formatPercent(change)) + '</span><span>' + escapeHtml(formatVolume(item.vol)) + '</span></div>';
      }).join("");
      panel.innerHTML = '<h2 id="panel-heading" tabindex="-1">' + escapeHtml(t("tape.heading")) + '</h2><div class="grid-list" aria-label="' + escapeHtml(t("tape.ariaLabel")) + '">' + tapeRows + '</div>';
      return;
    }

    if (state.activeTab === "heatmap") {
      var sectors = ["ALL", "Technology", "Energy", "Industrials"];
      var filterBtns = sectors.map(function (sec) {
        var label = sec === "ALL" ? t("heatmap.allSectors") : sec;
        var selected = state.sectorFilter === sec ? "primary" : "";
        return '<button type="button" class="' + selected + '" data-sector="' + escapeHtml(sec) + '">' + escapeHtml(label) + '</button>';
      }).join("");
      var items = HEATMAP_ITEMS.filter(function (it) {
        return state.sectorFilter === "ALL" || it.sector === state.sectorFilter;
      });
      var tiles = items.map(function (item) {
        var change = (item.last_bp - item.open_bp) / item.open_bp;
        var cls = change >= 0 ? "pos" : "neg";
        var aria = t("heatmap.tileAria", {
          ticker: item.ticker,
          sector: item.sector,
          price: formatCurrencyBp(item.last_bp),
          change: formatPercent(change)
        });
        return '<button type="button" class="row-card" data-select-ticker="' + escapeHtml(item.ticker) + '" aria-label="' + escapeHtml(aria) + '">' +
          '<strong>' + escapeHtml(item.ticker) + ' (' + escapeHtml(item.sector) + ')</strong>' +
          '<span class="' + cls + '">' + escapeHtml(formatCurrencyBp(item.last_bp)) + ' (' + escapeHtml(formatPercent(change)) + ')</span></button>';
      }).join("");
      panel.innerHTML = '<h2 id="panel-heading" tabindex="-1">' + escapeHtml(t("heatmap.heading")) + '</h2><div class="form-row">' + filterBtns + '</div><div class="grid-list">' + tiles + '</div>';
      return;
    }

    if (state.activeTab === "freeFloat") {
      var buckets = FREE_FLOAT_BY_TICKER[state.selectedTicker] || [];
      var rows = buckets.map(function (b) {
        return '<tr><td>' + escapeHtml(b.tier_bucket) + '</td><td>' + escapeHtml(formatVolume(b.holder_count)) + '</td><td>' + b.share_pct.toFixed(1) + '%</td></tr>';
      }).join("");
      panel.innerHTML = '<h2 id="panel-heading" tabindex="-1">' + escapeHtml(t("freeFloat.heading")) + '</h2><p>' + escapeHtml(t("freeFloat.tickerLabel", { ticker: state.selectedTicker })) + '</p>' +
        '<table><thead><tr><th>' + escapeHtml(t("freeFloat.tierColumn")) + '</th><th>' + escapeHtml(t("freeFloat.holdersColumn")) + '</th><th>' + escapeHtml(t("freeFloat.shareColumn")) + '</th></tr></thead><tbody>' + rows + '</tbody></table>';
      return;
    }

    if (state.activeTab === "brokerFlow") {
      var flows = BROKER_FLOW_BY_TICKER[state.selectedTicker] || [];
      var flowRows = flows.map(function (f) {
        var cls = f.net_vol >= 0 ? "pos" : "neg";
        return '<tr><td>' + escapeHtml(f.broker_bucket) + '</td><td>' + escapeHtml(formatVolume(f.buy_vol)) + '</td><td>' + escapeHtml(formatVolume(f.sell_vol)) + '</td><td class="' + cls + '">' + escapeHtml(formatVolume(f.net_vol)) + '</td><td>' + escapeHtml(formatCurrencyBp(f.net_value_bp)) + '</td></tr>';
      }).join("");
      panel.innerHTML = '<h2 id="panel-heading" tabindex="-1">' + escapeHtml(t("brokerFlow.heading")) + '</h2><table><thead><tr><th>' +
        escapeHtml(t("brokerFlow.bucketColumn")) + '</th><th>' + escapeHtml(t("brokerFlow.buyColumn")) + '</th><th>' +
        escapeHtml(t("brokerFlow.sellColumn")) + '</th><th>' + escapeHtml(t("brokerFlow.netColumn")) + '</th><th>' +
        escapeHtml(t("brokerFlow.netValueColumn")) + '</th></tr></thead><tbody>' + flowRows + '</tbody></table>';
      return;
    }

    if (state.activeTab === "watchlists") {
      var wlItems = state.watchlist.tickers.map(function (tk) {
        return '<div class="row-card"><strong>' + escapeHtml(tk) + '</strong><button type="button" data-remove-ticker="' + escapeHtml(tk) + '" aria-label="' + escapeHtml(t("watchlists.removeTickerAria", { ticker: tk })) + '">×</button></div>';
      }).join("");
      panel.innerHTML = '<h2 id="panel-heading" tabindex="-1">' + escapeHtml(t("watchlists.heading")) + '</h2>' +
        '<p>' + escapeHtml(t("watchlists.countLabel", { count: state.watchlist.tickers.length, max: MAX_WATCHLIST_TICKERS })) + '</p>' +
        '<div class="form-row"><label for="ticker-input">' + escapeHtml(t("watchlists.tickerInputLabel")) + '</label>' +
        '<input id="ticker-input" type="text" maxlength="8" placeholder="ACME" />' +
        '<button type="button" class="primary" id="add-ticker-btn">' + escapeHtml(t("watchlists.addButton")) + '</button>' +
        '<button type="button" id="save-watchlist-btn">' + escapeHtml(t("watchlists.saveButton")) + '</button></div>' +
        '<div class="grid-list">' + wlItems + '</div>';
      return;
    }

    if (state.activeTab === "alerts") {
      var alertItems = state.alerts.map(function (al) {
        return '<div class="row-card"><span><strong>' + escapeHtml(al.ticker) + '</strong> · ' + escapeHtml(al.rule_type) + ' · ' + escapeHtml(formatCurrencyBp(al.threshold_bp)) + '</span>' +
          '<button type="button" data-toggle-alert="' + escapeHtml(al.id) + '" aria-label="' + escapeHtml(t("alerts.toggleActiveAria", { ticker: al.ticker })) + '">' + (al.active ? "ON" : "OFF") + '</button></div>';
      }).join("");
      panel.innerHTML = '<h2 id="panel-heading" tabindex="-1">' + escapeHtml(t("alerts.heading")) + '</h2>' +
        '<div class="form-row"><label for="alert-rule-select">' + escapeHtml(t("alerts.ruleTypeLabel")) + '</label>' +
        '<select id="alert-rule-select"><option value="price_above">' + escapeHtml(t("alerts.ruleTypePriceAbove")) + '</option><option value="price_below">' + escapeHtml(t("alerts.ruleTypePriceBelow")) + '</option><option value="corporate_action">' + escapeHtml(t("alerts.ruleTypeCorporateAction")) + '</option></select>' +
        '<label for="alert-threshold-input">' + escapeHtml(t("alerts.thresholdLabel")) + '</label>' +
        '<input id="alert-threshold-input" type="number" min="0" value="15500" />' +
        '<button type="button" class="primary" id="create-alert-btn">' + escapeHtml(t("alerts.createButton")) + '</button></div>' +
        '<div class="grid-list">' + alertItems + '</div>';
      return;
    }

    if (state.activeTab === "privacy") {
      panel.innerHTML = '<h2 id="panel-heading" tabindex="-1">' + escapeHtml(t("privacy.heading")) + '</h2><p>' + escapeHtml(t("privacy.exportDescription")) + '</p>' +
        '<div class="form-row"><button type="button" class="primary" id="dsar-export-btn">' + escapeHtml(t("privacy.exportButton")) + '</button>' +
        '<button type="button" class="danger" id="dsar-delete-btn">' + escapeHtml(t("privacy.deleteButton")) + '</button></div>';
    }
  }

  function render() {
    if (typeof document === "undefined") {
      return;
    }
    renderChrome();
    renderView();
  }

  function addWatchlistTicker(raw) {
    var ticker = String(raw || "").trim().toUpperCase();
    if (!TICKER_PATTERN.test(ticker)) {
      state.statusMessage = t("errors.invalidTicker");
      render();
      return;
    }
    if (state.watchlist.tickers.indexOf(ticker) === -1) {
      if (state.watchlist.tickers.length >= MAX_WATCHLIST_TICKERS) {
        state.statusMessage = t("errors.watchlistLimitExceeded", { max: MAX_WATCHLIST_TICKERS });
        render();
        return;
      }
      state.watchlist.tickers.push(ticker);
      state.watchlist.version += 1;
    }
    state.statusMessage = "";
    render();
  }

  function wireEvents() {
    var themeBtn = document.getElementById("theme-toggle");
    var localeBtn = document.getElementById("locale-toggle");
    var panel = document.getElementById("panel-view");
    var tabList = document.querySelector("[role='tablist']");

    if (themeBtn) {
      themeBtn.addEventListener("click", function () {
        state.theme = state.theme === "dark" ? "light" : "dark";
        render();
      });
    }

    if (localeBtn) {
      localeBtn.addEventListener("click", function () {
        state.locale = state.locale === "en-US" ? "pseudo-en" : "en-US";
        render();
      });
    }

    if (tabList) {
      var tabs = Array.prototype.slice.call(tabList.querySelectorAll("[role='tab']"));
      tabs.forEach(function (tab, index) {
        tab.addEventListener("click", function () {
          state.activeTab = tab.getAttribute("data-tab") || "tape";
          render();
        });
        tab.addEventListener("keydown", function (event) {
          var nextIdx = index;
          if (event.key === "ArrowRight") nextIdx = (index + 1) % tabs.length;
          else if (event.key === "ArrowLeft") nextIdx = (index - 1 + tabs.length) % tabs.length;
          else if (event.key === "Home") nextIdx = 0;
          else if (event.key === "End") nextIdx = tabs.length - 1;
          else return;
          event.preventDefault();
          var target = tabs[nextIdx];
          state.activeTab = target.getAttribute("data-tab") || "tape";
          render();
          target.focus();
        });
      });
    }

    if (panel) {
      panel.addEventListener("click", function (event) {
        var target = event.target.closest("button");
        if (!target) return;

        var sector = target.getAttribute("data-sector");
        if (sector) {
          state.sectorFilter = sector;
          render();
          var sectorBtn = panel.querySelector('[data-sector="' + sector + '"]');
          if (sectorBtn) sectorBtn.focus();
          return;
        }

        var selectedTicker = target.getAttribute("data-select-ticker");
        if (selectedTicker) {
          state.selectedTicker = selectedTicker;
          state.activeTab = "freeFloat";
          render();
          var panelHeading = document.getElementById("panel-heading") || document.getElementById("main-content");
          if (panelHeading) panelHeading.focus();
          return;
        }

        var removeTicker = target.getAttribute("data-remove-ticker");
        if (removeTicker) {
          var removedIdx = state.watchlist.tickers.indexOf(removeTicker);
          if (state.watchlist.tickers.length <= 1) {
            state.statusMessage = t("errors.watchlistEmpty");
          } else {
            state.watchlist.tickers = state.watchlist.tickers.filter(function (tk) { return tk !== removeTicker; });
            state.watchlist.version += 1;
            state.statusMessage = "";
          }
          render();
          var remainingRemoveBtns = panel.querySelectorAll("[data-remove-ticker]");
          if (remainingRemoveBtns.length > 0) {
            var nextFocusIdx = removedIdx >= 0 ? Math.min(removedIdx, remainingRemoveBtns.length - 1) : 0;
            remainingRemoveBtns[nextFocusIdx].focus();
          } else {
            var tickerInputFallback = document.getElementById("ticker-input");
            if (tickerInputFallback) tickerInputFallback.focus();
          }
          return;
        }

        var toggleAlertId = target.getAttribute("data-toggle-alert");
        if (toggleAlertId) {
          state.alerts = state.alerts.map(function (al) {
            return al.id === toggleAlertId ? { id: al.id, ticker: al.ticker, rule_type: al.rule_type, threshold_bp: al.threshold_bp, active: !al.active, version: al.version + 1 } : al;
          });
          render();
          var toggleBtn = panel.querySelector('[data-toggle-alert="' + toggleAlertId + '"]');
          if (toggleBtn) toggleBtn.focus();
          return;
        }

        if (target.id === "add-ticker-btn") {
          var input = document.getElementById("ticker-input");
          addWatchlistTicker(input ? input.value : "");
          var tickerInputAfter = document.getElementById("ticker-input");
          if (tickerInputAfter) tickerInputAfter.focus();
          return;
        }

        if (target.id === "save-watchlist-btn") {
          Promise.resolve().then(function () {
            return attestedFetch("/api/v1/watchlists", {
              method: "PUT",
              requireAuth: true,
              body: JSON.stringify(state.watchlist)
            });
          }).catch(function (err) {
            state.statusMessage = err && err.message ? err.message : t("errors.appCheckRequired");
            render();
          });
          return;
        }

        if (target.id === "create-alert-btn") {
          var ruleSelect = document.getElementById("alert-rule-select");
          var threshInput = document.getElementById("alert-threshold-input");
          var threshold = Number.parseInt(threshInput ? threshInput.value : "", 10);
          if (!Number.isInteger(threshold) || threshold < 0) {
            state.statusMessage = t("errors.invalidThreshold");
            render();
            var createBtnInvalid = document.getElementById("create-alert-btn");
            if (createBtnInvalid) createBtnInvalid.focus();
            return;
          }
          state.alerts.push({
            id: "al-" + state.selectedTicker.toLowerCase() + "-" + (state.alerts.length + 1),
            ticker: state.selectedTicker,
            rule_type: ruleSelect ? ruleSelect.value : "price_above",
            threshold_bp: threshold,
            active: true,
            version: 1
          });
          state.statusMessage = "";
          render();
          var createBtnAfter = document.getElementById("create-alert-btn");
          if (createBtnAfter) createBtnAfter.focus();
          return;
        }

        if (target.id === "dsar-export-btn") {
          Promise.resolve().then(function () {
            return attestedFetch("/api/v1/me/export", { method: "GET", requireAuth: true });
          }).catch(function (err) {
            state.statusMessage = err && err.message ? err.message : t("errors.appCheckRequired");
            render();
          });
          return;
        }

        if (target.id === "dsar-delete-btn") {
          Promise.resolve().then(function () {
            return attestedFetch("/api/v1/me", { method: "DELETE", requireAuth: true });
          }).then(function () {
            state.statusMessage = t("privacy.deleteSuccess");
            render();
          }).catch(function (err) {
            state.statusMessage = err && err.message ? err.message : t("errors.appCheckRequired");
            render();
          });
        }
      });
    }
  }

  function init() {
    if (typeof window !== "undefined" && window.location && window.location.search) {
      var params = new URLSearchParams(window.location.search);
      var staleParam = params.get("stale_as_of");
      if (staleParam) {
        state.stale_as_of = staleParam;
      }
    }
    if (typeof document !== "undefined") {
      wireEvents();
      render();
    }
  }

  globalThis.ArchipelagoHub = {
    state: state,
    setStaleAsOf: function (iso) {
      state.stale_as_of = iso;
      if (typeof document !== "undefined") render();
    },
    buildAttestedHeaders: buildAttestedHeaders,
    addWatchlistTicker: addWatchlistTicker
  };

  if (typeof document !== "undefined") {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", init);
    } else {
      init();
    }
  }
})();
`;

function writeLf(filePath, content) {
  const normalized = content.replace(/\r\n/g, "\n");
  fs.writeFileSync(filePath, normalized, { encoding: "utf8" });
}

writeLf(path.join(distDir, "manifest.json"), JSON.stringify(manifest, null, 2) + "\n");
writeLf(path.join(distDir, "index.html"), indexHtml);
writeLf(path.join(distDir, "app.bundle.js"), bundleJs);

console.log("Built static web bundle in", path.relative(appRoot, distDir));
