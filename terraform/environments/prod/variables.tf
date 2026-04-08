variable "project_id" {
  description = "Prod project ID."
  type        = string
  default     = "dari-agent-host-prod"
}

variable "region" {
  description = "Primary region for prod."
  type        = string
  default     = "us-central1"
}

variable "environment" {
  description = "Environment name."
  type        = string
  default     = "prod"
}

variable "db_tier" {
  description = "Cloud SQL machine tier for prod."
  type        = string
  default     = "db-custom-2-7680"
}

variable "cloud_run_image" {
  description = "API Cloud Run image for prod."
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
}

variable "worker_image" {
  description = "Worker Cloud Run image for prod."
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
}

variable "db_migration_image" {
  description = "Database migration image for prod."
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
}

variable "cloud_run_min_instances" {
  description = "Minimum Cloud Run instances in prod."
  type        = number
  default     = 1
}

variable "cloud_run_max_instances" {
  description = "Maximum Cloud Run instances in prod."
  type        = number
  default     = 4
}

variable "worker_min_instances" {
  description = "Minimum worker Cloud Run instances in prod."
  type        = number
  default     = 1
}

variable "worker_max_instances" {
  description = "Maximum worker Cloud Run instances in prod."
  type        = number
  default     = 1
}

variable "session_idle_timeout_seconds" {
  description = "Worker session idle timeout in seconds for prod."
  type        = number
  default     = 1800
}

variable "api_hostname" {
  description = "Public hostname for the prod API load balancer."
  type        = string
  default     = "api.dari.dev"
}

variable "temporal_cloud_enabled" {
  description = "Whether to manage the prod Temporal Cloud namespace."
  type        = bool
  default     = true
}

variable "temporal_namespace_name" {
  description = "Override for the prod Temporal Cloud namespace name. Defaults to the GCP project ID when null."
  type        = string
  default     = null
}

variable "temporal_namespace_regions" {
  description = "Temporal Cloud region codes for the prod namespace."
  type        = list(string)
  default     = ["gcp-us-central1"]
}

variable "temporal_namespace_retention_days" {
  description = "Workflow retention period in days for the prod Temporal Cloud namespace."
  type        = number
  default     = 14
}

variable "temporal_namespace_delete_protection" {
  description = "Whether to enable delete protection on the prod Temporal Cloud namespace."
  type        = bool
  default     = true
}

variable "temporal_namespace_api_key_auth" {
  description = "Whether to enable API key authentication on the prod Temporal Cloud namespace."
  type        = bool
  default     = true
}

variable "temporal_api_key" {
  description = "Legacy bootstrap Temporal Cloud API key input retained for compatibility with existing CI env vars."
  type        = string
  default     = null
  sensitive   = true
}
