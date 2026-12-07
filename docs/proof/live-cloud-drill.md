# Timed Live-Cloud Sandbox Drill & Verification Receipt

- **Execution Status**: **Pending Timed Sandbox Execution** (not executed in `$0.00/mo` offline CI)
- **Budget Guardrail**: `<= $50.00/mo` hard monthly cap (`$10 / $25 / $50` Pub/Sub + email alerts at `20% / 50% / 100%` configured in `infra/gcp/storage_bigquery_finops.tf`)
- **Authentication Mode**: Keyless GitHub Actions OIDC Workload Identity Federation (`.github/workflows/cd-oidc-wif-deploy.yml`) or gated CLI invocation (`ENABLE_WIF_DEPLOY=true`, `ENABLE_LIVE_INFRA=1`, `--confirm-live`)
- **Teardown Scope**: `labels.env=sandbox AND labels.app=exchange-mobile-investor-hub` (production `--env prod` is blocked by `ERR_PROD_DELETION_PROTECTED`)

## Purpose

Offline CI validates HCL syntax, policy rules, Kustomize rendering, compiled binaries, and protocol simulators at `$0.00/mo`. Live GCP control-plane provisioning, HA VPN BGP/BFD convergence, immutable image digest read-back, and billed-resource cleanup require a funded sandbox window. This runbook records the exact timed drill sequence and evidence fields to capture during execution.

## Pre-Flight Guardrails

1. Confirm `ENABLE_WIF_DEPLOY=true`, `GCP_WORKLOAD_IDENTITY_PROVIDER`, `GCP_WIF_SERVICE_ACCOUNT`, `GCP_PROJECT_ID`, and `GCP_BILLING_ACCOUNT_ID` repository variables are populated in GitHub Actions (or export valid ADC credentials, `GCP_PROJECT_ID` / `TF_VAR_project_id`, and `TF_VAR_billing_account_id` for an isolated sandbox GCP project).
2. Populate real MongoDB Atlas and ClickHouse Cloud Private Service Connect (PSC) producer service attachment URIs (`TF_VAR_atlas_psc_service_attachment_primary`, `TF_VAR_atlas_psc_service_attachment_dr`, `TF_VAR_clickhouse_psc_service_attachment_primary`, `TF_VAR_clickhouse_psc_service_attachment_dr`) so `infra/gcp` PSC forwarding rules target live cluster attachments.
3. Confirm `sandbox_monthly_budget_usd = 50` and `environment = "sandbox"` in `infra/gcp/terraform.tfvars`.
4. Record drill window start UTC timestamp before provisioning any billable cloud resources.

## Drill Execution Steps

### Step 1: Provision Sandbox Infrastructure (`terraform apply`)

Trigger `.github/workflows/cd-oidc-wif-deploy.yml` via `workflow_dispatch` with `environment=sandbox` and `action=apply`, or run the gated local script from an authenticated operator shell:

Bash:

```bash
ENABLE_WIF_DEPLOY=true ENABLE_LIVE_INFRA=1 ./scripts/deploy.sh --verb create --env sandbox --plane all --confirm-live --json
```

Windows PowerShell 5.1:

```powershell
$env:ENABLE_WIF_DEPLOY="true"; $env:ENABLE_LIVE_INFRA="1"; .\scripts\deploy.ps1 --verb create --env sandbox --plane all --confirm-live --json
```

Confirm:
- `infra/gcp`, `infra/ecosystem`, and `infra/onprem` apply cleanly with `status = "applied_live"`.
- PSC VIPs resolve strictly within `10.70.240.0/24` (`us-central1`) and `10.71.240.0/24` (`us-east4`) with zero public DB IP allowlists.
- Billing budget `Exchange Mobile Investor Hub Sandbox Cap ($10/$25/$50)` is active.

### Step 2: Immutable Container Digest Second-Deploy Read-Back

Deploy workloads to `gke-mobile-primary` (`us-central1`) and `gke-mobile-dr` (`us-east4`) pinned by immutable `@sha256:...` digests, roll a second idempotent deploy revision, and read back the live running pod image digests:

```bash
kubectl --context=gke-mobile-primary -n exchange-mobile-hub get pods -o jsonpath='{range .items[*]}{.metadata.name}{"\t"}{range .status.containerStatuses[*]}{.imageID}{"\n"}{end}{end}'
kubectl --context=gke-mobile-dr -n exchange-mobile-hub get pods -o jsonpath='{range .items[*]}{.metadata.name}{"\t"}{range .status.containerStatuses[*]}{.imageID}{"\n"}{end}{end}'
```

Single-Line Command:

```bash
kubectl --context=gke-mobile-primary -n exchange-mobile-hub get pods -o jsonpath='{range .items[*]}{.metadata.name}{"\t"}{range .status.containerStatuses[*]}{.imageID}{"\n"}{end}{end}'; kubectl --context=gke-mobile-dr -n exchange-mobile-hub get pods -o jsonpath='{range .items[*]}{.metadata.name}{"\t"}{range .status.containerStatuses[*]}{.imageID}{"\n"}{end}{end}'
```

Confirm:
- Every running pod `imageID` matches the expected `@sha256:<64-hex>` Artifact Registry digest across both primary and second deploys.
- `runAsNonRoot: true` and `readOnlyRootFilesystem: true` pod security admissions pass under GKE Autopilot `restricted` Pod Security Standards.

### Step 3: Fault-Injection Regional Failover (`< 30s` RTO) & `ResumeFromSeq`

1. Verify baseline primary (`us-central1`) and DR (`us-east4`) readiness and GCLB backend health (`hc-mobile-edge-3x5s` configured at `3 x 5s = 15s`):
   ```bash
   gcloud compute backend-services get-health be-mobile-edge-global --global; gcloud compute routers get-status cr-mobile-primary --region=us-central1; gcloud compute routers get-status cr-mobile-dr --region=us-east4
   ```
2. Inject a regional primary outage (scale primary `delta-ws-gateway` / `heatmap-freefloat-bff` replicas to `0` or fail primary `/api/v1/readyz` and disrupt primary VPN tunnel).
3. Measure wall-clock time from fault injection until:
   - BFD `300ms x 3` (`900ms`) shifts FRR active BGP path to `169.254.62.0/30` (`us-east4`).
   - GCLB `hc-mobile-edge-3x5s` routes client traffic to `us-east4` within `< 30s` RTO (`15s` probe + `4s` drain + `3s` promotion + `3s` replay = `25s` target budget).
   - Connected WebSocket test client reconnects with `ResumeFromSeq` and receives contiguous `N+1..N+K` frames with `0` sequence gaps.
4. Inject single-region ClickHouse PSC isolation on primary and verify `us-east4` `/api/v1/readyz` remains `200 OK` (`degraded: false`) while primary serves stale-marked Memorystore Redis snapshots (`stale: true`, `stale_as_of` populated).

### Step 4: Scoped Labeled Teardown & Zero-Orphan Verification

Immediately upon completing Step 3 (and enforced nightly by `.github/workflows/cd-oidc-wif-deploy.yml` `03:00 UTC`), destroy all sandbox resources and verify `leftover_count == 0`:

Bash:

```bash
ENABLE_WIF_DEPLOY=true ENABLE_LIVE_INFRA=1 ./scripts/teardown.sh --verb destroy --env sandbox --plane all --confirm-live --json
```

Windows PowerShell 5.1:

```powershell
$env:ENABLE_WIF_DEPLOY="true"; $env:ENABLE_LIVE_INFRA="1"; .\scripts\teardown.ps1 --verb destroy --env sandbox --plane all --confirm-live --json
```

Confirm:
- `status == "destroyed_live"`, `query_ok == true`, `leftover_count == 0`, `exit_code == 0`.
- `gcloud asset search-all-resources --query="labels.env=sandbox AND labels.app=exchange-mobile-investor-hub"` returns zero active resources.

## Drill Execution Receipt Template

| Field | Target / Criterion | Observed Value |
|---|---|---|
| **Drill Status** | Pending Timed Sandbox Execution | `Pending Timed Sandbox Execution` |
| **Drill Window (Start / End UTC)** | Total elapsed `<= 2h` timed window | `_Pending_` |
| **GCP Sandbox Project ID** | Isolated `env=sandbox` project | `_Pending_` |
| **Terraform Apply Duration & Status** | Exit `0`, all 3 stacks applied | `_Pending_` |
| **Deployed Immutable Digests (Deploy 1 / Deploy 2)** | Identical `@sha256:...` read-back | `_Pending_` |
| **Measured Regional Failover RTO (s)** | `< 30.0s` end-to-end | `_Pending_` |
| **Measured `ResumeFromSeq` Sequence Gaps** | `0` missing or duplicate frames | `_Pending_` |
| **Scoped Teardown `leftover_count`** | `0` (`query_ok: true`) | `_Pending_` |
| **Observed Sandbox Billing Spend (USD)** | `<= $50.00` monthly cap | `_Pending_` |
| **Operator Sign-Off** | Name + UTC timestamp | `_Pending_` |
