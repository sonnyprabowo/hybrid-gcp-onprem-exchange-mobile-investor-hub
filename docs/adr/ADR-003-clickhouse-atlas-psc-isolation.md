# ADR-003: ClickHouse Cloud and MongoDB Atlas Isolation via GCP Private Service Connect

- **Status**: Accepted
- **Scope**: Ecosystem managed data stores (`infra/ecosystem/clickhouse_psc.tf`, `infra/ecosystem/mongodb_atlas_psc.tf`) and GCP PSC/DNS networking (`infra/gcp/psc_dns.tf`)

## Context

The Investor Hub stores two distinct data classes in managed external services:
1. High-volume time-series market heatmaps and daily free-float concentration buckets in ClickHouse Cloud (`sector_heatmap_1m`, `freefloat_concentration_daily`, `365-day` TTL).
2. Investor-owned watchlists, alert rules, push device tokens (`90-day` TTL with DSAR hard delete), and `24h` push deduplication keys in MongoDB Atlas (`REPLICASET`, `write_concern = majority`).

Exposing either database to `0.0.0.0/0` public IP allowlists or NAT-egress IP lists creates unnecessary attack surface and breaks private-only compliance boundaries.

## Decision

1. **Zero Public IP Allowlists**: Both `infra/ecosystem/clickhouse_psc.tf` (`public_ip_allowlists = []`, `private_access_only = true`) and `infra/ecosystem/mongodb_atlas_psc.tf` (`public_ip_access_lists = []`) prohibit public internet access and enforce TLS 1.3 (`8443`/`9440` for ClickHouse, `27017` for Atlas) plus CMEK encryption at rest.
2. **Dedicated PSC `/24` Subnets & Static Internal VIPs**: Allocate `snet-psc-primary` (`10.70.240.0/24` in `us-central1`) and `snet-psc-dr` (`10.71.240.0/24` in `us-east4`) with static internal IP reservations:
   - MongoDB Atlas PSC VIPs: `10.70.240.10` (primary) and `10.71.240.10` (DR)
   - ClickHouse Cloud PSC VIPs: `10.70.240.20` (primary) and `10.71.240.20` (DR)
3. **Global PSC Access & Split-Horizon Cloud DNS**: Configure forwarding rules with `allow_psc_global_access = true` and `ncc-mobile-hub` (`export_psc = true`), resolved over private Cloud DNS zone `mobile.example.internal.` (`atlas.mobile.example.internal.`, `atlas-dr.mobile.example.internal.`, `clickhouse.mobile.example.internal.`, `clickhouse-dr.mobile.example.internal.`).

```mermaid
flowchart TD
    subgraph gke_workloads ["GKE Autopilot Pods (us-central1 & us-east4)"]
        BFF_PRI["heatmap-freefloat-bff (us-central1)"]
        BFF_DR["heatmap-freefloat-bff (us-east4)"]
        DNS_PRIV["Split-Horizon Cloud DNS (mobile.example.internal.)"]
        BFF_PRI --> |"Lookup atlas / clickhouse"| DNS_PRIV
        BFF_DR --> |"Lookup atlas-dr / clickhouse-dr"| DNS_PRIV
    end

    subgraph psc_subnets ["Dedicated PSC /24 Subnets (allow_psc_global_access=true)"]
        VIP_ATLAS_PRI["10.70.240.10 (psc-fr-atlas-primary)"]
        VIP_CH_PRI["10.70.240.20 (psc-fr-clickhouse-primary)"]
        VIP_ATLAS_DR["10.71.240.10 (psc-fr-atlas-dr)"]
        VIP_CH_DR["10.71.240.20 (psc-fr-clickhouse-dr)"]
        BFF_PRI --> |"Private RFC1918"| VIP_ATLAS_PRI
        BFF_PRI --> |"Private RFC1918"| VIP_CH_PRI
        BFF_DR --> |"Private RFC1918"| VIP_ATLAS_DR
        BFF_DR --> |"Private RFC1918"| VIP_CH_DR
    end

    subgraph managed_stores ["Managed Ecosystem Stores (public_ip_allowlists = [])"]
        ATLAS["MongoDB Atlas REPLICASET (TLS 1.3 · CMEK · :27017)"]
        CH["ClickHouse ReplicatedMergeTree (TLS · :8443 / :9440)"]
        VIP_ATLAS_PRI --> |"PSC Service Attachment"| ATLAS
        VIP_ATLAS_DR --> |"PSC Service Attachment"| ATLAS
        VIP_CH_PRI --> |"PSC Service Attachment"| CH
        VIP_CH_DR --> |"PSC Service Attachment"| CH
    end
```

## Consequences

- **Zero Internet Routing**: All GKE-to-Atlas and GKE-to-ClickHouse traffic stays on Google backbone private PSC endpoints with static internal RFC1918 addresses enforced in Go config and K8s NetworkPolicies.
- **Regional Independence**: Each region maintains its own PSC forwarding rules and static VIPs, preventing cross-region dependency during primary-region isolation or DR promotion.
- **Static Gateability**: Terraform tests can deterministically assert `public_ip_allowlists = []`, `public_ip_access_lists = []`, and absence of `0.0.0.0/0` in CI without live cloud credentials.

## Alternatives Considered

- **VPC Peering**: Transitive routing limitations with NCC spokes and overlapping CIDR risk compared to PSC endpoint attachments.
- **Public Endpoints with IP Allowlists**: Requires managing Cloud NAT static egress IPs and exposes database endpoints on public DNS.
