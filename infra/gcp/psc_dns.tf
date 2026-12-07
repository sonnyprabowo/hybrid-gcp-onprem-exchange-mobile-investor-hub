# Dedicated Private Service Connect (PSC) /24 Subnets
resource "google_compute_subnetwork" "psc_primary" {
  name                     = "snet-psc-primary"
  project                  = var.project_id
  region                   = var.primary_region
  network                  = google_compute_network.vpc_primary.id
  ip_cidr_range            = "10.70.240.0/24"
  private_ip_google_access = true

  log_config {
    aggregation_interval = "INTERVAL_5_SEC"
    flow_sampling        = 0.5
    metadata             = "INCLUDE_ALL_METADATA"
  }
}

resource "google_compute_subnetwork" "psc_dr" {
  name                     = "snet-psc-dr"
  project                  = var.project_id
  region                   = var.dr_region
  network                  = google_compute_network.vpc_dr.id
  ip_cidr_range            = "10.71.240.0/24"
  private_ip_google_access = true

  log_config {
    aggregation_interval = "INTERVAL_5_SEC"
    flow_sampling        = 0.5
    metadata             = "INCLUDE_ALL_METADATA"
  }
}

# Static Internal PSC VIP Addresses (Atlas .10, ClickHouse .20)
resource "google_compute_address" "psc_atlas_primary" {
  name         = "vip-psc-atlas-primary"
  project      = var.project_id
  region       = var.primary_region
  subnetwork   = google_compute_subnetwork.psc_primary.id
  address_type = "INTERNAL"
  address      = "10.70.240.10"
}

resource "google_compute_address" "psc_atlas_dr" {
  name         = "vip-psc-atlas-dr"
  project      = var.project_id
  region       = var.dr_region
  subnetwork   = google_compute_subnetwork.psc_dr.id
  address_type = "INTERNAL"
  address      = "10.71.240.10"
}

resource "google_compute_address" "psc_clickhouse_primary" {
  name         = "vip-psc-clickhouse-primary"
  project      = var.project_id
  region       = var.primary_region
  subnetwork   = google_compute_subnetwork.psc_primary.id
  address_type = "INTERNAL"
  address      = "10.70.240.20"
}

resource "google_compute_address" "psc_clickhouse_dr" {
  name         = "vip-psc-clickhouse-dr"
  project      = var.project_id
  region       = var.dr_region
  subnetwork   = google_compute_subnetwork.psc_dr.id
  address_type = "INTERNAL"
  address      = "10.71.240.20"
}

# Private Service Connect Forwarding Rules (Primary Global Access + Dedicated Per-VPC DR)
resource "google_compute_forwarding_rule" "psc_atlas_primary" {
  name                    = "psc-fr-atlas-primary"
  project                 = var.project_id
  region                  = var.primary_region
  network                 = google_compute_network.vpc_primary.id
  ip_address              = google_compute_address.psc_atlas_primary.id
  target                  = var.atlas_psc_service_attachment_primary
  load_balancing_scheme   = ""
  allow_psc_global_access = true
  labels                  = local.common_labels
}

resource "google_compute_forwarding_rule" "psc_atlas_dr" {
  name                    = "psc-fr-atlas-dr"
  project                 = var.project_id
  region                  = var.dr_region
  network                 = google_compute_network.vpc_dr.id
  ip_address              = google_compute_address.psc_atlas_dr.id
  target                  = var.atlas_psc_service_attachment_dr
  load_balancing_scheme   = ""
  allow_psc_global_access = true
  labels                  = local.common_labels
}

resource "google_compute_forwarding_rule" "psc_clickhouse_primary" {
  name                    = "psc-fr-clickhouse-primary"
  project                 = var.project_id
  region                  = var.primary_region
  network                 = google_compute_network.vpc_primary.id
  ip_address              = google_compute_address.psc_clickhouse_primary.id
  target                  = var.clickhouse_psc_service_attachment_primary
  load_balancing_scheme   = ""
  allow_psc_global_access = true
  labels                  = local.common_labels
}

resource "google_compute_forwarding_rule" "psc_clickhouse_dr" {
  name                    = "psc-fr-clickhouse-dr"
  project                 = var.project_id
  region                  = var.dr_region
  network                 = google_compute_network.vpc_dr.id
  ip_address              = google_compute_address.psc_clickhouse_dr.id
  target                  = var.clickhouse_psc_service_attachment_dr
  load_balancing_scheme   = ""
  allow_psc_global_access = true
  labels                  = local.common_labels
}

# Split-Horizon Cloud DNS Managed Zones (Public & Private)
resource "google_dns_managed_zone" "public_mobile" {
  name        = "zone-mobile-example-com-public"
  project     = var.project_id
  dns_name    = "mobile.example.com."
  description = "Public DNS zone for investor mobile and web edge endpoints."
  visibility  = "public"
  labels      = local.common_labels

  dnssec_config {
    state = "on"
  }

  depends_on = [google_project_service.required_apis]
}

resource "google_dns_managed_zone" "private_mobile" {
  name        = "zone-mobile-example-internal-private"
  project     = var.project_id
  dns_name    = "mobile.example.internal."
  description = "Private split-horizon DNS zone for internal PSC and service endpoints."
  visibility  = "private"
  labels      = local.common_labels

  private_visibility_config {
    networks {
      network_url = google_compute_network.vpc_primary.id
    }
    networks {
      network_url = google_compute_network.vpc_dr.id
    }
  }

  depends_on = [google_project_service.required_apis]
}

resource "google_dns_record_set" "atlas_primary_a" {
  name         = "atlas.mobile.example.internal."
  project      = var.project_id
  managed_zone = google_dns_managed_zone.private_mobile.name
  type         = "A"
  ttl          = 60
  rrdatas      = [google_compute_address.psc_atlas_primary.address]
}

resource "google_dns_record_set" "atlas_dr_a" {
  name         = "atlas-dr.mobile.example.internal."
  project      = var.project_id
  managed_zone = google_dns_managed_zone.private_mobile.name
  type         = "A"
  ttl          = 60
  rrdatas      = [google_compute_address.psc_atlas_dr.address]
}

resource "google_dns_record_set" "clickhouse_primary_a" {
  name         = "clickhouse.mobile.example.internal."
  project      = var.project_id
  managed_zone = google_dns_managed_zone.private_mobile.name
  type         = "A"
  ttl          = 60
  rrdatas      = [google_compute_address.psc_clickhouse_primary.address]
}

resource "google_dns_record_set" "clickhouse_dr_a" {
  name         = "clickhouse-dr.mobile.example.internal."
  project      = var.project_id
  managed_zone = google_dns_managed_zone.private_mobile.name
  type         = "A"
  ttl          = 60
  rrdatas      = [google_compute_address.psc_clickhouse_dr.address]
}
