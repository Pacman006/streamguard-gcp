terraform {
  required_version = ">= 1.7, < 2.0"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 7.0"
    }
    google-beta = {
      source  = "hashicorp/google-beta"
      version = "~> 7.0"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

provider "google-beta" {
  project = var.project_id
  region  = var.region
}

locals {
  services = {
    ingest-gateway   = "sa-ingest-gateway"
    stream-processor = "sa-stream-processor"
    dlq-remediator   = "sa-dlq-remediator"
  }
  apis = toset([
    "artifactregistry.googleapis.com",
    "bigquery.googleapis.com",
    "iam.googleapis.com",
    "iamcredentials.googleapis.com",
    "pubsub.googleapis.com",
    "run.googleapis.com",
    "secretmanager.googleapis.com",
    "storage.googleapis.com",
  ])
}

resource "google_project_service" "api" {
  for_each           = local.apis
  service            = each.key
  disable_on_destroy = false
}

resource "google_service_account" "runtime" {
  for_each     = local.services
  account_id   = each.value
  display_name = "StreamGuard ${each.key}"
  depends_on   = [google_project_service.api]
}

resource "google_service_account" "push" {
  account_id   = "sa-pubsub-invoker"
  display_name = "StreamGuard Pub/Sub push"
  depends_on   = [google_project_service.api]
}

resource "google_project_service_identity" "pubsub" {
  provider   = google-beta
  project    = var.project_id
  service    = "pubsub.googleapis.com"
  depends_on = [google_project_service.api]
}
