package main

import (
	"bytes"
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"testing"
	"time"
)

func signTestJWT(t *testing.T, claims JWTClaims, secret []byte) string {
	t.Helper()
	hdrJSON, err := json.Marshal(map[string]string{"alg": "HS256", "typ": "JWT"})
	if err != nil {
		t.Fatalf("marshal jwt header: %v", err)
	}
	payJSON, err := json.Marshal(claims)
	if err != nil {
		t.Fatalf("marshal jwt claims: %v", err)
	}
	hEnc := base64.RawURLEncoding.EncodeToString(hdrJSON)
	pEnc := base64.RawURLEncoding.EncodeToString(payJSON)
	signingInput := hEnc + "." + pEnc
	mac := hmac.New(sha256.New, secret)
	mac.Write([]byte(signingInput))
	sig := base64.RawURLEncoding.EncodeToString(mac.Sum(nil))
	return signingInput + "." + sig
}

func signAlgNoneJWT(t *testing.T, claims JWTClaims) string {
	t.Helper()
	hdrJSON, _ := json.Marshal(map[string]string{"alg": "none", "typ": "JWT"})
	payJSON, _ := json.Marshal(claims)
	return base64.RawURLEncoding.EncodeToString(hdrJSON) + "." +
		base64.RawURLEncoding.EncodeToString(payJSON) + "."
}

type testHarness struct {
	srv       *Server
	analytics *MemoryAnalyticsStore
	cache     *MemoryRegionalCache
	investors *MemoryInvestorStore
	logs      *bytes.Buffer
	appSecret []byte
	oidSecret []byte
	now       time.Time
}

func newTestHarness(t *testing.T, region, chVIP, atlasVIP string) *testHarness {
	t.Helper()
	now := time.Date(2026, 12, 7, 4, 0, 0, 0, time.UTC)
	appSec := []byte("unit-test-appcheck-hmac-secret-material")
	oidSec := []byte("unit-test-oidc-hmac-secret-material")
	var logBuf bytes.Buffer
	logger := NewScrubbingLogger(&logBuf)

	analytics := NewMemoryAnalyticsStore(now)
	cache := NewMemoryRegionalCache(now.Add(-2*time.Minute), analytics)
	investors := NewMemoryInvestorStore()

	cfg := Config{
		Region:             region,
		ListenAddr:         "127.0.0.1:0",
		RedisAddr:          "10.70.64.10:6379",
		AtlasPSC:           atlasVIP,
		ClickHousePSC:      chVIP,
		AppCheckSecret:     appSec,
		OIDCSecret:         oidSec,
		RedisDeadline:      150 * time.Millisecond,
		ClickHouseDeadline: 80 * time.Millisecond,
		AtlasDeadline:      150 * time.Millisecond,
		ProbeDeadline:      150 * time.Millisecond,
		Clock:              func() time.Time { return now },
	}
	srv, err := NewServer(cfg, analytics, cache, investors, logger)
	if err != nil {
		t.Fatalf("NewServer failed: %v", err)
	}
	return &testHarness{
		srv:       srv,
		analytics: analytics,
		cache:     cache,
		investors: investors,
		logs:      &logBuf,
		appSecret: appSec,
		oidSecret: oidSec,
		now:       now,
	}
}

func (h *testHarness) appToken(t *testing.T) string {
	t.Helper()
	return signTestJWT(t, JWTClaims{
		AppID: "1:123456:android:investorhub",
		Exp:   h.now.Add(time.Hour).Unix(),
		Iat:   h.now.Unix(),
	}, h.appSecret)
}

func (h *testHarness) oidcToken(t *testing.T, sub string) string {
	t.Helper()
	return signTestJWT(t, JWTClaims{
		Sub: sub,
		Iss: "https://auth.mobile.example.com",
		Aud: "exchange-mobile-investor-hub",
		Exp: h.now.Add(time.Hour).Unix(),
		Iat: h.now.Unix(),
	}, h.oidSecret)
}

func doRequest(t *testing.T, handler http.Handler, method, path string, headers map[string]string, body any) *httptest.ResponseRecorder {
	t.Helper()
	var bodyReader *bytes.Reader
	if body != nil {
		raw, err := json.Marshal(body)
		if err != nil {
			t.Fatalf("marshal request body: %v", err)
		}
		bodyReader = bytes.NewReader(raw)
	} else {
		bodyReader = bytes.NewReader(nil)
	}
	req := httptest.NewRequest(method, path, bodyReader)
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	for k, v := range headers {
		req.Header.Set(k, v)
	}
	rec := httptest.NewRecorder()
	handler.ServeHTTP(rec, req)
	return rec
}

func TestValidatePSCEndpoints(t *testing.T) {
	validCases := []struct {
		name string
		ch   string
		at   string
	}{
		{"primary_bare_ips", "10.70.240.20", "10.70.240.10"},
		{"dr_bare_ips", "10.71.240.20", "10.71.240.10"},
		{"with_ports", "10.70.240.20:8443", "10.71.240.10:27017"},
	}
	for _, tc := range validCases {
		t.Run(tc.name, func(t *testing.T) {
			if err := ValidatePSCEndpoints(tc.ch, tc.at); err != nil {
				t.Fatalf("expected valid PSC endpoints (%s, %s), got error: %v", tc.ch, tc.at, err)
			}
		})
	}

	invalidCases := []struct {
		name string
		ch   string
		at   string
	}{
		{"public_clickhouse_ip", "34.120.10.20", "10.70.240.10"},
		{"public_atlas_ip", "10.70.240.20", "8.8.8.8"},
		{"public_dns_clickhouse", "clickhouse.public.example.com:8443", "10.70.240.10"},
		{"public_dns_atlas", "10.70.240.20", "cluster0.mongodb.net:27017"},
		{"wrong_private_subnet", "10.72.240.20", "10.70.240.10"},
		{"wildcard_zero", "0.0.0.0", "10.70.240.10"},
		{"empty_endpoint", "", "10.70.240.10"},
	}
	for _, tc := range invalidCases {
		t.Run(tc.name, func(t *testing.T) {
			if err := ValidatePSCEndpoints(tc.ch, tc.at); err == nil {
				t.Fatalf("expected fail-closed error for (%q, %q), got nil", tc.ch, tc.at)
			}
			_, err := NewServer(Config{
				Region:        "us-central1",
				ClickHousePSC: tc.ch,
				AtlasPSC:      tc.at,
			}, NewMemoryAnalyticsStore(time.Now()), nil, NewMemoryInvestorStore(), nil)
			if err == nil {
				t.Fatalf("NewServer must fail-closed for invalid PSC (%q, %q)", tc.ch, tc.at)
			}
		})
	}
}

func TestPerRegionReadinessIsolationAndFallback(t *testing.T) {
	primary := newTestHarness(t, "us-central1", "10.70.240.20", "10.70.240.10")
	dr := newTestHarness(t, "us-east4", "10.71.240.20", "10.71.240.10")

	// Liveness baseline
	hz := doRequest(t, primary.srv.Handler(), http.MethodGet, "/api/v1/healthz", nil, nil)
	if hz.Code != http.StatusOK {
		t.Fatalf("healthz status=%d want 200", hz.Code)
	}

	// Stall ClickHouse and Atlas PSC in primary only while primary Redis remains healthy
	primary.analytics.SetFault(200*time.Millisecond, nil)
	primary.investors.SetFault(errors.New("atlas psc timeout"))

	rzPrimary := doRequest(t, primary.srv.Handler(), http.MethodGet, "/api/v1/readyz", nil, nil)
	if rzPrimary.Code != http.StatusOK {
		t.Fatalf("primary readyz with healthy Redis fallback must stay 200 OK, got %d: %s", rzPrimary.Code, rzPrimary.Body.String())
	}
	var pStatus ReadinessStatus
	if err := json.Unmarshal(rzPrimary.Body.Bytes(), &pStatus); err != nil {
		t.Fatalf("decode primary readiness: %v", err)
	}
	if !pStatus.Ready || !pStatus.Degraded || pStatus.Region != "us-central1" || pStatus.RedisStatus != "ok" {
		t.Fatalf("unexpected primary readiness payload: %+v", pStatus)
	}

	// Peer DR region remains completely isolated and healthy
	rzDR := doRequest(t, dr.srv.Handler(), http.MethodGet, "/api/v1/readyz", nil, nil)
	if rzDR.Code != http.StatusOK {
		t.Fatalf("dr readyz must be unaffected by primary stall, got %d", rzDR.Code)
	}
	var drStatus ReadinessStatus
	if err := json.Unmarshal(rzDR.Body.Bytes(), &drStatus); err != nil {
		t.Fatalf("decode dr readiness: %v", err)
	}
	if !drStatus.Ready || drStatus.Degraded || drStatus.Region != "us-east4" {
		t.Fatalf("unexpected dr readiness payload: %+v", drStatus)
	}

	// Failing both ClickHouse and Redis in primary returns 503 only in primary
	primary.cache.SetFault(errors.New("redis unavailable"))
	rzPrimaryDown := doRequest(t, primary.srv.Handler(), http.MethodGet, "/api/v1/readyz", nil, nil)
	if rzPrimaryDown.Code != http.StatusServiceUnavailable {
		t.Fatalf("expected 503 when both ClickHouse and Redis fail, got %d", rzPrimaryDown.Code)
	}
	rzDRStillOK := doRequest(t, dr.srv.Handler(), http.MethodGet, "/api/v1/readyz", nil, nil)
	if rzDRStillOK.Code != http.StatusOK {
		t.Fatalf("dr readyz must stay 200 OK during primary outage, got %d", rzDRStillOK.Code)
	}
}

func TestHeatmapsFreeFloatBrokerFlowAndStaleFallback(t *testing.T) {
	h := newTestHarness(t, "us-central1", "10.70.240.20", "10.70.240.10")
	headers := map[string]string{"X-Firebase-AppCheck": h.appToken(t)}

	// Live ClickHouse heatmaps
	res := doRequest(t, h.srv.Handler(), http.MethodGet, "/api/v1/heatmaps?limit=10", headers, nil)
	if res.Code != http.StatusOK {
		t.Fatalf("heatmaps status=%d body=%s", res.Code, res.Body.String())
	}
	var hm HeatmapResponse
	if err := json.Unmarshal(res.Body.Bytes(), &hm); err != nil {
		t.Fatalf("decode heatmaps: %v", err)
	}
	if hm.Exchange != "ARCHIPELAGO-EX" || hm.Stale || hm.StaleAsOf != nil || len(hm.Items) != 3 {
		t.Fatalf("unexpected live heatmap response: %+v", hm)
	}

	// Sector filter
	secRes := doRequest(t, h.srv.Handler(), http.MethodGet, "/api/v1/heatmaps?sector=Energy&limit=5", headers, nil)
	if secRes.Code != http.StatusOK {
		t.Fatalf("sector filter failed: %d", secRes.Code)
	}
	var secHM HeatmapResponse
	_ = json.Unmarshal(secRes.Body.Bytes(), &secHM)
	if len(secHM.Items) != 1 || secHM.Items[0].Ticker != "NOVA" {
		t.Fatalf("unexpected sector filter items: %+v", secHM.Items)
	}

	// Freefloat & Broker-Flow live responses (zero individual PII)
	ffRes := doRequest(t, h.srv.Handler(), http.MethodGet, "/api/v1/freefloat/ACME", headers, nil)
	if ffRes.Code != http.StatusOK {
		t.Fatalf("freefloat failed: %d %s", ffRes.Code, ffRes.Body.String())
	}
	var ff FreeFloatResponse
	_ = json.Unmarshal(ffRes.Body.Bytes(), &ff)
	if ff.Stale || len(ff.Buckets) != 3 {
		t.Fatalf("unexpected freefloat response: %+v", ff)
	}
	rawFF := ffRes.Body.String()
	for _, forbiddenPII := range []string{"full_name", "national_id", "tax_id", "email", "phone", "account_number"} {
		if strings.Contains(strings.ToLower(rawFF), forbiddenPII) {
			t.Fatalf("unexpected PII field %q in freefloat payload", forbiddenPII)
		}
	}

	bfRes := doRequest(t, h.srv.Handler(), http.MethodGet, "/api/v1/broker-flow/HELIOS", headers, nil)
	if bfRes.Code != http.StatusOK {
		t.Fatalf("broker-flow failed: %d", bfRes.Code)
	}
	var bf BrokerFlowResponse
	_ = json.Unmarshal(bfRes.Body.Bytes(), &bf)
	if bf.Stale || len(bf.Flows) != 3 {
		t.Fatalf("unexpected broker-flow response: %+v", bf)
	}

	// ClickHouse PSC stall triggers automatic regional Redis stale fallback
	h.analytics.SetFault(200*time.Millisecond, nil)
	staleRes := doRequest(t, h.srv.Handler(), http.MethodGet, "/api/v1/heatmaps", headers, nil)
	if staleRes.Code != http.StatusOK {
		t.Fatalf("expected 200 stale fallback on ClickHouse stall, got %d: %s", staleRes.Code, staleRes.Body.String())
	}
	var staleHM HeatmapResponse
	_ = json.Unmarshal(staleRes.Body.Bytes(), &staleHM)
	if !staleHM.Stale || staleHM.StaleAsOf == nil || len(staleHM.Items) != 3 {
		t.Fatalf("expected stale=true with stale_as_of, got %+v", staleHM)
	}
	if _, err := time.Parse(time.RFC3339, *staleHM.StaleAsOf); err != nil {
		t.Fatalf("stale_as_of is not valid ISO-8601 RFC3339: %v", err)
	}

	staleFF := doRequest(t, h.srv.Handler(), http.MethodGet, "/api/v1/freefloat/NOVA", headers, nil)
	if staleFF.Code != http.StatusOK {
		t.Fatalf("expected 200 stale freefloat fallback, got %d", staleFF.Code)
	}
	var sff FreeFloatResponse
	_ = json.Unmarshal(staleFF.Body.Bytes(), &sff)
	if !sff.Stale || sff.StaleAsOf == nil {
		t.Fatalf("expected stale freefloat markers, got %+v", sff)
	}

	// Both ClickHouse stall and Redis unavailable -> 504 Gateway Timeout
	h.cache.SetFault(context.DeadlineExceeded)
	bothDead := doRequest(t, h.srv.Handler(), http.MethodGet, "/api/v1/heatmaps", headers, nil)
	if bothDead.Code != http.StatusGatewayTimeout {
		t.Fatalf("expected 504 when both ClickHouse and Redis exceed deadlines, got %d", bothDead.Code)
	}
}

func TestBoundsValidationAndForbiddenRoutes(t *testing.T) {
	h := newTestHarness(t, "us-central1", "10.70.240.20", "10.70.240.10")
	headers := map[string]string{"X-Firebase-AppCheck": h.appToken(t)}

	for _, badQuery := range []string{
		"/api/v1/heatmaps?limit=101",
		"/api/v1/heatmaps?limit=0",
		"/api/v1/heatmaps?limit=-5",
		"/api/v1/heatmaps?limit=abc",
		"/api/v1/heatmaps?sector=",
	} {
		res := doRequest(t, h.srv.Handler(), http.MethodGet, badQuery, headers, nil)
		if res.Code != http.StatusBadRequest {
			t.Fatalf("%s expected 400, got %d", badQuery, res.Code)
		}
	}

	for _, badTicker := range []string{"acme", "TOOLONG99", "AC-ME", "AC_ME"} {
		for _, base := range []string{"/api/v1/freefloat/", "/api/v1/broker-flow/"} {
			res := doRequest(t, h.srv.Handler(), http.MethodGet, base+badTicker, headers, nil)
			if res.Code != http.StatusBadRequest {
				t.Fatalf("%s%s expected 400, got %d", base, badTicker, res.Code)
			}
		}
	}

	notFoundTicker := doRequest(t, h.srv.Handler(), http.MethodGet, "/api/v1/freefloat/UNKNOWN1", headers, nil)
	if notFoundTicker.Code != http.StatusNotFound {
		t.Fatalf("expected 404 for unknown ticker, got %d", notFoundTicker.Code)
	}

	for _, forbiddenPath := range []string{"/api/v1/orders", "/api/v1/trades/execute", "/api/v1/custody", "/api/v1/payments"} {
		res := doRequest(t, h.srv.Handler(), http.MethodPost, forbiddenPath, headers, map[string]string{})
		if res.Code != http.StatusNotFound {
			t.Fatalf("forbidden route %s must return 404, got %d", forbiddenPath, res.Code)
		}
	}
}

func TestRBACMatrixDefaultDeny(t *testing.T) {
	h := newTestHarness(t, "us-central1", "10.70.240.20", "10.70.240.10")
	validApp := h.appToken(t)
	expiredApp := signTestJWT(t, JWTClaims{AppID: "app1", Exp: h.now.Add(-time.Minute).Unix()}, h.appSecret)
	algNoneApp := signAlgNoneJWT(t, JWTClaims{AppID: "app1", Exp: h.now.Add(time.Hour).Unix()})
	expiredOIDC := signTestJWT(t, JWTClaims{Sub: "alice", Exp: h.now.Add(-time.Minute).Unix()}, h.oidSecret)
	wrongSigOIDC := signTestJWT(t, JWTClaims{Sub: "alice", Exp: h.now.Add(time.Hour).Unix()}, []byte("wrong-secret"))

	// Unattested public endpoints -> 403 fail-closed
	for _, path := range []string{"/api/v1/heatmaps", "/api/v1/freefloat/ACME", "/api/v1/broker-flow/ACME"} {
		if r := doRequest(t, h.srv.Handler(), http.MethodGet, path, nil, nil); r.Code != http.StatusForbidden {
			t.Fatalf("missing AppCheck on %s expected 403, got %d", path, r.Code)
		}
		if r := doRequest(t, h.srv.Handler(), http.MethodGet, path, map[string]string{"X-Firebase-AppCheck": expiredApp}, nil); r.Code != http.StatusForbidden {
			t.Fatalf("expired AppCheck on %s expected 403, got %d", path, r.Code)
		}
		if r := doRequest(t, h.srv.Handler(), http.MethodGet, path, map[string]string{"X-Firebase-AppCheck": algNoneApp}, nil); r.Code != http.StatusForbidden {
			t.Fatalf("alg=none AppCheck on %s expected 403, got %d", path, r.Code)
		}
	}

	// Personal endpoints without AppCheck -> 403; with AppCheck but missing/invalid OIDC -> 401
	personalRoutes := []struct {
		method string
		path   string
	}{
		{http.MethodGet, "/api/v1/watchlists"},
		{http.MethodPost, "/api/v1/watchlists"},
		{http.MethodGet, "/api/v1/alerts"},
		{http.MethodGet, "/api/v1/me/export"},
		{http.MethodDelete, "/api/v1/me"},
	}
	for _, route := range personalRoutes {
		noHeaders := doRequest(t, h.srv.Handler(), route.method, route.path, nil, nil)
		if noHeaders.Code != http.StatusForbidden {
			t.Fatalf("unattested %s %s expected 403, got %d", route.method, route.path, noHeaders.Code)
		}
		noOIDC := doRequest(t, h.srv.Handler(), route.method, route.path, map[string]string{"X-Firebase-AppCheck": validApp}, nil)
		if noOIDC.Code != http.StatusUnauthorized {
			t.Fatalf("unauthenticated %s %s expected 401, got %d", route.method, route.path, noOIDC.Code)
		}
		badOIDC := doRequest(t, h.srv.Handler(), route.method, route.path, map[string]string{
			"X-Firebase-AppCheck": validApp,
			"Authorization":       "Bearer " + expiredOIDC,
		}, nil)
		if badOIDC.Code != http.StatusUnauthorized {
			t.Fatalf("expired OIDC %s %s expected 401, got %d", route.method, route.path, badOIDC.Code)
		}
		forgedOIDC := doRequest(t, h.srv.Handler(), route.method, route.path, map[string]string{
			"X-Firebase-AppCheck": validApp,
			"Authorization":       "Bearer " + wrongSigOIDC,
		}, nil)
		if forgedOIDC.Code != http.StatusUnauthorized {
			t.Fatalf("forged OIDC %s %s expected 401, got %d", route.method, route.path, forgedOIDC.Code)
		}
	}
}

func TestWatchlistsAndAlertsOCCAndOwnerScoping(t *testing.T) {
	h := newTestHarness(t, "us-central1", "10.70.240.20", "10.70.240.10")
	aliceHeaders := map[string]string{
		"X-Firebase-AppCheck": h.appToken(t),
		"Authorization":       "Bearer " + h.oidcToken(t, "investor-alice"),
	}
	bobHeaders := map[string]string{
		"X-Firebase-AppCheck": h.appToken(t),
		"Authorization":       "Bearer " + h.oidcToken(t, "investor-bob"),
	}

	// Enforce <= 50 tickers per watchlist
	tooMany := make([]string, 51)
	for i := range tooMany {
		tooMany[i] = fmt.Sprintf("T%03d", i)
	}
	overLimit := doRequest(t, h.srv.Handler(), http.MethodPost, "/api/v1/watchlists", aliceHeaders, map[string]any{
		"name":    "Oversized",
		"tickers": tooMany,
	})
	if overLimit.Code != http.StatusBadRequest {
		t.Fatalf("expected 400 for 51 tickers, got %d", overLimit.Code)
	}

	// Create valid watchlist (exactly 50 passes)
	fifty := tooMany[:50]
	create50 := doRequest(t, h.srv.Handler(), http.MethodPost, "/api/v1/watchlists", aliceHeaders, map[string]any{
		"name":    "MaxFifty",
		"tickers": fifty,
	})
	if create50.Code != http.StatusCreated {
		t.Fatalf("expected 201 for 50 tickers, got %d: %s", create50.Code, create50.Body.String())
	}

	// Create primary watchlist and test OCC 409 Conflict + cross-owner 404 isolation
	createRes := doRequest(t, h.srv.Handler(), http.MethodPost, "/api/v1/watchlists", aliceHeaders, map[string]any{
		"name":    "Core",
		"tickers": []string{"ACME", "NOVA"},
	})
	if createRes.Code != http.StatusCreated {
		t.Fatalf("create watchlist failed: %d %s", createRes.Code, createRes.Body.String())
	}
	var wl Watchlist
	_ = json.Unmarshal(createRes.Body.Bytes(), &wl)
	if wl.Version != 1 || wl.OwnerSub != "investor-alice" {
		t.Fatalf("unexpected created watchlist: %+v", wl)
	}

	// Duplicate name -> 409
	dupRes := doRequest(t, h.srv.Handler(), http.MethodPost, "/api/v1/watchlists", aliceHeaders, map[string]any{
		"name":    "Core",
		"tickers": []string{"HELIOS"},
	})
	if dupRes.Code != http.StatusConflict {
		t.Fatalf("expected 409 for duplicate watchlist name, got %d", dupRes.Code)
	}

	// Valid OCC update increments version 1 -> 2
	updRes := doRequest(t, h.srv.Handler(), http.MethodPut, "/api/v1/watchlists", aliceHeaders, map[string]any{
		"id":      wl.ID,
		"name":    "Core Updated",
		"tickers": []string{"ACME", "NOVA", "HELIOS"},
		"version": 1,
	})
	if updRes.Code != http.StatusOK {
		t.Fatalf("update watchlist failed: %d %s", updRes.Code, updRes.Body.String())
	}
	var wl2 Watchlist
	_ = json.Unmarshal(updRes.Body.Bytes(), &wl2)
	if wl2.Version != 2 {
		t.Fatalf("expected version 2 after update, got %d", wl2.Version)
	}

	// Stale OCC version 1 update -> 409 Conflict
	staleUpd := doRequest(t, h.srv.Handler(), http.MethodPut, "/api/v1/watchlists", aliceHeaders, map[string]any{
		"id":      wl.ID,
		"name":    "Stale Write",
		"tickers": []string{"ACME"},
		"version": 1,
	})
	if staleUpd.Code != http.StatusConflict {
		t.Fatalf("expected 409 on stale OCC update, got %d", staleUpd.Code)
	}

	// Bob cannot list or mutate Alice's watchlist
	bobList := doRequest(t, h.srv.Handler(), http.MethodGet, "/api/v1/watchlists", bobHeaders, nil)
	var bobWL WatchlistListResponse
	_ = json.Unmarshal(bobList.Body.Bytes(), &bobWL)
	if len(bobWL.Items) != 0 {
		t.Fatalf("bob must see 0 of alice's watchlists, got %d", len(bobWL.Items))
	}
	bobPut := doRequest(t, h.srv.Handler(), http.MethodPut, "/api/v1/watchlists", bobHeaders, map[string]any{
		"id":      wl.ID,
		"name":    "Hijack",
		"tickers": []string{"ACME"},
		"version": 2,
	})
	if bobPut.Code != http.StatusNotFound {
		t.Fatalf("expected 404 when bob modifies alice watchlist, got %d", bobPut.Code)
	}

	// Stale OCC delete -> 409, current OCC delete -> 200
	staleDel := doRequest(t, h.srv.Handler(), http.MethodDelete, fmt.Sprintf("/api/v1/watchlists?id=%s&version=1", wl.ID), aliceHeaders, nil)
	if staleDel.Code != http.StatusConflict {
		t.Fatalf("expected 409 on stale OCC delete, got %d", staleDel.Code)
	}
	okDel := doRequest(t, h.srv.Handler(), http.MethodDelete, fmt.Sprintf("/api/v1/watchlists?id=%s&version=2", wl.ID), aliceHeaders, nil)
	if okDel.Code != http.StatusOK {
		t.Fatalf("expected 200 on current OCC delete, got %d", okDel.Code)
	}

	// Alert rule CRUD + OCC 409
	alRes := doRequest(t, h.srv.Handler(), http.MethodPost, "/api/v1/alerts", aliceHeaders, map[string]any{
		"ticker":       "ACME",
		"rule_type":    "price_above",
		"threshold_bp": 14500,
	})
	if alRes.Code != http.StatusCreated {
		t.Fatalf("create alert failed: %d %s", alRes.Code, alRes.Body.String())
	}
	var al AlertRule
	_ = json.Unmarshal(alRes.Body.Bytes(), &al)
	if !al.Active || al.Version != 1 {
		t.Fatalf("expected active=true and version=1, got %+v", al)
	}
	alStale := doRequest(t, h.srv.Handler(), http.MethodPut, "/api/v1/alerts", aliceHeaders, map[string]any{
		"id":           al.ID,
		"ticker":       "ACME",
		"rule_type":    "price_above",
		"threshold_bp": 15000,
		"active":       true,
		"version":      99,
	})
	if alStale.Code != http.StatusConflict {
		t.Fatalf("expected 409 on stale alert OCC update, got %d", alStale.Code)
	}
}

func TestDSARExportHardDeleteAndLogScrubbing(t *testing.T) {
	h := newTestHarness(t, "us-central1", "10.70.240.20", "10.70.240.10")
	aliceApp := h.appToken(t)
	aliceOIDC := h.oidcToken(t, "investor-alice-secret-sub")
	aliceHeaders := map[string]string{
		"X-Firebase-AppCheck": aliceApp,
		"Authorization":       "Bearer " + aliceOIDC,
	}
	bobHeaders := map[string]string{
		"X-Firebase-AppCheck": aliceApp,
		"Authorization":       "Bearer " + h.oidcToken(t, "investor-bob"),
	}

	rawPushSecret := "fcm-sensitive-device-token-998877"
	h.investors.RegisterPushToken("investor-alice-secret-sub", rawPushSecret)

	_ = doRequest(t, h.srv.Handler(), http.MethodPost, "/api/v1/watchlists", aliceHeaders, map[string]any{
		"name":    "Retirement",
		"tickers": []string{"ACME"},
	})
	_ = doRequest(t, h.srv.Handler(), http.MethodPost, "/api/v1/alerts", aliceHeaders, map[string]any{
		"ticker":       "NOVA",
		"rule_type":    "corporate_action",
		"threshold_bp": 0,
	})
	_ = doRequest(t, h.srv.Handler(), http.MethodPost, "/api/v1/watchlists", bobHeaders, map[string]any{
		"name":    "BobList",
		"tickers": []string{"HELIOS"},
	})

	// Explicit test logging with sensitive fields must be scrubbed
	h.srv.logger.Info("audit_probe",
		"Authorization", "Bearer "+aliceOIDC,
		"X-Firebase-AppCheck", aliceApp,
		"sub", "investor-alice-secret-sub",
		"push_token", rawPushSecret,
	)

	// DSAR export includes watchlists, alerts, token count, and zero raw push token values
	expRes := doRequest(t, h.srv.Handler(), http.MethodGet, "/api/v1/me/export", aliceHeaders, nil)
	if expRes.Code != http.StatusOK {
		t.Fatalf("dsar export failed: %d %s", expRes.Code, expRes.Body.String())
	}
	if strings.Contains(expRes.Body.String(), rawPushSecret) {
		t.Fatalf("dsar export leaked raw push token")
	}
	var exported DsarExportResponse
	_ = json.Unmarshal(expRes.Body.Bytes(), &exported)
	if len(exported.Watchlists) != 1 || len(exported.Alerts) != 1 || exported.PushTokensCount != 1 {
		t.Fatalf("unexpected dsar export contents: %+v", exported)
	}

	// Hard-delete cascade
	delRes := doRequest(t, h.srv.Handler(), http.MethodDelete, "/api/v1/me", aliceHeaders, nil)
	if delRes.Code != http.StatusOK {
		t.Fatalf("dsar delete failed: %d %s", delRes.Code, delRes.Body.String())
	}
	var delAck DsarDeleteResponse
	_ = json.Unmarshal(delRes.Body.Bytes(), &delAck)
	if !delAck.Deleted || delAck.WatchlistsDeleted != 1 || delAck.AlertsDeleted != 1 || delAck.PushTokensDeleted != 1 {
		t.Fatalf("unexpected dsar delete summary: %+v", delAck)
	}

	// Subsequent read returns 404
	afterExport := doRequest(t, h.srv.Handler(), http.MethodGet, "/api/v1/me/export", aliceHeaders, nil)
	if afterExport.Code != http.StatusNotFound {
		t.Fatalf("expected 404 on dsar export after hard-delete, got %d", afterExport.Code)
	}

	// Repeated DELETE /api/v1/me is idempotent
	delAgain := doRequest(t, h.srv.Handler(), http.MethodDelete, "/api/v1/me", aliceHeaders, nil)
	if delAgain.Code != http.StatusOK {
		t.Fatalf("expected idempotent 200 on second DELETE /api/v1/me, got %d", delAgain.Code)
	}
	var delAgainAck DsarDeleteResponse
	_ = json.Unmarshal(delAgain.Body.Bytes(), &delAgainAck)
	if delAgainAck.WatchlistsDeleted != 0 || delAgainAck.AlertsDeleted != 0 || delAgainAck.PushTokensDeleted != 0 {
		t.Fatalf("expected 0 deleted counts on idempotent repeat, got %+v", delAgainAck)
	}

	// Bob's state unaffected
	bobExport := doRequest(t, h.srv.Handler(), http.MethodGet, "/api/v1/me/export", bobHeaders, nil)
	if bobExport.Code != http.StatusOK {
		t.Fatalf("bob dsar export must remain intact, got %d", bobExport.Code)
	}

	// Verify log scrubber redacted Authorization, AppCheck, sub, and push tokens
	logOutput := h.logs.String()
	for _, secretVal := range []string{aliceApp, aliceOIDC, "investor-alice-secret-sub", rawPushSecret} {
		if strings.Contains(logOutput, secretVal) {
			t.Fatalf("log output leaked sensitive value %q:\n%s", secretVal, logOutput)
		}
	}
	if !strings.Contains(logOutput, "[REDACTED]") {
		t.Fatalf("expected [REDACTED] markers in scrubbed logs:\n%s", logOutput)
	}
}

func TestHeatmapsP95LatencyUnder100ms(t *testing.T) {
	h := newTestHarness(t, "us-central1", "10.70.240.20", "10.70.240.10")
	headers := map[string]string{"X-Firebase-AppCheck": h.appToken(t)}

	const runs = 200
	durations := make([]time.Duration, runs)
	for i := 0; i < runs; i++ {
		start := time.Now()
		res := doRequest(t, h.srv.Handler(), http.MethodGet, "/api/v1/heatmaps?limit=50", headers, nil)
		durations[i] = time.Since(start)
		if res.Code != http.StatusOK {
			t.Fatalf("iteration %d failed: %d", i, res.Code)
		}
	}
	slices.Sort(durations)
	p95 := durations[(runs*95)/100]
	if p95 >= 100*time.Millisecond {
		t.Fatalf("heatmaps p95 latency %v exceeded 100ms target", p95)
	}
}

func BenchmarkHeatmapsHandler(b *testing.B) {
	now := time.Date(2026, 12, 7, 4, 0, 0, 0, time.UTC)
	appSec := []byte("bench-appcheck-secret")
	analytics := NewMemoryAnalyticsStore(now)
	cache := NewMemoryRegionalCache(now, analytics)
	investors := NewMemoryInvestorStore()
	srv, err := NewServer(Config{
		Region:             "us-central1",
		ClickHousePSC:      "10.70.240.20",
		AtlasPSC:           "10.70.240.10",
		AppCheckSecret:     appSec,
		OIDCSecret:         []byte("bench-oidc"),
		RedisDeadline:      2 * time.Second,
		ClickHouseDeadline: 5 * time.Second,
		AtlasDeadline:      5 * time.Second,
	}, analytics, cache, investors, NewScrubbingLogger(ioDiscard{}))
	if err != nil {
		b.Fatalf("NewServer: %v", err)
	}
	hdrJSON, _ := json.Marshal(map[string]string{"alg": "HS256", "typ": "JWT"})
	payJSON, _ := json.Marshal(JWTClaims{AppID: "bench", Exp: now.Add(time.Hour).Unix()})
	sIn := base64.RawURLEncoding.EncodeToString(hdrJSON) + "." + base64.RawURLEncoding.EncodeToString(payJSON)
	mac := hmac.New(sha256.New, appSec)
	mac.Write([]byte(sIn))
	tok := sIn + "." + base64.RawURLEncoding.EncodeToString(mac.Sum(nil))

	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		req := httptest.NewRequest(http.MethodGet, "/api/v1/heatmaps?limit=50", nil)
		req.Header.Set("X-Firebase-AppCheck", tok)
		rec := httptest.NewRecorder()
		srv.Handler().ServeHTTP(rec, req)
		if rec.Code != http.StatusOK {
			b.Fatalf("status=%d", rec.Code)
		}
	}
}

type ioDiscard struct{}

func (ioDiscard) Write(p []byte) (int, error) { return len(p), nil }
