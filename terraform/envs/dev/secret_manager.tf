resource "google_secret_manager_secret" "keys" {
  secret_id = "streamguard-partner-hmac-keys"
  replication {
    user_managed {
      replicas {
        location = var.region
      }
    }
  }
  depends_on = [google_project_service.api]
}

resource "google_secret_manager_secret_iam_member" "gateway" {
  secret_id = google_secret_manager_secret.keys.id
  role      = "roles/secretmanager.secretAccessor"
  member    = google_service_account.runtime["ingest-gateway"].member
}
