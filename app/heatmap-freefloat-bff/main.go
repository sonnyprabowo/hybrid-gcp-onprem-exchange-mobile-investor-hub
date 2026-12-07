package main

import (
	"context"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"net"
	"net/http"
	"net/netip"
	"os"
	"os/signal"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"
)

const (
	exchangeName       = "ARCHIPELAGO-EX"
	defaultRegion      = "us-central1"
	defaultListenAddr  = "0.0.0.0:8081"
	defaultRedisAddr   = "10.70.64.10:6379"
	defaultAtlasVIP    = "10.70.240.10"
	defaultClickVIP    = "10.70.240.20"
	maxHeatmapLimit    = 100
	defaultPageLimit   = 50
	maxWatchlistItems  = 50
	defaultRedisBudget = 2 * time.Second
	defaultStoreBudget = 5 * time.Second
	defaultProbeBudget = 1 * time.Second
)

var (
	tickerPattern = regexp.MustCompile(`^[A-Z0-9]{1,8}$`)
	sectorPattern = regexp.MustCompile(`^[A-Za-z0-9 _-]{1,64}$`)
	jwtPattern    = regexp.MustCompile(`eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+`)
	bearerPattern = regexp.MustCompile(`(?i)\bbearer\s+[A-Za-z0-9._~+/-]+=*`)
	tokenPattern  = regexp.MustCompile(`(?i)\b(?:fcm|apns|exponent)-[A-Za-z0-9._:-]+`)

	pscPrimaryRange = netip.MustParsePrefix("10.70.240.0/24")
	pscDRRange      = netip.MustParsePrefix("10.71.240.0/24")

	errNotFound        = errors.New("resource not found")
	errVersionConflict = errors.New("optimistic concurrency version conflict")
	errDuplicateName   = errors.New("duplicate watchlist name")
	errProfileErased   = errors.New("investor profile has been erased")
)

// Config defines runtime configuration for the heatmap-freefloat-bff service.
type Config struct {
	Region             string
	ListenAddr         string
	RedisAddr          string
	AtlasPSC           string
	ClickHousePSC      string
	AppCheckSecret     []byte
	OIDCSecret         []byte
	RedisDeadline      time.Duration
	ClickHouseDeadline time.Duration
	AtlasDeadline      time.Duration
	ProbeDeadline      time.Duration
	Clock              func() time.Time
}

// DefaultConfig loads service configuration from environment variables.
func DefaultConfig() Config {
	appSecret := []byte(os.Getenv("APPCHECK_HMAC_SECRET"))
	if len(appSecret) == 0 {
		appSecret = generateEphemeralSecret()
	}
	oidcSecret := []byte(os.Getenv("OIDC_HMAC_SECRET"))
	if len(oidcSecret) == 0 {
		oidcSecret = generateEphemeralSecret()
	}
	return Config{
		Region:             envOrDefault("REGION", defaultRegion),
		ListenAddr:         envOrDefault("LISTEN_ADDR", defaultListenAddr),
		RedisAddr:          envOrDefault("REDIS_ADDR", defaultRedisAddr),
		AtlasPSC:           envOrDefault("ATLAS_PSC_VIP", defaultAtlasVIP),
		ClickHousePSC:      envOrDefault("CLICKHOUSE_PSC_VIP", defaultClickVIP),
		AppCheckSecret:     appSecret,
		OIDCSecret:         oidcSecret,
		RedisDeadline:      defaultRedisBudget,
		ClickHouseDeadline: defaultStoreBudget,
		AtlasDeadline:      defaultStoreBudget,
		ProbeDeadline:      defaultProbeBudget,
		Clock:              time.Now,
	}
}

func envOrDefault(key, fallback string) string {
	if v := strings.TrimSpace(os.Getenv(key)); v != "" {
		return v
	}
	return fallback
}

func generateEphemeralSecret() []byte {
	buf := make([]byte, 32)
	if _, err := rand.Read(buf); err != nil {
		return []byte("ephemeral-fallback-key")
	}
	return buf
}

// ValidatePSCEndpoints enforces that ClickHouse and MongoDB Atlas endpoints
// resolve strictly to private PSC /24 ranges (10.70.240.0/24 or 10.71.240.0/24).
func ValidatePSCEndpoints(clickhouseEndpoint, atlasEndpoint string) error {
	if err := validateSinglePSCEndpoint("clickhouse", clickhouseEndpoint); err != nil {
		return err
	}
	if err := validateSinglePSCEndpoint("atlas", atlasEndpoint); err != nil {
		return err
	}
	return nil
}

func validateSinglePSCEndpoint(name, raw string) error {
	trimmed := strings.TrimSpace(raw)
	if trimmed == "" {
		return fmt.Errorf("%s PSC endpoint is required", name)
	}
	host := trimmed
	if strings.Contains(trimmed, ":") {
		h, port, err := net.SplitHostPort(trimmed)
		if err != nil {
			return fmt.Errorf("%s PSC endpoint %q has invalid host:port: %w", name, raw, err)
		}
		if port == "" {
			return fmt.Errorf("%s PSC endpoint %q has empty port", name, raw)
		}
		host = h
	}
	addr, err := netip.ParseAddr(host)
	if err != nil {
		return fmt.Errorf("%s PSC endpoint %q must be a private IPv4 literal, not DNS or malformed host", name, raw)
	}
	if !addr.Is4() || (!pscPrimaryRange.Contains(addr) && !pscDRRange.Contains(addr)) {
		return fmt.Errorf("%s PSC IP %s is outside permitted private PSC /24 ranges (10.70.240.0/24, 10.71.240.0/24)", name, addr)
	}
	return nil
}

// HealthStatus represents the liveness payload.
type HealthStatus struct {
	Status string `json:"status"`
	Region string `json:"region"`
	TsUTC  string `json:"ts_utc"`
}

// ReadinessStatus represents the per-region isolated readiness payload.
type ReadinessStatus struct {
	Ready            bool   `json:"ready"`
	Region           string `json:"region"`
	Degraded         bool   `json:"degraded"`
	ClickHouseStatus string `json:"clickhouse_status"`
	AtlasStatus      string `json:"atlas_status"`
	RedisStatus      string `json:"redis_status"`
	TsUTC            string `json:"ts_utc"`
}

// HeatmapItem represents one sector heatmap entry.
type HeatmapItem struct {
	Ticker     string `json:"ticker"`
	Sector     string `json:"sector"`
	OpenBp     int64  `json:"open_bp"`
	LastBp     int64  `json:"last_bp"`
	Vol        uint64 `json:"vol"`
	TurnoverBp int64  `json:"turnover_bp"`
	UpdatedAt  string `json:"updated_at"`
}

// HeatmapResponse represents the sector heatmap response payload.
type HeatmapResponse struct {
	Exchange  string        `json:"exchange"`
	Stale     bool          `json:"stale"`
	StaleAsOf *string       `json:"stale_as_of"`
	Items     []HeatmapItem `json:"items"`
}

// FreeFloatBucket represents an aggregated free-float concentration bucket.
type FreeFloatBucket struct {
	TierBucket  string  `json:"tier_bucket"`
	HolderCount uint32  `json:"holder_count"`
	SharePct    float64 `json:"share_pct"`
}

// FreeFloatResponse represents masked concentration tiers for a ticker.
type FreeFloatResponse struct {
	Exchange     string            `json:"exchange"`
	Ticker       string            `json:"ticker"`
	SnapshotDate string            `json:"snapshot_date"`
	Stale        bool              `json:"stale"`
	StaleAsOf    *string           `json:"stale_as_of"`
	Buckets      []FreeFloatBucket `json:"buckets"`
}

// BrokerFlowEntry represents an anonymized broker-flow aggregate.
type BrokerFlowEntry struct {
	BrokerBucket string `json:"broker_bucket"`
	BuyVol       int64  `json:"buy_vol"`
	SellVol      int64  `json:"sell_vol"`
	NetVol       int64  `json:"net_vol"`
	NetValueBp   int64  `json:"net_value_bp"`
}

// BrokerFlowResponse represents anonymized intraday broker-flow summaries.
type BrokerFlowResponse struct {
	Exchange     string            `json:"exchange"`
	Ticker       string            `json:"ticker"`
	ExchangeDate string            `json:"exchange_date"`
	Stale        bool              `json:"stale"`
	StaleAsOf    *string           `json:"stale_as_of"`
	Flows        []BrokerFlowEntry `json:"flows"`
}

// Watchlist represents an investor watchlist with optimistic concurrency version.
type Watchlist struct {
	ID        string   `json:"id"`
	OwnerSub  string   `json:"owner_sub"`
	Name      string   `json:"name"`
	Tickers   []string `json:"tickers"`
	Version   int      `json:"version"`
	UpdatedAt string   `json:"updated_at"`
}

// WatchlistListResponse wraps owned watchlists.
type WatchlistListResponse struct {
	Items []Watchlist `json:"items"`
}

// WatchlistCreateRequest validates watchlist creation payloads.
type WatchlistCreateRequest struct {
	Name    string   `json:"name"`
	Tickers []string `json:"tickers"`
}

// WatchlistUpdateRequest validates OCC watchlist updates.
type WatchlistUpdateRequest struct {
	ID      string   `json:"id"`
	Name    string   `json:"name"`
	Tickers []string `json:"tickers"`
	Version int      `json:"version"`
}

// AlertRule represents an investor price or corporate-action alert rule.
type AlertRule struct {
	ID          string `json:"id"`
	OwnerSub    string `json:"owner_sub"`
	Ticker      string `json:"ticker"`
	RuleType    string `json:"rule_type"`
	ThresholdBp int64  `json:"threshold_bp"`
	Active      bool   `json:"active"`
	Version     int    `json:"version"`
	UpdatedAt   string `json:"updated_at"`
}

// AlertRuleListResponse wraps owned alert rules.
type AlertRuleListResponse struct {
	Items []AlertRule `json:"items"`
}

// AlertRuleCreateRequest validates alert rule creation payloads.
type AlertRuleCreateRequest struct {
	Ticker      string `json:"ticker"`
	RuleType    string `json:"rule_type"`
	ThresholdBp *int64 `json:"threshold_bp"`
	Active      *bool  `json:"active"`
}

// AlertRuleUpdateRequest validates OCC alert rule updates.
type AlertRuleUpdateRequest struct {
	ID          string `json:"id"`
	Ticker      string `json:"ticker"`
	RuleType    string `json:"rule_type"`
	ThresholdBp *int64 `json:"threshold_bp"`
	Active      *bool  `json:"active"`
	Version     int    `json:"version"`
}

// DeleteAck confirms single-record deletion.
type DeleteAck struct {
	Deleted bool   `json:"deleted"`
	ID      string `json:"id"`
}

// DsarExportResponse represents an investor DSAR export bundle with tokens redacted.
type DsarExportResponse struct {
	ExportedAt      string      `json:"exported_at"`
	OwnerSub        string      `json:"owner_sub"`
	Watchlists      []Watchlist `json:"watchlists"`
	Alerts          []AlertRule `json:"alerts"`
	PushTokensCount int         `json:"push_tokens_count"`
}

// DsarDeleteResponse summarizes an idempotent hard-delete cascade.
type DsarDeleteResponse struct {
	Deleted           bool   `json:"deleted"`
	WatchlistsDeleted int    `json:"watchlists_deleted"`
	AlertsDeleted     int    `json:"alerts_deleted"`
	PushTokensDeleted int    `json:"push_tokens_deleted"`
	CompletedAt       string `json:"completed_at"`
}

// ErrorResponse matches the OpenAPI error payload schema.
type ErrorResponse struct {
	Code      string `json:"code"`
	Message   string `json:"message"`
	RequestID string `json:"request_id,omitempty"`
}

// AnalyticsStore models regional ClickHouse analytical queries over PSC.
type AnalyticsStore interface {
	QueryHeatmaps(ctx context.Context, sector string, limit int) ([]HeatmapItem, error)
	QueryFreeFloat(ctx context.Context, ticker string, limit int) ([]FreeFloatBucket, string, error)
	QueryBrokerFlow(ctx context.Context, ticker string, limit int) ([]BrokerFlowEntry, string, error)
	Ping(ctx context.Context) error
}

// RegionalCache models regional Memorystore Redis fallback snapshots.
type RegionalCache interface {
	GetHeatmapsSnapshot(ctx context.Context, sector string, limit int) ([]HeatmapItem, time.Time, error)
	PutHeatmapsSnapshot(ctx context.Context, items []HeatmapItem, asOf time.Time) error
	GetFreeFloatSnapshot(ctx context.Context, ticker string, limit int) ([]FreeFloatBucket, string, time.Time, error)
	GetBrokerFlowSnapshot(ctx context.Context, ticker string, limit int) ([]BrokerFlowEntry, string, time.Time, error)
	Ping(ctx context.Context) error
}

// InvestorStore models MongoDB Atlas document operations over PSC.
type InvestorStore interface {
	ListWatchlists(ctx context.Context, ownerSub string, limit int) ([]Watchlist, error)
	CreateWatchlist(ctx context.Context, ownerSub, name string, tickers []string, now time.Time) (Watchlist, error)
	UpdateWatchlist(ctx context.Context, ownerSub string, req WatchlistUpdateRequest, now time.Time) (Watchlist, error)
	DeleteWatchlist(ctx context.Context, ownerSub, id string, expectedVersion int) error
	ListAlerts(ctx context.Context, ownerSub string, limit int) ([]AlertRule, error)
	CreateAlert(ctx context.Context, ownerSub string, req AlertRuleCreateRequest, now time.Time) (AlertRule, error)
	UpdateAlert(ctx context.Context, ownerSub string, req AlertRuleUpdateRequest, now time.Time) (AlertRule, error)
	DeleteAlert(ctx context.Context, ownerSub, id string, expectedVersion int) error
	ExportUser(ctx context.Context, ownerSub string, now time.Time) (DsarExportResponse, error)
	DeleteUser(ctx context.Context, ownerSub string, now time.Time) (DsarDeleteResponse, error)
	Ping(ctx context.Context) error
}

// JWTClaims represents verified token claims.
type JWTClaims struct {
	Sub   string `json:"sub"`
	AppID string `json:"app_id,omitempty"`
	Iss   string `json:"iss,omitempty"`
	Aud   string `json:"aud,omitempty"`
	Exp   int64  `json:"exp"`
	Iat   int64  `json:"iat,omitempty"`
}

// VerifyHS256JWT validates an HS256-signed JWT and checks expiration.
func VerifyHS256JWT(token string, secret []byte, now time.Time) (JWTClaims, error) {
	parts := strings.Split(strings.TrimSpace(token), ".")
	if len(parts) != 3 {
		return JWTClaims{}, errors.New("malformed jwt")
	}
	headerBytes, err := base64.RawURLEncoding.DecodeString(parts[0])
	if err != nil {
		return JWTClaims{}, errors.New("invalid jwt header encoding")
	}
	var hdr struct {
		Alg string `json:"alg"`
		Typ string `json:"typ"`
	}
	if err := json.Unmarshal(headerBytes, &hdr); err != nil || hdr.Alg != "HS256" {
		return JWTClaims{}, errors.New("unsupported jwt algorithm")
	}
	if hdr.Typ != "" && !strings.EqualFold(hdr.Typ, "JWT") {
		return JWTClaims{}, errors.New("unexpected jwt typ")
	}
	gotSig, err := base64.RawURLEncoding.DecodeString(parts[2])
	if err != nil || len(gotSig) == 0 {
		return JWTClaims{}, errors.New("invalid jwt signature encoding")
	}
	mac := hmac.New(sha256.New, secret)
	mac.Write([]byte(parts[0] + "." + parts[1]))
	expectedSig := mac.Sum(nil)
	if !hmac.Equal(gotSig, expectedSig) {
		return JWTClaims{}, errors.New("invalid jwt signature")
	}
	payloadBytes, err := base64.RawURLEncoding.DecodeString(parts[1])
	if err != nil {
		return JWTClaims{}, errors.New("invalid jwt payload encoding")
	}
	var claims JWTClaims
	if err := json.Unmarshal(payloadBytes, &claims); err != nil {
		return JWTClaims{}, errors.New("invalid jwt claims json")
	}
	if claims.Exp <= 0 || now.Unix() >= claims.Exp {
		return JWTClaims{}, errors.New("jwt expired or missing exp")
	}
	return claims, nil
}

// ScrubString redacts bearer credentials, JWT strings, and device push tokens.
func ScrubString(s string) string {
	out := bearerPattern.ReplaceAllString(s, "Bearer [REDACTED]")
	out = jwtPattern.ReplaceAllString(out, "[REDACTED_JWT]")
	out = tokenPattern.ReplaceAllString(out, "[REDACTED_TOKEN]")
	return out
}

func isSensitiveKey(k string) bool {
	lower := strings.ToLower(strings.TrimSpace(k))
	for _, needle := range []string{
		"authorization",
		"appcheck",
		"x-firebase-appcheck",
		"push_token",
		"device_token",
		"token",
		"bearer",
		"secret",
		"password",
		"credential",
		"cookie",
		"jwt",
		"owner_sub",
	} {
		if lower == needle || strings.Contains(lower, needle) {
			return true
		}
	}
	return lower == "sub"
}

// ScrubAttr redacts sensitive structured log attributes recursively.
func ScrubAttr(a slog.Attr) slog.Attr {
	if isSensitiveKey(a.Key) {
		return slog.String(a.Key, "[REDACTED]")
	}
	switch a.Value.Kind() {
	case slog.KindString:
		return slog.String(a.Key, ScrubString(a.Value.String()))
	case slog.KindGroup:
		group := a.Value.Group()
		cleaned := make([]slog.Attr, len(group))
		for i, item := range group {
			cleaned[i] = ScrubAttr(item)
		}
		return slog.Attr{Key: a.Key, Value: slog.GroupValue(cleaned...)}
	default:
		return a
	}
}

// ScrubbingHandler wraps an slog.Handler to strip secrets, subjects, and tokens.
type ScrubbingHandler struct {
	inner slog.Handler
}

// NewScrubbingLogger builds a JSON logger that redacts credentials and subjects.
func NewScrubbingLogger(w io.Writer) *slog.Logger {
	base := slog.NewJSONHandler(w, &slog.HandlerOptions{
		Level:       slog.LevelInfo,
		ReplaceAttr: func(_ []string, a slog.Attr) slog.Attr { return ScrubAttr(a) },
	})
	return slog.New(&ScrubbingHandler{inner: base})
}

func (h *ScrubbingHandler) Enabled(ctx context.Context, level slog.Level) bool {
	return h.inner.Enabled(ctx, level)
}

func (h *ScrubbingHandler) Handle(ctx context.Context, r slog.Record) error {
	clean := slog.NewRecord(r.Time, r.Level, ScrubString(r.Message), r.PC)
	r.Attrs(func(a slog.Attr) bool {
		clean.AddAttrs(ScrubAttr(a))
		return true
	})
	return h.inner.Handle(ctx, clean)
}

func (h *ScrubbingHandler) WithAttrs(attrs []slog.Attr) slog.Handler {
	cleaned := make([]slog.Attr, len(attrs))
	for i, a := range attrs {
		cleaned[i] = ScrubAttr(a)
	}
	return &ScrubbingHandler{inner: h.inner.WithAttrs(cleaned)}
}

func (h *ScrubbingHandler) WithGroup(name string) slog.Handler {
	return &ScrubbingHandler{inner: h.inner.WithGroup(name)}
}

type contextKey string

const subjectContextKey contextKey = "oidc_sub"

// Server serves the ARCHIPELAGO-EX BFF HTTP API.
type Server struct {
	cfg       Config
	analytics AnalyticsStore
	cache     RegionalCache
	investors InvestorStore
	logger    *slog.Logger
	handler   http.Handler
}

// NewServer validates PSC configuration and constructs the HTTP handler tree.
func NewServer(
	cfg Config,
	analytics AnalyticsStore,
	cache RegionalCache,
	investors InvestorStore,
	logger *slog.Logger,
) (*Server, error) {
	if err := ValidatePSCEndpoints(cfg.ClickHousePSC, cfg.AtlasPSC); err != nil {
		return nil, err
	}
	if cfg.Clock == nil {
		cfg.Clock = time.Now
	}
	if cfg.RedisDeadline <= 0 {
		cfg.RedisDeadline = defaultRedisBudget
	}
	if cfg.ClickHouseDeadline <= 0 {
		cfg.ClickHouseDeadline = defaultStoreBudget
	}
	if cfg.AtlasDeadline <= 0 {
		cfg.AtlasDeadline = defaultStoreBudget
	}
	if cfg.ProbeDeadline <= 0 {
		cfg.ProbeDeadline = defaultProbeBudget
	}
	if logger == nil {
		logger = NewScrubbingLogger(os.Stdout)
	}

	s := &Server{
		cfg:       cfg,
		analytics: analytics,
		cache:     cache,
		investors: investors,
		logger:    logger,
	}

	mux := http.NewServeMux()
	mux.HandleFunc("GET /api/v1/healthz", s.handleHealthz)
	mux.HandleFunc("GET /api/v1/readyz", s.handleReadyz)
	mux.HandleFunc("GET /api/v1/heatmaps", s.requireAppCheck(s.handleHeatmaps))
	mux.HandleFunc("GET /api/v1/freefloat/{ticker}", s.requireAppCheck(s.handleFreeFloat))
	mux.HandleFunc("GET /api/v1/broker-flow/{ticker}", s.requireAppCheck(s.handleBrokerFlow))
	mux.HandleFunc("GET /api/v1/watchlists", s.requireAuth(s.handleListWatchlists))
	mux.HandleFunc("POST /api/v1/watchlists", s.requireAuth(s.handleCreateWatchlist))
	mux.HandleFunc("PUT /api/v1/watchlists", s.requireAuth(s.handleUpdateWatchlist))
	mux.HandleFunc("DELETE /api/v1/watchlists", s.requireAuth(s.handleDeleteWatchlist))
	mux.HandleFunc("GET /api/v1/alerts", s.requireAuth(s.handleListAlerts))
	mux.HandleFunc("POST /api/v1/alerts", s.requireAuth(s.handleCreateAlert))
	mux.HandleFunc("PUT /api/v1/alerts", s.requireAuth(s.handleUpdateAlert))
	mux.HandleFunc("DELETE /api/v1/alerts", s.requireAuth(s.handleDeleteAlert))
	mux.HandleFunc("GET /api/v1/me/export", s.requireAuth(s.handleExportMe))
	mux.HandleFunc("DELETE /api/v1/me", s.requireAuth(s.handleDeleteMe))
	mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		writeError(w, r, http.StatusNotFound, "NOT_FOUND", "route not found")
	})

	s.handler = s.withAccessLog(mux)
	return s, nil
}

// Handler returns the root http.Handler for serving or httptest.
func (s *Server) Handler() http.Handler {
	return s.handler
}

type statusRecorder struct {
	http.ResponseWriter
	status int
}

func (sr *statusRecorder) WriteHeader(code int) {
	sr.status = code
	sr.ResponseWriter.WriteHeader(code)
}

func (s *Server) withAccessLog(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		start := s.cfg.Clock()
		rec := &statusRecorder{ResponseWriter: w, status: http.StatusOK}
		next.ServeHTTP(rec, r)
		latencyMs := float64(s.cfg.Clock().Sub(start).Microseconds()) / 1000.0
		s.logger.Info("http_request",
			slog.String("method", r.Method),
			slog.String("path", r.URL.Path),
			slog.Int("status", rec.status),
			slog.Float64("latency_ms", latencyMs),
			slog.String("region", s.cfg.Region),
		)
	})
}

func (s *Server) requireAppCheck(next http.HandlerFunc) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		token := strings.TrimSpace(r.Header.Get("X-Firebase-AppCheck"))
		if token == "" {
			writeError(w, r, http.StatusForbidden, "APP_CHECK_REQUIRED", "missing X-Firebase-AppCheck header")
			return
		}
		claims, err := VerifyHS256JWT(token, s.cfg.AppCheckSecret, s.cfg.Clock())
		if err != nil || (strings.TrimSpace(claims.AppID) == "" && strings.TrimSpace(claims.Sub) == "") {
			writeError(w, r, http.StatusForbidden, "APP_CHECK_INVALID", "invalid X-Firebase-AppCheck attestation")
			return
		}
		next(w, r)
	}
}

func (s *Server) requireAuth(next http.HandlerFunc) http.HandlerFunc {
	return s.requireAppCheck(func(w http.ResponseWriter, r *http.Request) {
		authHeader := strings.TrimSpace(r.Header.Get("Authorization"))
		if len(authHeader) < 8 || !strings.EqualFold(authHeader[:7], "Bearer ") {
			writeError(w, r, http.StatusUnauthorized, "UNAUTHORIZED", "missing or malformed Authorization bearer token")
			return
		}
		rawJWT := strings.TrimSpace(authHeader[7:])
		claims, err := VerifyHS256JWT(rawJWT, s.cfg.OIDCSecret, s.cfg.Clock())
		if err != nil || strings.TrimSpace(claims.Sub) == "" {
			writeError(w, r, http.StatusUnauthorized, "UNAUTHORIZED", "invalid or expired OIDC token")
			return
		}
		ctx := context.WithValue(r.Context(), subjectContextKey, claims.Sub)
		next(w, r.WithContext(ctx))
	})
}

func subjectFromContext(ctx context.Context) string {
	v, _ := ctx.Value(subjectContextKey).(string)
	return v
}

func (s *Server) handleHealthz(w http.ResponseWriter, r *http.Request) {
	writeJSON(w, http.StatusOK, HealthStatus{
		Status: "ok",
		Region: s.cfg.Region,
		TsUTC:  s.cfg.Clock().UTC().Format(time.RFC3339),
	})
}

func (s *Server) handleReadyz(w http.ResponseWriter, r *http.Request) {
	var (
		chStatus    string
		atlasStatus string
		redisStatus = "ok"
		wg          sync.WaitGroup
	)
	wg.Add(3)
	go func() {
		defer wg.Done()
		chCtx, cancel := context.WithTimeout(r.Context(), s.cfg.ProbeDeadline)
		defer cancel()
		chStatus = classifyProbeErr(s.analytics.Ping(chCtx))
	}()
	go func() {
		defer wg.Done()
		atlasCtx, cancel := context.WithTimeout(r.Context(), s.cfg.ProbeDeadline)
		defer cancel()
		atlasStatus = classifyProbeErr(s.investors.Ping(atlasCtx))
	}()
	go func() {
		defer wg.Done()
		redisCtx, cancel := context.WithTimeout(r.Context(), s.cfg.ProbeDeadline)
		defer cancel()
		if err := s.cache.Ping(redisCtx); err != nil {
			redisStatus = "unavailable"
		}
	}()
	wg.Wait()

	degraded := chStatus != "ok" || atlasStatus != "ok" || redisStatus != "ok"
	if redisStatus == "unavailable" && chStatus != "ok" {
		writeError(w, r, http.StatusServiceUnavailable, "REGION_UNAVAILABLE", "regional analytical store and cache fallback are unavailable")
		return
	}

	writeJSON(w, http.StatusOK, ReadinessStatus{
		Ready:            true,
		Region:           s.cfg.Region,
		Degraded:         degraded,
		ClickHouseStatus: chStatus,
		AtlasStatus:      atlasStatus,
		RedisStatus:      redisStatus,
		TsUTC:            s.cfg.Clock().UTC().Format(time.RFC3339),
	})
}

func classifyProbeErr(err error) string {
	if err == nil {
		return "ok"
	}
	if errors.Is(err, context.DeadlineExceeded) {
		return "degraded"
	}
	return "unavailable"
}

func (s *Server) handleHeatmaps(w http.ResponseWriter, r *http.Request) {
	q := r.URL.Query()
	sector := ""
	if q.Has("sector") {
		sector = strings.TrimSpace(q.Get("sector"))
		if !sectorPattern.MatchString(sector) {
			writeError(w, r, http.StatusBadRequest, "INVALID_ARGUMENT", "invalid sector parameter")
			return
		}
	}
	limit, err := parseLimitParam(r, defaultPageLimit)
	if err != nil {
		writeError(w, r, http.StatusBadRequest, "INVALID_ARGUMENT", err.Error())
		return
	}

	chCtx, chCancel := context.WithTimeout(r.Context(), s.cfg.ClickHouseDeadline)
	defer chCancel()
	items, chErr := s.analytics.QueryHeatmaps(chCtx, sector, limit)
	if chErr == nil {
		if items == nil {
			items = []HeatmapItem{}
		}
		writeJSON(w, http.StatusOK, HeatmapResponse{
			Exchange:  exchangeName,
			Stale:     false,
			StaleAsOf: nil,
			Items:     items,
		})
		return
	}

	redisCtx, redisCancel := context.WithTimeout(r.Context(), s.cfg.RedisDeadline)
	defer redisCancel()
	cached, asOf, cacheErr := s.cache.GetHeatmapsSnapshot(redisCtx, sector, limit)
	if cacheErr == nil {
		if cached == nil {
			cached = []HeatmapItem{}
		}
		staleAt := asOf.UTC().Format(time.RFC3339)
		writeJSON(w, http.StatusOK, HeatmapResponse{
			Exchange:  exchangeName,
			Stale:     true,
			StaleAsOf: &staleAt,
			Items:     cached,
		})
		return
	}

	writeUpstreamFailure(w, r, chErr, cacheErr)
}

func (s *Server) handleFreeFloat(w http.ResponseWriter, r *http.Request) {
	ticker := r.PathValue("ticker")
	if !tickerPattern.MatchString(ticker) {
		writeError(w, r, http.StatusBadRequest, "INVALID_TICKER", "ticker must match ^[A-Z0-9]{1,8}$")
		return
	}
	limit, err := parseLimitParam(r, defaultPageLimit)
	if err != nil {
		writeError(w, r, http.StatusBadRequest, "INVALID_ARGUMENT", err.Error())
		return
	}

	chCtx, chCancel := context.WithTimeout(r.Context(), s.cfg.ClickHouseDeadline)
	defer chCancel()
	buckets, snapDate, chErr := s.analytics.QueryFreeFloat(chCtx, ticker, limit)
	if chErr == nil {
		writeJSON(w, http.StatusOK, FreeFloatResponse{
			Exchange:     exchangeName,
			Ticker:       ticker,
			SnapshotDate: snapDate,
			Stale:        false,
			StaleAsOf:    nil,
			Buckets:      buckets,
		})
		return
	}
	if errors.Is(chErr, errNotFound) {
		writeError(w, r, http.StatusNotFound, "NOT_FOUND", "ticker not found")
		return
	}

	redisCtx, redisCancel := context.WithTimeout(r.Context(), s.cfg.RedisDeadline)
	defer redisCancel()
	cached, snapDate, asOf, cacheErr := s.cache.GetFreeFloatSnapshot(redisCtx, ticker, limit)
	if cacheErr == nil {
		staleAt := asOf.UTC().Format(time.RFC3339)
		writeJSON(w, http.StatusOK, FreeFloatResponse{
			Exchange:     exchangeName,
			Ticker:       ticker,
			SnapshotDate: snapDate,
			Stale:        true,
			StaleAsOf:    &staleAt,
			Buckets:      cached,
		})
		return
	}
	if errors.Is(cacheErr, errNotFound) {
		writeError(w, r, http.StatusNotFound, "NOT_FOUND", "ticker not found")
		return
	}

	writeUpstreamFailure(w, r, chErr, cacheErr)
}

func (s *Server) handleBrokerFlow(w http.ResponseWriter, r *http.Request) {
	ticker := r.PathValue("ticker")
	if !tickerPattern.MatchString(ticker) {
		writeError(w, r, http.StatusBadRequest, "INVALID_TICKER", "ticker must match ^[A-Z0-9]{1,8}$")
		return
	}
	limit, err := parseLimitParam(r, defaultPageLimit)
	if err != nil {
		writeError(w, r, http.StatusBadRequest, "INVALID_ARGUMENT", err.Error())
		return
	}

	chCtx, chCancel := context.WithTimeout(r.Context(), s.cfg.ClickHouseDeadline)
	defer chCancel()
	flows, exchDate, chErr := s.analytics.QueryBrokerFlow(chCtx, ticker, limit)
	if chErr == nil {
		writeJSON(w, http.StatusOK, BrokerFlowResponse{
			Exchange:     exchangeName,
			Ticker:       ticker,
			ExchangeDate: exchDate,
			Stale:        false,
			StaleAsOf:    nil,
			Flows:        flows,
		})
		return
	}
	if errors.Is(chErr, errNotFound) {
		writeError(w, r, http.StatusNotFound, "NOT_FOUND", "ticker not found")
		return
	}

	redisCtx, redisCancel := context.WithTimeout(r.Context(), s.cfg.RedisDeadline)
	defer redisCancel()
	cached, exchDate, asOf, cacheErr := s.cache.GetBrokerFlowSnapshot(redisCtx, ticker, limit)
	if cacheErr == nil {
		staleAt := asOf.UTC().Format(time.RFC3339)
		writeJSON(w, http.StatusOK, BrokerFlowResponse{
			Exchange:     exchangeName,
			Ticker:       ticker,
			ExchangeDate: exchDate,
			Stale:        true,
			StaleAsOf:    &staleAt,
			Flows:        cached,
		})
		return
	}
	if errors.Is(cacheErr, errNotFound) {
		writeError(w, r, http.StatusNotFound, "NOT_FOUND", "ticker not found")
		return
	}

	writeUpstreamFailure(w, r, chErr, cacheErr)
}

func (s *Server) handleListWatchlists(w http.ResponseWriter, r *http.Request) {
	limit, err := parseLimitParam(r, defaultPageLimit)
	if err != nil {
		writeError(w, r, http.StatusBadRequest, "INVALID_ARGUMENT", err.Error())
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), s.cfg.AtlasDeadline)
	defer cancel()
	items, err := s.investors.ListWatchlists(ctx, subjectFromContext(r.Context()), limit)
	if err != nil {
		writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, WatchlistListResponse{Items: items})
}

func (s *Server) handleCreateWatchlist(w http.ResponseWriter, r *http.Request) {
	var req WatchlistCreateRequest
	if err := decodeStrictJSON(r.Body, &req); err != nil {
		writeError(w, r, http.StatusBadRequest, "INVALID_ARGUMENT", err.Error())
		return
	}
	name := strings.TrimSpace(req.Name)
	if len(name) < 1 || len(name) > 64 {
		writeError(w, r, http.StatusBadRequest, "INVALID_ARGUMENT", "watchlist name must be 1..64 characters")
		return
	}
	if err := validateTickerList(req.Tickers); err != nil {
		writeError(w, r, http.StatusBadRequest, "INVALID_ARGUMENT", err.Error())
		return
	}

	ctx, cancel := context.WithTimeout(r.Context(), s.cfg.AtlasDeadline)
	defer cancel()
	created, err := s.investors.CreateWatchlist(ctx, subjectFromContext(r.Context()), name, req.Tickers, s.cfg.Clock())
	if err != nil {
		writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusCreated, created)
}

func (s *Server) handleUpdateWatchlist(w http.ResponseWriter, r *http.Request) {
	var req WatchlistUpdateRequest
	if err := decodeStrictJSON(r.Body, &req); err != nil {
		writeError(w, r, http.StatusBadRequest, "INVALID_ARGUMENT", err.Error())
		return
	}
	req.ID = strings.TrimSpace(req.ID)
	req.Name = strings.TrimSpace(req.Name)
	if len(req.ID) < 1 || len(req.ID) > 128 {
		writeError(w, r, http.StatusBadRequest, "INVALID_ARGUMENT", "watchlist id must be 1..128 characters")
		return
	}
	if len(req.Name) < 1 || len(req.Name) > 64 {
		writeError(w, r, http.StatusBadRequest, "INVALID_ARGUMENT", "watchlist name must be 1..64 characters")
		return
	}
	if req.Version < 1 {
		writeError(w, r, http.StatusBadRequest, "INVALID_ARGUMENT", "version must be >= 1")
		return
	}
	if err := validateTickerList(req.Tickers); err != nil {
		writeError(w, r, http.StatusBadRequest, "INVALID_ARGUMENT", err.Error())
		return
	}

	ctx, cancel := context.WithTimeout(r.Context(), s.cfg.AtlasDeadline)
	defer cancel()
	updated, err := s.investors.UpdateWatchlist(ctx, subjectFromContext(r.Context()), req, s.cfg.Clock())
	if err != nil {
		writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, updated)
}

func (s *Server) handleDeleteWatchlist(w http.ResponseWriter, r *http.Request) {
	id, version, err := parseDeleteParams(r)
	if err != nil {
		writeError(w, r, http.StatusBadRequest, "INVALID_ARGUMENT", err.Error())
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), s.cfg.AtlasDeadline)
	defer cancel()
	if err := s.investors.DeleteWatchlist(ctx, subjectFromContext(r.Context()), id, version); err != nil {
		writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, DeleteAck{Deleted: true, ID: id})
}

func (s *Server) handleListAlerts(w http.ResponseWriter, r *http.Request) {
	limit, err := parseLimitParam(r, defaultPageLimit)
	if err != nil {
		writeError(w, r, http.StatusBadRequest, "INVALID_ARGUMENT", err.Error())
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), s.cfg.AtlasDeadline)
	defer cancel()
	items, err := s.investors.ListAlerts(ctx, subjectFromContext(r.Context()), limit)
	if err != nil {
		writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, AlertRuleListResponse{Items: items})
}

func (s *Server) handleCreateAlert(w http.ResponseWriter, r *http.Request) {
	var req AlertRuleCreateRequest
	if err := decodeStrictJSON(r.Body, &req); err != nil {
		writeError(w, r, http.StatusBadRequest, "INVALID_ARGUMENT", err.Error())
		return
	}
	if !tickerPattern.MatchString(req.Ticker) {
		writeError(w, r, http.StatusBadRequest, "INVALID_TICKER", "ticker must match ^[A-Z0-9]{1,8}$")
		return
	}
	if !isValidRuleType(req.RuleType) {
		writeError(w, r, http.StatusBadRequest, "INVALID_ARGUMENT", "unsupported rule_type")
		return
	}
	if req.ThresholdBp == nil || *req.ThresholdBp < 0 {
		writeError(w, r, http.StatusBadRequest, "INVALID_ARGUMENT", "threshold_bp must be a non-negative integer")
		return
	}
	if req.Active == nil {
		defaultActive := true
		req.Active = &defaultActive
	}

	ctx, cancel := context.WithTimeout(r.Context(), s.cfg.AtlasDeadline)
	defer cancel()
	created, err := s.investors.CreateAlert(ctx, subjectFromContext(r.Context()), req, s.cfg.Clock())
	if err != nil {
		writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusCreated, created)
}

func (s *Server) handleUpdateAlert(w http.ResponseWriter, r *http.Request) {
	var req AlertRuleUpdateRequest
	if err := decodeStrictJSON(r.Body, &req); err != nil {
		writeError(w, r, http.StatusBadRequest, "INVALID_ARGUMENT", err.Error())
		return
	}
	req.ID = strings.TrimSpace(req.ID)
	if len(req.ID) < 1 || len(req.ID) > 128 {
		writeError(w, r, http.StatusBadRequest, "INVALID_ARGUMENT", "alert id must be 1..128 characters")
		return
	}
	if !tickerPattern.MatchString(req.Ticker) {
		writeError(w, r, http.StatusBadRequest, "INVALID_TICKER", "ticker must match ^[A-Z0-9]{1,8}$")
		return
	}
	if !isValidRuleType(req.RuleType) {
		writeError(w, r, http.StatusBadRequest, "INVALID_ARGUMENT", "unsupported rule_type")
		return
	}
	if req.ThresholdBp == nil || *req.ThresholdBp < 0 {
		writeError(w, r, http.StatusBadRequest, "INVALID_ARGUMENT", "threshold_bp must be a non-negative integer")
		return
	}
	if req.Active == nil {
		writeError(w, r, http.StatusBadRequest, "INVALID_ARGUMENT", "active field is required")
		return
	}
	if req.Version < 1 {
		writeError(w, r, http.StatusBadRequest, "INVALID_ARGUMENT", "version must be >= 1")
		return
	}

	ctx, cancel := context.WithTimeout(r.Context(), s.cfg.AtlasDeadline)
	defer cancel()
	updated, err := s.investors.UpdateAlert(ctx, subjectFromContext(r.Context()), req, s.cfg.Clock())
	if err != nil {
		writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, updated)
}

func (s *Server) handleDeleteAlert(w http.ResponseWriter, r *http.Request) {
	id, version, err := parseDeleteParams(r)
	if err != nil {
		writeError(w, r, http.StatusBadRequest, "INVALID_ARGUMENT", err.Error())
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), s.cfg.AtlasDeadline)
	defer cancel()
	if err := s.investors.DeleteAlert(ctx, subjectFromContext(r.Context()), id, version); err != nil {
		writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, DeleteAck{Deleted: true, ID: id})
}

func (s *Server) handleExportMe(w http.ResponseWriter, r *http.Request) {
	ctx, cancel := context.WithTimeout(r.Context(), s.cfg.AtlasDeadline)
	defer cancel()
	export, err := s.investors.ExportUser(ctx, subjectFromContext(r.Context()), s.cfg.Clock())
	if err != nil {
		writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, export)
}

func (s *Server) handleDeleteMe(w http.ResponseWriter, r *http.Request) {
	ctx, cancel := context.WithTimeout(r.Context(), s.cfg.AtlasDeadline)
	defer cancel()
	res, err := s.investors.DeleteUser(ctx, subjectFromContext(r.Context()), s.cfg.Clock())
	if err != nil {
		writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, res)
}

func parseLimitParam(r *http.Request, defaultVal int) (int, error) {
	q := r.URL.Query()
	if !q.Has("limit") {
		return defaultVal, nil
	}
	raw := strings.TrimSpace(q.Get("limit"))
	val, err := strconv.Atoi(raw)
	if err != nil || val < 1 || val > maxHeatmapLimit {
		return 0, fmt.Errorf("limit must be an integer between 1 and %d", maxHeatmapLimit)
	}
	return val, nil
}

func parseDeleteParams(r *http.Request) (string, int, error) {
	q := r.URL.Query()
	id := strings.TrimSpace(q.Get("id"))
	if len(id) < 1 || len(id) > 128 {
		return "", 0, errors.New("id query parameter must be 1..128 characters")
	}
	verRaw := strings.TrimSpace(q.Get("version"))
	version, err := strconv.Atoi(verRaw)
	if err != nil || version < 1 {
		return "", 0, errors.New("version query parameter must be integer >= 1")
	}
	return id, version, nil
}

func validateTickerList(tickers []string) error {
	if len(tickers) < 1 || len(tickers) > maxWatchlistItems {
		return fmt.Errorf("tickers must contain between 1 and %d symbols", maxWatchlistItems)
	}
	for _, t := range tickers {
		if !tickerPattern.MatchString(t) {
			return fmt.Errorf("invalid ticker symbol %q", t)
		}
	}
	return nil
}

func isValidRuleType(rt string) bool {
	return rt == "price_above" || rt == "price_below" || rt == "corporate_action"
}

func decodeStrictJSON(body io.ReadCloser, dst any) error {
	if body == nil {
		return errors.New("empty request body")
	}
	defer body.Close()
	limited := io.LimitReader(body, 1<<20)
	dec := json.NewDecoder(limited)
	dec.DisallowUnknownFields()
	if err := dec.Decode(dst); err != nil {
		return fmt.Errorf("invalid json payload: %w", err)
	}
	var trailing any
	if err := dec.Decode(&trailing); err != io.EOF {
		return errors.New("unexpected trailing json content")
	}
	return nil
}

func writeUpstreamFailure(w http.ResponseWriter, r *http.Request, primaryErr, fallbackErr error) {
	if errors.Is(primaryErr, context.DeadlineExceeded) || errors.Is(fallbackErr, context.DeadlineExceeded) {
		writeError(w, r, http.StatusGatewayTimeout, "UPSTREAM_TIMEOUT", "upstream analytical and cache deadlines exceeded")
		return
	}
	writeError(w, r, http.StatusServiceUnavailable, "UPSTREAM_UNAVAILABLE", "upstream analytical and cache stores unavailable")
}

func writeStoreError(w http.ResponseWriter, r *http.Request, err error) {
	switch {
	case errors.Is(err, errNotFound), errors.Is(err, errProfileErased):
		writeError(w, r, http.StatusNotFound, "NOT_FOUND", err.Error())
	case errors.Is(err, errVersionConflict):
		writeError(w, r, http.StatusConflict, "VERSION_CONFLICT", err.Error())
	case errors.Is(err, errDuplicateName):
		writeError(w, r, http.StatusConflict, "DUPLICATE_NAME", err.Error())
	case errors.Is(err, context.DeadlineExceeded):
		writeError(w, r, http.StatusGatewayTimeout, "UPSTREAM_TIMEOUT", "document store deadline exceeded")
	default:
		writeError(w, r, http.StatusServiceUnavailable, "STORE_ERROR", "document store operation failed")
	}
}

func writeError(w http.ResponseWriter, r *http.Request, status int, code, msg string) {
	reqID := strings.TrimSpace(r.Header.Get("X-Request-Id"))
	writeJSON(w, status, ErrorResponse{
		Code:      code,
		Message:   msg,
		RequestID: reqID,
	})
}

func writeJSON(w http.ResponseWriter, status int, payload any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(payload)
}

// MemoryAnalyticsStore implements thread-safe regional analytical ClickHouse views.
type MemoryAnalyticsStore struct {
	mu       sync.RWMutex
	heatmaps []HeatmapItem
	floats   map[string][]FreeFloatBucket
	flows    map[string][]BrokerFlowEntry
	snapDate string
	delay    time.Duration
	faultErr error
}

// NewMemoryAnalyticsStore seeds synthetic ARCHIPELAGO-EX analytical fixtures.
func NewMemoryAnalyticsStore(now time.Time) *MemoryAnalyticsStore {
	ts := now.UTC().Format(time.RFC3339)
	snapDate := now.UTC().Format("2006-01-02")
	return &MemoryAnalyticsStore{
		snapDate: snapDate,
		heatmaps: []HeatmapItem{
			{Ticker: "ACME", Sector: "Technology", OpenBp: 14100, LastBp: 14250, Vol: 420500, TurnoverBp: 5992125000, UpdatedAt: ts},
			{Ticker: "NOVA", Sector: "Energy", OpenBp: 8820, LastBp: 8945, Vol: 315000, TurnoverBp: 2817675000, UpdatedAt: ts},
			{Ticker: "HELIOS", Sector: "Industrials", OpenBp: 21350, LastBp: 21190, Vol: 198400, TurnoverBp: 4204096000, UpdatedAt: ts},
		},
		floats: map[string][]FreeFloatBucket{
			"ACME": {
				{TierBucket: "retail_under_1pct", HolderCount: 18420, SharePct: 24.5},
				{TierBucket: "institutional_1_to_5pct", HolderCount: 38, SharePct: 41.2},
				{TierBucket: "strategic_over_5pct", HolderCount: 4, SharePct: 34.3},
			},
			"NOVA": {
				{TierBucket: "retail_under_1pct", HolderCount: 12910, SharePct: 19.8},
				{TierBucket: "institutional_1_to_5pct", HolderCount: 29, SharePct: 44.0},
				{TierBucket: "strategic_over_5pct", HolderCount: 3, SharePct: 36.2},
			},
			"HELIOS": {
				{TierBucket: "retail_under_1pct", HolderCount: 9540, SharePct: 21.1},
				{TierBucket: "institutional_1_to_5pct", HolderCount: 22, SharePct: 38.9},
				{TierBucket: "strategic_over_5pct", HolderCount: 5, SharePct: 40.0},
			},
		},
		flows: map[string][]BrokerFlowEntry{
			"ACME": {
				{BrokerBucket: "institutional_domestic", BuyVol: 180000, SellVol: 120000, NetVol: 60000, NetValueBp: 855000000},
				{BrokerBucket: "institutional_foreign", BuyVol: 145000, SellVol: 162000, NetVol: -17000, NetValueBp: -242250000},
				{BrokerBucket: "retail_aggregated", BuyVol: 95500, SellVol: 138500, NetVol: -43000, NetValueBp: -612750000},
			},
			"NOVA": {
				{BrokerBucket: "institutional_domestic", BuyVol: 140000, SellVol: 110000, NetVol: 30000, NetValueBp: 268350000},
				{BrokerBucket: "institutional_foreign", BuyVol: 95000, SellVol: 82000, NetVol: 13000, NetValueBp: 116285000},
				{BrokerBucket: "retail_aggregated", BuyVol: 80000, SellVol: 123000, NetVol: -43000, NetValueBp: -384635000},
			},
			"HELIOS": {
				{BrokerBucket: "institutional_domestic", BuyVol: 85000, SellVol: 92000, NetVol: -7000, NetValueBp: -148330000},
				{BrokerBucket: "institutional_foreign", BuyVol: 68000, SellVol: 54000, NetVol: 14000, NetValueBp: 296660000},
				{BrokerBucket: "retail_aggregated", BuyVol: 45400, SellVol: 52400, NetVol: -7000, NetValueBp: -148330000},
			},
		},
	}
}

// SetFault injects or clears a simulated PSC stall or error for this regional store.
func (m *MemoryAnalyticsStore) SetFault(delay time.Duration, err error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.delay = delay
	m.faultErr = err
}

func (m *MemoryAnalyticsStore) checkFault(ctx context.Context) error {
	m.mu.RLock()
	delay := m.delay
	fault := m.faultErr
	m.mu.RUnlock()

	if delay > 0 {
		timer := time.NewTimer(delay)
		defer timer.Stop()
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-timer.C:
		}
	}
	if fault != nil {
		return fault
	}
	return ctx.Err()
}

func (m *MemoryAnalyticsStore) Ping(ctx context.Context) error {
	return m.checkFault(ctx)
}

func (m *MemoryAnalyticsStore) QueryHeatmaps(ctx context.Context, sector string, limit int) ([]HeatmapItem, error) {
	if err := m.checkFault(ctx); err != nil {
		return nil, err
	}
	m.mu.RLock()
	defer m.mu.RUnlock()
	return filterHeatmaps(m.heatmaps, sector, limit), nil
}

func (m *MemoryAnalyticsStore) QueryFreeFloat(ctx context.Context, ticker string, limit int) ([]FreeFloatBucket, string, error) {
	if err := m.checkFault(ctx); err != nil {
		return nil, "", err
	}
	m.mu.RLock()
	defer m.mu.RUnlock()
	buckets, ok := m.floats[ticker]
	if !ok {
		return nil, "", errNotFound
	}
	return sliceBounded(buckets, limit), m.snapDate, nil
}

func (m *MemoryAnalyticsStore) QueryBrokerFlow(ctx context.Context, ticker string, limit int) ([]BrokerFlowEntry, string, error) {
	if err := m.checkFault(ctx); err != nil {
		return nil, "", err
	}
	m.mu.RLock()
	defer m.mu.RUnlock()
	flows, ok := m.flows[ticker]
	if !ok {
		return nil, "", errNotFound
	}
	return sliceBounded(flows, limit), m.snapDate, nil
}

// MemoryRegionalCache implements thread-safe regional Redis snapshot fallback.
type MemoryRegionalCache struct {
	mu       sync.RWMutex
	asOf     time.Time
	snapDate string
	heatmaps []HeatmapItem
	floats   map[string][]FreeFloatBucket
	flows    map[string][]BrokerFlowEntry
	faultErr error
}

// NewMemoryRegionalCache warms a regional cache snapshot from initial market data.
func NewMemoryRegionalCache(asOf time.Time, seed *MemoryAnalyticsStore) *MemoryRegionalCache {
	seed.mu.RLock()
	defer seed.mu.RUnlock()
	floatsCopy := make(map[string][]FreeFloatBucket, len(seed.floats))
	for k, v := range seed.floats {
		floatsCopy[k] = slices.Clone(v)
	}
	flowsCopy := make(map[string][]BrokerFlowEntry, len(seed.flows))
	for k, v := range seed.flows {
		flowsCopy[k] = slices.Clone(v)
	}
	return &MemoryRegionalCache{
		asOf:     asOf.UTC(),
		snapDate: seed.snapDate,
		heatmaps: slices.Clone(seed.heatmaps),
		floats:   floatsCopy,
		flows:    flowsCopy,
	}
}

// SetFault injects or clears a regional Redis availability fault.
func (c *MemoryRegionalCache) SetFault(err error) {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.faultErr = err
}

func (c *MemoryRegionalCache) Ping(ctx context.Context) error {
	c.mu.RLock()
	fault := c.faultErr
	c.mu.RUnlock()
	if fault != nil {
		return fault
	}
	return ctx.Err()
}

func (c *MemoryRegionalCache) PutHeatmapsSnapshot(_ context.Context, items []HeatmapItem, asOf time.Time) error {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.heatmaps = slices.Clone(items)
	c.asOf = asOf.UTC()
	return nil
}

func (c *MemoryRegionalCache) GetHeatmapsSnapshot(ctx context.Context, sector string, limit int) ([]HeatmapItem, time.Time, error) {
	if err := c.Ping(ctx); err != nil {
		return nil, time.Time{}, err
	}
	c.mu.RLock()
	defer c.mu.RUnlock()
	return filterHeatmaps(c.heatmaps, sector, limit), c.asOf, nil
}

func (c *MemoryRegionalCache) GetFreeFloatSnapshot(ctx context.Context, ticker string, limit int) ([]FreeFloatBucket, string, time.Time, error) {
	if err := c.Ping(ctx); err != nil {
		return nil, "", time.Time{}, err
	}
	c.mu.RLock()
	defer c.mu.RUnlock()
	buckets, ok := c.floats[ticker]
	if !ok {
		return nil, "", time.Time{}, errNotFound
	}
	return sliceBounded(buckets, limit), c.snapDate, c.asOf, nil
}

func (c *MemoryRegionalCache) GetBrokerFlowSnapshot(ctx context.Context, ticker string, limit int) ([]BrokerFlowEntry, string, time.Time, error) {
	if err := c.Ping(ctx); err != nil {
		return nil, "", time.Time{}, err
	}
	c.mu.RLock()
	defer c.mu.RUnlock()
	flows, ok := c.flows[ticker]
	if !ok {
		return nil, "", time.Time{}, errNotFound
	}
	return sliceBounded(flows, limit), c.snapDate, c.asOf, nil
}

// MemoryInvestorStore implements thread-safe owner-scoped Atlas collections with OCC.
type MemoryInvestorStore struct {
	mu         sync.RWMutex
	watchlists map[string]Watchlist
	alerts     map[string]AlertRule
	pushTokens map[string][]string
	erasedSubs map[string]bool
	nextSeq    int64
	faultErr   error
}

// NewMemoryInvestorStore initializes an empty owner-scoped investor state store.
func NewMemoryInvestorStore() *MemoryInvestorStore {
	return &MemoryInvestorStore{
		watchlists: make(map[string]Watchlist),
		alerts:     make(map[string]AlertRule),
		pushTokens: make(map[string][]string),
		erasedSubs: make(map[string]bool),
	}
}

// SetFault injects or clears a simulated Atlas PSC availability fault.
func (s *MemoryInvestorStore) SetFault(err error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.faultErr = err
}

// RegisterPushToken records an encrypted device token for DSAR accounting.
func (s *MemoryInvestorStore) RegisterPushToken(ownerSub, tokenCiphertext string) {
	s.mu.Lock()
	defer s.mu.Unlock()
	delete(s.erasedSubs, ownerSub)
	s.pushTokens[ownerSub] = append(s.pushTokens[ownerSub], tokenCiphertext)
}

func (s *MemoryInvestorStore) Ping(ctx context.Context) error {
	s.mu.RLock()
	fault := s.faultErr
	s.mu.RUnlock()
	if fault != nil {
		return fault
	}
	return ctx.Err()
}

func (s *MemoryInvestorStore) ListWatchlists(ctx context.Context, ownerSub string, limit int) ([]Watchlist, error) {
	if err := s.Ping(ctx); err != nil {
		return nil, err
	}
	s.mu.RLock()
	defer s.mu.RUnlock()
	out := make([]Watchlist, 0)
	for _, wl := range s.watchlists {
		if wl.OwnerSub == ownerSub {
			cp := wl
			cp.Tickers = slices.Clone(wl.Tickers)
			out = append(out, cp)
		}
	}
	slices.SortFunc(out, func(a, b Watchlist) int { return strings.Compare(a.ID, b.ID) })
	return sliceBounded(out, limit), nil
}

func (s *MemoryInvestorStore) CreateWatchlist(ctx context.Context, ownerSub, name string, tickers []string, now time.Time) (Watchlist, error) {
	if err := s.Ping(ctx); err != nil {
		return Watchlist{}, err
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	for _, existing := range s.watchlists {
		if existing.OwnerSub == ownerSub && existing.Name == name {
			return Watchlist{}, errDuplicateName
		}
	}
	delete(s.erasedSubs, ownerSub)
	s.nextSeq++
	id := fmt.Sprintf("wl-%06d", s.nextSeq)
	wl := Watchlist{
		ID:        id,
		OwnerSub:  ownerSub,
		Name:      name,
		Tickers:   slices.Clone(tickers),
		Version:   1,
		UpdatedAt: now.UTC().Format(time.RFC3339),
	}
	s.watchlists[id] = wl
	return wl, nil
}

func (s *MemoryInvestorStore) UpdateWatchlist(ctx context.Context, ownerSub string, req WatchlistUpdateRequest, now time.Time) (Watchlist, error) {
	if err := s.Ping(ctx); err != nil {
		return Watchlist{}, err
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	existing, ok := s.watchlists[req.ID]
	if !ok || existing.OwnerSub != ownerSub {
		return Watchlist{}, errNotFound
	}
	if existing.Version != req.Version {
		return Watchlist{}, errVersionConflict
	}
	for id, other := range s.watchlists {
		if id != req.ID && other.OwnerSub == ownerSub && other.Name == req.Name {
			return Watchlist{}, errDuplicateName
		}
	}
	existing.Name = req.Name
	existing.Tickers = slices.Clone(req.Tickers)
	existing.Version++
	existing.UpdatedAt = now.UTC().Format(time.RFC3339)
	s.watchlists[req.ID] = existing
	return existing, nil
}

func (s *MemoryInvestorStore) DeleteWatchlist(ctx context.Context, ownerSub, id string, expectedVersion int) error {
	if err := s.Ping(ctx); err != nil {
		return err
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	existing, ok := s.watchlists[id]
	if !ok || existing.OwnerSub != ownerSub {
		return errNotFound
	}
	if existing.Version != expectedVersion {
		return errVersionConflict
	}
	delete(s.watchlists, id)
	return nil
}

func (s *MemoryInvestorStore) ListAlerts(ctx context.Context, ownerSub string, limit int) ([]AlertRule, error) {
	if err := s.Ping(ctx); err != nil {
		return nil, err
	}
	s.mu.RLock()
	defer s.mu.RUnlock()
	out := make([]AlertRule, 0)
	for _, al := range s.alerts {
		if al.OwnerSub == ownerSub {
			out = append(out, al)
		}
	}
	slices.SortFunc(out, func(a, b AlertRule) int { return strings.Compare(a.ID, b.ID) })
	return sliceBounded(out, limit), nil
}

func (s *MemoryInvestorStore) CreateAlert(ctx context.Context, ownerSub string, req AlertRuleCreateRequest, now time.Time) (AlertRule, error) {
	if err := s.Ping(ctx); err != nil {
		return AlertRule{}, err
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	delete(s.erasedSubs, ownerSub)
	s.nextSeq++
	id := fmt.Sprintf("al-%06d", s.nextSeq)
	al := AlertRule{
		ID:          id,
		OwnerSub:    ownerSub,
		Ticker:      req.Ticker,
		RuleType:    req.RuleType,
		ThresholdBp: *req.ThresholdBp,
		Active:      *req.Active,
		Version:     1,
		UpdatedAt:   now.UTC().Format(time.RFC3339),
	}
	s.alerts[id] = al
	return al, nil
}

func (s *MemoryInvestorStore) UpdateAlert(ctx context.Context, ownerSub string, req AlertRuleUpdateRequest, now time.Time) (AlertRule, error) {
	if err := s.Ping(ctx); err != nil {
		return AlertRule{}, err
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	existing, ok := s.alerts[req.ID]
	if !ok || existing.OwnerSub != ownerSub {
		return AlertRule{}, errNotFound
	}
	if existing.Version != req.Version {
		return AlertRule{}, errVersionConflict
	}
	existing.Ticker = req.Ticker
	existing.RuleType = req.RuleType
	existing.ThresholdBp = *req.ThresholdBp
	existing.Active = *req.Active
	existing.Version++
	existing.UpdatedAt = now.UTC().Format(time.RFC3339)
	s.alerts[req.ID] = existing
	return existing, nil
}

func (s *MemoryInvestorStore) DeleteAlert(ctx context.Context, ownerSub, id string, expectedVersion int) error {
	if err := s.Ping(ctx); err != nil {
		return err
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	existing, ok := s.alerts[id]
	if !ok || existing.OwnerSub != ownerSub {
		return errNotFound
	}
	if existing.Version != expectedVersion {
		return errVersionConflict
	}
	delete(s.alerts, id)
	return nil
}

func (s *MemoryInvestorStore) ExportUser(ctx context.Context, ownerSub string, now time.Time) (DsarExportResponse, error) {
	if err := s.Ping(ctx); err != nil {
		return DsarExportResponse{}, err
	}
	s.mu.RLock()
	defer s.mu.RUnlock()
	if s.erasedSubs[ownerSub] {
		return DsarExportResponse{}, errProfileErased
	}
	watchlists := make([]Watchlist, 0)
	for _, wl := range s.watchlists {
		if wl.OwnerSub == ownerSub {
			cp := wl
			cp.Tickers = slices.Clone(wl.Tickers)
			watchlists = append(watchlists, cp)
		}
	}
	slices.SortFunc(watchlists, func(a, b Watchlist) int { return strings.Compare(a.ID, b.ID) })

	alerts := make([]AlertRule, 0)
	for _, al := range s.alerts {
		if al.OwnerSub == ownerSub {
			alerts = append(alerts, al)
		}
	}
	slices.SortFunc(alerts, func(a, b AlertRule) int { return strings.Compare(a.ID, b.ID) })

	return DsarExportResponse{
		ExportedAt:      now.UTC().Format(time.RFC3339),
		OwnerSub:        ownerSub,
		Watchlists:      watchlists,
		Alerts:          alerts,
		PushTokensCount: len(s.pushTokens[ownerSub]),
	}, nil
}

func (s *MemoryInvestorStore) DeleteUser(ctx context.Context, ownerSub string, now time.Time) (DsarDeleteResponse, error) {
	if err := s.Ping(ctx); err != nil {
		return DsarDeleteResponse{}, err
	}
	s.mu.Lock()
	defer s.mu.Unlock()

	wlDeleted := 0
	for id, wl := range s.watchlists {
		if wl.OwnerSub == ownerSub {
			delete(s.watchlists, id)
			wlDeleted++
		}
	}
	alDeleted := 0
	for id, al := range s.alerts {
		if al.OwnerSub == ownerSub {
			delete(s.alerts, id)
			alDeleted++
		}
	}
	tokDeleted := len(s.pushTokens[ownerSub])
	delete(s.pushTokens, ownerSub)
	s.erasedSubs[ownerSub] = true

	return DsarDeleteResponse{
		Deleted:           true,
		WatchlistsDeleted: wlDeleted,
		AlertsDeleted:     alDeleted,
		PushTokensDeleted: tokDeleted,
		CompletedAt:       now.UTC().Format(time.RFC3339),
	}, nil
}

func filterHeatmaps(items []HeatmapItem, sector string, limit int) []HeatmapItem {
	out := make([]HeatmapItem, 0, len(items))
	for _, item := range items {
		if sector != "" && !strings.EqualFold(item.Sector, sector) {
			continue
		}
		out = append(out, item)
		if len(out) >= limit {
			break
		}
	}
	return out
}

func sliceBounded[T any](items []T, limit int) []T {
	if limit >= len(items) {
		return slices.Clone(items)
	}
	return slices.Clone(items[:limit])
}

func main() {
	cfg := DefaultConfig()
	logger := NewScrubbingLogger(os.Stdout)
	analytics := NewMemoryAnalyticsStore(cfg.Clock())
	cache := NewMemoryRegionalCache(cfg.Clock(), analytics)
	investors := NewMemoryInvestorStore()

	srv, err := NewServer(cfg, analytics, cache, investors, logger)
	if err != nil {
		logger.Error("startup_failed", slog.String("error", err.Error()))
		os.Exit(1)
	}

	httpServer := &http.Server{
		Addr:              cfg.ListenAddr,
		Handler:           srv.Handler(),
		ReadHeaderTimeout: 5 * time.Second,
		ReadTimeout:       10 * time.Second,
		WriteTimeout:      15 * time.Second,
		IdleTimeout:       60 * time.Second,
	}

	errCh := make(chan error, 1)
	go func() {
		logger.Info("bff_listening", slog.String("addr", cfg.ListenAddr), slog.String("region", cfg.Region))
		if listenErr := httpServer.ListenAndServe(); listenErr != nil && !errors.Is(listenErr, http.ErrServerClosed) {
			errCh <- listenErr
		}
		close(errCh)
	}()

	sigCtx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()

	select {
	case <-sigCtx.Done():
		shutdownCtx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		_ = httpServer.Shutdown(shutdownCtx)
	case listenErr := <-errCh:
		if listenErr != nil {
			logger.Error("server_error", slog.String("error", listenErr.Error()))
			os.Exit(1)
		}
	}
}
