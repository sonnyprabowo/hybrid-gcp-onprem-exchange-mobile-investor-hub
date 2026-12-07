//! Integration tests for `delta-ws-gateway`.

use std::collections::HashSet;

use axum::body::Body;
use axum::http::{HeaderMap, HeaderValue, Request, StatusCode};
use delta_ws_gateway::{
    build_router, compute_egress_savings_pct, current_epoch_secs, scrub_headers, scrub_log_line,
    sign_app_check_token, validate_frame_bytes, validate_tickers, verify_app_check_token,
    AppCheckClaims, AppCheckError, DeltaEnvelope, DeltaPayload, FrameError,
    FullSnapshotInstrument, FullSnapshotPoll, GatewayState, ReadyResponse, SequenceRingBuffer,
    ShedPolicy, SubscriptionError, APP_CHECK_HEADER, EXCHANGE_ID, MAX_FRAME_BYTES,
    MAX_TICKERS_PER_SOCKET, MIN_EGRESS_SAVINGS_PCT, REDACTED_VALUE, SCHEMA_VERSION,
    WS_CLOSE_FRAME_TOO_BIG,
};
use ed25519_dalek::SigningKey;
use http_body_util::BodyExt;
use tower::ServiceExt;

fn test_signing_key(seed_byte: u8) -> SigningKey {
    SigningKey::from_bytes(&[seed_byte; 32])
}

fn sample_envelope(seq_id: u64, ticker: &str, stale_as_of: Option<String>) -> DeltaEnvelope {
    DeltaEnvelope::new(
        seq_id,
        ticker,
        DeltaPayload {
            last_bp: 14_250 + (seq_id as i64 % 50) * 5,
            bid_bp: 14_245 + (seq_id as i64 % 50) * 5,
            ask_bp: 14_255 + (seq_id as i64 % 50) * 5,
            vol_delta: 250,
        },
        stale_as_of,
        0,
        format!("2026-12-07T03:00:{:02}.000Z", seq_id % 60),
    )
}

#[test]
fn test_resume_from_seq_replay_is_gapless() {
    let mut ring = SequenceRingBuffer::new(1_024);
    let tickers = ["ACME", "NOVA", "HELIOS"];
    for seq in 1..=500u64 {
        let sym = tickers[((seq - 1) as usize) % tickers.len()];
        ring.push(sample_envelope(seq, sym, None));
    }

    let replayed = ring.replay_from(200, None);
    assert_eq!(replayed.len(), 300);
    assert_eq!(replayed.first().unwrap().seq_id, 201);
    assert_eq!(replayed.last().unwrap().seq_id, 500);

    for (idx, frame) in replayed.iter().enumerate() {
        let expected_seq = 201 + idx as u64;
        assert_eq!(frame.seq_id, expected_seq, "detected sequence gap or duplicate");
        assert_eq!(frame.resume_from_seq, 200);
        assert_eq!(frame.schema_version, SCHEMA_VERSION);
        assert_eq!(frame.exchange, EXCHANGE_ID);
    }

    let mut only_acme = HashSet::new();
    only_acme.insert("ACME".to_string());
    let filtered = ring.replay_from(200, Some(&only_acme));
    assert!(!filtered.is_empty());
    assert!(filtered.iter().all(|f| f.ticker == "ACME" && f.seq_id > 200));
}

#[test]
fn test_ring_buffer_bounded_capacity_and_shed_policy() {
    let mut ring = SequenceRingBuffer::new(10);
    assert_eq!(ring.shed_policy(), ShedPolicy::DropOldest);

    for seq in 1..=15u64 {
        let shed = ring.push(sample_envelope(seq, "ACME", None));
        assert_eq!(shed, seq > 10);
    }

    assert_eq!(ring.len(), 10);
    assert_eq!(ring.shed_count(), 5);
    assert_eq!(ring.oldest_seq(), 6);
    assert_eq!(ring.latest_seq(), 15);
}

#[test]
fn test_ed25519_app_check_verification_strict() {
    let signing_key = test_signing_key(0x11);
    let verifying_key = signing_key.verifying_key();
    let other_verifying_key = test_signing_key(0x22).verifying_key();
    let now = 1_765_000_000u64;

    let valid_claims = AppCheckClaims {
        iss: "https://firebaseappcheck.googleapis.com/projects/example-exchange-hub".to_string(),
        sub: "app-ios-001".to_string(),
        aud: "archipelago-mobile-hub".to_string(),
        iat: now - 60,
        exp: now + 300,
    };

    let token = sign_app_check_token(&valid_claims, &signing_key).expect("sign valid token");
    let verified = verify_app_check_token(&token, &verifying_key, now).expect("verify valid token");
    assert_eq!(verified, valid_claims);

    // Wrong verifying key must fail cryptographically.
    assert_eq!(
        verify_app_check_token(&token, &other_verifying_key, now),
        Err(AppCheckError::InvalidSignature)
    );

    // Tampered payload segment must fail strict Ed25519 verification.
    let mut tampered = token.clone();
    let replacement = if tampered.starts_with('A') { 'B' } else { 'A' };
    tampered.replace_range(0..1, &replacement.to_string());
    assert_eq!(
        verify_app_check_token(&tampered, &verifying_key, now),
        Err(AppCheckError::InvalidSignature)
    );

    // Expired token must fail closed even with a valid signature.
    let expired_claims = AppCheckClaims {
        exp: now - 1,
        ..valid_claims
    };
    let expired_token =
        sign_app_check_token(&expired_claims, &signing_key).expect("sign expired token");
    assert_eq!(
        verify_app_check_token(&expired_token, &verifying_key, now),
        Err(AppCheckError::ExpiredToken)
    );
}

#[tokio::test]
async fn test_ws_quotes_rejects_missing_or_invalid_app_check_with_403() {
    let signing_key = test_signing_key(0x33);
    let state = GatewayState::new(
        "us-central1",
        "10.70.64.10:6379",
        signing_key.verifying_key(),
        1_024,
    );
    let app = build_router(state);

    // Missing X-Firebase-AppCheck header -> 403 Forbidden.
    let req_missing = Request::builder()
        .uri("/ws/v1/quotes?tickers=ACME&ResumeFromSeq=0")
        .header("connection", "upgrade")
        .header("upgrade", "websocket")
        .header("sec-websocket-version", "13")
        .header("sec-websocket-key", "dGhlIHNhbXBsZSBub25jZQ==")
        .body(Body::empty())
        .unwrap();
    let resp_missing = app.clone().oneshot(req_missing).await.unwrap();
    assert_eq!(resp_missing.status(), StatusCode::FORBIDDEN);

    // Invalid signature -> 403 Forbidden.
    let req_invalid = Request::builder()
        .uri("/ws/v1/quotes?tickers=ACME&ResumeFromSeq=0")
        .header(APP_CHECK_HEADER, "eyJpc3MiOiJmYWtlIn0.AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA")
        .header("connection", "upgrade")
        .header("upgrade", "websocket")
        .header("sec-websocket-version", "13")
        .header("sec-websocket-key", "dGhlIHNhbXBsZSBub25jZQ==")
        .body(Body::empty())
        .unwrap();
    let resp_invalid = app.clone().oneshot(req_invalid).await.unwrap();
    assert_eq!(resp_invalid.status(), StatusCode::FORBIDDEN);

    // Expired signed token -> 403 Forbidden.
    let now = current_epoch_secs();
    let expired_claims = AppCheckClaims {
        iss: "https://firebaseappcheck.googleapis.com/projects/example-exchange-hub".to_string(),
        sub: "app-android-001".to_string(),
        aud: "archipelago-mobile-hub".to_string(),
        iat: now.saturating_sub(600),
        exp: now.saturating_sub(10),
    };
    let expired_token = sign_app_check_token(&expired_claims, &signing_key).unwrap();
    let req_expired = Request::builder()
        .uri("/ws/v1/quotes?tickers=ACME&ResumeFromSeq=0")
        .header(APP_CHECK_HEADER, expired_token)
        .header("connection", "upgrade")
        .header("upgrade", "websocket")
        .header("sec-websocket-version", "13")
        .header("sec-websocket-key", "dGhlIHNhbXBsZSBub25jZQ==")
        .body(Body::empty())
        .unwrap();
    let resp_expired = app.oneshot(req_expired).await.unwrap();
    assert_eq!(resp_expired.status(), StatusCode::FORBIDDEN);
}

#[test]
fn test_frame_size_bound_enforces_close_code_1009() {
    let at_limit = vec![b'x'; MAX_FRAME_BYTES];
    assert_eq!(validate_frame_bytes(&at_limit), Ok(MAX_FRAME_BYTES));

    let over_limit = vec![b'x'; MAX_FRAME_BYTES + 1];
    assert_eq!(
        validate_frame_bytes(&over_limit),
        Err(FrameError::TooLarge {
            size: MAX_FRAME_BYTES + 1,
            limit: MAX_FRAME_BYTES,
            close_code: WS_CLOSE_FRAME_TOO_BIG,
        })
    );
    assert_eq!(WS_CLOSE_FRAME_TOO_BIG, 1009);
}

#[test]
fn test_ticker_subscription_bounds() {
    assert_eq!(validate_tickers(&[]), Err(SubscriptionError::EmptySubscription));

    let valid_100: Vec<String> = (1..=MAX_TICKERS_PER_SOCKET)
        .map(|i| format!("TKR{i:03}"))
        .collect();
    assert_eq!(validate_tickers(&valid_100).unwrap().len(), 100);

    let invalid_101: Vec<String> = (1..=(MAX_TICKERS_PER_SOCKET + 1))
        .map(|i| format!("TKR{i:03}"))
        .collect();
    assert_eq!(
        validate_tickers(&invalid_101),
        Err(SubscriptionError::TooManyTickers {
            count: 101,
            max: 100,
        })
    );

    assert!(matches!(
        validate_tickers(&["bad_sym".to_string()]),
        Err(SubscriptionError::InvalidSymbol(_))
    ));
}

#[tokio::test]
async fn test_stale_as_of_propagation_and_per_region_readyz_isolation() {
    let key = test_signing_key(0x55).verifying_key();
    let primary = GatewayState::new("us-central1", "10.70.64.10:6379", key, 128);
    let dr = GatewayState::new("us-east1", "10.72.64.10:6379", key, 128);

    primary.publish_envelope(sample_envelope(1, "ACME", None));
    primary.set_degraded_stale_as_of(Some("2026-12-07T03:05:00.000Z".to_string()));

    // Verify stale_as_of propagates into replayed DeltaEnvelope frames.
    let stale_marker = primary.current_stale_as_of();
    let replayed = primary.ring.read().unwrap().replay_from(0, None);
    let stamped = replayed[0].with_stale_fallback(stale_marker.as_deref());
    assert_eq!(
        stamped.stale_as_of.as_deref(),
        Some("2026-12-07T03:05:00.000Z")
    );

    // Primary /api/v1/readyz reports degraded=true with stale_as_of while still 200 OK.
    let primary_app = build_router(primary.clone());
    let dr_app = build_router(dr.clone());

    let resp_primary = primary_app
        .clone()
        .oneshot(Request::builder().uri("/api/v1/readyz").body(Body::empty()).unwrap())
        .await
        .unwrap();
    assert_eq!(resp_primary.status(), StatusCode::OK);
    let body_bytes = resp_primary.into_body().collect().await.unwrap().to_bytes();
    let ready_json: ReadyResponse = serde_json::from_slice(&body_bytes).unwrap();
    assert!(ready_json.ready);
    assert!(ready_json.degraded);
    assert_eq!(
        ready_json.stale_as_of.as_deref(),
        Some("2026-12-07T03:05:00.000Z")
    );

    // Failing primary readiness must NOT poison DR regional readiness.
    primary.set_local_ready(false);
    let resp_primary_down = primary_app
        .oneshot(Request::builder().uri("/api/v1/readyz").body(Body::empty()).unwrap())
        .await
        .unwrap();
    assert_eq!(resp_primary_down.status(), StatusCode::SERVICE_UNAVAILABLE);

    let resp_dr = dr_app
        .oneshot(Request::builder().uri("/api/v1/readyz").body(Body::empty()).unwrap())
        .await
        .unwrap();
    assert_eq!(resp_dr.status(), StatusCode::OK);
}

#[test]
fn test_delta_egress_savings_exceeds_80_percent() {
    let tickers = ["ACME", "NOVA", "HELIOS"];
    let mut delta_total = 0usize;
    let mut snapshot_total = 0usize;

    for seq in 1..=300u64 {
        let sym = tickers[((seq - 1) as usize) % tickers.len()];
        let envelope = sample_envelope(seq, sym, None);
        let delta_bytes = envelope.encode_bounded().unwrap();
        delta_total += delta_bytes.len();

        let instruments: Vec<FullSnapshotInstrument> = tickers
            .iter()
            .map(|t| FullSnapshotInstrument {
                ticker: (*t).to_string(),
                exchange: EXCHANGE_ID.to_string(),
                sector: "Equities".to_string(),
                currency: "USD".to_string(),
                lot_size: 100,
                open_bp: 14_200,
                high_bp: 14_400,
                low_bp: 14_100,
                last_bp: 14_250,
                cumulative_vol: (seq as i64) * 250,
                bids: (0..5).map(|lvl| [14_245 - lvl * 5, 500 + lvl * 250]).collect(),
                asks: (0..5).map(|lvl| [14_255 + lvl * 5, 500 + lvl * 250]).collect(),
                updated_at: "2026-12-07T03:00:00.000Z".to_string(),
            })
            .collect();

        let snapshot = FullSnapshotPoll {
            schema_version: SCHEMA_VERSION.to_string(),
            exchange: EXCHANGE_ID.to_string(),
            snapshot_seq: seq,
            polled_at: "2026-12-07T03:00:00.000Z".to_string(),
            stale: false,
            stale_as_of: None,
            instruments,
        };
        let snapshot_bytes = serde_json::to_vec(&snapshot).unwrap();
        snapshot_total += snapshot_bytes.len();
    }

    let savings = compute_egress_savings_pct(delta_total, snapshot_total);
    assert!(
        savings > MIN_EGRESS_SAVINGS_PCT,
        "expected > {MIN_EGRESS_SAVINGS_PCT}% egress savings, observed {savings:.2}%"
    );
}

#[test]
fn test_structured_log_scrubbing_redacts_secrets() {
    let mut headers = HeaderMap::new();
    headers.insert("authorization", HeaderValue::from_static("Bearer secret-jwt-token"));
    headers.insert(
        "x-firebase-appcheck",
        HeaderValue::from_static("eyJpc3MiOiJ0ZXN0In0.sigbytes"),
    );
    headers.insert("x-request-id", HeaderValue::from_static("trace-12345"));

    let scrubbed = scrub_headers(&headers);
    assert_eq!(scrubbed.get("authorization").map(String::as_str), Some(REDACTED_VALUE));
    assert_eq!(
        scrubbed.get("x-firebase-appcheck").map(String::as_str),
        Some(REDACTED_VALUE)
    );
    assert_eq!(scrubbed.get("x-request-id").map(String::as_str), Some("trace-12345"));

    let line = scrub_log_line(
        "region=us-central1 Authorization=BearerSecret X-Firebase-AppCheck=tok.sig path=/ws/v1/quotes",
    );
    assert!(!line.contains("BearerSecret"));
    assert!(!line.contains("tok.sig"));
    assert!(line.contains("region=us-central1"));
    assert!(line.contains("path=/ws/v1/quotes"));
}
