output "ingest_url" {
  value = "${google_cloud_run_v2_service.service["ingest-gateway"].uri}/ingest"
}

output "quarantine_bucket" {
  value = google_storage_bucket.quarantine.name
}

output "analytics_table" {
  value = "${var.project_id}.${google_bigquery_table.orders.dataset_id}.${google_bigquery_table.orders.table_id}"
}

output "hmac_secret_id" {
  value = google_secret_manager_secret.keys.secret_id
}
