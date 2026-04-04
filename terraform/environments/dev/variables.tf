variable "project_id" {
  description = "Dev project ID."
  type        = string
  default     = "dari-agent-host-dev"
}

variable "region" {
  description = "Primary region for dev."
  type        = string
  default     = "us-central1"
}

variable "environment" {
  description = "Environment name."
  type        = string
  default     = "dev"
}

variable "db_tier" {
  description = "Cloud SQL machine tier for dev."
  type        = string
  default     = "db-custom-1-3840"
}

variable "cloud_run_image" {
  description = "Cloud Run image for dev."
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
}

variable "db_migration_image" {
  description = "Database migration image for dev."
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
}

variable "cloud_run_min_instances" {
  description = "Minimum Cloud Run instances in dev."
  type        = number
  default     = 0
}

variable "cloud_run_max_instances" {
  description = "Maximum Cloud Run instances in dev."
  type        = number
  default     = 2
}

variable "api_hostname" {
  description = "Public hostname for the dev API load balancer."
  type        = string
  default     = "dev-api.dari.dev"
}
