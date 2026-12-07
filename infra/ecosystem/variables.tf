variable "gcp_project_id" {
  description = "Google Cloud project ID hosting the consumer PSC endpoints."
  type        = string
  default     = "prj-mobile-investor-sandbox"
}

variable "primary_region" {
  description = "Primary GCP region for managed database PSC endpoints."
  type        = string
  default     = "us-central1"
}

variable "dr_region" {
  description = "Disaster recovery GCP region for managed database PSC endpoints."
  type        = string
  default     = "us-east4"
}

variable "environment" {
  description = "Target deployment environment (sandbox or prod)."
  type        = string
  default     = "sandbox"

  validation {
    condition     = contains(["sandbox", "prod"], var.environment)
    error_message = "environment must be either 'sandbox' or 'prod'."
  }
}

variable "atlas_psc_vip_primary" {
  description = "Static internal PSC VIP for MongoDB Atlas in the primary VPC."
  type        = string
  default     = "10.70.240.10"
}

variable "atlas_psc_vip_dr" {
  description = "Static internal PSC VIP for MongoDB Atlas in the DR VPC."
  type        = string
  default     = "10.71.240.10"
}

variable "clickhouse_psc_vip_primary" {
  description = "Static internal PSC VIP for ClickHouse Cloud in the primary VPC."
  type        = string
  default     = "10.70.240.20"
}

variable "clickhouse_psc_vip_dr" {
  description = "Static internal PSC VIP for ClickHouse Cloud in the DR VPC."
  type        = string
  default     = "10.71.240.20"
}

variable "grafana_namespace" {
  description = "Kubernetes namespace for the OSS Grafana LGTM telemetry stack."
  type        = string
  default     = "observability"
}
