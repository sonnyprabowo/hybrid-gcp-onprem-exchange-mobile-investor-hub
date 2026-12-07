data "google_project" "current" {
  project_id = var.project_id
}

# Cloud KMS Keyring & 90-Day Rotating CMEK Key
resource "google_kms_key_ring" "mobile_keyring" {
  name     = "kr-mobile-investor-hub"
  project  = var.project_id
  location = "us"

  depends_on = [google_project_service.required_apis]
}

resource "google_kms_crypto_key" "mobile_cmek" {
  name            = "cmek-mobile-data-key"
  key_ring        = google_kms_key_ring.mobile_keyring.id
  rotation_period = "7776000s"
  purpose         = "ENCRYPT_DECRYPT"
  labels          = local.common_labels

  lifecycle {
    prevent_destroy = true
  }
}

resource "google_kms_crypto_key_iam_member" "gcs_cmek" {
  crypto_key_id = google_kms_crypto_key.mobile_cmek.id
  role          = "roles/cloudkms.cryptoKeyEncrypterDecrypter"
  member        = "serviceAccount:service-${data.google_project.current.number}@gs-project-accounts.iam.gserviceaccount.com"
}

resource "google_kms_crypto_key_iam_member" "bq_cmek" {
  crypto_key_id = google_kms_crypto_key.mobile_cmek.id
  role          = "roles/cloudkms.cryptoKeyEncrypterDecrypter"
  member        = "serviceAccount:bq-${data.google_project.current.number}@bigquery-encryption.iam.gserviceaccount.com"
}

resource "google_kms_crypto_key_iam_member" "pubsub_cmek" {
  crypto_key_id = google_kms_crypto_key.mobile_cmek.id
  role          = "roles/cloudkms.cryptoKeyEncrypterDecrypter"
  member        = "serviceAccount:service-${data.google_project.current.number}@gcp-sa-pubsub.iam.gserviceaccount.com"
}

# GCS Dual-Region Bucket (365-Day EOD Lifecycle + 30-Day Telemetry Lifecycle + CMEK)
resource "google_storage_bucket" "eod_and_telemetry" {
  # checkov:skip=CKV_GCP_62:Access logs are captured via Cloud Audit Logs and Grafana Loki without requiring a secondary recursive logging bucket.
  name                        = "bkt-${var.project_id}-mobile-eod-telemetry"
  project                     = var.project_id
  location                    = "US"
  storage_class               = "STANDARD"
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = var.environment != "prod"
  labels                      = local.common_labels

  custom_placement_config {
    data_locations = [
      upper(var.primary_region),
      upper(var.dr_region),
    ]
  }

  versioning {
    enabled = true
  }

  encryption {
    default_kms_key_name = google_kms_crypto_key.mobile_cmek.id
  }

  lifecycle_rule {
    condition {
      age            = 365
      matches_prefix = ["eod/"]
    }
    action {
      type = "Delete"
    }
  }

  lifecycle_rule {
    condition {
      age            = 30
      matches_prefix = ["telemetry/"]
    }
    action {
      type = "Delete"
    }
  }

  depends_on = [
    google_project_service.required_apis,
    google_kms_crypto_key_iam_member.gcs_cmek,
  ]
}

# BigQuery Dataset & Telemetry Table (Hard 30-Day TTL + CMEK)
resource "google_bigquery_dataset" "mobile_telemetry" {
  dataset_id                      = "mobile_client_telemetry"
  project                         = var.project_id
  location                        = "US"
  description                     = "Pseudonymous mobile latency and App Check telemetry with a 30-day hard TTL."
  default_table_expiration_ms     = 2592000000
  default_partition_expiration_ms = 2592000000
  delete_contents_on_destroy      = var.environment != "prod"
  labels                          = local.common_labels

  default_encryption_configuration {
    kms_key_name = google_kms_crypto_key.mobile_cmek.id
  }

  access {
    role          = "OWNER"
    user_by_email = google_service_account.ci_deployer.email
  }

  access {
    role          = "WRITER"
    user_by_email = google_service_account.gke_workload.email
  }

  depends_on = [
    google_project_service.required_apis,
    google_kms_crypto_key_iam_member.bq_cmek,
  ]
}

resource "google_bigquery_table" "client_latency_events" {
  dataset_id          = google_bigquery_dataset.mobile_telemetry.dataset_id
  table_id            = "client_latency_events"
  project             = var.project_id
  deletion_protection = var.environment == "prod"
  labels              = local.common_labels

  time_partitioning {
    type          = "DAY"
    field         = "event_ts"
    expiration_ms = 2592000000
  }

  encryption_configuration {
    kms_key_name = google_kms_crypto_key.mobile_cmek.id
  }

  schema = jsonencode([
    {
      name = "event_ts"
      type = "TIMESTAMP"
      mode = "REQUIRED"
    },
    {
      name = "region"
      type = "STRING"
      mode = "REQUIRED"
    },
    {
      name = "client_platform"
      type = "STRING"
      mode = "REQUIRED"
    },
    {
      name = "endpoint"
      type = "STRING"
      mode = "REQUIRED"
    },
    {
      name = "latency_ms"
      type = "INT64"
      mode = "REQUIRED"
    },
    {
      name = "app_check_verified"
      type = "BOOL"
      mode = "REQUIRED"
    }
  ])
}

# FinOps Billing Budgets ($10 / $25 / $50 Thresholds Wired to Pub/Sub + Monitoring Channel)
resource "google_pubsub_topic" "finops_budget_alerts" {
  name         = "topic-finops-budget-alerts"
  project      = var.project_id
  kms_key_name = google_kms_crypto_key.mobile_cmek.id
  labels       = local.common_labels

  depends_on = [
    google_project_service.required_apis,
    google_kms_crypto_key_iam_member.pubsub_cmek,
  ]
}

resource "google_monitoring_notification_channel" "finops_email" {
  display_name = "FinOps Budget Email Alerts"
  project      = var.project_id
  type         = "email"

  labels = {
    email_address = var.budget_alert_email
  }

  depends_on = [google_project_service.required_apis]
}

resource "google_billing_budget" "sandbox_cap" {
  billing_account = var.billing_account_id
  display_name    = "Exchange Mobile Investor Hub Sandbox Cap ($10/$25/$50)"

  budget_filter {
    projects = ["projects/${data.google_project.current.number}"]
  }

  amount {
    specified_amount {
      currency_code = "USD"
      units         = tostring(var.sandbox_monthly_budget_usd)
    }
  }

  threshold_rules {
    threshold_percent = 0.20
    spend_basis       = "CURRENT_SPEND"
  }

  threshold_rules {
    threshold_percent = 0.50
    spend_basis       = "CURRENT_SPEND"
  }

  threshold_rules {
    threshold_percent = 1.00
    spend_basis       = "CURRENT_SPEND"
  }

  all_updates_rule {
    pubsub_topic                     = google_pubsub_topic.finops_budget_alerts.id
    monitoring_notification_channels = [google_monitoring_notification_channel.finops_email.id]
    disable_default_iam_recipients   = false
  }

  depends_on = [google_project_service.required_apis]
}
