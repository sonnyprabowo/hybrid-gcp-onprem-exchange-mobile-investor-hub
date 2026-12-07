locals {
  required_services = toset([
    "compute.googleapis.com",
    "container.googleapis.com",
    "networkconnectivity.googleapis.com",
    "redis.googleapis.com",
    "pubsub.googleapis.com",
    "bigquery.googleapis.com",
    "cloudkms.googleapis.com",
    "dns.googleapis.com",
    "billingbudgets.googleapis.com",
    "monitoring.googleapis.com",
    "iam.googleapis.com",
    "iamcredentials.googleapis.com",
    "sts.googleapis.com",
  ])
}

resource "google_project_service" "required_apis" {
  for_each           = local.required_services
  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

resource "google_network_connectivity_hub" "mobile_hub" {
  name        = "ncc-mobile-hub"
  project     = var.project_id
  description = "Network Connectivity Center hub connecting primary and DR mobile VPC spokes."
  export_psc  = true
  labels      = local.common_labels

  depends_on = [google_project_service.required_apis]
}

resource "google_compute_network" "vpc_primary" {
  name                    = "vpc-mobile-primary"
  project                 = var.project_id
  auto_create_subnetworks = false
  routing_mode            = "GLOBAL"

  depends_on = [google_project_service.required_apis]
}

resource "google_compute_network" "vpc_dr" {
  name                    = "vpc-mobile-dr"
  project                 = var.project_id
  auto_create_subnetworks = false
  routing_mode            = "GLOBAL"

  depends_on = [google_project_service.required_apis]
}

resource "google_compute_firewall" "allow_gclb_hc_primary" {
  name          = "fw-allow-gclb-hc-primary"
  project       = var.project_id
  network       = google_compute_network.vpc_primary.id
  direction     = "INGRESS"
  priority      = 1000
  source_ranges = ["35.191.0.0/16", "130.211.0.0/22"]

  allow {
    protocol = "tcp"
    ports    = ["8080"]
  }

  log_config {
    metadata = "INCLUDE_ALL_METADATA"
  }
}

resource "google_compute_firewall" "allow_gclb_hc_dr" {
  name          = "fw-allow-gclb-hc-dr"
  project       = var.project_id
  network       = google_compute_network.vpc_dr.id
  direction     = "INGRESS"
  priority      = 1000
  source_ranges = ["35.191.0.0/16", "130.211.0.0/22"]

  allow {
    protocol = "tcp"
    ports    = ["8080"]
  }

  log_config {
    metadata = "INCLUDE_ALL_METADATA"
  }
}

resource "google_compute_subnetwork" "gke_primary" {
  name                     = "snet-gke-primary"
  project                  = var.project_id
  region                   = var.primary_region
  network                  = google_compute_network.vpc_primary.id
  ip_cidr_range            = "10.70.16.0/20"
  private_ip_google_access = true

  secondary_ip_range {
    range_name    = "gke-pods-primary"
    ip_cidr_range = "10.70.128.0/18"
  }

  secondary_ip_range {
    range_name    = "gke-services-primary"
    ip_cidr_range = "10.70.192.0/20"
  }

  log_config {
    aggregation_interval = "INTERVAL_5_SEC"
    flow_sampling        = 0.5
    metadata             = "INCLUDE_ALL_METADATA"
  }
}

resource "google_compute_subnetwork" "redis_primary" {
  name                     = "snet-redis-primary"
  project                  = var.project_id
  region                   = var.primary_region
  network                  = google_compute_network.vpc_primary.id
  ip_cidr_range            = "10.70.64.0/24"
  private_ip_google_access = true

  log_config {
    aggregation_interval = "INTERVAL_5_SEC"
    flow_sampling        = 0.5
    metadata             = "INCLUDE_ALL_METADATA"
  }
}

resource "google_compute_subnetwork" "gke_dr" {
  name                     = "snet-gke-dr"
  project                  = var.project_id
  region                   = var.dr_region
  network                  = google_compute_network.vpc_dr.id
  ip_cidr_range            = "10.71.16.0/20"
  private_ip_google_access = true

  secondary_ip_range {
    range_name    = "gke-pods-dr"
    ip_cidr_range = "10.71.128.0/18"
  }

  secondary_ip_range {
    range_name    = "gke-services-dr"
    ip_cidr_range = "10.71.192.0/20"
  }

  log_config {
    aggregation_interval = "INTERVAL_5_SEC"
    flow_sampling        = 0.5
    metadata             = "INCLUDE_ALL_METADATA"
  }
}

resource "google_compute_subnetwork" "redis_dr" {
  name                     = "snet-redis-dr"
  project                  = var.project_id
  region                   = var.dr_region
  network                  = google_compute_network.vpc_dr.id
  ip_cidr_range            = "10.71.64.0/24"
  private_ip_google_access = true

  log_config {
    aggregation_interval = "INTERVAL_5_SEC"
    flow_sampling        = 0.5
    metadata             = "INCLUDE_ALL_METADATA"
  }
}

resource "google_network_connectivity_spoke" "spoke_primary" {
  name        = "spoke-vpc-mobile-primary"
  project     = var.project_id
  location    = "global"
  hub         = google_network_connectivity_hub.mobile_hub.id
  description = "Primary region mobile VPC spoke (10.70.0.0/16)."
  labels      = local.common_labels

  linked_vpc_network {
    uri = google_compute_network.vpc_primary.self_link
  }
}

resource "google_network_connectivity_spoke" "spoke_dr" {
  name        = "spoke-vpc-mobile-dr"
  project     = var.project_id
  location    = "global"
  hub         = google_network_connectivity_hub.mobile_hub.id
  description = "DR region mobile VPC spoke (10.71.0.0/16)."
  labels      = local.common_labels

  linked_vpc_network {
    uri = google_compute_network.vpc_dr.self_link
  }
}

resource "google_compute_router" "router_primary" {
  name    = "cr-mobile-primary"
  project = var.project_id
  region  = var.primary_region
  network = google_compute_network.vpc_primary.id

  bgp {
    asn               = var.gcp_asn
    advertise_mode    = "CUSTOM"
    advertised_groups = ["ALL_SUBNETS"]

    advertised_ip_ranges {
      range       = "10.70.240.0/24"
      description = "Primary dedicated PSC subnet"
    }
  }
}

resource "google_compute_router" "router_dr" {
  name    = "cr-mobile-dr"
  project = var.project_id
  region  = var.dr_region
  network = google_compute_network.vpc_dr.id

  bgp {
    asn               = var.gcp_asn
    advertise_mode    = "CUSTOM"
    advertised_groups = ["ALL_SUBNETS"]

    advertised_ip_ranges {
      range       = "10.71.240.0/24"
      description = "DR dedicated PSC subnet"
    }
  }
}

resource "google_compute_ha_vpn_gateway" "havpn_primary" {
  name    = "havpn-mobile-primary"
  project = var.project_id
  region  = var.primary_region
  network = google_compute_network.vpc_primary.id
}

resource "google_compute_ha_vpn_gateway" "havpn_dr" {
  name    = "havpn-mobile-dr"
  project = var.project_id
  region  = var.dr_region
  network = google_compute_network.vpc_dr.id
}

resource "google_compute_external_vpn_gateway" "onprem_frr" {
  name            = "ext-vpn-onprem-frr"
  project         = var.project_id
  redundancy_type = "TWO_IPS_REDUNDANCY"
  description     = "Sovereign on-premises dual FRR BGP+BFD peer gateway."

  interface {
    id         = 0
    ip_address = var.onprem_peer_ip
  }

  interface {
    id         = 1
    ip_address = var.onprem_peer_ip_secondary
  }
}

resource "random_password" "vpn_shared_secret" {
  length  = 32
  special = false
}

# Baseline 2-tunnel active-active HA VPN (Primary 169.254.61.0/30, DR 169.254.62.0/30)
resource "google_compute_vpn_tunnel" "primary_t0" {
  name                            = "vpn-tunnel-primary-0"
  project                         = var.project_id
  region                          = var.primary_region
  vpn_gateway                     = google_compute_ha_vpn_gateway.havpn_primary.id
  peer_external_gateway           = google_compute_external_vpn_gateway.onprem_frr.id
  peer_external_gateway_interface = 0
  shared_secret                   = random_password.vpn_shared_secret.result
  router                          = google_compute_router.router_primary.id
  vpn_gateway_interface           = 0
  ike_version                     = 2
}

resource "google_compute_router_interface" "primary_t0_if" {
  name       = "if-bgp-primary-0"
  project    = var.project_id
  region     = var.primary_region
  router     = google_compute_router.router_primary.name
  ip_range   = "169.254.61.1/30"
  vpn_tunnel = google_compute_vpn_tunnel.primary_t0.name
}

resource "google_compute_router_peer" "primary_t0_peer" {
  name                      = "peer-onprem-primary-0"
  project                   = var.project_id
  region                    = var.primary_region
  router                    = google_compute_router.router_primary.name
  peer_ip_address           = "169.254.61.2"
  peer_asn                  = var.onprem_asn
  advertised_route_priority = 100
  interface                 = google_compute_router_interface.primary_t0_if.name

  bfd {
    min_receive_interval        = 300
    min_transmit_interval       = 300
    multiplier                  = 3
    session_initialization_mode = "ACTIVE"
  }
}

resource "google_compute_vpn_tunnel" "dr_t0" {
  name                            = "vpn-tunnel-dr-0"
  project                         = var.project_id
  region                          = var.dr_region
  vpn_gateway                     = google_compute_ha_vpn_gateway.havpn_dr.id
  peer_external_gateway           = google_compute_external_vpn_gateway.onprem_frr.id
  peer_external_gateway_interface = 1
  shared_secret                   = random_password.vpn_shared_secret.result
  router                          = google_compute_router.router_dr.id
  vpn_gateway_interface           = 0
  ike_version                     = 2
}

resource "google_compute_router_interface" "dr_t0_if" {
  name       = "if-bgp-dr-0"
  project    = var.project_id
  region     = var.dr_region
  router     = google_compute_router.router_dr.name
  ip_range   = "169.254.62.1/30"
  vpn_tunnel = google_compute_vpn_tunnel.dr_t0.name
}

resource "google_compute_router_peer" "dr_t0_peer" {
  name                      = "peer-onprem-dr-0"
  project                   = var.project_id
  region                    = var.dr_region
  router                    = google_compute_router.router_dr.name
  peer_ip_address           = "169.254.62.2"
  peer_asn                  = var.onprem_asn
  advertised_route_priority = 200
  interface                 = google_compute_router_interface.dr_t0_if.name

  bfd {
    min_receive_interval        = 300
    min_transmit_interval       = 300
    multiplier                  = 3
    session_initialization_mode = "ACTIVE"
  }
}

# Optional 4-tunnel full-mesh toggle (Primary 169.254.63.0/30, DR 169.254.64.0/30)
resource "google_compute_vpn_tunnel" "primary_t1_full_mesh" {
  count                           = var.enable_4_tunnel_full_mesh ? 1 : 0
  name                            = "vpn-tunnel-primary-1"
  project                         = var.project_id
  region                          = var.primary_region
  vpn_gateway                     = google_compute_ha_vpn_gateway.havpn_primary.id
  peer_external_gateway           = google_compute_external_vpn_gateway.onprem_frr.id
  peer_external_gateway_interface = 1
  shared_secret                   = random_password.vpn_shared_secret.result
  router                          = google_compute_router.router_primary.id
  vpn_gateway_interface           = 1
  ike_version                     = 2
}

resource "google_compute_router_interface" "primary_t1_if_full_mesh" {
  count      = var.enable_4_tunnel_full_mesh ? 1 : 0
  name       = "if-bgp-primary-1"
  project    = var.project_id
  region     = var.primary_region
  router     = google_compute_router.router_primary.name
  ip_range   = "169.254.63.1/30"
  vpn_tunnel = google_compute_vpn_tunnel.primary_t1_full_mesh[0].name
}

resource "google_compute_router_peer" "primary_t1_peer_full_mesh" {
  count                     = var.enable_4_tunnel_full_mesh ? 1 : 0
  name                      = "peer-onprem-primary-1"
  project                   = var.project_id
  region                    = var.primary_region
  router                    = google_compute_router.router_primary.name
  peer_ip_address           = "169.254.63.2"
  peer_asn                  = var.onprem_asn
  advertised_route_priority = 110
  interface                 = google_compute_router_interface.primary_t1_if_full_mesh[0].name

  bfd {
    min_receive_interval        = 300
    min_transmit_interval       = 300
    multiplier                  = 3
    session_initialization_mode = "ACTIVE"
  }
}

resource "google_compute_vpn_tunnel" "dr_t1_full_mesh" {
  count                           = var.enable_4_tunnel_full_mesh ? 1 : 0
  name                            = "vpn-tunnel-dr-1"
  project                         = var.project_id
  region                          = var.dr_region
  vpn_gateway                     = google_compute_ha_vpn_gateway.havpn_dr.id
  peer_external_gateway           = google_compute_external_vpn_gateway.onprem_frr.id
  peer_external_gateway_interface = 0
  shared_secret                   = random_password.vpn_shared_secret.result
  router                          = google_compute_router.router_dr.id
  vpn_gateway_interface           = 1
  ike_version                     = 2
}

resource "google_compute_router_interface" "dr_t1_if_full_mesh" {
  count      = var.enable_4_tunnel_full_mesh ? 1 : 0
  name       = "if-bgp-dr-1"
  project    = var.project_id
  region     = var.dr_region
  router     = google_compute_router.router_dr.name
  ip_range   = "169.254.64.1/30"
  vpn_tunnel = google_compute_vpn_tunnel.dr_t1_full_mesh[0].name
}

resource "google_compute_router_peer" "dr_t1_peer_full_mesh" {
  count                     = var.enable_4_tunnel_full_mesh ? 1 : 0
  name                      = "peer-onprem-dr-1"
  project                   = var.project_id
  region                    = var.dr_region
  router                    = google_compute_router.router_dr.name
  peer_ip_address           = "169.254.64.2"
  peer_asn                  = var.onprem_asn
  advertised_route_priority = 210
  interface                 = google_compute_router_interface.dr_t1_if_full_mesh[0].name

  bfd {
    min_receive_interval        = 300
    min_transmit_interval       = 300
    multiplier                  = 3
    session_initialization_mode = "ACTIVE"
  }
}
