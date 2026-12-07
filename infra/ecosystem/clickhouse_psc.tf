locals {
  clickhouse_psc_spec = {
    cloud_provider       = "GCP"
    service_name         = "clickhouse-mobile-investor-${var.environment}"
    engine               = "ReplicatedMergeTree"
    retention_ttl_days   = 365
    tls_ports            = [8443, 9440]
    public_ip_allowlists = []
    private_access_only  = true
    private_service_connect = {
      enabled = true
      endpoints = [
        {
          region      = var.primary_region
          vpc_cidr    = "10.70.0.0/16"
          psc_subnet  = "10.70.240.0/24"
          private_vip = var.clickhouse_psc_vip_primary
          dns_name    = "clickhouse.mobile.example.internal"
        },
        {
          region      = var.dr_region
          vpc_cidr    = "10.71.0.0/16"
          psc_subnet  = "10.71.240.0/24"
          private_vip = var.clickhouse_psc_vip_dr
          dns_name    = "clickhouse-dr.mobile.example.internal"
        },
      ]
    }
    tables = [
      {
        name         = "sector_heatmap_1m"
        engine       = "ReplicatedReplacingMergeTree"
        partition_by = "toYYYYMM(exchange_date)"
        order_by     = "(exchange_date, sector, ticker)"
        ttl          = "exchange_date + INTERVAL 365 DAY"
      },
      {
        name         = "freefloat_concentration_daily"
        engine       = "ReplicatedReplacingMergeTree"
        partition_by = "toYYYYMM(snapshot_date)"
        order_by     = "(snapshot_date, ticker, tier_bucket)"
        ttl          = "snapshot_date + INTERVAL 365 DAY"
      },
    ]
  }
}

resource "terraform_data" "clickhouse_psc_config" {
  input = local.clickhouse_psc_spec
}
