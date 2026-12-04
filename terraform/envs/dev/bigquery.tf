resource "google_bigquery_dataset" "analytics" {
  dataset_id = "streamguard_analytics"
  location   = var.region
  depends_on = [google_project_service.api]
}

resource "google_bigquery_table" "orders" {
  dataset_id = google_bigquery_dataset.analytics.dataset_id
  table_id   = "orders_realtime"
  clustering = ["partner_id"]

  time_partitioning {
    type  = "DAY"
    field = "event_timestamp"
  }

  schema = jsonencode([
    { name = "event_id", type = "STRING", mode = "REQUIRED" },
    { name = "partner_id", type = "STRING", mode = "REQUIRED" },
    { name = "order_id", type = "STRING", mode = "REQUIRED" },
    { name = "amount_cents", type = "INTEGER", mode = "REQUIRED" },
    { name = "currency", type = "STRING", mode = "REQUIRED" },
    { name = "event_timestamp", type = "TIMESTAMP", mode = "REQUIRED" },
  ])
}

resource "google_bigquery_table_iam_member" "processor" {
  project    = var.project_id
  dataset_id = google_bigquery_table.orders.dataset_id
  table_id   = google_bigquery_table.orders.table_id
  role       = "roles/bigquery.dataEditor"
  member     = google_service_account.runtime["stream-processor"].member
}

resource "google_project_iam_member" "processor_jobs" {
  project = var.project_id
  role    = "roles/bigquery.jobUser"
  member  = google_service_account.runtime["stream-processor"].member
}
