# Hybrid GCP & On-Premises Exchange Mobile Investor Hub

[![CI](https://github.com/sonnyprabowo/hybrid-gcp-onprem-exchange-mobile-investor-hub/actions/workflows/ci-validate-lint.yml/badge.svg)](https://github.com/sonnyprabowo/hybrid-gcp-onprem-exchange-mobile-investor-hub/actions/workflows/ci-validate-lint.yml) [![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)

Reference architecture and offline verification suite for a dual-region GCP and sovereign on-premises exchange investor hub (`ARCHIPELAGO-EX`), combining gapless WebSocket market-tick delta streaming, private-only analytics over GCP Private Service Connect (PSC), and PII-masked retail free-float aggregation across On-Premises (`10.140.0.0/16`, `ASN 65200`) and Google Cloud (`us-central1` `10.70.0.0/16` & `us-east4` `10.71.0.0/16`, `ASN 65210`).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/architecture-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/architecture-light.svg">
  <img alt="Hybrid GCP and On-Premises Exchange Mobile Investor Hub Architecture" src="docs/assets/architecture-light.svg" width="100%">
</picture>

## Architecture Overview

The platform separates sovereign exchange matching from mobile investor fan-out across three layers:

- **Mobile Edge & Global Ingress**: Expo clients (`iOS`, `Android`, `Web`) authenticate via Firebase App Check (`Ed25519` `X-Firebase-AppCheck`) behind a Global External Application Load Balancer (`EXTERNAL_MANAGED`), Cloud CDN, and Cloud Armor WAF (`3 x 5s = 15s` `/api/v1/readyz` probe for `< 30s` RTO).
- **Dual-Region GKE Autopilot & Private PSC**: Regional `delta-ws-gateway` (Rust `axum`, `64 KB` max frame, `SequenceRingBuffer` + Memorystore Redis `ResumeFromSeq` replay) and `heatmap-freefloat-bff` / `push-alert-dispatcher` (Go + Cloud Pub/Sub + DLQ) read ClickHouse Cloud (`10.70/71.240.20`) and MongoDB Atlas (`10.70/71.240.10`) exclusively over GCP PSC (`public_ip_allowlists = []`).
- **Hybrid Transit & Sovereign On-Premises**: GCP Network Connectivity Center (`ncc-mobile-hub`, `export_psc = true`) and HA VPN (`169.254.61.0/30`, `169.254.62.0/30`, BFD `300ms x 3`) connect dual FRR routers (`0.0.0.0/0` denied), a `24h` Redpanda NVMe ring buffer, and a read-only (`SELECT` only) `registry-mask-bridge`.

## Verification Scope

| Scope | Coverage | Reference |
|---|---|---|
| **Offline Verification Suite** | Python `pytest` suites (`contracts`, `delta-ws`, `k8s`, `lifecycle`, `onprem`, `pii-mask`, `terraform`, `docs/tco`), Go `vet`/`test`, Rust `cargo test`, `terraform fmt`/`validate`, `tflint`, `checkov`, and `kubectl kustomize` | [Offline Verification](docs/proof/offline-verification.md) · [Repo Hygiene](docs/proof/repo-hygiene-check.md) |
| **Hardening & Accessibility** | Runtime boundary audit, mobile accessibility parity, and manual screen-reader/keyboard walkthrough | [Hardening Audit](docs/proof/rea-hardening-audit.md) · [A11y Parity](docs/proof/a11y-and-replica-parity.md) · [Manual Walkthrough](docs/proof/manual-a11y-walkthrough.md) |
| **Timed Cloud Sandbox Drill** | Optional manual `workflow_dispatch` via keyless GitHub Actions OIDC WIF (`.github/workflows/cd-oidc-wif-deploy.yml`) capped at `<= $50.00/mo` with scoped teardown | [Live Cloud Drill](docs/proof/live-cloud-drill.md) |

## Quickstart

Requires Python 3.10+, GNU `make` (Git Bash or WSL on Windows), and optional Go 1.24+, Rust `cargo`, `terraform`, `kubectl`, `tflint`, `checkov`, or Docker.

```bash
make test                                                              # run pytest + Go + Rust offline suites
make verify                                                            # run scripts/verify_local.sh + run_test_suite.py
./scripts/deploy.sh --verb preview --plane all --env offline --json    # offline deployment preview (Bash)
./scripts/teardown.sh --verb destroy --env offline --json              # offline teardown preview/check
```

Windows PowerShell 5.1:

```powershell
.\scripts\verify_local.ps1 --verb create --env offline --json; if ($?) { .\scripts\deploy.ps1 --verb preview --plane all --env offline --json }
```

## Cost & FinOps Guardrails

- **Offline CI & Local Runs**: `$0.00/mo` on GitHub Actions `ubuntu-latest` and local workstations.
- **Timed Sandbox Cap**: `<= $50.00/mo` hard budget (`$10 / $25 / $50` thresholds at `20% / 50% / 100%` in `infra/gcp/storage_bigquery_finops.tf`), gated by `ENABLE_WIF_DEPLOY=true` and `--confirm-live` (`ENABLE_LIVE_INFRA=1`).
- **Scoped Teardown**: `make teardown` or `./scripts/teardown.sh --verb destroy --env sandbox --confirm-live --json` (`.\scripts\teardown.ps1` on Windows) enforces `labels.env=sandbox AND labels.app=exchange-mobile-investor-hub` and fails closed on non-zero leftover resources. See [docs/tco-cost-model.csv](docs/tco-cost-model.csv).

| Plane | Primary Services & Scope | Steady-State Prod (USD/mo) |
|---|---|---:|
| **GCP Compute & Edge** | Dual GKE Autopilot (`us-central1`, `us-east4`), Memorystore Redis HA, Global App LB + Cloud Armor WAF | `$1,390` |
| **GCP Hybrid & Data Gov** | NCC Hub + HA VPN (`~900 GB/mo` sync), 4 PSC VIPs, Split-Horizon DNS, GCS/BQ TTL, KMS CMEK, Pub/Sub | `$480` |
| **Ecosystem Managed Data** | ClickHouse Cloud (`365d` TTL, PSC), MongoDB Atlas (`TLS 1.3`, CMEK, PSC), OSS Grafana LGTM (`30d`) | `$1,440` |
| **Sovereign On-Premises** | Dual FRR BGP+BFD routers (`10.140.0.0/16`), `24h` Redpanda NVMe ring, read-only `registry-mask-bridge` | `$0` |
| **Total Steady-State TCO** | **Dual-region GCP + Private PSC + Sovereign On-Premises** | **`$3,310 / mo`** |

## Known Limits

- **Live Cloud Execution Optionality**: Live GCP project provisioning, HA VPN physical BGP/BFD failover, GKE Autopilot Binary Authorization admission, and live ClickHouse/Atlas PSC peering require `ENABLE_WIF_DEPLOY=true` against a funded GCP billing account and are omitted from `$0` offline CI.
- **Local Toolchain & Container Runtime**: `scripts/run_test_suite.py` reports `docker_runtime = "unavailable"` when no Docker daemon is running and delegates Go/Terraform checks cleanly when optional binaries are absent locally.
- **Simulated On-Premises Companion**: `local-companion/onprem-feed-sim` and `tools/mobile-sim` emulate exchange ticks and client `ResumeFromSeq` reconnects locally without connecting to production exchange hardware.

## Repository Layout

```text
hybrid-gcp-onprem-exchange-mobile-investor-hub/
├── .github/workflows/   # SHA-pinned CI (ci-validate-lint.yml) and WIF-gated CD (cd-oidc-wif-deploy.yml)
├── app/                 # delta-ws-gateway (Rust), heatmap-freefloat-bff & push-alert-dispatcher (Go), registry-mask-bridge (Python)
├── contracts/           # Shared Delta-WS v1 and BFF HTTP/JSON schemas
├── docs/                # Dark/Light SVGs (assets/), ADRs (001..003), Runbooks (RB-01..02), proof/, tco-cost-model.csv
├── infra/               # Terraform stacks: gcp/ (with multi-OS .terraform.lock.hcl), ecosystem/, onprem/
├── k8s/                 # Base Kustomize workloads, NetworkPolicies, and regional overlays (gcp-primary-mobile, gcp-dr-mobile)
├── local-companion/     # Local on-premises market feed simulator
├── scripts/             # Cross-OS CLI twins (.sh + .ps1) and unified test runner (run_test_suite.py)
├── tests/               # Pytest verification suites (contracts, delta-ws, k8s, lifecycle, onprem, pii-mask, terraform, docs/tco)
├── tools/               # Mobile client simulator (mobile-sim/sim.py)
├── Makefile             # fmt, lint, test, verify, plan, deploy, teardown targets
└── LICENSE              # Apache License 2.0
```

## Documentation

- **Verification & Proofs**: [Offline Verification](docs/proof/offline-verification.md) · [Hardening Audit](docs/proof/rea-hardening-audit.md) · [A11y & Parity](docs/proof/a11y-and-replica-parity.md) · [Repo Hygiene](docs/proof/repo-hygiene-check.md) · [Manual A11y Walkthrough](docs/proof/manual-a11y-walkthrough.md) · [Live Cloud Drill](docs/proof/live-cloud-drill.md)
- **Architecture Decisions**: [ADR-001: Hybrid NCC, HA VPN & PSC](docs/adr/ADR-001-hybrid-ncc-havpn-psc.md) · [ADR-002: Polyglot Rust, Go & Expo](docs/adr/ADR-002-polyglot-rust-go-expo.md) · [ADR-003: ClickHouse & Atlas PSC Isolation](docs/adr/ADR-003-clickhouse-atlas-psc-isolation.md)
- **Operations & FinOps**: [RB-01: BGP Failover & DR Promotion](docs/runbooks/RB-01-bgp-failover-and-dr-promotion.md) · [RB-02: Redpanda 24h Replay & PSC Fallback](docs/runbooks/RB-02-redpanda-24h-replay-and-psc-fallback.md) · [TCO Cost Model (CSV)](docs/tco-cost-model.csv) · [LICENSE](LICENSE)
