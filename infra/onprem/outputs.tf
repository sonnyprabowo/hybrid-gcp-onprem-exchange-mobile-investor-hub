output "frr_bgp_bfd_config" {
  description = "Rendered FRR BGP+BFD configuration for sovereign on-premises routers."
  value       = terraform_data.frr_bgp_bfd_config.output
}

output "redpanda_feed_bridge_config" {
  description = "Redpanda 24h NVMe ring-buffer and read-only shareholding registry bridge config."
  value       = terraform_data.redpanda_feed_bridge.output
}
