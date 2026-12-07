package main

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"
)

type countingFailSender struct {
	mu    sync.Mutex
	calls int
	err   error
}

func (c *countingFailSender) Send(_ context.Context, _ PushNotification) error {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.calls++
	return c.err
}

func (c *countingFailSender) Calls() int {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.calls
}

type dispatcherHarness struct {
	disp   *Dispatcher
	store  *MemoryAlertStore
	dedup  *BoundedDedupStore
	sender *MemoryPushSender
	dlq    *MemoryDLQ
	logs   *bytes.Buffer
	now    time.Time
}

func newDispatcherHarness(t *testing.T, customSender PushSender) *dispatcherHarness {
	t.Helper()
	curNow := time.Date(2026, 12, 7, 4, 0, 0, 0, time.UTC)
	store := NewMemoryAlertStore()
	dedup := NewBoundedDedupStore(100)
	sender := NewMemoryPushSender()
	dlq := NewMemoryDLQ()
	var logBuf bytes.Buffer
	logger := NewScrubbingLogger(&logBuf)

	h := &dispatcherHarness{
		store:  store,
		dedup:  dedup,
		sender: sender,
		dlq:    dlq,
		logs:   &logBuf,
		now:    curNow,
	}

	// Seed owned investor watchlists, rules, and push devices
	store.AddWatchlist("investor-alice", "ACME", "NOVA")
	store.AddWatchlist("investor-bob", "HELIOS")

	store.AddRule(AlertRule{
		ID:          "rule-alice-acme-up",
		OwnerSub:    "investor-alice",
		Exchange:    exchangeName,
		Ticker:      "ACME",
		RuleType:    "price_above",
		ThresholdBp: 14500,
		Active:      true,
	})
	store.AddRule(AlertRule{
		ID:          "rule-alice-nova-ca",
		OwnerSub:    "investor-alice",
		Exchange:    exchangeName,
		Ticker:      "NOVA",
		RuleType:    "corporate_action",
		ThresholdBp: 0,
		Active:      true,
	})
	store.AddRule(AlertRule{
		ID:          "rule-bob-helios-down",
		OwnerSub:    "investor-bob",
		Exchange:    exchangeName,
		Ticker:      "HELIOS",
		RuleType:    "price_below",
		ThresholdBp: 21000,
		Active:      true,
	})

	// Foreign, unowned, inactive, and wrong-exchange rules that MUST NOT dispatch
	store.AddRule(AlertRule{
		ID:          "rule-unowned-acme",
		OwnerSub:    "",
		Exchange:    exchangeName,
		Ticker:      "ACME",
		RuleType:    "price_above",
		ThresholdBp: 100,
		Active:      true,
	})
	store.AddRule(AlertRule{
		ID:          "rule-foreign-no-watchlist",
		OwnerSub:    "foreign-tenant-99",
		Exchange:    exchangeName,
		Ticker:      "ACME",
		RuleType:    "price_above",
		ThresholdBp: 100,
		Active:      true,
	})
	store.AddRule(AlertRule{
		ID:          "rule-foreign-exchange",
		OwnerSub:    "investor-alice",
		Exchange:    "FOREIGN-EX",
		Ticker:      "ACME",
		RuleType:    "price_above",
		ThresholdBp: 100,
		Active:      true,
	})
	store.AddRule(AlertRule{
		ID:          "rule-inactive",
		OwnerSub:    "investor-alice",
		Exchange:    exchangeName,
		Ticker:      "ACME",
		RuleType:    "price_above",
		ThresholdBp: 100,
		Active:      false,
	})

	store.AddPushToken("investor-alice", "fcm", "fcm-alice-secret-device-token-001")
	store.AddPushToken("investor-bob", "apns", "apns-bob-secret-device-token-002")
	store.AddPushToken("foreign-tenant-99", "fcm", "fcm-foreign-secret-device-token-999")

	var activeSender PushSender = sender
	if customSender != nil {
		activeSender = customSender
	}

	cfg := Config{
		Region:              "us-central1",
		ListenAddr:          "127.0.0.1:0",
		AtlasPSC:            "10.70.240.10",
		DedupTTL:            24 * time.Hour,
		MaxDedupEntries:     100,
		MaxDeliveryAttempts: 3,
		RetryBackoff:        time.Millisecond,
		StoreDeadline:       time.Second,
		ProbeDeadline:       time.Second,
		Clock:               func() time.Time { return h.now },
	}
	disp, err := NewDispatcher(cfg, store, dedup, activeSender, dlq, logger)
	if err != nil {
		t.Fatalf("NewDispatcher: %v", err)
	}
	h.disp = disp
	return h
}

func postPubSubEnvelope(t *testing.T, handler http.Handler, ev MarketEvent, msgID string) *httptest.ResponseRecorder {
	t.Helper()
	evBytes, err := json.Marshal(ev)
	if err != nil {
		t.Fatalf("marshal event: %v", err)
	}
	env := PubSubPushEnvelope{
		Subscription: "projects/example/subscriptions/alerts-push",
		Message: &PubSubMessage{
			MessageID:   msgID,
			PublishTime: "2026-12-07T04:00:00Z",
			Data:        base64.StdEncoding.EncodeToString(evBytes),
		},
	}
	raw, _ := json.Marshal(env)
	req := httptest.NewRequest(http.MethodPost, "/internal/pubsub/events", bytes.NewReader(raw))
	req.Header.Set("Content-Type", "application/json")
	rec := httptest.NewRecorder()
	handler.ServeHTTP(rec, req)
	return rec
}

func TestValidateAtlasPSCEndpoint(t *testing.T) {
	if err := ValidateAtlasPSCEndpoint("10.70.240.10"); err != nil {
		t.Fatalf("expected valid primary PSC VIP: %v", err)
	}
	if err := ValidateAtlasPSCEndpoint("10.71.240.10:27017"); err != nil {
		t.Fatalf("expected valid dr PSC VIP: %v", err)
	}
	for _, bad := range []string{"", "8.8.8.8", "atlas.mongodb.net", "10.72.240.10", "0.0.0.0"} {
		if err := ValidateAtlasPSCEndpoint(bad); err == nil {
			t.Fatalf("expected fail-closed error for Atlas endpoint %q", bad)
		}
	}
}

func TestHealthAndReadyz(t *testing.T) {
	h := newDispatcherHarness(t, nil)
	hz := httptest.NewRecorder()
	h.disp.Handler().ServeHTTP(hz, httptest.NewRequest(http.MethodGet, "/api/v1/healthz", nil))
	if hz.Code != http.StatusOK {
		t.Fatalf("healthz status=%d", hz.Code)
	}

	rz := httptest.NewRecorder()
	h.disp.Handler().ServeHTTP(rz, httptest.NewRequest(http.MethodGet, "/api/v1/readyz", nil))
	if rz.Code != http.StatusOK {
		t.Fatalf("readyz status=%d", rz.Code)
	}

	h.store.SetFault(errors.New("atlas psc down"))
	rzFail := httptest.NewRecorder()
	h.disp.Handler().ServeHTTP(rzFail, httptest.NewRequest(http.MethodGet, "/api/v1/readyz", nil))
	if rzFail.Code != http.StatusServiceUnavailable {
		t.Fatalf("expected 503 when Atlas unavailable, got %d", rzFail.Code)
	}
}

func TestPriceThresholdCorporateActionAndForeignRuleFiltering(t *testing.T) {
	h := newDispatcherHarness(t, nil)

	// 1. Price threshold alert for ACME triggers ONLY investor-alice (foreign/unowned/inactive ignored)
	priceEv := MarketEvent{
		EventID:    "evt-acme-001",
		Exchange:   exchangeName,
		Ticker:     "ACME",
		EventType:  "price_tick",
		PriceBp:    14600,
		SeqID:      101,
		OccurredAt: "2026-12-07T04:00:00Z",
	}
	res := postPubSubEnvelope(t, h.disp.Handler(), priceEv, "pubsub-1")
	if res.Code != http.StatusOK {
		t.Fatalf("price tick dispatch failed: %d %s", res.Code, res.Body.String())
	}
	var out DispatchResponse
	_ = json.Unmarshal(res.Body.Bytes(), &out)
	if out.MatchedRules != 1 || out.DispatchedCount != 1 || out.DLQCount != 0 {
		t.Fatalf("expected exactly 1 matched owned rule and 1 dispatch, got %+v", out)
	}

	// 2. Corporate action alert for NOVA triggers investor-alice
	caEv := MarketEvent{
		EventID:    "evt-nova-ca-001",
		Exchange:   exchangeName,
		Ticker:     "NOVA",
		EventType:  "corporate_action",
		PriceBp:    0,
		ActionCode: "DIVIDEND",
		Summary:    "Cash dividend declared for NOVA",
		SeqID:      102,
		OccurredAt: "2026-12-07T04:01:00Z",
	}
	resCA := postPubSubEnvelope(t, h.disp.Handler(), caEv, "pubsub-2")
	if resCA.Code != http.StatusOK {
		t.Fatalf("corporate action dispatch failed: %d %s", resCA.Code, resCA.Body.String())
	}

	// 3. Price below threshold alert for HELIOS triggers investor-bob
	heliosEv := MarketEvent{
		EventID:    "evt-helios-001",
		Exchange:   exchangeName,
		Ticker:     "HELIOS",
		EventType:  "price_tick",
		PriceBp:    20900,
		SeqID:      103,
		OccurredAt: "2026-12-07T04:02:00Z",
	}
	resHelios := postPubSubEnvelope(t, h.disp.Handler(), heliosEv, "pubsub-3")
	if resHelios.Code != http.StatusOK {
		t.Fatalf("helios dispatch failed: %d", resHelios.Code)
	}

	sent := h.sender.Sent()
	if len(sent) != 3 {
		t.Fatalf("expected 3 total dispatched notifications, got %d", len(sent))
	}

	// Ensure foreign token never received a notification and zero PII appears in notification payload
	for _, n := range sent {
		if n.DeviceToken == "fcm-foreign-secret-device-token-999" {
			t.Fatalf("foreign tenant token erroneously dispatched")
		}
		payloadBytes, _ := json.Marshal(n)
		text := string(payloadBytes)
		for _, forbidden := range []string{"investor-alice", "investor-bob", "foreign-tenant-99", "fcm-alice", "apns-bob"} {
			if strings.Contains(text, forbidden) {
				t.Fatalf("notification payload leaked PII/token %q: %s", forbidden, text)
			}
		}
	}
}

func TestDuplicateDeliveryIdempotentAndConflict409(t *testing.T) {
	h := newDispatcherHarness(t, nil)

	ev := MarketEvent{
		EventID:    "evt-dedup-001",
		Exchange:   exchangeName,
		Ticker:     "ACME",
		EventType:  "price_tick",
		PriceBp:    14800,
		SeqID:      200,
		OccurredAt: "2026-12-07T04:05:00Z",
	}

	// First delivery -> dispatches 1 push
	first := postPubSubEnvelope(t, h.disp.Handler(), ev, "msg-1")
	if first.Code != http.StatusOK {
		t.Fatalf("first delivery failed: %d", first.Code)
	}
	var firstResp DispatchResponse
	_ = json.Unmarshal(first.Body.Bytes(), &firstResp)
	if firstResp.Status != "dispatched" || firstResp.DispatchedCount != 1 {
		t.Fatalf("unexpected first response: %+v", firstResp)
	}

	// Identical duplicate delivery -> 200 OK no-op, total pushes remains exactly 1
	dup := postPubSubEnvelope(t, h.disp.Handler(), ev, "msg-1-retry")
	if dup.Code != http.StatusOK {
		t.Fatalf("duplicate delivery must return 200 OK, got %d: %s", dup.Code, dup.Body.String())
	}
	var dupResp DispatchResponse
	_ = json.Unmarshal(dup.Body.Bytes(), &dupResp)
	if dupResp.Status != "duplicate_noop" || dupResp.DispatchedCount != 0 {
		t.Fatalf("unexpected duplicate response: %+v", dupResp)
	}
	if len(h.sender.Sent()) != 1 {
		t.Fatalf("expected exact total = 1 dispatched push across duplicate deliveries, got %d", len(h.sender.Sent()))
	}

	// Conflicting payload with same dedup_key -> 409 Conflict
	conflicting := ev
	conflicting.PriceBp = 15999
	conflictRes := postPubSubEnvelope(t, h.disp.Handler(), conflicting, "msg-1-conflict")
	if conflictRes.Code != http.StatusConflict {
		t.Fatalf("expected 409 Conflict on differing payload for same dedup_key, got %d: %s", conflictRes.Code, conflictRes.Body.String())
	}
	if len(h.sender.Sent()) != 1 {
		t.Fatalf("conflicting delivery must not dispatch extra push, got %d", len(h.sender.Sent()))
	}

	// Advance clock past 24h TTL -> same dedup_key expires and can be processed fresh
	h.now = h.now.Add(24*time.Hour + time.Second)
	afterTTL := postPubSubEnvelope(t, h.disp.Handler(), ev, "msg-24h")
	if afterTTL.Code != http.StatusOK {
		t.Fatalf("expected 200 OK after 24h TTL expiry, got %d", afterTTL.Code)
	}
	if len(h.sender.Sent()) != 2 {
		t.Fatalf("expected fresh dispatch after 24h TTL expiry, got %d", len(h.sender.Sent()))
	}
}

func TestBoundedDedupCapacityEviction(t *testing.T) {
	store := NewBoundedDedupStore(3)
	now := time.Date(2026, 12, 7, 4, 0, 0, 0, time.UTC)
	exp := now.Add(24 * time.Hour)
	for i := 0; i < 5; i++ {
		_, err := store.CheckAndReserve(context.Background(), fmt.Sprintf("k-%d", i), "hash", now, exp)
		if err != nil {
			t.Fatalf("CheckAndReserve %d: %v", i, err)
		}
	}
	if store.Size() != 3 {
		t.Fatalf("expected bounded dedup size 3, got %d", store.Size())
	}
}

func TestDeadLetterQueueRetryCapAndLogTokenRedaction(t *testing.T) {
	failSender := &countingFailSender{err: errors.New("upstream fcm 503 with token fcm-alice-secret-device-token-001")}
	h := newDispatcherHarness(t, failSender)

	ev := MarketEvent{
		EventID:    "evt-dlq-001",
		Exchange:   exchangeName,
		Ticker:     "ACME",
		EventType:  "price_tick",
		PriceBp:    15000,
		SeqID:      300,
		OccurredAt: "2026-12-07T04:10:00Z",
	}
	res := postPubSubEnvelope(t, h.disp.Handler(), ev, "msg-dlq")
	if res.Code != http.StatusOK {
		t.Fatalf("expected 200 ack after DLQ capture, got %d: %s", res.Code, res.Body.String())
	}
	var out DispatchResponse
	_ = json.Unmarshal(res.Body.Bytes(), &out)
	if out.DispatchedCount != 0 || out.DLQCount != 1 {
		t.Fatalf("expected 0 dispatched and 1 dlq entry, got %+v", out)
	}

	// Retry cap must stop cleanly at 3 attempts
	if failSender.Calls() != 3 {
		t.Fatalf("expected exact retry cap = 3 attempts, got %d", failSender.Calls())
	}

	entries := h.dlq.Entries()
	if len(entries) != 1 || entries[0].Attempts != 3 || !strings.HasPrefix(entries[0].TokenDigest, "sha256:") {
		t.Fatalf("unexpected DLQ entries: %+v", entries)
	}
	dlqJSON, _ := json.Marshal(entries[0])
	if strings.Contains(string(dlqJSON), "fcm-alice-secret-device-token-001") {
		t.Fatalf("DLQ entry leaked raw device token: %s", string(dlqJSON))
	}

	// Verify logs never emit plaintext device tokens or owner_sub
	h.disp.logger.Info("diagnostic",
		"device_token", "fcm-alice-secret-device-token-001",
		"owner_sub", "investor-alice",
		"msg", "bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJhIn0.sig",
	)
	logText := h.logs.String()
	for _, secret := range []string{
		"fcm-alice-secret-device-token-001",
		"apns-bob-secret-device-token-002",
		"investor-alice",
		"eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJhIn0.sig",
	} {
		if strings.Contains(logText, secret) {
			t.Fatalf("log output leaked sensitive string %q:\n%s", secret, logText)
		}
	}
	if !strings.Contains(logText, "[REDACTED]") {
		t.Fatalf("expected [REDACTED] markers in logs:\n%s", logText)
	}
}
