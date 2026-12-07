variable "project_id" {
  description = "Google Cloud project ID for the Exchange Mobile Investor Hub."
  type        = string
}

variable "billing_account_id" {
  description = "Google Cloud billing account ID used for FinOps budget caps."
  type        = string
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

variable "primary_region" {
  description = "Primary Google Cloud region."
  type        = string
  default     = "us-central1"
}

variable "dr_region" {
  description = "Disaster recovery Google Cloud region."
  type        = string
  default     = "us-east4"
}

variable "enable_4_tunnel_full_mesh" {
  description = "When true, allocates two additional HA VPN tunnels (169.254.63.0/30 and 169.254.64.0/30) for per-gateway 4-tunnel full-mesh redundancy."
  type        = bool
  default     = false
}

variable "onprem_peer_ip" {
  description = "Primary on-premises FRR router public peer IP (RFC 5737 documentation default)."
  type        = string
  default     = "198.51.100.11"
}

variable "onprem_peer_ip_secondary" {
  description = "Secondary on-premises FRR router public peer IP for redundant HA VPN peering."
  type        = string
  default     = "198.51.100.12"
}

variable "onprem_asn" {
  description = "BGP Autonomous System Number for sovereign on-premises colocation routers."
  type        = number
  default     = 65200
}

variable "gcp_asn" {
  description = "BGP Autonomous System Number for GCP Cloud Routers."
  type        = number
  default     = 65210
}

variable "common_labels" {
  description = "Standard resource labels applied across GCP resources for ownership and teardown scoping."
  type        = map(string)
  default = {
    app        = "exchange-mobile-investor-hub"
    env        = "sandbox"
    managed_by = "terraform"
  }
}

variable "github_repository" {
  description = "GitHub repository (owner/repo) authorized for keyless OIDC Workload Identity Federation."
  type        = string
  default     = "example-org/hybrid-gcp-onprem-exchange-mobile-investor-hub"
}

variable "atlas_psc_service_attachment_primary" {
  description = "MongoDB Atlas GCP Private Service Connect service attachment URI in the primary region."
  type        = string
  default     = "projects/atlas-psc-producer/regions/us-central1/serviceAttachments/atlas-primary"
}

variable "atlas_psc_service_attachment_dr" {
  description = "MongoDB Atlas GCP Private Service Connect service attachment URI in the DR region."
  type        = string
  default     = "projects/atlas-psc-producer/regions/us-east4/serviceAttachments/atlas-dr"
}

variable "clickhouse_psc_service_attachment_primary" {
  description = "ClickHouse Cloud GCP Private Service Connect service attachment URI in the primary region."
  type        = string
  default     = "projects/clickhouse-psc-producer/regions/us-central1/serviceAttachments/ch-primary"
}

variable "clickhouse_psc_service_attachment_dr" {
  description = "ClickHouse Cloud GCP Private Service Connect service attachment URI in the DR region."
  type        = string
  default     = "projects/clickhouse-psc-producer/regions/us-east4/serviceAttachments/ch-dr"
}

variable "budget_alert_email" {
  description = "Notification email address for FinOps budget threshold alerts."
  type        = string
  default     = "finops-alerts@example.com"
}

variable "sandbox_monthly_budget_usd" {
  description = "Monthly USD hard cap for sandbox billing budget alerts ($10 / $25 / $50 thresholds at 20%, 50%, 100%)."
  type        = number
  default     = 50
}

locals {
  common_labels = merge(
    var.common_labels,
    {
      app = "exchange-mobile-investor-hub"
      env = var.environment
    }
  )
}
