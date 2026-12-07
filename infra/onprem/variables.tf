variable "onprem_cidr" {
  description = "Sovereign on-premises colocation RFC 1918 supernet."
  type        = string
  default     = "10.140.0.0/16"
}

variable "onprem_asn" {
  description = "BGP Autonomous System Number for on-premises FRR routers."
  type        = number
  default     = 65200
}

variable "gcp_asn" {
  description = "BGP Autonomous System Number for GCP Cloud Routers."
  type        = number
  default     = 65210
}

variable "enable_4_tunnel_full_mesh" {
  description = "When true, renders FRR BGP+BFD neighbor stanzas for all 4 HA VPN tunnels."
  type        = bool
  default     = false
}

variable "redpanda_retention_ms" {
  description = "Redpanda NVMe ring-buffer retention window in milliseconds (24 hours)."
  type        = number
  default     = 86400000
}

variable "redpanda_compression_codec" {
  description = "Compression codec for market-data delta frames."
  type        = string
  default     = "zstd"
}

variable "redpanda_zstd_level" {
  description = "Zstandard compression level for outbound market-data batches."
  type        = number
  default     = 3
}
