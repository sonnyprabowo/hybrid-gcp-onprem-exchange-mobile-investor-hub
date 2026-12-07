# Runbook RB-01: BGP Failover and Dual-Region DR Promotion

- **Objective**: Detect primary-region tunnel or workload failure via BFD (`300ms x 3`) and Global External App LB (`3 x 5s = 15s`) and promote `us-east4` DR within `< 30s` RTO.
- **Scope**: `havpn-mobile-primary` (`us-central1`), `havpn-mobile-dr` (`us-east4`), `be-mobile-edge-global` (`hc-mobile-edge-3x5s`), and on-premises FRR peers (`ASN 65200`).

## Detection & Failover Flow

```mermaid
flowchart TD
    START["Alert: Primary Tunnel Down or /api/v1/readyz 503"] --> BFD_CHK{"BFD 300ms x 3 Expired (900ms)?"}
    BFD_CHK --> |"Yes"| BGP_SHIFT["FRR Withdraws 169.254.61.0/30 · Shifts to 169.254.62.0/30 (Prio 200)"]
    BFD_CHK --> |"No (App/Cluster Fault)"| HC_CHK["GCLB Probe hc-mobile-edge-3x5s (3 x 5s = 15s)"]
    BGP_SHIFT --> HC_CHK
    HC_CHK --> |"3 Consecutive Failures"| DR_PROMO["GCLB Shifts Anycast Traffic to us-east4 (RTO < 30s)"]
    DR_PROMO --> VERIFY["Verify DR /api/v1/readyz & ResumeFromSeq Replay"]
    VERIFY --> RESTORE["After Root Cause Fix: Re-enable Primary Tunnel & Observe Graceful Failback"]
```

## Step 1: Inspect GCLB Health Probes and BGP/BFD Peer State

Multi-line GCP verification commands:

```bash
gcloud compute backend-services get-health be-mobile-edge-global --global
gcloud compute routers get-status cr-mobile-primary --region=us-central1
gcloud compute routers get-status cr-mobile-dr --region=us-east4
```

Single-Line Command:

```bash
gcloud compute backend-services get-health be-mobile-edge-global --global; gcloud compute routers get-status cr-mobile-primary --region=us-central1; gcloud compute routers get-status cr-mobile-dr --region=us-east4
```

Confirm:
- `hc-mobile-edge-3x5s` uses `checkIntervalSec: 5`, `timeoutSec: 5`, `unhealthyThreshold: 3` (`15s` detection window) targeting `/api/v1/readyz` on port `8080`.
- `peer-onprem-primary-0` (`169.254.61.2`, priority `100`) and `peer-onprem-dr-0` (`169.254.62.2`, priority `200`) report BFD `minReceiveInterval: 300`, `minTransmitInterval: 300`, `multiplier: 3`.

## Step 2: Inspect On-Premises FRR Peer & Route Maps via Dynamic SSH Zone Lookup

When inspecting an on-premises edge bastion or GCP jump host VM (`<INSTANCE_NAME>`), resolve the zone dynamically before connecting:

Multi-line command:

```bash
ZONE=$(gcloud compute instances list --filter="name=frr-bastion-vm" --format="value(zone)")
gcloud compute ssh frr-bastion-vm --zone="${ZONE}" --command="sudo vtysh -c 'show bfd peers brief' -c 'show ip bgp summary' -c 'show ip route bgp'"
```

Single-Line Command:

```bash
gcloud compute ssh frr-bastion-vm --zone=$(gcloud compute instances list --filter="name=frr-bastion-vm" --format="value(zone)") --command="sudo vtysh -c 'show bfd peers brief' -c 'show ip bgp summary' -c 'show ip route bgp'"
```

Verify that:
- `RM-GCP-IN` continues blocking `0.0.0.0/0` (`DENY-DEFAULT`) and only accepts `10.70.0.0/16 le 24` and `10.71.0.0/16 le 24`.
- DR routes via `169.254.62.1` (`cr-mobile-dr`) become best path within `< 1s` of primary link loss.

## Step 3: Verify DR Cluster Readiness and Rollback Guard

Check DR GKE Autopilot workloads and `/api/v1/readyz` status:

Multi-line command:

```bash
kubectl --context=gke-mobile-dr -n mobile-hub get pods
kubectl --context=gke-mobile-dr -n mobile-hub exec deploy/delta-ws-gateway -- wget -qO- http://127.0.0.1:8080/api/v1/readyz
```

Single-Line Command:

```bash
kubectl --context=gke-mobile-dr -n mobile-hub get pods; kubectl --context=gke-mobile-dr -n mobile-hub exec deploy/delta-ws-gateway -- wget -qO- http://127.0.0.1:8080/api/v1/readyz
```

- **Promotion Criterion**: `ready: true` in `us-east4` and GCLB healthy count `>= 1` backend NEG in `us-east4` within `30s`.
- **Failback Rule**: Do not manually override `advertised_route_priority = 100` on primary until primary BFD peers remain `Up` for `>= 5` minutes and `healthy_threshold = 2` passes on `/api/v1/readyz`.
