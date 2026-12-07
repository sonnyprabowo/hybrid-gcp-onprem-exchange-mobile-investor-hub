locals {
  grafana_lgtm_helm_values = {
    namespace     = var.grafana_namespace
    release_name  = "oss-grafana-lgtm"
    chart_version = "1.0.0"
    components = {
      grafana = {
        enabled                = true
        anonymous_auth_enabled = false
        datasources = [
          { name = "Mimir", type = "prometheus", url = "http://mimir-gateway.observability.svc.cluster.local:8080/prometheus" },
          { name = "Loki", type = "loki", url = "http://loki-gateway.observability.svc.cluster.local:3100" },
          { name = "Tempo", type = "tempo", url = "http://tempo-query-frontend.observability.svc.cluster.local:3200" },
        ]
      }
      mimir = {
        enabled        = true
        retention_days = 30
        scrape_targets = ["delta-ws-gateway", "heatmap-freefloat-bff", "push-alert-dispatcher"]
      }
      loki = {
        enabled        = true
        retention_days = 30
        pii_scrubbing  = true
      }
      tempo = {
        enabled            = true
        otlp_grpc_port     = 4317
        otlp_http_port     = 4318
        block_retention_hr = 720
      }
      alloy = {
        enabled     = true
        daemonset   = true
        otlp_export = true
      }
    }
  }
}

resource "terraform_data" "grafana_lgtm_helm_release" {
  input = local.grafana_lgtm_helm_values
}
