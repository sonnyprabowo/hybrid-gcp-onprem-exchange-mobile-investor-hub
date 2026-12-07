//! Binary entrypoint for the regional ARCHIPELAGO-EX `delta-ws-gateway`.

use std::env;
use std::net::SocketAddr;

use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use base64::Engine;
use delta_ws_gateway::{build_router, GatewayState, DEFAULT_RING_CAPACITY, REDIS_TIMEOUT_MS};
use ed25519_dalek::{SigningKey, VerifyingKey};
use tokio::net::TcpListener;
use tracing::{info, warn};
use tracing_subscriber::EnvFilter;

fn load_app_check_verifying_key() -> VerifyingKey {
    if let Ok(encoded) = env::var("APP_CHECK_ED25519_PUBKEY_B64") {
        if let Ok(raw) = URL_SAFE_NO_PAD.decode(encoded.trim()) {
            if let Ok(arr) = <[u8; 32]>::try_from(raw.as_slice()) {
                if let Ok(key) = VerifyingKey::from_bytes(&arr) {
                    return key;
                }
            }
        }
        warn!("APP_CHECK_ED25519_PUBKEY_B64 could not be parsed; falling back to ephemeral dev key");
    }

    // Ephemeral deterministic non-production fallback key when no external public key is configured.
    let seed: [u8; 32] = [0x42; 32];
    SigningKey::from_bytes(&seed).verifying_key()
}

#[tokio::main]
async fn main() {
    tracing_subscriber::fmt()
        .with_env_filter(
            EnvFilter::try_from_default_env().unwrap_or_else(|_| EnvFilter::new("info")),
        )
        .json()
        .init();

    let listen_addr = env::var("LISTEN_ADDR").unwrap_or_else(|_| "0.0.0.0:8080".to_string());
    let region = env::var("REGION").unwrap_or_else(|_| "us-central1".to_string());
    let redis_addr = env::var("REDIS_ADDR").unwrap_or_else(|_| "10.70.64.10:6379".to_string());
    let ring_capacity = env::var("RING_CAPACITY")
        .ok()
        .and_then(|v| v.parse::<usize>().ok())
        .unwrap_or(DEFAULT_RING_CAPACITY);
    let redis_timeout_ms = env::var("REDIS_TIMEOUT_MS")
        .ok()
        .and_then(|v| v.parse::<u64>().ok())
        .unwrap_or(REDIS_TIMEOUT_MS);

    let verifying_key = load_app_check_verifying_key();
    let mut state = GatewayState::new(region.clone(), redis_addr.clone(), verifying_key, ring_capacity);
    state.redis_timeout_ms = redis_timeout_ms;

    let app = build_router(state);
    let addr: SocketAddr = listen_addr
        .parse()
        .expect("LISTEN_ADDR must be a valid socket address (for example 0.0.0.0:8080)");

    info!(
        region = %region,
        listen_addr = %addr,
        redis_addr = %redis_addr,
        redis_timeout_ms = redis_timeout_ms,
        ring_capacity = ring_capacity,
        "starting delta-ws-gateway"
    );

    let listener = TcpListener::bind(addr)
        .await
        .expect("failed to bind TCP listener for delta-ws-gateway");
    axum::serve(listener, app)
        .await
        .expect("delta-ws-gateway server exited with error");
}
