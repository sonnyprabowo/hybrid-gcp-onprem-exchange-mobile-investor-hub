//! Regional Delta-WS v1 market quote WebSocket gateway for ARCHIPELAGO-EX.
//!
//! Provides Ed25519 Firebase App Check verification, a bounded sequence ring buffer
//! for gapless `ResumeFromSeq` replay, compact delta framing with 64 KB frame bounds,
//! per-region health/readiness probes, and structured header scrubbing.

use std::borrow::Cow;
use std::collections::{BTreeMap, HashSet, VecDeque};
use std::fmt;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, RwLock};
use std::time::{SystemTime, UNIX_EPOCH};

use axum::extract::ws::rejection::WebSocketUpgradeRejection;
use axum::extract::ws::{CloseFrame, Message, WebSocket, WebSocketUpgrade};
use axum::extract::{Query, State};
use axum::http::{HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::get;
use axum::{Json, Router};
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use base64::Engine;
use ed25519_dalek::{Signature, Signer, SigningKey, VerifyingKey};
use serde::{Deserialize, Serialize};
use tracing::{info, warn};

/// Maximum WebSocket payload size in bytes (64 KB).
pub const MAX_FRAME_BYTES: usize = 65_536;

/// WebSocket close code sent when a frame exceeds `MAX_FRAME_BYTES`.
pub const WS_CLOSE_FRAME_TOO_BIG: u16 = 1009;

/// Maximum number of tickers a single WebSocket connection may subscribe to.
pub const MAX_TICKERS_PER_SOCKET: usize = 100;

/// Delta-WS wire contract schema version.
pub const SCHEMA_VERSION: &str = "v1";

/// Exchange identifier stamped into every `DeltaEnvelope`.
pub const EXCHANGE_ID: &str = "ARCHIPELAGO-EX";

/// Timeout budget in milliseconds for regional Memorystore Redis operations.
pub const REDIS_TIMEOUT_MS: u64 = 2_000;

/// Default bounded capacity for the in-memory sequence ring buffer.
pub const DEFAULT_RING_CAPACITY: usize = 10_000;

/// Canonical HTTP header carrying the Firebase App Check attestation token.
pub const APP_CHECK_HEADER: &str = "x-firebase-appcheck";

/// Canonical HTTP header carrying optional bearer authorization.
pub const AUTHORIZATION_HEADER: &str = "authorization";

/// Redaction placeholder written into structured logs for sensitive headers.
pub const REDACTED_VALUE: &str = "[REDACTED]";

/// Minimum bandwidth reduction percentage target for delta frames vs full snapshots.
pub const MIN_EGRESS_SAVINGS_PCT: f64 = 80.0;

/// Incremental price and volume deltas encoded in integer basis points.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct DeltaPayload {
    pub last_bp: i64,
    pub bid_bp: i64,
    pub ask_bp: i64,
    pub vol_delta: i64,
}

/// Canonical Delta-WS v1 outbound market update frame.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct DeltaEnvelope {
    pub schema_version: String,
    pub seq_id: u64,
    pub exchange: String,
    pub ticker: String,
    pub delta: DeltaPayload,
    pub stale_as_of: Option<String>,
    pub resume_from_seq: u64,
    pub ts_utc: String,
}

impl DeltaEnvelope {
    /// Construct a new `DeltaEnvelope` with canonical schema version and exchange ID.
    pub fn new(
        seq_id: u64,
        ticker: impl Into<String>,
        delta: DeltaPayload,
        stale_as_of: Option<String>,
        resume_from_seq: u64,
        ts_utc: impl Into<String>,
    ) -> Self {
        Self {
            schema_version: SCHEMA_VERSION.to_string(),
            seq_id,
            exchange: EXCHANGE_ID.to_string(),
            ticker: ticker.into(),
            delta,
            stale_as_of,
            resume_from_seq,
            ts_utc: ts_utc.into(),
        }
    }

    /// Encode the envelope as compact JSON and enforce the 64 KB frame bound.
    pub fn encode_bounded(&self) -> Result<Vec<u8>, FrameError> {
        let encoded = serde_json::to_vec(self).map_err(|err| FrameError::Serialization(err.to_string()))?;
        validate_frame_bytes(&encoded)?;
        Ok(encoded)
    }

    /// Return a clone with fallback `stale_as_of` stamped when not already present.
    pub fn with_stale_fallback(&self, fallback_stale_as_of: Option<&str>) -> Self {
        let mut cloned = self.clone();
        if cloned.stale_as_of.is_none() {
            if let Some(ts) = fallback_stale_as_of {
                cloned.stale_as_of = Some(ts.to_string());
            }
        }
        cloned
    }
}

/// Full-snapshot instrument record used to benchmark egress savings against delta framing.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct FullSnapshotInstrument {
    pub ticker: String,
    pub exchange: String,
    pub sector: String,
    pub currency: String,
    pub lot_size: u32,
    pub open_bp: i64,
    pub high_bp: i64,
    pub low_bp: i64,
    pub last_bp: i64,
    pub cumulative_vol: i64,
    pub bids: Vec<[i64; 2]>,
    pub asks: Vec<[i64; 2]>,
    pub updated_at: String,
}

/// Full-snapshot REST poll response model for bandwidth savings measurement.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct FullSnapshotPoll {
    pub schema_version: String,
    pub exchange: String,
    pub snapshot_seq: u64,
    pub polled_at: String,
    pub stale: bool,
    pub stale_as_of: Option<String>,
    pub instruments: Vec<FullSnapshotInstrument>,
}

/// Calculate egress bandwidth reduction percentage of delta bytes vs snapshot bytes.
pub fn compute_egress_savings_pct(delta_bytes: usize, snapshot_bytes: usize) -> f64 {
    if snapshot_bytes == 0 {
        return 0.0;
    }
    (1.0 - (delta_bytes as f64 / snapshot_bytes as f64)) * 100.0
}

/// Frame size and encoding error taxonomy.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum FrameError {
    TooLarge {
        size: usize,
        limit: usize,
        close_code: u16,
    },
    Serialization(String),
}

impl fmt::Display for FrameError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::TooLarge {
                size,
                limit,
                close_code,
            } => write!(
                f,
                "frame size {size} bytes exceeds limit {limit} bytes (close code {close_code})"
            ),
            Self::Serialization(msg) => write!(f, "frame serialization error: {msg}"),
        }
    }
}

impl std::error::Error for FrameError {}

/// Validate that a serialized WebSocket frame does not exceed `MAX_FRAME_BYTES`.
pub fn validate_frame_bytes(frame: &[u8]) -> Result<usize, FrameError> {
    let size = frame.len();
    if size > MAX_FRAME_BYTES {
        return Err(FrameError::TooLarge {
            size,
            limit: MAX_FRAME_BYTES,
            close_code: WS_CLOSE_FRAME_TOO_BIG,
        });
    }
    Ok(size)
}

/// Ticker subscription validation error taxonomy.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum SubscriptionError {
    EmptySubscription,
    TooManyTickers { count: usize, max: usize },
    InvalidSymbol(String),
}

impl fmt::Display for SubscriptionError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::EmptySubscription => write!(f, "subscription must include at least one ticker"),
            Self::TooManyTickers { count, max } => {
                write!(f, "ticker count {count} exceeds maximum {max} per socket")
            }
            Self::InvalidSymbol(sym) => {
                write!(f, "invalid ticker symbol '{sym}'; expected 1..=8 ASCII uppercase alphanumeric chars")
            }
        }
    }
}

impl std::error::Error for SubscriptionError {}

/// Validate a single ticker symbol against `^[A-Z0-9]{1,8}$`.
pub fn is_valid_ticker_symbol(symbol: &str) -> bool {
    let len = symbol.len();
    (1..=8).contains(&len)
        && symbol
            .bytes()
            .all(|b| b.is_ascii_uppercase() || b.is_ascii_digit())
}

/// Validate and deduplicate a socket ticker subscription list (`1..=100` symbols).
pub fn validate_tickers(tickers: &[String]) -> Result<Vec<String>, SubscriptionError> {
    if tickers.is_empty() {
        return Err(SubscriptionError::EmptySubscription);
    }
    if tickers.len() > MAX_TICKERS_PER_SOCKET {
        return Err(SubscriptionError::TooManyTickers {
            count: tickers.len(),
            max: MAX_TICKERS_PER_SOCKET,
        });
    }
    let mut seen = HashSet::with_capacity(tickers.len());
    let mut validated = Vec::with_capacity(tickers.len());
    for raw in tickers {
        let symbol = raw.trim();
        if !is_valid_ticker_symbol(symbol) {
            return Err(SubscriptionError::InvalidSymbol(raw.clone()));
        }
        if seen.insert(symbol.to_string()) {
            validated.push(symbol.to_string());
        }
    }
    Ok(validated)
}

/// Explicit eviction policy enforced when `SequenceRingBuffer` reaches capacity.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum ShedPolicy {
    DropOldest,
}

/// Bounded sequence ring buffer compatible with regional Memorystore Redis streams.
///
/// Retains the newest `capacity` envelopes in monotonic `seq_id` order and enforces
/// explicit `DropOldest` shedding when full so memory usage remains strictly bounded.
#[derive(Debug)]
pub struct SequenceRingBuffer {
    capacity: usize,
    shed_policy: ShedPolicy,
    frames: VecDeque<DeltaEnvelope>,
    shed_count: u64,
}

impl SequenceRingBuffer {
    /// Create a new bounded `SequenceRingBuffer` with explicit `DropOldest` shedding.
    pub fn new(capacity: usize) -> Self {
        let bounded_capacity = capacity.max(1);
        Self {
            capacity: bounded_capacity,
            shed_policy: ShedPolicy::DropOldest,
            frames: VecDeque::with_capacity(bounded_capacity),
            shed_count: 0,
        }
    }

    /// Append a `DeltaEnvelope`. Returns `true` if the oldest frame was shed to stay within capacity.
    pub fn push(&mut self, envelope: DeltaEnvelope) -> bool {
        let mut shed = false;
        if self.frames.len() >= self.capacity {
            match self.shed_policy {
                ShedPolicy::DropOldest => {
                    self.frames.pop_front();
                    self.shed_count += 1;
                    shed = true;
                }
            }
        }
        self.frames.push_back(envelope);
        shed
    }

    /// Replay all frames strictly after `resume_from_seq` (`N+1..N+K`) in monotonic order.
    pub fn replay_from(
        &self,
        resume_from_seq: u64,
        tickers: Option<&HashSet<String>>,
    ) -> Vec<DeltaEnvelope> {
        let mut replayed = Vec::new();
        for frame in &self.frames {
            if frame.seq_id <= resume_from_seq {
                continue;
            }
            if let Some(filter) = tickers {
                if !filter.contains(&frame.ticker) {
                    continue;
                }
            }
            let mut outbound = frame.clone();
            outbound.resume_from_seq = resume_from_seq;
            replayed.push(outbound);
        }
        replayed
    }

    pub fn latest_seq(&self) -> u64 {
        self.frames.back().map(|f| f.seq_id).unwrap_or(0)
    }

    pub fn oldest_seq(&self) -> u64 {
        self.frames.front().map(|f| f.seq_id).unwrap_or(0)
    }

    pub fn len(&self) -> usize {
        self.frames.len()
    }

    pub fn is_empty(&self) -> bool {
        self.frames.is_empty()
    }

    pub fn capacity(&self) -> usize {
        self.capacity
    }

    pub fn shed_policy(&self) -> ShedPolicy {
        self.shed_policy
    }

    pub fn shed_count(&self) -> u64 {
        self.shed_count
    }
}

/// Verified Firebase App Check token payload claims.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct AppCheckClaims {
    pub iss: String,
    pub sub: String,
    pub aud: String,
    pub iat: u64,
    pub exp: u64,
}

/// App Check cryptographic verification failure taxonomy.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum AppCheckError {
    MissingHeader,
    MalformedToken,
    InvalidEncoding,
    InvalidSignature,
    ExpiredToken,
    InvalidClaims,
}

impl fmt::Display for AppCheckError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::MissingHeader => write!(f, "missing X-Firebase-AppCheck header"),
            Self::MalformedToken => write!(f, "malformed App Check token format"),
            Self::InvalidEncoding => write!(f, "invalid base64url encoding in App Check token"),
            Self::InvalidSignature => write!(f, "Ed25519 signature verification failed"),
            Self::ExpiredToken => write!(f, "App Check token has expired"),
            Self::InvalidClaims => write!(f, "App Check token claims are incomplete"),
        }
    }
}

impl std::error::Error for AppCheckError {}

/// Sign an `AppCheckClaims` payload using an Ed25519 `SigningKey`.
///
/// Produces `<base64url(claims_json)>.<base64url(ed25519_signature)>`.
pub fn sign_app_check_token(
    claims: &AppCheckClaims,
    signing_key: &SigningKey,
) -> Result<String, serde_json::Error> {
    let payload_json = serde_json::to_vec(claims)?;
    let payload_b64 = URL_SAFE_NO_PAD.encode(&payload_json);
    let signature: Signature = signing_key.sign(payload_b64.as_bytes());
    let sig_b64 = URL_SAFE_NO_PAD.encode(signature.to_bytes());
    Ok(format!("{payload_b64}.{sig_b64}"))
}

/// Cryptographically verify an Ed25519 Firebase App Check token using strict verification.
///
/// Fails closed on any missing segment, base64url decoding error, non-64-byte signature,
/// cryptographic mismatch via `VerifyingKey::verify_strict`, expired `exp`, or empty claims.
pub fn verify_app_check_token(
    token: &str,
    verifying_key: &VerifyingKey,
    now_epoch_secs: u64,
) -> Result<AppCheckClaims, AppCheckError> {
    let trimmed = token.trim();
    if trimmed.is_empty() {
        return Err(AppCheckError::MissingHeader);
    }
    let mut parts = trimmed.split('.');
    let payload_b64 = parts.next().ok_or(AppCheckError::MalformedToken)?;
    let sig_b64 = parts.next().ok_or(AppCheckError::MalformedToken)?;
    if parts.next().is_some() || payload_b64.is_empty() || sig_b64.is_empty() {
        return Err(AppCheckError::MalformedToken);
    }

    let sig_bytes = URL_SAFE_NO_PAD
        .decode(sig_b64)
        .map_err(|_| AppCheckError::InvalidEncoding)?;
    let signature =
        Signature::from_slice(&sig_bytes).map_err(|_| AppCheckError::InvalidSignature)?;

    verifying_key
        .verify_strict(payload_b64.as_bytes(), &signature)
        .map_err(|_| AppCheckError::InvalidSignature)?;

    let payload_bytes = URL_SAFE_NO_PAD
        .decode(payload_b64)
        .map_err(|_| AppCheckError::InvalidEncoding)?;
    let claims: AppCheckClaims =
        serde_json::from_slice(&payload_bytes).map_err(|_| AppCheckError::InvalidClaims)?;

    if claims.iss.trim().is_empty()
        || claims.sub.trim().is_empty()
        || claims.aud.trim().is_empty()
    {
        return Err(AppCheckError::InvalidClaims);
    }
    if claims.exp <= now_epoch_secs {
        return Err(AppCheckError::ExpiredToken);
    }
    Ok(claims)
}

/// Verify the `X-Firebase-AppCheck` HTTP header from a request `HeaderMap`.
pub fn verify_app_check_header(
    headers: &HeaderMap,
    verifying_key: &VerifyingKey,
    now_epoch_secs: u64,
) -> Result<AppCheckClaims, AppCheckError> {
    let raw = headers
        .get(APP_CHECK_HEADER)
        .ok_or(AppCheckError::MissingHeader)?
        .to_str()
        .map_err(|_| AppCheckError::MalformedToken)?;
    verify_app_check_token(raw, verifying_key, now_epoch_secs)
}

/// Scrub sensitive headers (`Authorization`, `X-Firebase-AppCheck`) for structured logging.
pub fn scrub_headers(headers: &HeaderMap) -> BTreeMap<String, String> {
    let mut sanitized = BTreeMap::new();
    for (name, value) in headers {
        let lower = name.as_str().to_ascii_lowercase();
        if lower == AUTHORIZATION_HEADER || lower == APP_CHECK_HEADER {
            sanitized.insert(lower, REDACTED_VALUE.to_string());
        } else {
            let safe_val = value.to_str().unwrap_or("<binary>").to_string();
            sanitized.insert(lower, safe_val);
        }
    }
    sanitized
}

/// Scrub inline sensitive header assignments from arbitrary log lines.
pub fn scrub_log_line(raw: &str) -> String {
    let mut output = Vec::new();
    for segment in raw.split_whitespace() {
        let lower = segment.to_ascii_lowercase();
        if lower.starts_with("authorization=") {
            output.push(format!("authorization={REDACTED_VALUE}"));
        } else if lower.starts_with("authorization:") {
            output.push(format!("authorization:{REDACTED_VALUE}"));
        } else if lower.starts_with("x-firebase-appcheck=") {
            output.push(format!("x-firebase-appcheck={REDACTED_VALUE}"));
        } else if lower.starts_with("x-firebase-appcheck:") {
            output.push(format!("x-firebase-appcheck:{REDACTED_VALUE}"));
        } else if lower.starts_with("bearer ") {
            output.push(REDACTED_VALUE.to_string());
        } else {
            output.push(segment.to_string());
        }
    }
    output.join(" ")
}

/// Return current UNIX timestamp in seconds.
pub fn current_epoch_secs() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

/// Inbound client control frame sent over `/ws/v1/quotes`.
#[derive(Debug, Clone, Deserialize)]
#[serde(tag = "type", rename_all = "snake_case")]
pub enum ClientControlFrame {
    Subscribe {
        tickers: Vec<String>,
        #[serde(default)]
        resume_from_seq: Option<u64>,
    },
    ResumeFromSeq {
        resume_from_seq: u64,
        #[serde(default)]
        tickers: Option<Vec<String>>,
    },
    Heartbeat {
        latest_seq_id: u64,
    },
}

/// Structured HTTP error body returned by gateway endpoints.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ErrorBody {
    pub error: String,
    pub code: u16,
    pub region: String,
}

/// Response payload for `GET /api/v1/healthz`.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct HealthResponse {
    pub status: String,
    pub region: String,
    pub exchange: String,
    pub schema_version: String,
}

/// Response payload for per-region `GET /api/v1/readyz`.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ReadyResponse {
    pub ready: bool,
    pub region: String,
    pub redis_addr: String,
    pub redis_timeout_ms: u64,
    pub degraded: bool,
    pub stale_as_of: Option<String>,
    pub ring_len: usize,
    pub ring_capacity: usize,
    pub latest_seq_id: u64,
    pub shed_count: u64,
}

/// Query parameters supported on `GET /ws/v1/quotes`.
#[derive(Debug, Default, Deserialize)]
pub struct WsQuotesQuery {
    pub tickers: Option<String>,
    #[serde(rename = "ResumeFromSeq")]
    pub resume_from_seq_pascal: Option<u64>,
    pub resume_from_seq: Option<u64>,
}

impl WsQuotesQuery {
    pub fn effective_resume_from_seq(&self) -> Option<u64> {
        self.resume_from_seq_pascal.or(self.resume_from_seq)
    }
}

/// Shared per-region gateway runtime state.
#[derive(Clone)]
pub struct GatewayState {
    pub region: String,
    pub redis_addr: String,
    pub redis_timeout_ms: u64,
    pub app_check_key: VerifyingKey,
    pub ring: Arc<RwLock<SequenceRingBuffer>>,
    pub local_ready: Arc<AtomicBool>,
    pub degraded_stale_as_of: Arc<RwLock<Option<String>>>,
}

impl GatewayState {
    /// Construct isolated per-region gateway state.
    pub fn new(
        region: impl Into<String>,
        redis_addr: impl Into<String>,
        app_check_key: VerifyingKey,
        ring_capacity: usize,
    ) -> Self {
        Self {
            region: region.into(),
            redis_addr: redis_addr.into(),
            redis_timeout_ms: REDIS_TIMEOUT_MS,
            app_check_key,
            ring: Arc::new(RwLock::new(SequenceRingBuffer::new(ring_capacity))),
            local_ready: Arc::new(AtomicBool::new(true)),
            degraded_stale_as_of: Arc::new(RwLock::new(None)),
        }
    }

    /// Toggle local regional readiness without affecting peer regions.
    pub fn set_local_ready(&self, ready: bool) {
        self.local_ready.store(ready, Ordering::SeqCst);
    }

    /// Set or clear regional degraded fallback `stale_as_of` timestamp.
    pub fn set_degraded_stale_as_of(&self, stale_as_of: Option<String>) {
        if let Ok(mut guard) = self.degraded_stale_as_of.write() {
            *guard = stale_as_of;
        }
    }

    /// Read current regional `stale_as_of` fallback marker.
    pub fn current_stale_as_of(&self) -> Option<String> {
        self.degraded_stale_as_of
            .read()
            .ok()
            .and_then(|guard| guard.clone())
    }

    /// Append a `DeltaEnvelope` into this region's bounded sequence ring buffer.
    pub fn publish_envelope(&self, envelope: DeltaEnvelope) -> bool {
        if let Ok(mut guard) = self.ring.write() {
            guard.push(envelope)
        } else {
            false
        }
    }
}

/// Build the Axum HTTP + WebSocket router for a regional `delta-ws-gateway` instance.
pub fn build_router(state: GatewayState) -> Router {
    Router::new()
        .route("/api/v1/healthz", get(healthz_handler))
        .route("/api/v1/readyz", get(readyz_handler))
        .route("/ws/v1/quotes", get(ws_quotes_handler))
        .with_state(state)
}

async fn healthz_handler(State(state): State<GatewayState>) -> impl IntoResponse {
    (
        StatusCode::OK,
        Json(HealthResponse {
            status: "ok".to_string(),
            region: state.region,
            exchange: EXCHANGE_ID.to_string(),
            schema_version: SCHEMA_VERSION.to_string(),
        }),
    )
}

async fn readyz_handler(State(state): State<GatewayState>) -> Response {
    let is_ready = state.local_ready.load(Ordering::SeqCst);
    let stale_as_of = state.current_stale_as_of();
    let (ring_len, ring_capacity, latest_seq_id, shed_count) = match state.ring.read() {
        Ok(guard) => (
            guard.len(),
            guard.capacity(),
            guard.latest_seq(),
            guard.shed_count(),
        ),
        Err(_) => (0, 0, 0, 0),
    };

    if !is_ready {
        return (
            StatusCode::SERVICE_UNAVAILABLE,
            Json(ErrorBody {
                error: "local regional backend not ready".to_string(),
                code: StatusCode::SERVICE_UNAVAILABLE.as_u16(),
                region: state.region,
            }),
        )
            .into_response();
    }

    (
        StatusCode::OK,
        Json(ReadyResponse {
            ready: true,
            region: state.region,
            redis_addr: state.redis_addr,
            redis_timeout_ms: state.redis_timeout_ms,
            degraded: stale_as_of.is_some(),
            stale_as_of,
            ring_len,
            ring_capacity,
            latest_seq_id,
            shed_count,
        }),
    )
        .into_response()
}

async fn ws_quotes_handler(
    State(state): State<GatewayState>,
    headers: HeaderMap,
    Query(query): Query<WsQuotesQuery>,
    ws: Result<WebSocketUpgrade, WebSocketUpgradeRejection>,
) -> Response {
    let scrubbed = scrub_headers(&headers);
    let now = current_epoch_secs();

    if let Err(err) = verify_app_check_header(&headers, &state.app_check_key, now) {
        warn!(
            region = %state.region,
            reason = %err,
            headers = ?scrubbed,
            "rejected websocket upgrade: App Check verification failed"
        );
        return (
            StatusCode::FORBIDDEN,
            Json(ErrorBody {
                error: err.to_string(),
                code: StatusCode::FORBIDDEN.as_u16(),
                region: state.region,
            }),
        )
            .into_response();
    }

    let initial_tickers: Option<HashSet<String>> = if let Some(raw_tickers) = &query.tickers {
        let parsed: Vec<String> = raw_tickers
            .split(',')
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty())
            .collect();
        match validate_tickers(&parsed) {
            Ok(valid) => Some(valid.into_iter().collect()),
            Err(err) => {
                warn!(
                    region = %state.region,
                    reason = %err,
                    "rejected websocket upgrade: ticker subscription invalid"
                );
                return (
                    StatusCode::BAD_REQUEST,
                    Json(ErrorBody {
                        error: err.to_string(),
                        code: StatusCode::BAD_REQUEST.as_u16(),
                        region: state.region,
                    }),
                )
                    .into_response();
            }
        }
    } else {
        None
    };

    let initial_resume_seq = query.effective_resume_from_seq();
    info!(
        region = %state.region,
        resume_from_seq = ?initial_resume_seq,
        headers = ?scrubbed,
        "accepted attested websocket upgrade"
    );

    let ws = match ws {
        Ok(upgrade) => upgrade,
        Err(rejection) => return rejection.into_response(),
    };

    ws.max_frame_size(MAX_FRAME_BYTES)
        .max_message_size(MAX_FRAME_BYTES)
        .on_upgrade(move |socket| {
            handle_ws_session(socket, state, initial_tickers, initial_resume_seq)
        })
}

async fn handle_ws_session(
    mut socket: WebSocket,
    state: GatewayState,
    mut subscribed_tickers: Option<HashSet<String>>,
    initial_resume_seq: Option<u64>,
) {
    if let Some(resume_seq) = initial_resume_seq {
        if send_replay_batch(&mut socket, &state, resume_seq, subscribed_tickers.as_ref())
            .await
            .is_err()
        {
            return;
        }
    }

    while let Some(Ok(msg)) = socket.recv().await {
        match msg {
            Message::Text(text) => {
                if validate_frame_bytes(text.as_bytes()).is_err() {
                    let _ = send_oversize_close(&mut socket).await;
                    return;
                }
                if let Ok(control) = serde_json::from_str::<ClientControlFrame>(&text) {
                    match control {
                        ClientControlFrame::Subscribe {
                            tickers,
                            resume_from_seq,
                        } => match validate_tickers(&tickers) {
                            Ok(valid) => {
                                subscribed_tickers = Some(valid.into_iter().collect());
                                if let Some(seq) = resume_from_seq {
                                    if send_replay_batch(
                                        &mut socket,
                                        &state,
                                        seq,
                                        subscribed_tickers.as_ref(),
                                    )
                                    .await
                                    .is_err()
                                    {
                                        return;
                                    }
                                }
                            }
                            Err(_) => {
                                let _ = socket
                                    .send(Message::Close(Some(CloseFrame {
                                        code: 1008,
                                        reason: Cow::Borrowed(
                                            "ticker subscription exceeds 100 symbols or invalid",
                                        ),
                                    })))
                                    .await;
                                return;
                            }
                        },
                        ClientControlFrame::ResumeFromSeq {
                            resume_from_seq,
                            tickers,
                        } => {
                            if let Some(list) = tickers {
                                match validate_tickers(&list) {
                                    Ok(valid) => {
                                        subscribed_tickers = Some(valid.into_iter().collect());
                                    }
                                    Err(_) => {
                                        let _ = socket
                                            .send(Message::Close(Some(CloseFrame {
                                                code: 1008,
                                                reason: Cow::Borrowed("invalid ticker filter"),
                                            })))
                                            .await;
                                        return;
                                    }
                                }
                            }
                            if send_replay_batch(
                                &mut socket,
                                &state,
                                resume_from_seq,
                                subscribed_tickers.as_ref(),
                            )
                            .await
                            .is_err()
                            {
                                return;
                            }
                        }
                        ClientControlFrame::Heartbeat { .. } => {}
                    }
                }
            }
            Message::Binary(bin) => {
                if validate_frame_bytes(&bin).is_err() {
                    let _ = send_oversize_close(&mut socket).await;
                    return;
                }
            }
            Message::Close(_) => return,
            Message::Ping(payload) => {
                if socket.send(Message::Pong(payload)).await.is_err() {
                    return;
                }
            }
            Message::Pong(_) => {}
        }
    }
}

async fn send_oversize_close(socket: &mut WebSocket) -> Result<(), axum::Error> {
    socket
        .send(Message::Close(Some(CloseFrame {
            code: WS_CLOSE_FRAME_TOO_BIG,
            reason: Cow::Borrowed("frame exceeds 65536 bytes"),
        })))
        .await
}

async fn send_replay_batch(
    socket: &mut WebSocket,
    state: &GatewayState,
    resume_from_seq: u64,
    tickers: Option<&HashSet<String>>,
) -> Result<(), ()> {
    let stale_marker = state.current_stale_as_of();
    let frames = match state.ring.read() {
        Ok(guard) => guard.replay_from(resume_from_seq, tickers),
        Err(_) => Vec::new(),
    };

    for frame in frames {
        let stamped = frame.with_stale_fallback(stale_marker.as_deref());
        match stamped.encode_bounded() {
            Ok(bytes) => {
                let text = String::from_utf8_lossy(&bytes).into_owned();
                if socket.send(Message::Text(text)).await.is_err() {
                    return Err(());
                }
            }
            Err(FrameError::TooLarge { .. }) => {
                let _ = send_oversize_close(socket).await;
                return Err(());
            }
            Err(FrameError::Serialization(_)) => return Err(()),
        }
    }
    Ok(())
}
