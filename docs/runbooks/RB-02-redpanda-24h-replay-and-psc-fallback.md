# Runbook RB-02: Redpanda 24h Replay, Redis Stale Fallback, and Scoped Sandbox Teardown

- **Objective**: Maintain gapless investor quote delivery during hybrid link interruption via stale-marked Memorystore Redis fallback, drain the `24h` Redpanda `local-nvme` ring buffer in `< 5s` upon reconnect, and execute clean scoped sandbox teardown (`env=sandbox`) with zero orphaned resources.
- **Scope**: `infra/onprem/redpanda_feed_bridge.tf`, `app/delta-ws-gateway`, `infra/gcp/psc_dns.tf`, and `scripts/teardown.{sh,ps1}`.

## Replay, Fallback & Teardown Flow

```mermaid
flowchart TD
    OUTAGE["Hybrid VPN / Feed Interruption Detected"] --> STALE["delta-ws-gateway Marks Redis Fallback stale_as_of"]
    STALE --> BUFFER["On-Prem Redpanda Buffers Ticks in 24h local-nvme zstd Ring"]
    BUFFER --> RECONNECT["BGP + BFD Tunnel Restored"]
    RECONNECT --> DRAIN["Replay archipelago.market.ticks.v1 Backlog (< 5s Target)"]
    DRAIN --> RESUME["Clients Reconnect with ResumeFromSeq & Clear stale_as_of"]
    RESUME --> TEARDOWN["Timed Drill End: Scoped Teardown (labels.env=sandbox)"]
    TEARDOWN --> AUDIT{"Cloud Asset Query leftover_count == 0?"}
    AUDIT --> |"Yes"| DONE["Zero Orphans Confirmed"]
    AUDIT --> |"No"| FAIL_CLOSED["Fail-Closed ERR_LEFTOVER_RESOURCES (Exit 1)"]
```

## Step 1: Verify Stale-Marked Redis Fallback During Feed Isolation

When the upstream on-premises feed stalls, `delta-ws-gateway` continues serving cached sequence frames from Memorystore Redis (`2,000ms` timeout) with `stale_as_of` stamped in `DeltaEnvelope` and `degraded: true` on `/api/v1/readyz`.

Multi-line command:

```bash
kubectl -n mobile-hub exec deploy/delta-ws-gateway -- wget -qO- http://127.0.0.1:8080/api/v1/readyz
```

Single-Line Command:

```bash
kubectl -n mobile-hub exec deploy/delta-ws-gateway -- wget -qO- http://127.0.0.1:8080/api/v1/readyz
```

Verify PSC endpoint reachability for ClickHouse (`10.70.240.20` / `10.71.240.20`) and MongoDB Atlas (`10.70.240.10` / `10.71.240.10`) via private Cloud DNS (`mobile.example.internal.`):

Multi-line command:

```bash
gcloud compute addresses list --filter="name~'vip-psc-'"
gcloud dns record-sets list --zone=zone-mobile-example-internal-private
```

Single-Line Command:

```bash
gcloud compute addresses list --filter="name~'vip-psc-'"; gcloud dns record-sets list --zone=zone-mobile-example-internal-private
```

## Step 2: Drain the 24h Redpanda Ring Buffer (`< 5s` Target)

Upon HA VPN recovery, inspect consumer group lag on `archipelago.market.ticks.v1` (`12` partitions, `86400000ms` retention, `zstd` level `3`) and `archipelago.freefloat.masked.v1` (`6` partitions) from the on-premises Redpanda node (using dynamic zone lookup if hosted on a lab bastion VM):

Multi-line command:

```bash
ZONE=$(gcloud compute instances list --filter="name=onprem-redpanda-vm" --format="value(zone)")
gcloud compute ssh onprem-redpanda-vm --zone="${ZONE}" --command="rpk group describe delta-ws-consumer && rpk topic describe archipelago.market.ticks.v1"
```

Single-Line Command:

```bash
gcloud compute ssh onprem-redpanda-vm --zone=$(gcloud compute instances list --filter="name=onprem-redpanda-vm" --format="value(zone)") --command="rpk group describe delta-ws-consumer && rpk topic describe archipelago.market.ticks.v1"
```

Confirm consumer lag returns to `0` within `5s`, `/api/v1/readyz` reports `degraded: false` and `stale_as_of: null`, and mobile clients receive sequential frames from `ResumeFromSeq + 1`.

## Step 3: Scoped Timed-Drill Teardown (`env=sandbox`, Zero Orphans)

At the end of any live sandbox drill (`<= $50.00/mo` cap), run the scoped teardown script matching `labels.env=sandbox AND labels.app=exchange-mobile-investor-hub`. Production (`--env prod`) is protected by `deletion_protection` and fails closed with `ERR_PROD_DELETION_PROTECTED`.

Linux / macOS Bash:

```bash
ENABLE_WIF_DEPLOY=true ENABLE_LIVE_INFRA=1 ./scripts/teardown.sh --verb destroy --env sandbox --plane all --confirm-live --json
```

Windows PowerShell 5.1:

```powershell
$env:ENABLE_WIF_DEPLOY="true"; $env:ENABLE_LIVE_INFRA="1"; .\scripts\teardown.ps1 --verb destroy --env sandbox --plane all --confirm-live --json
```

Teardown verifies `leftover_count == 0` via `gcloud asset search-all-resources` and exits non-zero (`ERR_LEFTOVER_RESOURCES` or `ERR_RESOURCE_QUERY_FAILED`) if any resource remains or the asset query fails.
