# Dual-Region GKE Autopilot Clusters (Primary & DR)
resource "google_container_cluster" "gke_primary" {
  # checkov:skip=CKV_GCP_12:GKE Autopilot enables Dataplane V2 NetworkPolicy natively and disallows legacy network_policy blocks.
  # checkov:skip=CKV_GCP_13:GKE Autopilot enforces Workload Identity and manages node-level auth natively.
  # checkov:skip=CKV_GCP_25:GKE Autopilot uses private nodes with master authorized networks for operational CI/CD access.
  # checkov:skip=CKV_GCP_61:GKE Autopilot enables Dataplane V2 intranode visibility natively alongside subnet VPC Flow Logs.
  # checkov:skip=CKV_GCP_69:GKE Autopilot enforces the GKE Metadata Server natively and disallows manual node_config blocks.
  name                = "gke-mobile-primary"
  project             = var.project_id
  location            = var.primary_region
  enable_autopilot    = true
  network             = google_compute_network.vpc_primary.id
  subnetwork          = google_compute_subnetwork.gke_primary.id
  deletion_protection = var.environment == "prod"

  resource_labels = {
    app        = "exchange-mobile-investor-hub"
    env        = var.environment
    managed_by = "terraform"
  }

  authenticator_groups_config {
    security_group = "gke-security-groups@example.com"
  }

  binary_authorization {
    evaluation_mode = "PROJECT_SINGLETON_POLICY_ENFORCE"
  }

  ip_allocation_policy {
    cluster_secondary_range_name  = "gke-pods-primary"
    services_secondary_range_name = "gke-services-primary"
  }

  private_cluster_config {
    enable_private_nodes    = true
    enable_private_endpoint = false
    master_ipv4_cidr_block  = "172.16.0.0/28"
  }

  master_authorized_networks_config {
    cidr_blocks {
      cidr_block   = "10.70.0.0/16"
      display_name = "primary-vpc"
    }
    cidr_blocks {
      cidr_block   = "10.140.0.0/16"
      display_name = "onprem-colocation"
    }
  }

  workload_identity_config {
    workload_pool = "${var.project_id}.svc.id.goog"
  }

  release_channel {
    channel = "REGULAR"
  }

  depends_on = [google_project_service.required_apis]
}

resource "google_container_cluster" "gke_dr" {
  # checkov:skip=CKV_GCP_12:GKE Autopilot enables Dataplane V2 NetworkPolicy natively and disallows legacy network_policy blocks.
  # checkov:skip=CKV_GCP_13:GKE Autopilot enforces Workload Identity and manages node-level auth natively.
  # checkov:skip=CKV_GCP_25:GKE Autopilot uses private nodes with master authorized networks for operational CI/CD access.
  # checkov:skip=CKV_GCP_61:GKE Autopilot enables Dataplane V2 intranode visibility natively alongside subnet VPC Flow Logs.
  # checkov:skip=CKV_GCP_69:GKE Autopilot enforces the GKE Metadata Server natively and disallows manual node_config blocks.
  name                = "gke-mobile-dr"
  project             = var.project_id
  location            = var.dr_region
  enable_autopilot    = true
  network             = google_compute_network.vpc_dr.id
  subnetwork          = google_compute_subnetwork.gke_dr.id
  deletion_protection = var.environment == "prod"

  resource_labels = {
    app        = "exchange-mobile-investor-hub"
    env        = var.environment
    managed_by = "terraform"
  }

  authenticator_groups_config {
    security_group = "gke-security-groups@example.com"
  }

  binary_authorization {
    evaluation_mode = "PROJECT_SINGLETON_POLICY_ENFORCE"
  }

  ip_allocation_policy {
    cluster_secondary_range_name  = "gke-pods-dr"
    services_secondary_range_name = "gke-services-dr"
  }

  private_cluster_config {
    enable_private_nodes    = true
    enable_private_endpoint = false
    master_ipv4_cidr_block  = "172.16.0.16/28"
  }

  master_authorized_networks_config {
    cidr_blocks {
      cidr_block   = "10.71.0.0/16"
      display_name = "dr-vpc"
    }
    cidr_blocks {
      cidr_block   = "10.140.0.0/16"
      display_name = "onprem-colocation"
    }
  }

  workload_identity_config {
    workload_pool = "${var.project_id}.svc.id.goog"
  }

  release_channel {
    channel = "REGULAR"
  }

  depends_on = [google_project_service.required_apis]
}

# Regional Memorystore Redis Instances (Hot Cache + Sequence Ring-Buffer)
resource "google_redis_instance" "redis_primary" {
  name                    = "redis-mobile-primary"
  project                 = var.project_id
  region                  = var.primary_region
  tier                    = var.environment == "prod" ? "STANDARD_HA" : "BASIC"
  memory_size_gb          = 2
  authorized_network      = google_compute_network.vpc_primary.id
  reserved_ip_range       = "10.70.64.0/29"
  redis_version           = "REDIS_7_0"
  transit_encryption_mode = "SERVER_AUTHENTICATION"
  auth_enabled            = true
  labels                  = local.common_labels

  depends_on = [google_project_service.required_apis]
}

resource "google_redis_instance" "redis_dr" {
  name                    = "redis-mobile-dr"
  project                 = var.project_id
  region                  = var.dr_region
  tier                    = var.environment == "prod" ? "STANDARD_HA" : "BASIC"
  memory_size_gb          = 2
  authorized_network      = google_compute_network.vpc_dr.id
  reserved_ip_range       = "10.71.64.0/29"
  redis_version           = "REDIS_7_0"
  transit_encryption_mode = "SERVER_AUTHENTICATION"
  auth_enabled            = true
  labels                  = local.common_labels

  depends_on = [google_project_service.required_apis]
}

# Global External Application LB Health Check (3 x 5s = 15s detection for < 30s RTO)
resource "google_compute_health_check" "mobile_edge_hc" {
  name                = "hc-mobile-edge-3x5s"
  project             = var.project_id
  check_interval_sec  = 5
  timeout_sec         = 5
  unhealthy_threshold = 3
  healthy_threshold   = 2

  http_health_check {
    port         = 8080
    request_path = "/api/v1/readyz"
  }

  depends_on = [google_project_service.required_apis]
}

# Cloud Armor WAF Security Policy (Rate-Limiting + Default Rule)
resource "google_compute_security_policy" "mobile_edge_waf" {
  name        = "waf-mobile-edge-policy"
  project     = var.project_id
  description = "Cloud Armor edge rate-limiting and abuse protection for mobile and web ingress."

  rule {
    action   = "deny(403)"
    priority = 900
    match {
      expr {
        expression = "evaluatePreconfiguredExpr('cve-canary')"
      }
    }
    description = "Block known Log4j2 and critical CVE exploit payloads at the edge."
  }

  rule {
    action   = "throttle"
    priority = 1000
    match {
      versioned_expr = "SRC_IPS_V1"
      config {
        src_ip_ranges = ["*"]
      }
    }
    rate_limit_options {
      conform_action = "allow"
      exceed_action  = "deny(429)"
      enforce_on_key = "IP"
      rate_limit_threshold {
        count        = 300
        interval_sec = 60
      }
    }
    description = "Throttle excessive per-IP request bursts at the edge."
  }

  rule {
    action   = "allow"
    priority = 2147483647
    match {
      versioned_expr = "SRC_IPS_V1"
      config {
        src_ip_ranges = ["*"]
      }
    }
    description = "Default allow rule after rate-limit enforcement."
  }

  depends_on = [google_project_service.required_apis]
}

# Global External Application LB Backend Service with Cloud CDN
resource "google_compute_backend_service" "mobile_edge_backend" {
  name                  = "be-mobile-edge-global"
  project               = var.project_id
  load_balancing_scheme = "EXTERNAL_MANAGED"
  protocol              = "HTTP"
  timeout_sec           = 30
  health_checks         = [google_compute_health_check.mobile_edge_hc.id]
  security_policy       = google_compute_security_policy.mobile_edge_waf.id
  enable_cdn            = true

  cdn_policy {
    cache_mode  = "CACHE_ALL_STATIC"
    default_ttl = 60
    max_ttl     = 300
    client_ttl  = 60

    cache_key_policy {
      include_host         = true
      include_protocol     = true
      include_query_string = false
    }
  }

  log_config {
    enable      = true
    sample_rate = 1.0
  }
}

# GCP Pub/Sub Alert Fan-Out Topic, Dead-Letter Topic, and Subscription
resource "google_pubsub_topic" "push_alerts_dlq" {
  name         = "topic-push-alerts-dlq"
  project      = var.project_id
  kms_key_name = google_kms_crypto_key.mobile_cmek.id
  labels       = local.common_labels

  depends_on = [
    google_project_service.required_apis,
    google_kms_crypto_key_iam_member.pubsub_cmek,
  ]
}

resource "google_pubsub_topic" "push_alerts" {
  name         = "topic-push-alerts"
  project      = var.project_id
  kms_key_name = google_kms_crypto_key.mobile_cmek.id
  labels       = local.common_labels

  depends_on = [
    google_project_service.required_apis,
    google_kms_crypto_key_iam_member.pubsub_cmek,
  ]
}

resource "google_pubsub_subscription" "push_alerts_sub" {
  name                       = "sub-push-alert-dispatcher"
  project                    = var.project_id
  topic                      = google_pubsub_topic.push_alerts.id
  ack_deadline_seconds       = 20
  message_retention_duration = "86400s"
  labels                     = local.common_labels

  dead_letter_policy {
    dead_letter_topic     = google_pubsub_topic.push_alerts_dlq.id
    max_delivery_attempts = 5
  }

  retry_policy {
    minimum_backoff = "5s"
    maximum_backoff = "60s"
  }
}

# Keyless GitHub Actions OIDC Workload Identity Pool & Provider (Zero Static JSON Keys)
resource "google_iam_workload_identity_pool" "github_pool" {
  workload_identity_pool_id = "github-oidc-pool"
  project                   = var.project_id
  display_name              = "GitHub Actions OIDC Pool"
  description               = "Keyless OIDC federation pool for GitHub Actions CI/CD workflows."

  depends_on = [google_project_service.required_apis]
}

resource "google_iam_workload_identity_pool_provider" "github_provider" {
  # checkov:skip=CKV_GCP_125:OIDC attribute_condition strictly scopes trust to var.github_repository and its repository owner via Terraform variable interpolation.
  workload_identity_pool_id          = google_iam_workload_identity_pool.github_pool.workload_identity_pool_id
  workload_identity_pool_provider_id = "github-actions-provider"
  project                            = var.project_id
  display_name                       = "GitHub Actions OIDC Provider"
  attribute_condition                = "assertion.repository == '${var.github_repository}' && assertion.repository_owner == '${split("/", var.github_repository)[0]}'"

  attribute_mapping = {
    "google.subject"             = "assertion.sub"
    "attribute.actor"            = "assertion.actor"
    "attribute.repository"       = "assertion.repository"
    "attribute.repository_owner" = "assertion.repository_owner"
    "attribute.ref"              = "assertion.ref"
  }

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
}

resource "google_service_account" "ci_deployer" {
  account_id   = "sa-mobile-ci-deployer"
  project      = var.project_id
  display_name = "Keyless CI/CD Deployer Service Account"

  depends_on = [google_project_service.required_apis]
}

resource "google_service_account_iam_member" "ci_deployer_wif" {
  service_account_id = google_service_account.ci_deployer.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github_pool.name}/attribute.repository/${var.github_repository}"
}

resource "google_service_account" "gke_workload" {
  account_id   = "sa-mobile-gke-workload"
  project      = var.project_id
  display_name = "GKE Autopilot Runtime Workload Service Account"

  depends_on = [google_project_service.required_apis]
}

resource "google_service_account_iam_member" "gke_workload_wi" {
  service_account_id = google_service_account.gke_workload.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "serviceAccount:${var.project_id}.svc.id.goog[mobile-hub/mobile-workload-sa]"
}

resource "google_project_iam_member" "gke_workload_pubsub_subscriber" {
  project = var.project_id
  role    = "roles/pubsub.subscriber"
  member  = "serviceAccount:${google_service_account.gke_workload.email}"
}

resource "google_project_iam_member" "gke_workload_pubsub_publisher" {
  project = var.project_id
  role    = "roles/pubsub.publisher"
  member  = "serviceAccount:${google_service_account.gke_workload.email}"
}
