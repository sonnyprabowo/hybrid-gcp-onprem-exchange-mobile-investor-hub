# ADR-002: Polyglot Edge and Runtime (Rust Delta-WS, Go BFF/Push, Expo Client)

- **Status**: Accepted
- **Scope**: Mobile and Web client (`Expo`), WebSocket streaming gateway (`app/delta-ws-gateway`), REST BFF (`app/heatmap-freefloat-bff`), and push alert dispatcher (`app/push-alert-dispatcher`)

## Context

Retail and institutional investors monitoring exchange order-book ticks on cellular networks experience frequent radio handoffs and high-bandwidth costs if full market snapshots are polled repeatedly. At the same time, watchlist CRUD, sector heatmaps, free-float concentration analytics, and push notification fan-out benefit from fast-iterating HTTP/PubSub services with strict PII boundaries and deadline budgets.

## Decision

1. **Rust `delta-ws-gateway` (`/ws/v1/quotes`)**: Built on `axum` and `ed25519-dalek` to enforce strict Firebase App Check verification (`X-Firebase-AppCheck`), bounded `64 KB` (`65,536` bytes, WebSocket close `1009`) frames, `100` tickers per socket (`^[A-Z0-9]{1,8}$`), and a bounded `SequenceRingBuffer` (`DropOldest` shedding) backed by Memorystore Redis (`2,000ms` timeout) for gapless `ResumeFromSeq` replay.
2. **Go `heatmap-freefloat-bff` & `push-alert-dispatcher`**: Built with Go standard library HTTP/TLS, strict `2s`/`5s`/`1s` Redis/Store/Probe deadlines, optimistic concurrency control (`version` field) on watchlists/alert rules, `409` deduplication on push alerts, and Pub/Sub (`topic-push-alerts` + `topic-push-alerts-dlq` with `5` max delivery attempts) to FCM/APNs.
3. **Expo Cross-Platform Client**: Targets iOS, Android, and Web from one codebase with Firebase App Check attestation, delta-frame reconciliation (`ResumeFromSeq`), and WCAG 2.2 AA mobile touch targets.
4. **Python `registry-mask-bridge` (`app/registry-mask-bridge`)**: Runs on-premises with a strict `READ_ONLY` SQL boundary (`SELECT` only; `INSERT`/`UPDATE`/`DELETE`/`DROP`/`ALTER` blocked) to mask raw retail investor PII before publishing aggregated free-float tiers over gRPC/Protobuf.

```mermaid
flowchart TD
    subgraph edge_zone ["Mobile Edge & Global Ingress"]
        EXPO["Expo App (iOS / Android / Web · App Check)"]
        GCLB["Global External App LB + Cloud Armor WAF"]
        EXPO --> |"WSS / HTTPS + X-Firebase-AppCheck"| GCLB
    end

    subgraph gke_zone ["GKE Autopilot Workloads (us-central1 & us-east4)"]
        RUST["Rust delta-ws-gateway (:8080 · 64 KB cap)"]
        GO_BFF["Go heatmap-freefloat-bff (:8081)"]
        GO_PUSH["Go push-alert-dispatcher (Pub/Sub + DLQ)"]
        REDIS["Memorystore Redis 7.0 (Seq Ring & Stale Fallback)"]
        GCLB --> |"WSS /ws/v1/quotes (ResumeFromSeq)"| RUST
        GCLB --> |"HTTPS /api/v1/heatmap & watchlists"| GO_BFF
        RUST --> |"2s Timeout"| REDIS
        GO_BFF --> |"2s Timeout"| REDIS
        GO_BFF --> |"topic-push-alerts"| GO_PUSH
    end

    subgraph onprem_data ["Private Data & On-Premises Feeds"]
        REDPANDA["On-Prem Redpanda 24h Ring"]
        MASK["Python registry-mask-bridge (SELECT Only)"]
        PSC_DB["ClickHouse & MongoDB Atlas (Private PSC)"]
        REDPANDA --> |"Market Tick Deltas"| RUST
        MASK --> |"Tier-1 Masked Free-Float"| GO_BFF
        GO_BFF --> |"PSC TLS 1.3"| PSC_DB
    end
```

## Consequences

- **Bandwidth Reduction**: Compact integer basis-point `DeltaEnvelope` payloads reduce mobile egress by `>= 80%` versus full-snapshot polling while supporting seamless `ResumeFromSeq` replay after tunnel or cellular drops.
- **Zero Sensitive Header Leakage**: Both Rust (`scrub_headers` / `scrub_log_line`) and Go (`slog` scrubbers) redact `Authorization`, `X-Firebase-AppCheck`, JWTs, and push tokens before writing logs.
- **Clean Responsibility Split**: Latency-sensitive WebSocket fan-out uses predictable Rust memory bounds, while I/O-orchestrated BFF/PubSub pipelines stay concise in Go.

## Alternatives Considered

- **Single-Language Monolith (Node.js or Go-only)**: Node.js introduces GC tail jitter on high-fanout WebSocket frames; Go-only could work, but Rust guarantees compile-time ownership over bounded ring buffers and strict `64 KB` frame sizing.
- **Full-Snapshot REST Polling**: Violates mobile bandwidth budgets and increases ClickHouse/Redis read load by an order of magnitude.
