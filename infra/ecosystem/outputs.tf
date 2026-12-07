output "mongodb_atlas_psc_endpoints" {
  description = "Private Service Connect configuration for GCP-hosted MongoDB Atlas."
  value       = terraform_data.mongodb_atlas_psc_config.output
}

output "clickhouse_psc_endpoints" {
  description = "Private Service Connect configuration for GCP-hosted ClickHouse Cloud."
  value       = terraform_data.clickhouse_psc_config.output
}

output "grafana_lgtm_helm_values" {
  description = "Rendered OSS Grafana LGTM Helm values (Mimir, Loki, Tempo, Grafana, Alloy)."
  value       = terraform_data.grafana_lgtm_helm_release.output
}
