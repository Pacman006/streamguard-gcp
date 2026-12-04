resource "google_pubsub_topic" "raw" {
  name = "partner-events-raw"
  message_storage_policy {
    allowed_persistence_regions = [var.region]
  }
  depends_on = [google_project_service.api]
}

resource "google_pubsub_topic" "dlq" {
  name = "partner-events-dlq"
  message_storage_policy {
    allowed_persistence_regions = [var.region]
  }
  depends_on = [google_project_service.api]
}

resource "google_pubsub_topic_iam_member" "gateway" {
  for_each = {
    raw = google_pubsub_topic.raw.name
    dlq = google_pubsub_topic.dlq.name
  }
  topic  = each.value
  role   = "roles/pubsub.publisher"
  member = google_service_account.runtime["ingest-gateway"].member
}

resource "google_pubsub_topic_iam_member" "forward" {
  topic  = google_pubsub_topic.dlq.name
  role   = "roles/pubsub.publisher"
  member = google_project_service_identity.pubsub.member
}

resource "google_service_account_iam_member" "sign_oidc" {
  service_account_id = google_service_account.push.name
  role               = "roles/iam.serviceAccountTokenCreator"
  member             = google_project_service_identity.pubsub.member
}

resource "google_pubsub_subscription" "raw_push" {
  name                       = "streamguard-raw-push"
  topic                      = google_pubsub_topic.raw.id
  ack_deadline_seconds       = 60
  message_retention_duration = "604800s"
  expiration_policy {
    ttl = ""
  }

  push_config {
    push_endpoint = "${google_cloud_run_v2_service.service["stream-processor"].uri}/process"
    oidc_token {
      service_account_email = google_service_account.push.email
      audience              = google_cloud_run_v2_service.service["stream-processor"].uri
    }
  }
  dead_letter_policy {
    dead_letter_topic     = google_pubsub_topic.dlq.id
    max_delivery_attempts = 5
  }
  depends_on = [
    google_cloud_run_v2_service_iam_member.worker_push,
    google_pubsub_topic_iam_member.forward,
    google_service_account_iam_member.sign_oidc,
  ]
}

resource "google_pubsub_subscription_iam_member" "ack_forwarded" {
  subscription = google_pubsub_subscription.raw_push.name
  role         = "roles/pubsub.subscriber"
  member       = google_project_service_identity.pubsub.member
}

resource "google_pubsub_subscription" "dlq_push" {
  name                       = "streamguard-dlq-push"
  topic                      = google_pubsub_topic.dlq.id
  ack_deadline_seconds       = 60
  message_retention_duration = "604800s"
  expiration_policy {
    ttl = ""
  }

  push_config {
    push_endpoint = "${google_cloud_run_v2_service.service["dlq-remediator"].uri}/quarantine"
    oidc_token {
      service_account_email = google_service_account.push.email
      audience              = google_cloud_run_v2_service.service["dlq-remediator"].uri
    }
  }
  depends_on = [
    google_cloud_run_v2_service_iam_member.worker_push,
    google_service_account_iam_member.sign_oidc,
  ]
}
