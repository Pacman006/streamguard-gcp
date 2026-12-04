locals {
  service_environment = {
    ingest-gateway = {
      HMAC_SECRET_ID = google_secret_manager_secret.keys.secret_id
      RAW_TOPIC      = google_pubsub_topic.raw.name
      DLQ_TOPIC      = google_pubsub_topic.dlq.name
    }
    stream-processor = {
      BQ_TABLE     = "${var.project_id}.${google_bigquery_table.orders.dataset_id}.${google_bigquery_table.orders.table_id}"
      GCP_REGION   = var.region
      BQ_MAX_BYTES = "104857600"
    }
    dlq-remediator = {
      QUARANTINE_BUCKET = google_storage_bucket.quarantine.name
    }
  }
}

resource "google_cloud_run_v2_service" "service" {
  for_each            = local.services
  name                = each.key
  location            = var.region
  ingress             = each.key == "ingest-gateway" ? "INGRESS_TRAFFIC_ALL" : "INGRESS_TRAFFIC_INTERNAL_ONLY"
  deletion_protection = false

  template {
    service_account = google_service_account.runtime[each.key].email
    timeout         = "55s"
    scaling {
      min_instance_count = 0
      max_instance_count = var.deployment_tier == "free_tier" ? 3 : 20
    }
    containers {
      image = var.images[each.key]
      resources {
        limits   = { cpu = "1", memory = "512Mi" }
        cpu_idle = true
      }
      dynamic "env" {
        for_each = merge(local.service_environment[each.key], {
          GOOGLE_CLOUD_PROJECT = var.project_id
          SINK_MODE            = "gcp"
        })
        content {
          name  = env.key
          value = env.value
        }
      }
    }
  }
}

resource "google_cloud_run_v2_service_iam_member" "gateway_public" {
  location = var.region
  name     = google_cloud_run_v2_service.service["ingest-gateway"].name
  role     = "roles/run.invoker"
  member   = "allUsers"
}

resource "google_cloud_run_v2_service_iam_member" "worker_push" {
  for_each = toset(["stream-processor", "dlq-remediator"])
  location = var.region
  name     = google_cloud_run_v2_service.service[each.key].name
  role     = "roles/run.invoker"
  member   = google_service_account.push.member
}
