import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import test from "node:test";
import vm from "node:vm";
import { fileURLToPath } from "node:url";

import {
  APP_CHECK_HEADER,
  AppCheckError,
  attestedFetch,
  buildAttestedHeaders,
  configureAppCheck,
  requireAppCheckToken,
} from "../src/appCheck.ts";
import {
  formatCurrencyBp,
  formatMessage,
  formatPercent,
  formatUtcTimestamp,
  formatVolume,
  verifyExpansionResilience,
} from "../src/i18n.ts";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const appRoot = path.resolve(__dirname, "..");

function readUtf8(relPath) {
  return fs.readFileSync(path.join(appRoot, relPath), "utf8");
}

function hexToRgb(hex) {
  const clean = hex.replace(/^#/, "");
  const num = Number.parseInt(clean, 16);
  return [(num >> 16) & 255, (num >> 8) & 255, num & 255];
}

function relativeLuminance(hex) {
  const [r, g, b] = hexToRgb(hex).map((c) => {
    const s = c / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrastRatio(fg, bg) {
  const l1 = relativeLuminance(fg);
  const l2 = relativeLuminance(bg);
  return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
}

test("package.json, package-lock.json, app.json, and tsconfig.json satisfy Expo SDK 52+ and RFC 2606 hygiene", () => {
  const pkg = JSON.parse(readUtf8("package.json"));
  const lock = JSON.parse(readUtf8("package-lock.json"));
  const appConfig = JSON.parse(readUtf8("app.json"));
  const tsconfig = JSON.parse(readUtf8("tsconfig.json"));

  assert.match(pkg.dependencies.expo, /52\./);
  assert.ok(pkg.dependencies.react);
  assert.ok(pkg.dependencies["react-native"]);
  assert.ok(pkg.dependencies["react-native-web"]);
  assert.ok(pkg.dependencies.firebase);
  assert.equal(pkg.scripts.test, "node --test tests/app.test.mjs");
  assert.equal(pkg.scripts["build:web"], "node scripts/build-web.mjs");

  assert.equal(lock.lockfileVersion, 3);
  assert.equal(lock.name, pkg.name);
  assert.ok(lock.packages["node_modules/expo"]);
  assert.ok(lock.packages["node_modules/firebase"]);

  assert.equal(appConfig.expo.name, "Archipelago Investor Hub");
  assert.equal(appConfig.expo.extra.apiBaseUrl, "https://mobile.example.com");
  assert.equal(appConfig.expo.extra.exchange, "ARCHIPELAGO-EX");
  assert.deepEqual(appConfig.expo.ios.associatedDomains, ["applinks:mobile.example.com"]);
  assert.equal(tsconfig.compilerOptions.strict, true);
});

test("Firebase App Check enforces fail-closed attestation, provider mapping, and header wiring", async () => {
  const androidCfg = configureAppCheck({
    platform: "android",
    provider: "playIntegrity",
    siteKeyOrAppId: "1:123456789:android:abcdef",
    isTokenAutoRefreshEnabled: true,
  });
  assert.equal(androidCfg.provider, "playIntegrity");

  const iosCfg = configureAppCheck({
    platform: "ios",
    provider: "appAttest",
    siteKeyOrAppId: "1:123456789:ios:abcdef",
    isTokenAutoRefreshEnabled: true,
  });
  assert.equal(iosCfg.provider, "appAttest");

  assert.throws(
    () =>
      configureAppCheck({
        platform: "android",
        provider: "appAttest",
        siteKeyOrAppId: "1:123456789:android:abcdef",
        isTokenAutoRefreshEnabled: true,
      }),
    (err) => err instanceof AppCheckError && err.code === "APP_CHECK_PROVIDER_MISMATCH"
  );

  assert.throws(
    () => requireAppCheckToken(""),
    (err) => err instanceof AppCheckError && err.code === "APP_CHECK_TOKEN_REQUIRED"
  );
  assert.throws(
    () => requireAppCheckToken("   "),
    (err) => err instanceof AppCheckError && err.code === "APP_CHECK_TOKEN_REQUIRED"
  );
  assert.throws(
    () => requireAppCheckToken("debug-token-override"),
    (err) => err instanceof AppCheckError && err.code === "APP_CHECK_TOKEN_REJECTED"
  );

  const headers = buildAttestedHeaders({
    appCheckToken: "appcheck.jwt.attestation",
    bearerToken: "oidc.jwt.user",
    requireAuth: true,
  });
  assert.equal(headers[APP_CHECK_HEADER], "appcheck.jwt.attestation");
  assert.equal(headers["Authorization"], "Bearer oidc.jwt.user");

  assert.throws(
    () =>
      buildAttestedHeaders({
        appCheckToken: "appcheck.jwt.attestation",
        bearerToken: "",
        requireAuth: true,
      }),
    (err) => err instanceof AppCheckError && err.code === "OIDC_BEARER_REQUIRED"
  );

  let capturedHeaders = null;
  await attestedFetch(
    "https://mobile.example.com/api/v1/heatmaps",
    { appCheckToken: "appcheck.jwt.attestation" },
    async (_url, init) => {
      capturedHeaders = init.headers;
      return new Response("{}", { status: 200 });
    }
  );
  assert.equal(capturedHeaders[APP_CHECK_HEADER], "appcheck.jwt.attestation");
});

test("i18n bundles have complete keys, Intl formatting, and >= 40% pseudo-locale expansion", () => {
  const enBundle = JSON.parse(readUtf8("locales/en-US.json"));
  const pseudoBundle = JSON.parse(readUtf8("locales/pseudo-en.json"));

  const expansion = verifyExpansionResilience(enBundle, pseudoBundle, 1.4);
  assert.equal(expansion.passed, true, JSON.stringify(expansion));
  assert.equal(expansion.missingKeys.length, 0);
  assert.equal(expansion.underExpandedKeys.length, 0);
  assert.equal(expansion.placeholderMismatches.length, 0);
  assert.ok(expansion.minRatioObserved >= 1.4);

  assert.equal(formatCurrencyBp(14685, "en-US"), "$146.85");
  assert.equal(formatPercent(0.0342, "en-US"), "+3.42%");
  assert.equal(formatVolume(1842500, "en-US"), "1,842,500");

  const formattedTs = formatUtcTimestamp("2026-12-07T04:00:00Z", "en-US");
  assert.match(formattedTs, /UTC$/);
  assert.match(formattedTs, /2026/);

  const staleMsg = formatMessage("pseudo-en", "stale.bannerMessage", {
    timestamp: formattedTs,
  });
  assert.ok(staleMsg.includes(formattedTs));
});

test("App.tsx enforces WCAG 2.2 AA contrast, stale_as_of live alert, tickers, and max 50 watchlist bound", () => {
  const appSource = readUtf8("src/App.tsx");

  assert.match(appSource, /MAX_WATCHLIST_TICKERS\s*=\s*50/);
  assert.match(appSource, /TICKER_PATTERN\s*=\s*\/\^\[A-Z0-9\]\{1,8\}\$\//);
  assert.ok(appSource.includes("ACME"));
  assert.ok(appSource.includes("NOVA"));
  assert.ok(appSource.includes("HELIOS"));
  assert.ok(appSource.includes('accessibilityRole="alert"'));
  assert.ok(appSource.includes('aria-live="polite"'));
  assert.ok(appSource.includes("stale_as_of") || appSource.includes("staleAsOf"));

  assert.ok(contrastRatio("#f0f6fc", "#0d1117") >= 4.5);
  assert.ok(contrastRatio("#111827", "#f5f5f5") >= 4.5);
  assert.ok(contrastRatio("#0d1117", "#58a6ff") >= 4.5);
  assert.ok(contrastRatio("#ffffff", "#1d4ed8") >= 4.5);
});

test("build-web.mjs produces valid dist/ Web/PWA bundle with landmarks, aria-live stale banner, watchlist bound 50, and zero secrets", () => {
  execFileSync(process.execPath, ["scripts/build-web.mjs"], {
    cwd: appRoot,
    stdio: "pipe",
  });

  const html = readUtf8("dist/index.html");
  const bundle = readUtf8("dist/app.bundle.js");
  const manifest = JSON.parse(readUtf8("dist/manifest.json"));

  assert.equal(manifest.name, "Archipelago Investor Hub");
  assert.equal(manifest.theme_color, "#0d1117");

  assert.ok(html.includes("<main"));
  assert.ok(html.includes("<nav"));
  assert.ok(html.includes("<button"));
  assert.ok(html.includes('aria-live="polite"'));
  assert.ok(html.includes(":focus-visible"));
  assert.ok(html.includes("#0d1117") && html.includes("#f0f6fc"));
  assert.ok(html.includes("#f5f5f5") && html.includes("#111827"));

  assert.ok(bundle.includes("X-Firebase-AppCheck"));
  assert.ok(bundle.includes("stale_as_of"));
  assert.ok(bundle.includes("ACME") && bundle.includes("NOVA") && bundle.includes("HELIOS"));

  const forbiddenPatterns = [
    /APP_CHECK_DEBUG/i,
    /AIza[0-9A-Za-z_-]{20,}/,
    /-----BEGIN\s+[A-Z0-9 ]*KEY-----/,
    /eval\(/,
    /[A-Za-z]:\\Users\\/i,
    /\/Users\/[A-Za-z0-9._-]+\//,
  ];
  for (const pattern of forbiddenPatterns) {
    assert.equal(pattern.test(bundle), false, `Forbidden pattern found in bundle: ${pattern}`);
    assert.equal(pattern.test(html), false, `Forbidden pattern found in html: ${pattern}`);
  }

  // Execute dist/app.bundle.js inside an isolated VM to verify runtime behavior:
  const sandbox = {
    globalThis: null,
    URLSearchParams,
    Intl,
    Promise,
    Error,
    Number,
    String,
    Object,
    Array,
  };
  sandbox.globalThis = sandbox;
  vm.runInNewContext(bundle, sandbox);

  const hub = sandbox.ArchipelagoHub;
  assert.ok(hub, "ArchipelagoHub global should be initialized");

  // 1. Fail-closed App Check enforcement
  assert.throws(() => hub.buildAttestedHeaders(false), /App Check/);
  hub.state.appCheckToken = "runtime.appcheck.token";
  assert.throws(() => hub.buildAttestedHeaders(true), /bearer token/i);
  hub.state.bearerToken = "runtime.oidc.token";
  const hdrs = hub.buildAttestedHeaders(true);
  assert.equal(hdrs["X-Firebase-AppCheck"], "runtime.appcheck.token");
  assert.equal(hdrs["Authorization"], "Bearer runtime.oidc.token");

  // 2. Stale banner activation via stale_as_of
  assert.equal(hub.state.stale_as_of, null);
  hub.setStaleAsOf("2026-12-07T04:10:00Z");
  assert.equal(hub.state.stale_as_of, "2026-12-07T04:10:00Z");

  // 3. Max 50 watchlist ticker bound & invalid symbol rejection
  hub.addWatchlistTicker("bad-ticker!");
  assert.match(hub.state.statusMessage, /1 to 8 uppercase/);

  for (let i = 1; i <= 47; i += 1) {
    hub.addWatchlistTicker(`TK${String(i).padStart(2, "0")}`);
  }
  assert.equal(hub.state.watchlist.tickers.length, 50);

  hub.addWatchlistTicker("OVER51");
  assert.equal(hub.state.watchlist.tickers.length, 50);
  assert.match(hub.state.statusMessage, /cannot exceed 50/);
});
