# syntax=docker/dockerfile:1.7

FROM rust:1.83-slim-bookworm AS builder

WORKDIR /src

RUN apt-get update \
    && apt-get install -y --no-install-recommends pkg-config ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY Cargo.toml Cargo.lock ./
COPY src ./src
COPY tests ./tests

ENV RUSTFLAGS="-C relocation-model=pie -C link-arg=-Wl,-z,relro,-z,now"
ENV CFLAGS="-D_FORTIFY_SOURCE=2 -fstack-protector-strong -fPIE"

RUN cargo build --release --bin delta-ws-gateway \
    && strip /src/target/release/delta-ws-gateway

FROM gcr.io/distroless/cc-debian12:nonroot

WORKDIR /app

COPY --from=builder --chown=65532:65532 /src/target/release/delta-ws-gateway /app/delta-ws-gateway

USER 65532:65532

ENV LISTEN_ADDR="0.0.0.0:8080" \
    REGION="us-central1" \
    REDIS_ADDR="10.70.64.10:6379" \
    REDIS_TIMEOUT_MS="2000" \
    RUST_LOG="info"

EXPOSE 8080

ENTRYPOINT ["/app/delta-ws-gateway"]
