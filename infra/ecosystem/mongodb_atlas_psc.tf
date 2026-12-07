locals {
  mongodb_atlas_psc_spec = {
    cloud_provider          = "GCP"
    cluster_name            = "atlas-mobile-investor-${var.environment}"
    cluster_type            = "REPLICASET"
    write_concern           = "majority"
    tls_min_version         = "TLS1_3"
    port                    = 27017
    continuous_backup       = true
    cmek_encryption_at_rest = true
    public_ip_access_lists  = []
    private_service_connect = {
      enabled = true
      endpoints = [
        {
          region      = var.primary_region
          vpc_cidr    = "10.70.0.0/16"
          psc_subnet  = "10.70.240.0/24"
          private_vip = var.atlas_psc_vip_primary
          dns_name    = "atlas.mobile.example.internal"
        },
        {
          region      = var.dr_region
          vpc_cidr    = "10.71.0.0/16"
          psc_subnet  = "10.71.240.0/24"
          private_vip = var.atlas_psc_vip_dr
          dns_name    = "atlas-dr.mobile.example.internal"
        },
      ]
    }
    collections = {
      watchlists  = { unique_index = ["owner_sub", "name"], occ_version_field = "version" }
      alert_rules = { owner_field = "owner_sub", occ_version_field = "version" }
      push_tokens = { ttl_days = 90, dsar_hard_delete = true }
      push_dedup  = { ttl_hours = 24, conflict_http_status = 409 }
    }
  }
}

resource "terraform_data" "mongodb_atlas_psc_config" {
  input = local.mongodb_atlas_psc_spec
}
