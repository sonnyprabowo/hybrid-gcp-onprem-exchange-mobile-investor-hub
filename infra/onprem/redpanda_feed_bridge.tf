locals {
  redpanda_ring_buffer_config = {
    subnet_cidr      = "10.140.20.0/24"
    storage_class    = "local-nvme"
    retention_ms     = var.redpanda_retention_ms
    compression_type = var.redpanda_compression_codec
    zstd_level       = var.redpanda_zstd_level
    topics = [
      {
        name              = "archipelago.market.ticks.v1"
        partitions        = 12
        replication_level = 3
        retention_ms      = var.redpanda_retention_ms
        cleanup_policy    = "delete"
      },
      {
        name              = "archipelago.freefloat.masked.v1"
        partitions        = 6
        replication_level = 3
        retention_ms      = var.redpanda_retention_ms
        cleanup_policy    = "compact,delete"
      },
    ]
  }

  shareholding_registry_bridge_config = {
    subnet_cidr             = "10.140.10.0/24"
    sql_access_mode         = "READ_ONLY"
    allowed_sql_verbs       = ["SELECT"]
    denied_sql_verbs        = ["INSERT", "UPDATE", "DELETE", "DROP", "ALTER"]
    raw_retail_pii_egress   = false
    output_tier             = "Tier-1-Aggregated-Buckets"
    synthetic_exchange_code = "ARCHIPELAGO-EX"
    synthetic_tickers       = ["ACME", "NOVA", "HELIOS"]
  }
}

resource "terraform_data" "redpanda_feed_bridge" {
  input = {
    redpanda        = local.redpanda_ring_buffer_config
    registry_bridge = local.shareholding_registry_bridge_config
  }
}
