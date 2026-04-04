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
  description = "Cloud Run image for prod."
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

variable "api_hostname" {
  description = "Public hostname for the prod API load balancer."
  type        = string
  default     = "api.dari.dev"
}
