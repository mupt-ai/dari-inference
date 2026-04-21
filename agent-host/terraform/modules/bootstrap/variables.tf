variable "project_id" {
  description = "GCP project ID for this environment."
  type        = string
}

variable "github_owner" {
  description = "GitHub organization or user that owns the infra repo."
  type        = string
}

variable "github_repo" {
  description = "GitHub repo name that is allowed to assume the Terraform deployer service account."
  type        = string
}

variable "environment" {
  description = "Environment name, used for resource descriptions."
  type        = string
}

variable "terraform_service_account_id" {
  description = "Service account ID used by GitHub Actions to run Terraform."
  type        = string
  default     = "terraform-deployer"
}

variable "workload_identity_pool_id" {
  description = "Workload Identity Pool ID for GitHub Actions."
  type        = string
  default     = "github-actions"
}

variable "workload_identity_provider_id" {
  description = "Workload Identity Provider ID for GitHub Actions."
  type        = string
  default     = "github-actions"
}

variable "terraform_state_bucket_name" {
  description = "Globally unique name for the remote Terraform state bucket."
  type        = string
}

variable "terraform_state_bucket_location" {
  description = "Location for the Terraform state bucket."
  type        = string
  default     = "US"
}
