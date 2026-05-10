output "project_id" {
  description = "Project ID for this bootstrap environment."
  value       = var.project_id
}

output "project_number" {
  description = "Project number used to construct the workload identity provider resource name."
  value       = data.google_project.current.number
}

output "terraform_state_bucket_name" {
  description = "Remote Terraform state bucket name."
  value       = google_storage_bucket.terraform_state.name
}

output "terraform_service_account_email" {
  description = "Service account impersonated by GitHub Actions."
  value       = google_service_account.terraform_deployer.email
}

output "workload_identity_pool_name" {
  description = "Full Workload Identity Pool resource name."
  value       = google_iam_workload_identity_pool.github_actions.name
}

output "workload_identity_provider_name" {
  description = "Full Workload Identity Provider resource name."
  value       = google_iam_workload_identity_pool_provider.github_actions.name
}
