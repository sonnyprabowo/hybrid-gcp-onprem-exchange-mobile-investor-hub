export const APP_CHECK_HEADER = "X-Firebase-AppCheck";

export type AppCheckProviderKind =
  | "playIntegrity"
  | "appAttest"
  | "recaptchaEnterprise";

export interface AppCheckConfig {
  platform: "android" | "ios" | "web";
  provider: AppCheckProviderKind;
  siteKeyOrAppId: string;
  isTokenAutoRefreshEnabled: boolean;
}

export interface AttestedRequestOptions {
  method?: "GET" | "POST" | "PUT" | "DELETE";
  appCheckToken: string | null | undefined;
  bearerToken?: string | null | undefined;
  requireAuth?: boolean;
  headers?: Record<string, string>;
  body?: string;
}

export class AppCheckError extends Error {
  readonly code: string;

  constructor(code: string, message: string) {
    super(message);
    this.name = "AppCheckError";
    this.code = code;
  }
}

const EXPECTED_PROVIDER_BY_PLATFORM: Record<
  AppCheckConfig["platform"],
  AppCheckProviderKind
> = {
  android: "playIntegrity",
  ios: "appAttest",
  web: "recaptchaEnterprise",
};

const FORBIDDEN_TOKEN_PATTERNS = [
  /debug/i,
  /^dummy/i,
  /^hardcoded/i,
  /^test-secret/i,
];

export function configureAppCheck(config: AppCheckConfig): AppCheckConfig {
  const siteKeyOrAppId = (config.siteKeyOrAppId ?? "").trim();
  if (!siteKeyOrAppId) {
    throw new AppCheckError(
      "APP_CHECK_CONFIG_INVALID",
      "App Check site key or app identifier must be provided at runtime."
    );
  }
  for (const pattern of FORBIDDEN_TOKEN_PATTERNS) {
    if (pattern.test(siteKeyOrAppId)) {
      throw new AppCheckError(
        "APP_CHECK_UNSAFE_CONFIG",
        "Debug or placeholder App Check identifiers are prohibited."
      );
    }
  }
  const expectedProvider = EXPECTED_PROVIDER_BY_PLATFORM[config.platform];
  if (config.provider !== expectedProvider) {
    throw new AppCheckError(
      "APP_CHECK_PROVIDER_MISMATCH",
      `Platform ${config.platform} must use ${expectedProvider} provider.`
    );
  }
  return {
    platform: config.platform,
    provider: config.provider,
    siteKeyOrAppId,
    isTokenAutoRefreshEnabled: Boolean(config.isTokenAutoRefreshEnabled),
  };
}

export function requireAppCheckToken(
  token: string | null | undefined
): string {
  const normalized = typeof token === "string" ? token.trim() : "";
  if (!normalized) {
    throw new AppCheckError(
      "APP_CHECK_TOKEN_REQUIRED",
      "Firebase App Check attestation token is required."
    );
  }
  for (const pattern of FORBIDDEN_TOKEN_PATTERNS) {
    if (pattern.test(normalized)) {
      throw new AppCheckError(
        "APP_CHECK_TOKEN_REJECTED",
        "Debug or placeholder App Check tokens are rejected."
      );
    }
  }
  return normalized;
}

export function buildAttestedHeaders(
  options: Pick<
    AttestedRequestOptions,
    "appCheckToken" | "bearerToken" | "requireAuth" | "headers"
  >
): Record<string, string> {
  const attestedToken = requireAppCheckToken(options.appCheckToken);
  const resolved: Record<string, string> = {
    Accept: "application/json",
    ...(options.headers ?? {}),
    [APP_CHECK_HEADER]: attestedToken,
  };

  if (options.requireAuth) {
    const bearer =
      typeof options.bearerToken === "string" ? options.bearerToken.trim() : "";
    if (!bearer) {
      throw new AppCheckError(
        "OIDC_BEARER_REQUIRED",
        "OIDC bearer token is required for authenticated investor endpoints."
      );
    }
    resolved["Authorization"] = `Bearer ${bearer}`;
  } else if (
    typeof options.bearerToken === "string" &&
    options.bearerToken.trim().length > 0
  ) {
    resolved["Authorization"] = `Bearer ${options.bearerToken.trim()}`;
  }

  return resolved;
}

export type FetchLike = (
  input: string,
  init?: { method?: string; headers?: Record<string, string>; body?: string }
) => Promise<Response>;

export async function attestedFetch(
  url: string,
  options: AttestedRequestOptions,
  fetchImpl: FetchLike = fetch
): Promise<Response> {
  const headers = buildAttestedHeaders(options);
  if (options.body && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
  return fetchImpl(url, {
    method: options.method ?? "GET",
    headers,
    body: options.body,
  });
}
