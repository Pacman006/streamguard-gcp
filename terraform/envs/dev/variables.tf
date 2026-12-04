variable "project_id" {
  type        = string
  description = "Billing-enabled GCP project ID."
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id))
    error_message = "Use a valid GCP project ID."
  }
}

variable "region" {
  type        = string
  default     = "us-central1"
  description = "StreamGuard deployment region."
  validation {
    condition     = var.region == "us-central1"
    error_message = "StreamGuard requires us-central1."
  }
}

variable "deployment_tier" {
  type        = string
  default     = "free_tier"
  description = "Cloud Run scale limit profile."
  validation {
    condition     = contains(["free_tier", "enterprise"], var.deployment_tier)
    error_message = "Use free_tier or enterprise."
  }
}

variable "images" {
  type = object({
    ingest-gateway   = string
    stream-processor = string
    dlq-remediator   = string
  })
  description = "Immutable us-central1 Artifact Registry image URLs for the three services."
  validation {
    condition = alltrue([
      for image in values(var.images) :
      can(regex("^us-central1-docker[.]pkg[.]dev/[^/]+/[^/]+/[^@]+@sha256:[0-9a-f]{64}$", image))
    ])
    error_message = "Provide us-central1 Artifact Registry images by sha256 digest."
  }
}
