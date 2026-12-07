package main

import (
	"context"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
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
	"strings"
	"sync"
	"syscall"
	"time"
)

const (
	exchangeName        = "ARCHIPELAGO-EX"
	defaultRegion       = "us-central1"
	defaultListenAddr   = "0.0.0.0:8082"
	defaultAtlasVIP     = "10.70.240.10"
	defaultDedupTTL     = 24 * time.Hour
	defaultMaxDedupSize = 10000
	defaultMaxRetries   = 3
	defaultStoreBudget  = 5 * time.Second
	defaultProbeBudget  = 1 * time.Second
)

var (
	tickerPattern = regexp.MustCompile(`^[A-Z0-9]{1,8}$`)
	jwtPattern    = regexp.MustCompile(`eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+`)
	bearerPattern = regexp.MustCompile(`(?i)\bbearer\s+[A-Za-z0-9._~+/-]+=*`)
	tokenPattern  = regexp.MustCompile(`(?i)\b(?:fcm|apns|exponent)-[A-Za-z0-9._:-]+`)

	pscPrimaryRange = netip.MustParsePrefix("10.70.240.0/24")
	pscDRRange      = netip.MustParsePrefix("10.71.240.0/24")

	errDedupConflict = errors.New("conflicting payload hash for existing dedup_key")
)

// Config configures the push-alert-dispatcher service.
type Config struct {
	Region              string
	ListenAddr          string
	AtlasPSC            string
	DedupTTL            time.Duration
	MaxDedupEntries     int
	MaxDeliveryAttempts int
	RetryBackoff        time.Duration
	StoreDeadline       time.Duration
	ProbeDeadline       time.Duration
	Clock               func() time.Time
}

// DefaultConfig reads configuration from environment variables with safe regional defaults.
func DefaultConfig() Config {
	return Config{
		Region:              envOrDefault("REGION", defaultRegion),
		ListenAddr:          envOrDefault("LISTEN_ADDR", defaultListenAddr),
		AtlasPSC:            envOrDefault("ATLAS_PSC_VIP", defaultAtlasVIP),
		DedupTTL:            defaultDedupTTL,
		MaxDedupEntries:     defaultMaxDedupSize,
		MaxDeliveryAttempts: defaultMaxRetries,
		RetryBackoff:        25 * time.Millisecond,
		StoreDeadline:       defaultStoreBudget,
		ProbeDeadline:       defaultProbeBudget,
		Clock:               time.Now,
	}
}

func envOrDefault(key, fallback string) string {
	if v := strings.TrimSpace(os.Getenv(key)); v != "" {
		return v
	}
	return fallback
}

// ValidateAtlasPSCEndpoint enforces private GCP PSC IPv4 addressing for MongoDB Atlas.
func ValidateAtlasPSCEndpoint(raw string) error {
	trimmed := strings.TrimSpace(raw)
	if trimmed == "" {
		return errors.New("atlas PSC endpoint is required")
	}
	host := trimmed
	if strings.Contains(trimmed, ":") {
		h, port, err := net.SplitHostPort(trimmed)
		if err != nil {
			return fmt.Errorf("invalid atlas PSC host:port %q: %w", raw, err)
		}
		if port == "" {
			return fmt.Errorf("empty port in atlas PSC endpoint %q", raw)
		}
		host = h
	}
	addr, err := netip.ParseAddr(host)
	if err != nil {
		return fmt.Errorf("atlas PSC endpoint %q must be a private IPv4 literal", raw)
	}
	if !addr.Is4() || (!pscPrimaryRange.Contains(addr) && !pscDRRange.Contains(addr)) {
		return fmt.Errorf("atlas PSC IP %s is outside permitted private PSC /24 ranges", addr)
	}
	return nil
}

// ScrubString removes credentials, JWTs, and push device tokens from log text.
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
		"device_token",
		"push_token",
		"token",
		"bearer",
		"secret",
		"password",
		"credential",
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

// ScrubbingHandler wraps an slog.Handler to prevent credential and token leakage.
type ScrubbingHandler struct {
	inner slog.Handler
}

// NewScrubbingLogger constructs a structured JSON logger with sensitive attribute scrubbing.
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

// HealthStatus represents service liveness output.
type HealthStatus struct {
	Status string `json:"status"`
	Region string `json:"region"`
	TsUTC  string `json:"ts_utc"`
}

// ReadinessStatus represents regional readiness output.
type ReadinessStatus struct {
	Ready       bool   `json:"ready"`
	Region      string `json:"region"`
	Degraded    bool   `json:"degraded"`
	AtlasStatus string `json:"atlas_status"`
	TsUTC       string `json:"ts_utc"`
}

// ErrorResponse represents structured JSON HTTP errors.
type ErrorResponse struct {
	Code    string `json:"code"`
	Message string `json:"message"`
}

// PubSubPushEnvelope represents a GCP Pub/Sub HTTP push request envelope.
type PubSubPushEnvelope struct {
	Message      *PubSubMessage `json:"message,omitempty"`
	Subscription string         `json:"subscription,omitempty"`
}

// PubSubMessage carries the base64-encoded MarketEvent payload and Pub/Sub metadata.
type PubSubMessage struct {
	Data        string            `json:"data"`
	MessageID   string            `json:"messageId"`
	PublishTime string            `json:"publishTime"`
	Attributes  map[string]string `json:"attributes,omitempty"`
}

// MarketEvent represents a threshold price tick or corporate-action event.
type MarketEvent struct {
	EventID    string `json:"event_id"`
	Exchange   string `json:"exchange"`
	Ticker     string `json:"ticker"`
	EventType  string `json:"event_type"`
	PriceBp    int64  `json:"price_bp"`
	ActionCode string `json:"action_code,omitempty"`
	Summary    string `json:"summary,omitempty"`
	SeqID      uint64 `json:"seq_id,omitempty"`
	OccurredAt string `json:"occurred_at"`
	DedupKey   string `json:"dedup_key,omitempty"`
}

// AlertRule mirrors Atlas alert_rules records.
type AlertRule struct {
	ID          string
	OwnerSub    string
	Exchange    string
	Ticker      string
	RuleType    string
	ThresholdBp int64
	Active      bool
}

// PushRegistration represents an investor push device token registration.
type PushRegistration struct {
	OwnerSub    string
	Platform    string
	DeviceToken string
}

// AlertStore models MongoDB Atlas lookups for watchlists, alert rules, and push devices.
type AlertStore interface {
	ListRulesForTicker(ctx context.Context, ticker string) ([]AlertRule, error)
	OwnerHasWatchlistTicker(ctx context.Context, ownerSub, ticker string) (bool, error)
	ListPushTokens(ctx context.Context, ownerSub string) ([]PushRegistration, error)
	Ping(ctx context.Context) error
}

// PushNotification represents a sanitized outbound FCM/APNs push message (zero PII).
type PushNotification struct {
	Platform    string `json:"platform"`
	DeviceToken string `json:"-"`
	DedupKey    string `json:"dedup_key"`
	Exchange    string `json:"exchange"`
	Ticker      string `json:"ticker"`
	RuleType    string `json:"rule_type"`
	Title       string `json:"title"`
	Body        string `json:"body"`
	OccurredAt  string `json:"occurred_at"`
}

// PushSender dispatches notifications to FCM or APNs.
type PushSender interface {
	Send(ctx context.Context, msg PushNotification) error
}

// DeadLetterEntry records a failed push notification after exhausting retry caps.
type DeadLetterEntry struct {
	DedupKey    string `json:"dedup_key"`
	PayloadHash string `json:"payload_hash"`
	RuleID      string `json:"rule_id"`
	Platform    string `json:"platform"`
	TokenDigest string `json:"token_digest"`
	Attempts    int    `json:"attempts"`
	LastError   string `json:"last_error"`
	FailedAt    string `json:"failed_at"`
}

// DeadLetterQueue captures permanently failed notifications once retry cap is hit.
type DeadLetterQueue interface {
	RecordDeadLetter(ctx context.Context, entry DeadLetterEntry) error
}

// DedupRecord tracks a processed dedup_key and payload hash within the 24h TTL window.
type DedupRecord struct {
	DedupKey    string
	PayloadHash string
	ExpiresAt   time.Time
}

// DedupStore models idempotency storage with 24h TTL conflict verification.
type DedupStore interface {
	CheckAndReserve(ctx context.Context, key, payloadHash string, now, expiresAt time.Time) (alreadyProcessed bool, err error)
}

// DispatchResponse summarizes Pub/Sub event ingestion and push outcomes.
type DispatchResponse struct {
	Status          string `json:"status"`
	DedupKey        string `json:"dedup_key"`
	PayloadHash     string `json:"payload_hash"`
	MatchedRules    int    `json:"matched_rules"`
	DispatchedCount int    `json:"dispatched_count"`
	DLQCount        int    `json:"dlq_count"`
}

// ComputeDedupKey deterministically derives the idempotency key for an event.
func ComputeDedupKey(ev MarketEvent) string {
	if custom := strings.TrimSpace(ev.DedupKey); custom != "" {
		return custom
	}
	raw := fmt.Sprintf("%s|%s|%s|%s", ev.Exchange, ev.Ticker, ev.EventType, ev.EventID)
	sum := sha256.Sum256([]byte(raw))
	return "dedup-" + hex.EncodeToString(sum[:16])
}

// ComputePayloadHash returns the SHA-256 hex digest of immutable event content.
func ComputePayloadHash(ev MarketEvent) string {
	canonical := fmt.Sprintf("%s|%s|%s|%s|%d|%s|%s|%d|%s",
		ev.Exchange,
		ev.Ticker,
		ev.EventType,
		ev.EventID,
		ev.PriceBp,
		ev.ActionCode,
		ev.Summary,
		ev.SeqID,
		ev.OccurredAt,
	)
	sum := sha256.Sum256([]byte(canonical))
	return hex.EncodeToString(sum[:])
}

func maskTokenDigest(token string) string {
	sum := sha256.Sum256([]byte(token))
	return "sha256:" + hex.EncodeToString(sum[:8])
}

// BoundedDedupStore maintains bounded 24h TTL idempotency state in memory.
type BoundedDedupStore struct {
	mu      sync.Mutex
	maxSize int
	entries map[string]DedupRecord
	order   []string
}

// NewBoundedDedupStore creates a bounded TTL deduplication store.
func NewBoundedDedupStore(maxSize int) *BoundedDedupStore {
	if maxSize <= 0 {
		maxSize = defaultMaxDedupSize
	}
	return &BoundedDedupStore{
		maxSize: maxSize,
		entries: make(map[string]DedupRecord),
	}
}

// CheckAndReserve atomically detects duplicate or conflicting deliveries within TTL.
func (d *BoundedDedupStore) CheckAndReserve(_ context.Context, key, payloadHash string, now, expiresAt time.Time) (bool, error) {
	d.mu.Lock()
	defer d.mu.Unlock()

	d.pruneExpiredLocked(now)

	if rec, exists := d.entries[key]; exists {
		if rec.PayloadHash != payloadHash {
			return false, errDedupConflict
		}
		return true, nil
	}

	for len(d.entries) >= d.maxSize && len(d.order) > 0 {
		oldest := d.order[0]
		d.order = d.order[1:]
		delete(d.entries, oldest)
	}

	d.entries[key] = DedupRecord{
		DedupKey:    key,
		PayloadHash: payloadHash,
		ExpiresAt:   expiresAt,
	}
	d.order = append(d.order, key)
	return false, nil
}

func (d *BoundedDedupStore) pruneExpiredLocked(now time.Time) {
	kept := d.order[:0]
	for _, key := range d.order {
		rec, ok := d.entries[key]
		if !ok {
			continue
		}
		if !now.Before(rec.ExpiresAt) {
			delete(d.entries, key)
			continue
		}
		kept = append(kept, key)
	}
	d.order = kept
}

// Size returns current active entries in the dedup store.
func (d *BoundedDedupStore) Size() int {
	d.mu.Lock()
	defer d.mu.Unlock()
	return len(d.entries)
}

// MemoryAlertStore holds owner-scoped watchlists, alert rules, and device tokens.
type MemoryAlertStore struct {
	mu         sync.RWMutex
	watchlists map[string]map[string]bool
	rules      []AlertRule
	tokens     map[string][]PushRegistration
	faultErr   error
}

// NewMemoryAlertStore creates an empty in-memory Atlas rule/watchlist fixture store.
func NewMemoryAlertStore() *MemoryAlertStore {
	return &MemoryAlertStore{
		watchlists: make(map[string]map[string]bool),
		tokens:     make(map[string][]PushRegistration),
	}
}

// AddWatchlist registers tickers owned by an investor subject.
func (m *MemoryAlertStore) AddWatchlist(ownerSub string, tickers ...string) {
	m.mu.Lock()
	defer m.mu.Unlock()
	set, ok := m.watchlists[ownerSub]
	if !ok {
		set = make(map[string]bool)
		m.watchlists[ownerSub] = set
	}
	for _, t := range tickers {
		set[t] = true
	}
}

// AddRule registers an alert rule in the fixture store.
func (m *MemoryAlertStore) AddRule(rule AlertRule) {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.rules = append(m.rules, rule)
}

// AddPushToken registers a device push token for an owner subject.
func (m *MemoryAlertStore) AddPushToken(ownerSub, platform, deviceToken string) {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.tokens[ownerSub] = append(m.tokens[ownerSub], PushRegistration{
		OwnerSub:    ownerSub,
		Platform:    platform,
		DeviceToken: deviceToken,
	})
}

// SetFault injects or clears a simulated Atlas PSC error.
func (m *MemoryAlertStore) SetFault(err error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.faultErr = err
}

func (m *MemoryAlertStore) Ping(ctx context.Context) error {
	m.mu.RLock()
	fault := m.faultErr
	m.mu.RUnlock()
	if fault != nil {
		return fault
	}
	return ctx.Err()
}

func (m *MemoryAlertStore) ListRulesForTicker(ctx context.Context, ticker string) ([]AlertRule, error) {
	if err := m.Ping(ctx); err != nil {
		return nil, err
	}
	m.mu.RLock()
	defer m.mu.RUnlock()
	out := make([]AlertRule, 0)
	for _, r := range m.rules {
		if r.Ticker == ticker {
			out = append(out, r)
		}
	}
	return out, nil
}

func (m *MemoryAlertStore) OwnerHasWatchlistTicker(ctx context.Context, ownerSub, ticker string) (bool, error) {
	if err := m.Ping(ctx); err != nil {
		return false, err
	}
	m.mu.RLock()
	defer m.mu.RUnlock()
	tickers, ok := m.watchlists[ownerSub]
	if !ok {
		return false, nil
	}
	return tickers[ticker], nil
}

func (m *MemoryAlertStore) ListPushTokens(ctx context.Context, ownerSub string) ([]PushRegistration, error) {
	if err := m.Ping(ctx); err != nil {
		return nil, err
	}
	m.mu.RLock()
	defer m.mu.RUnlock()
	return slices.Clone(m.tokens[ownerSub]), nil
}

// MemoryPushSender records dispatched notifications for verification or local runtime.
type MemoryPushSender struct {
	mu       sync.Mutex
	sent     []PushNotification
	failNext int
	always   error
}

// NewMemoryPushSender initializes an in-memory FCM/APNs dispatcher stub.
func NewMemoryPushSender() *MemoryPushSender {
	return &MemoryPushSender{}
}

// SetAlwaysFail forces every Send call to return err until cleared.
func (s *MemoryPushSender) SetAlwaysFail(err error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.always = err
}

// SetFailNext forces the next n Send calls to fail before succeeding.
func (s *MemoryPushSender) SetFailNext(n int) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.failNext = n
}

// Send dispatches or simulates failure for one push notification.
func (s *MemoryPushSender) Send(ctx context.Context, msg PushNotification) error {
	if err := ctx.Err(); err != nil {
		return err
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.always != nil {
		return s.always
	}
	if s.failNext > 0 {
		s.failNext--
		return errors.New("transient fcm/apns upstream error")
	}
	s.sent = append(s.sent, msg)
	return nil
}

// Sent returns a copy of all successfully dispatched notifications.
func (s *MemoryPushSender) Sent() []PushNotification {
	s.mu.Lock()
	defer s.mu.Unlock()
	return slices.Clone(s.sent)
}

// MemoryDLQ stores permanently failed notification envelopes.
type MemoryDLQ struct {
	mu      sync.Mutex
	entries []DeadLetterEntry
}

// NewMemoryDLQ initializes an in-memory dead-letter sink.
func NewMemoryDLQ() *MemoryDLQ {
	return &MemoryDLQ{}
}

func (q *MemoryDLQ) RecordDeadLetter(_ context.Context, entry DeadLetterEntry) error {
	q.mu.Lock()
	defer q.mu.Unlock()
	q.entries = append(q.entries, entry)
	return nil
}

// Entries returns a copy of recorded dead-letter envelopes.
func (q *MemoryDLQ) Entries() []DeadLetterEntry {
	q.mu.Lock()
	defer q.mu.Unlock()
	return slices.Clone(q.entries)
}

// Dispatcher handles Pub/Sub alert matching, deduplication, and push dispatch.
type Dispatcher struct {
	cfg     Config
	store   AlertStore
	dedup   DedupStore
	sender  PushSender
	dlq     DeadLetterQueue
	logger  *slog.Logger
	handler http.Handler
}

// NewDispatcher validates Atlas PSC connectivity and builds the HTTP handler.
func NewDispatcher(
	cfg Config,
	store AlertStore,
	dedup DedupStore,
	sender PushSender,
	dlq DeadLetterQueue,
	logger *slog.Logger,
) (*Dispatcher, error) {
	if err := ValidateAtlasPSCEndpoint(cfg.AtlasPSC); err != nil {
		return nil, err
	}
	if cfg.DedupTTL <= 0 {
		cfg.DedupTTL = defaultDedupTTL
	}
	if cfg.MaxDeliveryAttempts <= 0 {
		cfg.MaxDeliveryAttempts = defaultMaxRetries
	}
	if cfg.StoreDeadline <= 0 {
		cfg.StoreDeadline = defaultStoreBudget
	}
	if cfg.ProbeDeadline <= 0 {
		cfg.ProbeDeadline = defaultProbeBudget
	}
	if cfg.Clock == nil {
		cfg.Clock = time.Now
	}
	if logger == nil {
		logger = NewScrubbingLogger(os.Stdout)
	}

	d := &Dispatcher{
		cfg:    cfg,
		store:  store,
		dedup:  dedup,
		sender: sender,
		dlq:    dlq,
		logger: logger,
	}

	mux := http.NewServeMux()
	mux.HandleFunc("GET /api/v1/healthz", d.handleHealthz)
	mux.HandleFunc("GET /api/v1/readyz", d.handleReadyz)
	mux.HandleFunc("POST /internal/pubsub/events", d.handlePubSubEvent)
	mux.HandleFunc("/", func(w http.ResponseWriter, _ *http.Request) {
		writeJSONError(w, http.StatusNotFound, "NOT_FOUND", "route not found")
	})
	d.handler = mux
	return d, nil
}

// Handler returns the root HTTP handler.
func (d *Dispatcher) Handler() http.Handler {
	return d.handler
}

func (d *Dispatcher) handleHealthz(w http.ResponseWriter, _ *http.Request) {
	writeJSON(w, http.StatusOK, HealthStatus{
		Status: "ok",
		Region: d.cfg.Region,
		TsUTC:  d.cfg.Clock().UTC().Format(time.RFC3339),
	})
}

func (d *Dispatcher) handleReadyz(w http.ResponseWriter, r *http.Request) {
	ctx, cancel := context.WithTimeout(r.Context(), d.cfg.ProbeDeadline)
	defer cancel()
	if err := d.store.Ping(ctx); err != nil {
		writeJSONError(w, http.StatusServiceUnavailable, "ATLAS_UNAVAILABLE", "regional Atlas PSC dependency unavailable")
		return
	}
	writeJSON(w, http.StatusOK, ReadinessStatus{
		Ready:       true,
		Region:      d.cfg.Region,
		Degraded:    false,
		AtlasStatus: "ok",
		TsUTC:       d.cfg.Clock().UTC().Format(time.RFC3339),
	})
}

func (d *Dispatcher) handlePubSubEvent(w http.ResponseWriter, r *http.Request) {
	ev, err := decodePubSubOrEvent(r.Body)
	if err != nil {
		writeJSONError(w, http.StatusBadRequest, "INVALID_EVENT", err.Error())
		return
	}
	if err := validateMarketEvent(&ev, d.cfg.Clock()); err != nil {
		writeJSONError(w, http.StatusBadRequest, "INVALID_EVENT", err.Error())
		return
	}

	dedupKey := ComputeDedupKey(ev)
	payloadHash := ComputePayloadHash(ev)
	now := d.cfg.Clock()
	expiresAt := now.Add(d.cfg.DedupTTL)

	ctx, cancel := context.WithTimeout(r.Context(), d.cfg.StoreDeadline)
	defer cancel()

	alreadyProcessed, err := d.dedup.CheckAndReserve(ctx, dedupKey, payloadHash, now, expiresAt)
	if err != nil {
		if errors.Is(err, errDedupConflict) {
			d.logger.Warn("dedup_payload_conflict",
				slog.String("dedup_key", dedupKey),
				slog.String("ticker", ev.Ticker),
			)
			writeJSONError(w, http.StatusConflict, "DEDUP_PAYLOAD_CONFLICT", err.Error())
			return
		}
		writeJSONError(w, http.StatusServiceUnavailable, "DEDUP_STORE_ERROR", "dedup store check failed")
		return
	}
	if alreadyProcessed {
		d.logger.Info("pubsub_duplicate_noop",
			slog.String("dedup_key", dedupKey),
			slog.String("ticker", ev.Ticker),
		)
		writeJSON(w, http.StatusOK, DispatchResponse{
			Status:          "duplicate_noop",
			DedupKey:        dedupKey,
			PayloadHash:     payloadHash,
			MatchedRules:    0,
			DispatchedCount: 0,
			DLQCount:        0,
		})
		return
	}

	rules, err := d.store.ListRulesForTicker(ctx, ev.Ticker)
	if err != nil {
		writeJSONError(w, http.StatusServiceUnavailable, "ATLAS_ERROR", "failed querying alert rules")
		return
	}

	matched := 0
	dispatched := 0
	dlqCount := 0
	dispatchedTokens := make(map[string]bool)

	for _, rule := range rules {
		if !isOwnedEligibleRule(ctx, d.store, rule, ev) {
			continue
		}
		matched++

		regs, err := d.store.ListPushTokens(ctx, rule.OwnerSub)
		if err != nil {
			writeJSONError(w, http.StatusServiceUnavailable, "ATLAS_ERROR", "failed querying device registrations")
			return
		}
		for _, reg := range regs {
			if reg.OwnerSub != rule.OwnerSub || strings.TrimSpace(reg.DeviceToken) == "" {
				continue
			}
			uniqueTarget := reg.Platform + ":" + reg.DeviceToken
			if dispatchedTokens[uniqueTarget] {
				continue
			}
			dispatchedTokens[uniqueTarget] = true

			notif := buildNotification(dedupKey, ev, rule, reg)
			if err := d.deliverWithRetryCap(ctx, notif, rule.ID, payloadHash); err != nil {
				dlqCount++
				continue
			}
			dispatched++
		}
	}

	d.logger.Info("pubsub_event_processed",
		slog.String("dedup_key", dedupKey),
		slog.String("ticker", ev.Ticker),
		slog.Int("matched_rules", matched),
		slog.Int("dispatched_count", dispatched),
		slog.Int("dlq_count", dlqCount),
	)

	writeJSON(w, http.StatusOK, DispatchResponse{
		Status:          "dispatched",
		DedupKey:        dedupKey,
		PayloadHash:     payloadHash,
		MatchedRules:    matched,
		DispatchedCount: dispatched,
		DLQCount:        dlqCount,
	})
}

func (d *Dispatcher) deliverWithRetryCap(ctx context.Context, notif PushNotification, ruleID, payloadHash string) error {
	var lastErr error
	for attempt := 1; attempt <= d.cfg.MaxDeliveryAttempts; attempt++ {
		if err := d.sender.Send(ctx, notif); err == nil {
			return nil
		} else {
			lastErr = err
		}
		if attempt < d.cfg.MaxDeliveryAttempts && d.cfg.RetryBackoff > 0 {
			timer := time.NewTimer(d.cfg.RetryBackoff)
			select {
			case <-ctx.Done():
				timer.Stop()
				lastErr = ctx.Err()
			case <-timer.C:
			}
		}
	}

	entry := DeadLetterEntry{
		DedupKey:    notif.DedupKey,
		PayloadHash: payloadHash,
		RuleID:      ruleID,
		Platform:    notif.Platform,
		TokenDigest: maskTokenDigest(notif.DeviceToken),
		Attempts:    d.cfg.MaxDeliveryAttempts,
		LastError:   ScrubString(lastErr.Error()),
		FailedAt:    d.cfg.Clock().UTC().Format(time.RFC3339),
	}
	if dlqErr := d.dlq.RecordDeadLetter(ctx, entry); dlqErr != nil {
		d.logger.Error("dlq_record_failed",
			slog.String("dedup_key", notif.DedupKey),
			slog.String("error", dlqErr.Error()),
		)
	}
	d.logger.Warn("push_delivery_exhausted_to_dlq",
		slog.String("dedup_key", notif.DedupKey),
		slog.String("platform", notif.Platform),
		slog.String("device_token", notif.DeviceToken),
		slog.Int("attempts", d.cfg.MaxDeliveryAttempts),
	)
	return lastErr
}

func isOwnedEligibleRule(ctx context.Context, store AlertStore, rule AlertRule, ev MarketEvent) bool {
	if strings.TrimSpace(rule.OwnerSub) == "" || !rule.Active {
		return false
	}
	if rule.Exchange != "" && rule.Exchange != exchangeName {
		return false
	}
	if rule.Ticker != ev.Ticker {
		return false
	}
	ownsTicker, err := store.OwnerHasWatchlistTicker(ctx, rule.OwnerSub, ev.Ticker)
	if err != nil || !ownsTicker {
		return false
	}
	switch rule.RuleType {
	case "price_above":
		return ev.EventType == "price_tick" && ev.PriceBp >= rule.ThresholdBp
	case "price_below":
		return ev.EventType == "price_tick" && ev.PriceBp <= rule.ThresholdBp
	case "corporate_action":
		return ev.EventType == "corporate_action"
	default:
		return false
	}
}

func buildNotification(dedupKey string, ev MarketEvent, rule AlertRule, reg PushRegistration) PushNotification {
	var title, body string
	if ev.EventType == "corporate_action" {
		code := ev.ActionCode
		if code == "" {
			code = "CORPORATE_ACTION"
		}
		title = fmt.Sprintf("%s %s (%s)", exchangeName, ev.Ticker, code)
		body = ev.Summary
		if body == "" {
			body = fmt.Sprintf("Corporate action notice published for %s", ev.Ticker)
		}
	} else {
		title = fmt.Sprintf("%s Price Alert: %s", exchangeName, ev.Ticker)
		body = fmt.Sprintf("%s reached %d bp (%s threshold %d bp)", ev.Ticker, ev.PriceBp, rule.RuleType, rule.ThresholdBp)
	}
	return PushNotification{
		Platform:    reg.Platform,
		DeviceToken: reg.DeviceToken,
		DedupKey:    dedupKey,
		Exchange:    ev.Exchange,
		Ticker:      ev.Ticker,
		RuleType:    rule.RuleType,
		Title:       title,
		Body:        body,
		OccurredAt:  ev.OccurredAt,
	}
}

func decodePubSubOrEvent(body io.ReadCloser) (MarketEvent, error) {
	if body == nil {
		return MarketEvent{}, errors.New("empty request body")
	}
	defer body.Close()
	raw, err := io.ReadAll(io.LimitReader(body, 1<<20))
	if err != nil {
		return MarketEvent{}, fmt.Errorf("read body: %w", err)
	}

	var envelope PubSubPushEnvelope
	if err := json.Unmarshal(raw, &envelope); err == nil && envelope.Message != nil {
		decoded, err := base64.StdEncoding.DecodeString(strings.TrimSpace(envelope.Message.Data))
		if err != nil {
			return MarketEvent{}, errors.New("invalid base64 data in Pub/Sub message")
		}
		var ev MarketEvent
		if err := json.Unmarshal(decoded, &ev); err != nil {
			return MarketEvent{}, fmt.Errorf("invalid MarketEvent inside Pub/Sub message: %w", err)
		}
		if ev.EventID == "" {
			ev.EventID = strings.TrimSpace(envelope.Message.MessageID)
		}
		if ev.OccurredAt == "" {
			ev.OccurredAt = strings.TrimSpace(envelope.Message.PublishTime)
		}
		return ev, nil
	}

	var ev MarketEvent
	if err := json.Unmarshal(raw, &ev); err != nil {
		return MarketEvent{}, fmt.Errorf("invalid event json: %w", err)
	}
	return ev, nil
}

func validateMarketEvent(ev *MarketEvent, now time.Time) error {
	if strings.TrimSpace(ev.Exchange) == "" {
		ev.Exchange = exchangeName
	}
	if ev.Exchange != exchangeName {
		return fmt.Errorf("unsupported exchange %q", ev.Exchange)
	}
	if !tickerPattern.MatchString(ev.Ticker) {
		return fmt.Errorf("invalid ticker symbol %q", ev.Ticker)
	}
	if ev.EventType != "price_tick" && ev.EventType != "corporate_action" {
		return fmt.Errorf("unsupported event_type %q", ev.EventType)
	}
	if strings.TrimSpace(ev.EventID) == "" {
		return errors.New("event_id is required")
	}
	if ev.PriceBp < 0 {
		return errors.New("price_bp must be non-negative")
	}
	if strings.TrimSpace(ev.OccurredAt) == "" {
		ev.OccurredAt = now.UTC().Format(time.RFC3339)
	}
	return nil
}

func writeJSONError(w http.ResponseWriter, status int, code, msg string) {
	writeJSON(w, status, ErrorResponse{Code: code, Message: msg})
}

func writeJSON(w http.ResponseWriter, status int, payload any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(payload)
}

func main() {
	cfg := DefaultConfig()
	logger := NewScrubbingLogger(os.Stdout)
	store := NewMemoryAlertStore()
	dedup := NewBoundedDedupStore(cfg.MaxDedupEntries)
	sender := NewMemoryPushSender()
	dlq := NewMemoryDLQ()

	d, err := NewDispatcher(cfg, store, dedup, sender, dlq, logger)
	if err != nil {
		logger.Error("startup_failed", slog.String("error", err.Error()))
		os.Exit(1)
	}

	httpServer := &http.Server{
		Addr:              cfg.ListenAddr,
		Handler:           d.Handler(),
		ReadHeaderTimeout: 5 * time.Second,
		ReadTimeout:       10 * time.Second,
		WriteTimeout:      15 * time.Second,
		IdleTimeout:       60 * time.Second,
	}

	errCh := make(chan error, 1)
	go func() {
		logger.Info("dispatcher_listening", slog.String("addr", cfg.ListenAddr), slog.String("region", cfg.Region))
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
