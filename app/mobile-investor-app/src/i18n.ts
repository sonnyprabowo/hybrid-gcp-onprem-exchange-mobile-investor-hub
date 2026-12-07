import enUS from "../locales/en-US.json" with { type: "json" };
import pseudoEn from "../locales/pseudo-en.json" with { type: "json" };

export type SupportedLocale = "en-US" | "pseudo-en";
export type MessageBundle = Record<string, string>;

const BUNDLES: Record<SupportedLocale, MessageBundle> = {
  "en-US": enUS,
  "pseudo-en": pseudoEn,
};

function resolveIntlLocale(locale: SupportedLocale): string {
  return locale === "pseudo-en" ? "en-US" : locale;
}

export function getBundle(locale: SupportedLocale): MessageBundle {
  return BUNDLES[locale] ?? BUNDLES["en-US"];
}

export function formatMessage(
  locale: SupportedLocale,
  key: string,
  params: Record<string, string | number> = {}
): string {
  const bundle = getBundle(locale);
  const template = bundle[key] ?? BUNDLES["en-US"][key];
  if (typeof template !== "string") {
    throw new Error(`Missing i18n message key: ${key}`);
  }
  return template.replace(/\{([a-zA-Z0-9_]+)\}/g, (_match, token: string) => {
    if (Object.prototype.hasOwnProperty.call(params, token)) {
      return String(params[token]);
    }
    return `{${token}}`;
  });
}

export function formatCurrencyBp(
  basisPoints: number,
  locale: SupportedLocale,
  currency = "USD"
): string {
  const amount = basisPoints / 100;
  return new Intl.NumberFormat(resolveIntlLocale(locale), {
    style: "currency",
    currency,
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(amount);
}

export function formatPercent(
  ratio: number,
  locale: SupportedLocale
): string {
  return new Intl.NumberFormat(resolveIntlLocale(locale), {
    style: "percent",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
    signDisplay: "exceptZero",
  }).format(ratio);
}

export function formatVolume(
  volume: number,
  locale: SupportedLocale
): string {
  return new Intl.NumberFormat(resolveIntlLocale(locale), {
    maximumFractionDigits: 0,
  }).format(volume);
}

export function formatUtcTimestamp(
  isoString: string,
  locale: SupportedLocale
): string {
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) {
    throw new Error(`Invalid UTC timestamp: ${isoString}`);
  }
  const formatted = new Intl.DateTimeFormat(resolveIntlLocale(locale), {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
    timeZone: "UTC",
  }).format(date);
  return `${formatted} UTC`;
}

export interface ExpansionCheckResult {
  passed: boolean;
  minRatioObserved: number;
  missingKeys: string[];
  underExpandedKeys: Array<{
    key: string;
    enLength: number;
    pseudoLength: number;
    ratio: number;
  }>;
  placeholderMismatches: string[];
}

function extractPlaceholders(value: string): string[] {
  const matches = value.match(/\{[a-zA-Z0-9_]+\}/g) ?? [];
  return [...new Set(matches)].sort();
}

export function verifyExpansionResilience(
  baseBundle: MessageBundle = enUS,
  expandedBundle: MessageBundle = pseudoEn,
  minExpansionRatio = 1.4
): ExpansionCheckResult {
  const missingKeys: string[] = [];
  const underExpandedKeys: ExpansionCheckResult["underExpandedKeys"] = [];
  const placeholderMismatches: string[] = [];
  let minRatioObserved = Number.POSITIVE_INFINITY;

  for (const [key, baseText] of Object.entries(baseBundle)) {
    const pseudoText = expandedBundle[key];
    if (typeof pseudoText !== "string") {
      missingKeys.push(key);
      continue;
    }

    const basePlaceholders = extractPlaceholders(baseText);
    const pseudoPlaceholders = extractPlaceholders(pseudoText);
    if (
      basePlaceholders.length !== pseudoPlaceholders.length ||
      basePlaceholders.some((p, idx) => p !== pseudoPlaceholders[idx])
    ) {
      placeholderMismatches.push(key);
    }

    const ratio = pseudoText.length / Math.max(baseText.length, 1);
    if (ratio < minRatioObserved) {
      minRatioObserved = ratio;
    }
    if (ratio < minExpansionRatio) {
      underExpandedKeys.push({
        key,
        enLength: baseText.length,
        pseudoLength: pseudoText.length,
        ratio: Number(ratio.toFixed(3)),
      });
    }
  }

  return {
    passed:
      missingKeys.length === 0 &&
      underExpandedKeys.length === 0 &&
      placeholderMismatches.length === 0,
    minRatioObserved: Number.isFinite(minRatioObserved)
      ? Number(minRatioObserved.toFixed(3))
      : 0,
    missingKeys,
    underExpandedKeys,
    placeholderMismatches,
  };
}
