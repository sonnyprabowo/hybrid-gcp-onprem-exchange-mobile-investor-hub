# ADR-001: Hybrid GCP NCC Hub, HA VPN (BGP+BFD), and Private Service Connect

- **Status**: Accepted
- **Scope**: Hybrid transit across Sovereign On-Premises (`10.140.0.0/16`, `ASN 65200`) and GCP Dual-Region (`us-central1` `10.70.0.0/16`, `us-east4` `10.71.0.0/16`, `ASN 65210`)

## Context

The Exchange Mobile Investor Hub ingests live market tick deltas and aggregated free-float holdings from a sovereign on-premises matching and registry environment (`10.140.0.0/16`) into dual-region GKE Autopilot clusters on Google Cloud without exposing internal data planes or matching engines to the public internet. Failover between `us-central1` (primary) and `us-east4` (DR) must detect link loss in under 1 second at the routing layer and shift global ingress within 30 seconds.

## Decision

1. **Network Connectivity Center (NCC) Hub & Spokes**: Deploy `ncc-mobile-hub` with `export_psc = true` linking `vpc-mobile-primary` (`10.70.0.0/16`) and `vpc-mobile-dr` (`10.71.0.0/16`) in `GLOBAL` routing mode.
2. **HA VPN with Dynamic BGP & BFD (`300ms x 3`)**: Establish redundant IKEv2 HA VPN gateways (`havpn-mobile-primary` and `havpn-mobile-dr`) peering over APIPA links `169.254.61.0/30` (priority `100`) and `169.254.62.0/30` (priority `200`) to dual on-premises FRR routers (`198.51.100.11`, `198.51.100.12`), with an optional `enable_4_tunnel_full_mesh` toggle adding `169.254.63.0/30` and `169.254.64.0/30`. Active BFD (`300ms` TX/RX, multiplier `3`) detects tunnel failure in `900ms`.
3. **Strict Prefix Filtering**: On-premises FRR route-map `RM-GCP-IN` explicitly denies `0.0.0.0/0` (`DENY-DEFAULT`) and permits only `10.70.0.0/16 le 24` and `10.71.0.0/16 le 24`.
4. **Private Service Connect (PSC) Subnet Advertisement**: Cloud Routers `cr-mobile-primary` and `cr-mobile-dr` advertise dedicated PSC `/24` ranges (`10.70.240.0/24` and `10.71.240.0/24`) with `allow_psc_global_access = true`.

```mermaid
flowchart TD
    subgraph onprem_zone ["Sovereign On-Premises (10.140.0.0/16 · ASN 65200)"]
        FRR1["FRR Router 1 (198.51.100.11)"]
        FRR2["FRR Router 2 (198.51.100.12)"]
        REDP["Redpanda 24h NVMe Ring (10.140.20.0/24)"]
        BRIDGE["Read-Only Registry Bridge (10.140.10.0/24)"]
        REDP --> FRR1
        BRIDGE --> FRR2
    end

    subgraph transit_zone ["HA VPN + BGP + BFD (300ms x 3)"]
        T_PRI["Primary Tunnel 169.254.61.0/30 (Prio 100)"]
        T_DR["DR Tunnel 169.254.62.0/30 (Prio 200)"]
        FRR1 --> |"IKEv2 / BFD 300ms x 3"| T_PRI
        FRR2 --> |"IKEv2 / BFD 300ms x 3"| T_DR
    end

    subgraph gcp_zone ["GCP NCC Hub (ncc-mobile-hub · ASN 65210 · export_psc=true)"]
        CR_PRI["cr-mobile-primary (us-central1 · 10.70.0.0/16)"]
        CR_DR["cr-mobile-dr (us-east4 · 10.71.0.0/16)"]
        PSC_PRI["PSC VIPs 10.70.240.10 / .20"]
        PSC_DR["PSC VIPs 10.71.240.10 / .20"]
        T_PRI --> |"No 0.0.0.0/0"| CR_PRI
        T_DR --> |"No 0.0.0.0/0"| CR_DR
        CR_PRI --> PSC_PRI
        CR_DR --> PSC_DR
    end
```

## Consequences

- **Deterministic Failover**: Sub-second BFD (`900ms`) triggers BGP convergence without waiting for `180s` BGP hold timers, complementing the `3 x 5s = 15s` Global External App LB health probe.
- **Zero Public Exposure**: On-premises networks never accept a default route from cloud routers, and managed databases sit behind private `/24` PSC VIPs.
- **Cost Flexibility**: Baseline 2-tunnel active-active topology satisfies dual-region HA while `enable_4_tunnel_full_mesh = true` scales up to 4 tunnels for full ECMP multipath without Terraform refactoring.

## Alternatives Considered

- **Cloud Interconnect Dedicated**: Lower jitter, but requires physical cross-connect provisioning and higher fixed monthly circuit commitments unsuitable for portable timed sandbox drills.
- **Static VPN Routing**: Simpler initial setup, but cannot perform sub-second dead-peer detection or dynamic active/standby region preference via BGP MED/priority.
