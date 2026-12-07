output "ncc_hub_id" {
  description = "Network Connectivity Center hub resource ID."
  value       = google_network_connectivity_hub.mobile_hub.id
}

output "vpc_primary_id" {
  description = "Primary region VPC network ID."
  value       = google_compute_network.vpc_primary.id
}

output "vpc_dr_id" {
  description = "DR region VPC network ID."
  value       = google_compute_network.vpc_dr.id
}

output "psc_vip_addresses" {
  description = "Static internal PSC VIP addresses for MongoDB Atlas and ClickHouse Cloud."
  value = {
    atlas_primary      = google_compute_address.psc_atlas_primary.address
    atlas_dr           = google_compute_address.psc_atlas_dr.address
    clickhouse_primary = google_compute_address.psc_clickhouse_primary.address
    clickhouse_dr      = google_compute_address.psc_clickhouse_dr.address
  }
}

output "gke_cluster_names" {
  description = "Primary and DR GKE Autopilot cluster names."
  value = {
    primary = google_container_cluster.gke_primary.name
    dr      = google_container_cluster.gke_dr.name
  }
}

output "github_wif_provider_name" {
  description = "Workload Identity Provider resource name for GitHub Actions OIDC."
  value       = google_iam_workload_identity_pool_provider.github_provider.name
}

output "ci_deployer_service_account" {
  description = "Keyless CI/CD deployer service account email."
  value       = google_service_account.ci_deployer.email
}

output "telemetry_bucket_name" {
  description = "GCS Dual-Region bucket name for EOD snapshots and 30-day telemetry."
  value       = google_storage_bucket.eod_and_telemetry.name
}

output "bigquery_telemetry_dataset_id" {
  description = "BigQuery telemetry dataset ID with 30-day hard TTL."
  value       = google_bigquery_dataset.mobile_telemetry.dataset_id
}
