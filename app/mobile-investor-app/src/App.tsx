import React, { useMemo, useState } from "react";
import {
  Pressable,
  SafeAreaView,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";
import { attestedFetch } from "./appCheck.ts";
import {
  formatCurrencyBp,
  formatMessage,
  formatPercent,
  formatUtcTimestamp,
  formatVolume,
  type SupportedLocale,
} from "./i18n.ts";

export const MAX_WATCHLIST_TICKERS = 50;
export const TICKER_PATTERN = /^[A-Z0-9]{1,8}$/;
export const DEFAULT_API_BASE_URL = "https://mobile.example.com";

export type ThemeMode = "dark" | "light";
export type ActiveTab =
  | "tape"
  | "heatmap"
  | "freeFloat"
  | "brokerFlow"
  | "watchlists"
  | "alerts"
  | "privacy";

export interface SemanticPalette {
  mode: ThemeMode;
  background: string;
  surface: string;
  surfaceAlt: string;
  border: string;
  textPrimary: string;
  textSecondary: string;
  accent: string;
  accentText: string;
  positive: string;
  negative: string;
  warningBackground: string;
  warningText: string;
  warningBorder: string;
  focusRing: string;
}

export const DARK_PALETTE: SemanticPalette = {
  mode: "dark",
  background: "#0d1117",
  surface: "#161b22",
  surfaceAlt: "#21262d",
  border: "#30363d",
  textPrimary: "#f0f6fc",
  textSecondary: "#c9d1d9",
  accent: "#58a6ff",
  accentText: "#0d1117",
  positive: "#3fb950",
  negative: "#ff7b72",
  warningBackground: "#2b2100",
  warningText: "#f0f6fc",
  warningBorder: "#d29922",
  focusRing: "#79c0ff",
};

export const LIGHT_PALETTE: SemanticPalette = {
  mode: "light",
  background: "#f5f5f5",
  surface: "#ffffff",
  surfaceAlt: "#e5e7eb",
  border: "#9ca3af",
  textPrimary: "#111827",
  textSecondary: "#374151",
  accent: "#1d4ed8",
  accentText: "#ffffff",
  positive: "#15803d",
  negative: "#b91c1c",
  warningBackground: "#fef3c7",
  warningText: "#111827",
  warningBorder: "#b45309",
  focusRing: "#1d4ed8",
};

export interface HeatmapItem {
  ticker: string;
  sector: string;
  open_bp: number;
  last_bp: number;
  vol: number;
  turnover_bp: number;
  updated_at: string;
}

export interface FreeFloatBucket {
  tier_bucket: string;
  holder_count: number;
  share_pct: number;
}

export interface BrokerFlowEntry {
  broker_bucket: string;
  buy_vol: number;
  sell_vol: number;
  net_vol: number;
  net_value_bp: number;
}

export interface WatchlistModel {
  id: string;
  name: string;
  tickers: string[];
  version: number;
  updated_at: string;
}

export type AlertRuleType = "price_above" | "price_below" | "corporate_action";

export interface AlertRuleModel {
  id: string;
  ticker: string;
  rule_type: AlertRuleType;
  threshold_bp: number;
  active: boolean;
  version: number;
  updated_at: string;
}

export const INITIAL_HEATMAP_ITEMS: HeatmapItem[] = [
  {
    ticker: "ACME",
    sector: "Technology",
    open_bp: 14200,
    last_bp: 14685,
    vol: 1842500,
    turnover_bp: 27057112500,
    updated_at: "2026-12-07T04:00:00Z",
  },
  {
    ticker: "NOVA",
    sector: "Energy",
    open_bp: 8850,
    last_bp: 8690,
    vol: 964200,
    turnover_bp: 8378898000,
    updated_at: "2026-12-07T04:00:00Z",
  },
  {
    ticker: "HELIOS",
    sector: "Industrials",
    open_bp: 21340,
    last_bp: 21910,
    vol: 512800,
    turnover_bp: 11235448000,
    updated_at: "2026-12-07T04:00:00Z",
  },
];

export const INITIAL_FREE_FLOAT_BY_TICKER: Record<string, FreeFloatBucket[]> = {
  ACME: [
    { tier_bucket: "Institutional (>5%)", holder_count: 14, share_pct: 48.5 },
    { tier_bucket: "Asset Managers (1-5%)", holder_count: 39, share_pct: 31.2 },
    { tier_bucket: "Retail Aggregated (<1%)", holder_count: 18420, share_pct: 20.3 },
  ],
  NOVA: [
    { tier_bucket: "Institutional (>5%)", holder_count: 11, share_pct: 52.0 },
    { tier_bucket: "Asset Managers (1-5%)", holder_count: 27, share_pct: 28.4 },
    { tier_bucket: "Retail Aggregated (<1%)", holder_count: 9310, share_pct: 19.6 },
  ],
  HELIOS: [
    { tier_bucket: "Institutional (>5%)", holder_count: 9, share_pct: 44.1 },
    { tier_bucket: "Asset Managers (1-5%)", holder_count: 31, share_pct: 34.7 },
    { tier_bucket: "Retail Aggregated (<1%)", holder_count: 12150, share_pct: 21.2 },
  ],
};

export const INITIAL_BROKER_FLOW_BY_TICKER: Record<string, BrokerFlowEntry[]> = {
  ACME: [
    { broker_bucket: "Tier-A Clearing", buy_vol: 642000, sell_vol: 510000, net_vol: 132000, net_value_bp: 1938420000 },
    { broker_bucket: "Regional Custody", buy_vol: 310000, sell_vol: 355000, net_vol: -45000, net_value_bp: -660825000 },
    { broker_bucket: "Retail Direct", buy_vol: 215000, sell_vol: 189000, net_vol: 26000, net_value_bp: 381810000 },
  ],
  NOVA: [
    { broker_bucket: "Tier-A Clearing", buy_vol: 280000, sell_vol: 334000, net_vol: -54000, net_value_bp: -469260000 },
    { broker_bucket: "Regional Custody", buy_vol: 195000, sell_vol: 171000, net_vol: 24000, net_value_bp: 208560000 },
  ],
  HELIOS: [
    { broker_bucket: "Tier-A Clearing", buy_vol: 221000, sell_vol: 164000, net_vol: 57000, net_value_bp: 1248870000 },
    { broker_bucket: "Retail Direct", buy_vol: 98000, sell_vol: 89000, net_vol: 9000, net_value_bp: 197190000 },
  ],
};

export function validateTicker(raw: string): string | null {
  const normalized = raw.trim().toUpperCase();
  if (!TICKER_PATTERN.test(normalized)) {
    return null;
  }
  return normalized;
}

export function addTickerToWatchlist(
  current: string[],
  candidate: string
): { ok: true; tickers: string[] } | { ok: false; errorKey: string } {
  const ticker = validateTicker(candidate);
  if (!ticker) {
    return { ok: false, errorKey: "errors.invalidTicker" };
  }
  if (current.includes(ticker)) {
    return { ok: true, tickers: current };
  }
  if (current.length >= MAX_WATCHLIST_TICKERS) {
    return { ok: false, errorKey: "errors.watchlistLimitExceeded" };
  }
  return { ok: true, tickers: [...current, ticker] };
}

export function removeTickerFromWatchlist(
  current: string[],
  ticker: string
): { ok: true; tickers: string[] } | { ok: false; errorKey: string } {
  const next = current.filter((item) => item !== ticker);
  if (next.length === 0) {
    return { ok: false, errorKey: "errors.watchlistEmpty" };
  }
  return { ok: true, tickers: next };
}

export function computePriceChangePct(openBp: number, lastBp: number): number {
  if (openBp <= 0) {
    return 0;
  }
  return (lastBp - openBp) / openBp;
}

export function shouldShowStaleBanner(
  stale: boolean,
  staleAsOf: string | null | undefined
): boolean {
  return Boolean(stale || (typeof staleAsOf === "string" && staleAsOf.trim().length > 0));
}

function hexToRgb(hex: string): [number, number, number] {
  const clean = hex.replace(/^#/, "");
  const num = Number.parseInt(clean, 16);
  return [(num >> 16) & 255, (num >> 8) & 255, num & 255];
}

function relativeLuminance(hex: string): number {
  const [r, g, b] = hexToRgb(hex).map((channel) => {
    const srgb = channel / 255;
    return srgb <= 0.03928 ? srgb / 12.92 : ((srgb + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function getContrastRatio(fgHex: string, bgHex: string): number {
  const l1 = relativeLuminance(fgHex);
  const l2 = relativeLuminance(bgHex);
  const lighter = Math.max(l1, l2);
  const darker = Math.min(l1, l2);
  return Number(((lighter + 0.05) / (darker + 0.05)).toFixed(2));
}

export interface InvestorHubAppProps {
  initialTheme?: ThemeMode;
  initialLocale?: SupportedLocale;
  initialStaleAsOf?: string | null;
  appCheckToken?: string | null;
  bearerToken?: string | null;
  apiBaseUrl?: string;
}

export function InvestorHubApp(props: InvestorHubAppProps = {}) {
  const [themeMode, setThemeMode] = useState<ThemeMode>(props.initialTheme ?? "dark");
  const [locale, setLocale] = useState<SupportedLocale>(props.initialLocale ?? "en-US");
  const [activeTab, setActiveTab] = useState<ActiveTab>("tape");
  const [sectorFilter, setSectorFilter] = useState<string>("ALL");
  const [selectedTicker, setSelectedTicker] = useState<string>("ACME");
  const [staleAsOf] = useState<string | null>(props.initialStaleAsOf ?? null);
  const [watchlist, setWatchlist] = useState<WatchlistModel>({
    id: "wl-core",
    name: "Core Watchlist",
    tickers: ["ACME", "NOVA", "HELIOS"],
    version: 1,
    updated_at: "2026-12-07T04:00:00Z",
  });
  const [tickerDraft, setTickerDraft] = useState<string>("");
  const [alerts, setAlerts] = useState<AlertRuleModel[]>([
    {
      id: "al-acme-1",
      ticker: "ACME",
      rule_type: "price_above",
      threshold_bp: 15000,
      active: true,
      version: 1,
      updated_at: "2026-12-07T04:00:00Z",
    },
  ]);
  const [alertRuleType, setAlertRuleType] = useState<AlertRuleType>("price_above");
  const [alertThresholdDraft, setAlertThresholdDraft] = useState<string>("15500");
  const [statusMessage, setStatusMessage] = useState<string>("");

  const palette = themeMode === "dark" ? DARK_PALETTE : LIGHT_PALETTE;
  const apiBase = props.apiBaseUrl ?? DEFAULT_API_BASE_URL;
  const isStale = shouldShowStaleBanner(Boolean(staleAsOf), staleAsOf);

  const filteredHeatmap = useMemo(() => {
    if (sectorFilter === "ALL") {
      return INITIAL_HEATMAP_ITEMS;
    }
    return INITIAL_HEATMAP_ITEMS.filter((item) => item.sector === sectorFilter);
  }, [sectorFilter]);

  const sectors = useMemo(
    () => Array.from(new Set(INITIAL_HEATMAP_ITEMS.map((item) => item.sector))),
    []
  );

  const freeFloatBuckets = INITIAL_FREE_FLOAT_BY_TICKER[selectedTicker] ?? [];
  const brokerFlows = INITIAL_BROKER_FLOW_BY_TICKER[selectedTicker] ?? [];

  const handleAddTicker = () => {
    const result = addTickerToWatchlist(watchlist.tickers, tickerDraft);
    if (!result.ok) {
      setStatusMessage(
        formatMessage(locale, result.errorKey, { max: MAX_WATCHLIST_TICKERS })
      );
      return;
    }
    setWatchlist((prev) => ({
      ...prev,
      tickers: result.tickers,
      version: prev.version + 1,
    }));
    setTickerDraft("");
    setStatusMessage("");
  };

  const handleRemoveTicker = (ticker: string) => {
    const result = removeTickerFromWatchlist(watchlist.tickers, ticker);
    if (!result.ok) {
      setStatusMessage(formatMessage(locale, result.errorKey));
      return;
    }
    setWatchlist((prev) => ({
      ...prev,
      tickers: result.tickers,
      version: prev.version + 1,
    }));
    setStatusMessage("");
  };

  const handleSaveWatchlist = async () => {
    try {
      await attestedFetch(`${apiBase}/api/v1/watchlists`, {
        method: "PUT",
        appCheckToken: props.appCheckToken,
        bearerToken: props.bearerToken,
        requireAuth: true,
        body: JSON.stringify({
          id: watchlist.id,
          name: watchlist.name,
          tickers: watchlist.tickers,
          version: watchlist.version,
        }),
      });
    } catch (err) {
      setStatusMessage(
        err instanceof Error ? err.message : formatMessage(locale, "errors.appCheckRequired")
      );
    }
  };

  const handleCreateAlert = () => {
    const threshold = Number.parseInt(alertThresholdDraft, 10);
    if (!Number.isInteger(threshold) || threshold < 0) {
      setStatusMessage(formatMessage(locale, "errors.invalidThreshold"));
      return;
    }
    setAlerts((prev) => [
      ...prev,
      {
        id: `al-${selectedTicker.toLowerCase()}-${prev.length + 1}`,
        ticker: selectedTicker,
        rule_type: alertRuleType,
        threshold_bp: threshold,
        active: true,
        version: 1,
        updated_at: new Date().toISOString(),
      },
    ]);
    setStatusMessage("");
  };

  const handleDsarExport = async () => {
    try {
      await attestedFetch(`${apiBase}/api/v1/me/export`, {
        method: "GET",
        appCheckToken: props.appCheckToken,
        bearerToken: props.bearerToken,
        requireAuth: true,
      });
    } catch (err) {
      setStatusMessage(
        err instanceof Error ? err.message : formatMessage(locale, "errors.appCheckRequired")
      );
    }
  };

  const handleDsarDelete = async () => {
    try {
      await attestedFetch(`${apiBase}/api/v1/me`, {
        method: "DELETE",
        appCheckToken: props.appCheckToken,
        bearerToken: props.bearerToken,
        requireAuth: true,
      });
      setStatusMessage(formatMessage(locale, "privacy.deleteSuccess"));
    } catch (err) {
      setStatusMessage(
        err instanceof Error ? err.message : formatMessage(locale, "errors.appCheckRequired")
      );
    }
  };

  const tabs: Array<{ id: ActiveTab; labelKey: string }> = [
    { id: "tape", labelKey: "nav.tape" },
    { id: "heatmap", labelKey: "nav.heatmap" },
    { id: "freeFloat", labelKey: "nav.freeFloat" },
    { id: "brokerFlow", labelKey: "nav.brokerFlow" },
    { id: "watchlists", labelKey: "nav.watchlists" },
    { id: "alerts", labelKey: "nav.alerts" },
    { id: "privacy", labelKey: "nav.privacy" },
  ];

  return (
    <SafeAreaView style={[styles.safeArea, { backgroundColor: palette.background }]}>
      <ScrollView
        contentContainerStyle={styles.container}
        accessibilityLabel={formatMessage(locale, "a11y.mainRegionLabel")}
      >
        <View style={[styles.headerCard, { backgroundColor: palette.surface, borderColor: palette.border }]}>
          <View style={styles.headerTextBlock}>
            <Text accessibilityRole="header" style={[styles.title, { color: palette.textPrimary }]}>
              {formatMessage(locale, "app.title")}
            </Text>
            <Text style={[styles.subtitle, { color: palette.textSecondary }]}>
              {formatMessage(locale, "app.subtitle")}
            </Text>
          </View>
          <View style={styles.toolbarRow}>
            <Pressable
              accessibilityRole="button"
              accessibilityLabel={formatMessage(locale, "theme.toggleLabel")}
              onPress={() => setThemeMode((prev) => (prev === "dark" ? "light" : "dark"))}
              style={[styles.controlButton, { borderColor: palette.border, backgroundColor: palette.surfaceAlt }]}
            >
              <Text style={{ color: palette.textPrimary, fontWeight: "600" }}>
                {formatMessage(locale, themeMode === "dark" ? "theme.dark" : "theme.light")}
              </Text>
            </Pressable>
            <Pressable
              accessibilityRole="button"
              accessibilityLabel={formatMessage(locale, "locale.toggleLabel")}
              onPress={() => setLocale((prev) => (prev === "en-US" ? "pseudo-en" : "en-US"))}
              style={[styles.controlButton, { borderColor: palette.border, backgroundColor: palette.surfaceAlt }]}
            >
              <Text style={{ color: palette.textPrimary, fontWeight: "600" }}>
                {formatMessage(locale, locale === "en-US" ? "locale.enUS" : "locale.pseudoEn")}
              </Text>
            </Pressable>
          </View>
        </View>

        {isStale && staleAsOf ? (
          <View
            accessibilityRole="alert"
            accessibilityLiveRegion="polite"
            aria-live="polite"
            style={[
              styles.banner,
              {
                backgroundColor: palette.warningBackground,
                borderColor: palette.warningBorder,
              },
            ]}
          >
            <Text style={[styles.bannerTitle, { color: palette.warningText }]}>
              {formatMessage(locale, "stale.bannerTitle")}
            </Text>
            <Text style={{ color: palette.warningText }}>
              {formatMessage(locale, "stale.bannerMessage", {
                timestamp: formatUtcTimestamp(staleAsOf, locale),
              })}
            </Text>
          </View>
        ) : null}

        <View
          accessibilityRole="tablist"
          accessibilityLabel={formatMessage(locale, "nav.landmarkLabel")}
          style={styles.tabRow}
        >
          {tabs.map((tab) => {
            const selected = activeTab === tab.id;
            return (
              <Pressable
                key={tab.id}
                accessibilityRole="tab"
                accessibilityState={{ selected }}
                accessibilityLabel={formatMessage(locale, tab.labelKey)}
                onPress={() => setActiveTab(tab.id)}
                style={[
                  styles.tabButton,
                  {
                    backgroundColor: selected ? palette.accent : palette.surface,
                    borderColor: palette.border,
                  },
                ]}
              >
                <Text
                  style={{
                    color: selected ? palette.accentText : palette.textPrimary,
                    fontWeight: "600",
                  }}
                >
                  {formatMessage(locale, tab.labelKey)}
                </Text>
              </Pressable>
            );
          })}
        </View>

        {statusMessage ? (
          <View
            accessibilityLiveRegion="polite"
            aria-live="polite"
            style={[styles.card, { backgroundColor: palette.surfaceAlt, borderColor: palette.border }]}
          >
            <Text style={{ color: palette.textPrimary }}>{statusMessage}</Text>
          </View>
        ) : null}

        {activeTab === "tape" ? (
          <View
            accessibilityLabel={formatMessage(locale, "tape.ariaLabel")}
            style={[styles.card, { backgroundColor: palette.surface, borderColor: palette.border }]}
          >
            <Text accessibilityRole="header" style={[styles.sectionTitle, { color: palette.textPrimary }]}>
              {formatMessage(locale, "tape.heading")}
            </Text>
            {INITIAL_HEATMAP_ITEMS.map((item) => {
              const change = computePriceChangePct(item.open_bp, item.last_bp);
              return (
                <View key={item.ticker} style={[styles.rowItem, { borderColor: palette.border }]}>
                  <Text style={{ color: palette.textPrimary, fontWeight: "700" }}>{item.ticker}</Text>
                  <Text style={{ color: palette.textPrimary }}>
                    {formatCurrencyBp(item.last_bp, locale)}
                  </Text>
                  <Text style={{ color: change >= 0 ? palette.positive : palette.negative }}>
                    {formatPercent(change, locale)}
                  </Text>
                  <Text style={{ color: palette.textSecondary }}>
                    {formatVolume(item.vol, locale)}
                  </Text>
                </View>
              );
            })}
          </View>
        ) : null}

        {activeTab === "heatmap" ? (
          <View style={[styles.card, { backgroundColor: palette.surface, borderColor: palette.border }]}>
            <Text accessibilityRole="header" style={[styles.sectionTitle, { color: palette.textPrimary }]}>
              {formatMessage(locale, "heatmap.heading")}
            </Text>
            <View style={styles.tabRow}>
              <Pressable
                accessibilityRole="button"
                accessibilityLabel={formatMessage(locale, "heatmap.allSectors")}
                onPress={() => setSectorFilter("ALL")}
                style={[styles.controlButton, { borderColor: palette.border, backgroundColor: palette.surfaceAlt }]}
              >
                <Text style={{ color: palette.textPrimary }}>
                  {formatMessage(locale, "heatmap.allSectors")}
                </Text>
              </Pressable>
              {sectors.map((sector) => (
                <Pressable
                  key={sector}
                  accessibilityRole="button"
                  accessibilityLabel={sector}
                  onPress={() => setSectorFilter(sector)}
                  style={[styles.controlButton, { borderColor: palette.border, backgroundColor: palette.surfaceAlt }]}
                >
                  <Text style={{ color: palette.textPrimary }}>{sector}</Text>
                </Pressable>
              ))}
            </View>
            {filteredHeatmap.map((item) => {
              const change = computePriceChangePct(item.open_bp, item.last_bp);
              return (
                <Pressable
                  key={item.ticker}
                  accessibilityRole="button"
                  accessibilityLabel={formatMessage(locale, "heatmap.tileAria", {
                    ticker: item.ticker,
                    sector: item.sector,
                    price: formatCurrencyBp(item.last_bp, locale),
                    change: formatPercent(change, locale),
                  })}
                  onPress={() => setSelectedTicker(item.ticker)}
                  style={[styles.rowItem, { borderColor: palette.border }]}
                >
                  <Text style={{ color: palette.textPrimary, fontWeight: "700" }}>
                    {item.ticker} ({item.sector})
                  </Text>
                  <Text style={{ color: change >= 0 ? palette.positive : palette.negative }}>
                    {formatCurrencyBp(item.last_bp, locale)} ({formatPercent(change, locale)})
                  </Text>
                </Pressable>
              );
            })}
          </View>
        ) : null}

        {activeTab === "freeFloat" ? (
          <View style={[styles.card, { backgroundColor: palette.surface, borderColor: palette.border }]}>
            <Text accessibilityRole="header" style={[styles.sectionTitle, { color: palette.textPrimary }]}>
              {formatMessage(locale, "freeFloat.heading")}
            </Text>
            <Text style={{ color: palette.textSecondary }}>
              {formatMessage(locale, "freeFloat.tickerLabel", { ticker: selectedTicker })}
            </Text>
            {freeFloatBuckets.map((bucket) => (
              <View key={bucket.tier_bucket} style={[styles.rowItem, { borderColor: palette.border }]}>
                <Text style={{ color: palette.textPrimary }}>{bucket.tier_bucket}</Text>
                <Text style={{ color: palette.textSecondary }}>
                  {formatVolume(bucket.holder_count, locale)}
                </Text>
                <Text style={{ color: palette.textPrimary }}>{bucket.share_pct.toFixed(1)}%</Text>
              </View>
            ))}
          </View>
        ) : null}

        {activeTab === "brokerFlow" ? (
          <View style={[styles.card, { backgroundColor: palette.surface, borderColor: palette.border }]}>
            <Text accessibilityRole="header" style={[styles.sectionTitle, { color: palette.textPrimary }]}>
              {formatMessage(locale, "brokerFlow.heading")}
            </Text>
            {brokerFlows.map((flow) => (
              <View key={flow.broker_bucket} style={[styles.rowItem, { borderColor: palette.border }]}>
                <Text style={{ color: palette.textPrimary }}>{flow.broker_bucket}</Text>
                <Text style={{ color: flow.net_vol >= 0 ? palette.positive : palette.negative }}>
                  {formatVolume(flow.net_vol, locale)}
                </Text>
                <Text style={{ color: palette.textPrimary }}>
                  {formatCurrencyBp(flow.net_value_bp, locale)}
                </Text>
              </View>
            ))}
          </View>
        ) : null}

        {activeTab === "watchlists" ? (
          <View style={[styles.card, { backgroundColor: palette.surface, borderColor: palette.border }]}>
            <Text accessibilityRole="header" style={[styles.sectionTitle, { color: palette.textPrimary }]}>
              {formatMessage(locale, "watchlists.heading")}
            </Text>
            <Text style={{ color: palette.textSecondary }}>
              {formatMessage(locale, "watchlists.countLabel", {
                count: watchlist.tickers.length,
                max: MAX_WATCHLIST_TICKERS,
              })}
            </Text>
            <View style={styles.inputRow}>
              <TextInput
                accessibilityLabel={formatMessage(locale, "watchlists.tickerInputLabel")}
                value={tickerDraft}
                onChangeText={setTickerDraft}
                placeholder="ACME"
                placeholderTextColor={palette.textSecondary}
                style={[
                  styles.input,
                  { color: palette.textPrimary, borderColor: palette.border },
                ]}
              />
              <Pressable
                accessibilityRole="button"
                accessibilityLabel={formatMessage(locale, "watchlists.addButton")}
                onPress={handleAddTicker}
                style={[styles.controlButton, { backgroundColor: palette.accent, borderColor: palette.accent }]}
              >
                <Text style={{ color: palette.accentText, fontWeight: "600" }}>
                  {formatMessage(locale, "watchlists.addButton")}
                </Text>
              </Pressable>
            </View>
            {watchlist.tickers.map((ticker) => (
              <View key={ticker} style={[styles.rowItem, { borderColor: palette.border }]}>
                <Text style={{ color: palette.textPrimary, fontWeight: "700" }}>{ticker}</Text>
                <Pressable
                  accessibilityRole="button"
                  accessibilityLabel={formatMessage(locale, "watchlists.removeTickerAria", { ticker })}
                  onPress={() => handleRemoveTicker(ticker)}
                  style={[styles.controlButton, { borderColor: palette.border }]}
                >
                  <Text style={{ color: palette.textPrimary }}>×</Text>
                </Pressable>
              </View>
            ))}
            <Pressable
              accessibilityRole="button"
              accessibilityLabel={formatMessage(locale, "watchlists.saveButton")}
              onPress={handleSaveWatchlist}
              style={[styles.controlButton, { backgroundColor: palette.accent, borderColor: palette.accent }]}
            >
              <Text style={{ color: palette.accentText, fontWeight: "600" }}>
                {formatMessage(locale, "watchlists.saveButton")}
              </Text>
            </Pressable>
          </View>
        ) : null}

        {activeTab === "alerts" ? (
          <View style={[styles.card, { backgroundColor: palette.surface, borderColor: palette.border }]}>
            <Text accessibilityRole="header" style={[styles.sectionTitle, { color: palette.textPrimary }]}>
              {formatMessage(locale, "alerts.heading")}
            </Text>
            <View style={styles.tabRow} accessibilityLabel={formatMessage(locale, "alerts.ruleTypeLabel")}>
              {(
                [
                  { id: "price_above", labelKey: "alerts.ruleTypePriceAbove" },
                  { id: "price_below", labelKey: "alerts.ruleTypePriceBelow" },
                  { id: "corporate_action", labelKey: "alerts.ruleTypeCorporateAction" },
                ] as const
              ).map((rt) => (
                <Pressable
                  key={rt.id}
                  accessibilityRole="button"
                  accessibilityState={{ selected: alertRuleType === rt.id }}
                  accessibilityLabel={formatMessage(locale, rt.labelKey)}
                  onPress={() => setAlertRuleType(rt.id)}
                  style={[
                    styles.controlButton,
                    {
                      borderColor: palette.border,
                      backgroundColor: alertRuleType === rt.id ? palette.accent : palette.surfaceAlt,
                    },
                  ]}
                >
                  <Text
                    style={{
                      color: alertRuleType === rt.id ? palette.accentText : palette.textPrimary,
                      fontWeight: "600",
                    }}
                  >
                    {formatMessage(locale, rt.labelKey)}
                  </Text>
                </Pressable>
              ))}
            </View>
            <View style={styles.inputRow}>
              <TextInput
                accessibilityLabel={formatMessage(locale, "alerts.thresholdLabel")}
                value={alertThresholdDraft}
                onChangeText={setAlertThresholdDraft}
                keyboardType="numeric"
                style={[styles.input, { color: palette.textPrimary, borderColor: palette.border }]}
              />
              <Pressable
                accessibilityRole="button"
                accessibilityLabel={formatMessage(locale, "alerts.createButton")}
                onPress={handleCreateAlert}
                style={[styles.controlButton, { backgroundColor: palette.accent, borderColor: palette.accent }]}
              >
                <Text style={{ color: palette.accentText, fontWeight: "600" }}>
                  {formatMessage(locale, "alerts.createButton")}
                </Text>
              </Pressable>
            </View>
            {alerts.map((rule) => (
              <View key={rule.id} style={[styles.rowItem, { borderColor: palette.border }]}>
                <Text style={{ color: palette.textPrimary }}>
                  {rule.ticker} · {rule.rule_type} · {formatCurrencyBp(rule.threshold_bp, locale)}
                </Text>
                <Pressable
                  accessibilityRole="button"
                  accessibilityLabel={formatMessage(locale, "alerts.toggleActiveAria", { ticker: rule.ticker })}
                  onPress={() =>
                    setAlerts((prev) =>
                      prev.map((item) =>
                        item.id === rule.id
                          ? { ...item, active: !item.active, version: item.version + 1 }
                          : item
                      )
                    )
                  }
                  style={[styles.controlButton, { borderColor: palette.border }]}
                >
                  <Text style={{ color: palette.textPrimary }}>
                    {rule.active ? "ON" : "OFF"}
                  </Text>
                </Pressable>
              </View>
            ))}
          </View>
        ) : null}

        {activeTab === "privacy" ? (
          <View style={[styles.card, { backgroundColor: palette.surface, borderColor: palette.border }]}>
            <Text accessibilityRole="header" style={[styles.sectionTitle, { color: palette.textPrimary }]}>
              {formatMessage(locale, "privacy.heading")}
            </Text>
            <Text style={{ color: palette.textSecondary }}>
              {formatMessage(locale, "privacy.exportDescription")}
            </Text>
            <View style={styles.toolbarRow}>
              <Pressable
                accessibilityRole="button"
                accessibilityLabel={formatMessage(locale, "privacy.exportButton")}
                onPress={handleDsarExport}
                style={[styles.controlButton, { backgroundColor: palette.accent, borderColor: palette.accent }]}
              >
                <Text style={{ color: palette.accentText, fontWeight: "600" }}>
                  {formatMessage(locale, "privacy.exportButton")}
                </Text>
              </Pressable>
              <Pressable
                accessibilityRole="button"
                accessibilityLabel={formatMessage(locale, "privacy.deleteButton")}
                onPress={handleDsarDelete}
                style={[styles.controlButton, { borderColor: palette.negative, backgroundColor: palette.surfaceAlt }]}
              >
                <Text style={{ color: palette.negative, fontWeight: "600" }}>
                  {formatMessage(locale, "privacy.deleteButton")}
                </Text>
              </Pressable>
            </View>
          </View>
        ) : null}
      </ScrollView>
    </SafeAreaView>
  );
}

export default InvestorHubApp;

const styles = StyleSheet.create({
  safeArea: {
    flex: 1,
  },
  container: {
    padding: 16,
    gap: 12,
  },
  headerCard: {
    borderWidth: 1,
    borderRadius: 10,
    padding: 14,
    gap: 10,
  },
  headerTextBlock: {
    gap: 4,
  },
  title: {
    fontSize: 22,
    fontWeight: "700",
  },
  subtitle: {
    fontSize: 14,
  },
  toolbarRow: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: 8,
  },
  tabRow: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: 8,
  },
  tabButton: {
    borderWidth: 1,
    borderRadius: 8,
    paddingVertical: 10,
    paddingHorizontal: 12,
    minHeight: 44,
    justifyContent: "center",
  },
  controlButton: {
    borderWidth: 1,
    borderRadius: 8,
    paddingVertical: 10,
    paddingHorizontal: 12,
    minHeight: 44,
    justifyContent: "center",
  },
  banner: {
    borderWidth: 1,
    borderRadius: 10,
    padding: 12,
    gap: 4,
  },
  bannerTitle: {
    fontWeight: "700",
    fontSize: 15,
  },
  card: {
    borderWidth: 1,
    borderRadius: 10,
    padding: 14,
    gap: 10,
  },
  sectionTitle: {
    fontSize: 18,
    fontWeight: "700",
  },
  rowItem: {
    borderTopWidth: 1,
    paddingVertical: 10,
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
    gap: 8,
  },
  inputRow: {
    flexDirection: "row",
    gap: 8,
    alignItems: "center",
  },
  input: {
    flex: 1,
    borderWidth: 1,
    borderRadius: 8,
    paddingHorizontal: 12,
    paddingVertical: 10,
    minHeight: 44,
  },
});
