# Offline Verification Summary

This report records the `$0.00/mo` offline verification run across Python, Go, Node/Expo, Terraform/IaC policy gates, and Kustomize manifests for **Hybrid GCP & On-Premises Exchange Mobile Investor Hub**, along with local workstation toolchain boundaries and deferred live-cloud scope.

## Summary by Verification Plane

| Plane / Toolchain | Command / Scope | Observed Result | Status |
|---|---|---|---|
| **Python (`pytest`) End-to-End Offline Suite** | `python -B -X utf8 -m pytest tests/test_e2e_offline.py -v` | `10 / 10` passed (`0` failed, `0` skipped) covering all 9 acceptance scenarios plus the Docker-daemon-off gate | `PASS` |
| **Python (`pytest`) Full Suite** | `python -B -X utf8 -m pytest tests/ --ignore=tests/test_lifecycle_parity.py -v` and `tests/test_lifecycle_parity.py -v` | `100 / 100` core + `15 / 15` lifecycle parity (`115 / 115` total, `0` failed, `0` skipped) | `PASS` |
| **Go (`heatmap-freefloat-bff`)** | WSL Ubuntu (`go1.27.4`): `go vet -mod=readonly ./...` and `go test -count=1 -mod=readonly -v ./...` | `8 / 8` top-level tests (`18` total cases including `10` PSC VIP subtests, `0` failed, `0` skipped); compiled ELF64 PIE binary live HTTP verified | `PASS` |
| **Go (`push-alert-dispatcher`)** | WSL Ubuntu (`go1.27.4`): `go vet -mod=readonly ./...` and `go test -count=1 -mod=readonly -v ./...` | `6 / 6` tests (`0` failed, `0` skipped); compiled ELF64 PIE binary live dedup + `409` conflict verified | `PASS` |
| **Node / Expo (`app/mobile-investor-app`)** | `node scripts/build-web.mjs` and `npm test` (`node --test tests/app.test.mjs`) | `5 / 5` passed (`0` failed, `0` skipped); static `dist/` Web/PWA bundle verified (`aria-live="polite"`, WCAG 2.2 AA contrast, max `50` watchlist bound) | `PASS` |
| **Terraform Format & Validate** | `terraform fmt -check -recursive infra` and `terraform validate` (`infra/gcp`, `infra/ecosystem`, `infra/onprem`) | Exit `0` across all 3 stacks (`Terraform v1.17.0` Windows / `v1.17.2` WSL) with 5-OS `.terraform.lock.hcl` | `PASS` |
| **Terraform Lint & Security Policy** | WSL Ubuntu: `tflint --format compact` (`v0.66.0`) and `checkov -d . --framework terraform --compact --quiet` (`3.4.12`) | `tflint`: `0` issues (exit `0`); `checkov`: `112` passed, `0` failed, `12` skipped (documented GKE Autopilot / audit / OIDC skips) | `PASS` |
| **Kubernetes / Kustomize** | `kubectl kustomize k8s/overlays/gcp-primary-mobile` and `k8s/overlays/gcp-dr-mobile` (`kubectl v1.36.1`, `kustomize v5.8.1`) | Exit `0` on both regional overlays (`11 / 11` manifest assertions passed in `tests/test_k8s_manifests.py`) | `PASS` |
| **Rust (`app/delta-ws-gateway`)** | `scripts/run_test_suite.py` (`cargo test`) | `cargo.status = "toolchain_unavailable"` on local Windows host; `8 / 8` protocol/wire-contract/Ed25519 parity checks passed in `tests/test_delta_ws_protocol.py` | `CI-Deferred` |
| **Container Runtime (`docker`)** | `scripts/run_test_suite.py --json` | `docker_runtime = "unavailable"` reported truthfully (local Docker Desktop daemon stopped); zero fake passes | `Daemon-Off` |

## Acceptance Scenarios Covered (`tests/test_e2e_offline.py`)

1. **Gapless Delta-WS & Heatmap Latency**: `tools/mobile-sim/sim.py` achieves `> 80%` bandwidth savings (`0` gaps) while full-snapshot baseline fails the `> 80%` gate; live `heatmap-freefloat-bff` HTTP `GET /api/v1/heatmaps?limit=50` returns `200 OK` with `p95 < 100 ms`.
2. **Private DR PSC VIP Resolution**: Compiled `heatmap-freefloat-bff` and `push-alert-dispatcher` accept `10.71.240.10` and `10.71.240.20` (`us-east4`) and fail closed (exit code `1`) on public IP addresses or public DNS names.
3. **Idempotent Push Alert Deduplication**: Live `push-alert-dispatcher` dispatches once on first `dedup_key`, returns `200 duplicate_noop` on identical retry, returns `409 Conflict` (`DEDUP_PAYLOAD_CONFLICT`) on payload mismatch, and passes seeded `1`-push delivery verification (`go test`).
4. **Authenticated DSAR Export & Hard-Delete Cascade**: Live `heatmap-freefloat-bff` exports owned watchlists/alerts without secret leakage, cascades deletion via `DELETE /api/v1/me`, and returns `404` on subsequent read while keeping peer tenant data intact and redacting structured logs.
5. **Tightened Regional Failover & `ResumeFromSeq`**: `infra/gcp/gke_redis_edge.tf` enforces `3 x 5s = 15s` `/api/v1/readyz` probes (`15s + 4s + 3s + 3s = 25s <= 30s` RTO) alongside `300ms x 3` (`900ms`) BFD, whereas a `3 x 10s = 30s` probe window breaches `< 30s` RTO (`40s`); `sim.py` confirms `0`-gap `ResumeFromSeq` replay.
6. **`24h` Dual-Tunnel WAN Brownout Buffer & Fast Drain**: `local-companion/onprem-feed-sim/concentrator.py` buffers a simulated `86400s` (`24h`) dual-tunnel disconnect with `0` dropped frames, `0` premature evictions, and `< 5s` monotonic drain; short retention (`< 24h`) triggers tick drops and fails the monotonic gate.
7. **Degraded Redis Fallback, Health Isolation & Accessible Stale Banner**: Single-region ClickHouse PSC stalls keep `us-east4` DR `200 OK` (`degraded: false`) while `us-central1` serves stale-marked Redis snapshots (`stale: true`, `stale_as_of`), and `app/mobile-investor-app/dist/index.html` + `app.bundle.js` activate an `aria-live="polite"` stale banner.
8. **Adversarial Security Bounds & Zero Wildcard DB Allowlists**: Unattested requests fail closed with `403`, unauthenticated requests fail with `401`, `limit=101` returns `400`, `> 64 KB` WebSocket frames trigger close code `1009`, `> 100` tickers are rejected, ClickHouse/Atlas TF configs have `public_ip_allowlists = []` / `public_ip_access_lists = []`, and FRR denies `0.0.0.0/0`.
9. **Sovereign Shareholding Registry PII Masking & Read-Only SQL**: `app/registry-mask-bridge/masker.py` aggregates tier buckets with `0` PII keys or raw tokens in payloads/logs and fails closed (`sqlite3.OperationalError`) on `INSERT`, `UPDATE`, and `DELETE`.
10. **Truthful Docker Gate**: `scripts/run_test_suite.py` reports `docker_runtime = "unavailable"` both when Docker CLI is absent from `PATH` and when `docker info` fails, without fabricating container test results.

## Toolchain Boundaries & Unexecuted Live Checks

- **Rust Native Compilation (`rustc` / `cargo`) & Docker Image Builds**: `rustc` and `cargo` are not installed on the Windows host, and the local Docker daemon is inactive. Native `cargo test` execution inside `app/delta-ws-gateway/` and Linux container builds execute in GitHub Actions `ubuntu-latest` CI (`.github/workflows/ci-validate-lint.yml`).
- **Live Cloud Provisioning, Failover & Teardown**: Live GCP `terraform apply`, HA VPN physical BGP/BFD failover, immutable container digest second-deploy read-back, live ClickHouse/Atlas PSC peering, and `<= $50.00/mo` sandbox teardown drills have **not** been executed in this `$0.00/mo` offline run. See [docs/proof/live-cloud-drill.md](live-cloud-drill.md).
- **Manual Assistive-Technology Walkthrough**: Keyboard-only navigation and live screen-reader verification (`NVDA`, `VoiceOver`, `TalkBack`) have **not** been executed in automated offline CI. See [docs/proof/manual-a11y-walkthrough.md](manual-a11y-walkthrough.md).
