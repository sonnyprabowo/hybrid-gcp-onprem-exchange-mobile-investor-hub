locals {
  baseline_neighbors = [
    {
      name             = "gcp-primary-t0"
      local_apipa_cidr = "169.254.61.2/30"
      peer_ip          = "169.254.61.1"
      remote_as        = var.gcp_asn
      bfd_profile      = "gcp-havpn-300x3"
    },
    {
      name             = "gcp-dr-t0"
      local_apipa_cidr = "169.254.62.2/30"
      peer_ip          = "169.254.62.1"
      remote_as        = var.gcp_asn
      bfd_profile      = "gcp-havpn-300x3"
    },
  ]

  full_mesh_extra_neighbors = var.enable_4_tunnel_full_mesh ? [
    {
      name             = "gcp-primary-t1"
      local_apipa_cidr = "169.254.63.2/30"
      peer_ip          = "169.254.63.1"
      remote_as        = var.gcp_asn
      bfd_profile      = "gcp-havpn-300x3"
    },
    {
      name             = "gcp-dr-t1"
      local_apipa_cidr = "169.254.64.2/30"
      peer_ip          = "169.254.64.1"
      remote_as        = var.gcp_asn
      bfd_profile      = "gcp-havpn-300x3"
    },
  ] : []

  frr_neighbors = concat(local.baseline_neighbors, local.full_mesh_extra_neighbors)

  frr_bfd_bgp_template = <<-EOT
    frr defaults traditional
    hostname frr-onprem-edge
    log syslog informational
    !
    ip prefix-list DENY-DEFAULT seq 5 deny 0.0.0.0/0
    ip prefix-list ALLOW-GCP-SPOKES seq 10 permit 10.70.0.0/16 le 24
    ip prefix-list ALLOW-GCP-SPOKES seq 20 permit 10.71.0.0/16 le 24
    ip prefix-list ADVERTISE-ONPREM seq 10 permit ${var.onprem_cidr}
    !
    route-map RM-GCP-IN deny 5
     match ip address prefix-list DENY-DEFAULT
    route-map RM-GCP-IN permit 10
     match ip address prefix-list ALLOW-GCP-SPOKES
    !
    route-map RM-GCP-OUT permit 10
     match ip address prefix-list ADVERTISE-ONPREM
    !
    bfd
     profile gcp-havpn-300x3
      receive-interval 300
      transmit-interval 300
      detect-multiplier 3
     exit
    exit
    !
    router bgp ${var.onprem_asn}
     bgp router-id 10.140.1.1
     no bgp ebgp-requires-policy
     bgp bestpath as-path multipath-relax
     maximum-paths 4
     %{for n in local.frr_neighbors}
     neighbor ${n.peer_ip} remote-as ${n.remote_as}
     neighbor ${n.peer_ip} description ${n.name}
     neighbor ${n.peer_ip} bfd profile ${n.bfd_profile}
     %{endfor}
     address-family ipv4 unicast
      network ${var.onprem_cidr}
      %{for n in local.frr_neighbors}
      neighbor ${n.peer_ip} route-map RM-GCP-IN in
      neighbor ${n.peer_ip} route-map RM-GCP-OUT out
      %{endfor}
     exit-address-family
    exit
  EOT
}

resource "terraform_data" "frr_bgp_bfd_config" {
  input = {
    onprem_cidr       = var.onprem_cidr
    onprem_asn        = var.onprem_asn
    gcp_asn           = var.gcp_asn
    ecmp_max_paths    = 4
    deny_default_cidr = "0.0.0.0/0"
    bfd_timers = {
      min_receive_ms  = 300
      min_transmit_ms = 300
      multiplier      = 3
    }
    neighbors    = local.frr_neighbors
    rendered_frr = local.frr_bfd_bgp_template
  }
}
