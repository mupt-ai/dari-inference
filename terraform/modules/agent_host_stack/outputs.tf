output "artifact_registry_repository" {
  description = "Artifact Registry repository name."
  value       = google_artifact_registry_repository.main.id
}

output "artifact_registry_repository_url" {
  description = "Artifact Registry Docker repository host/path prefix."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.main.repository_id}"
}

output "cloud_run_service_name" {
  description = "Cloud Run API service name."
  value       = google_cloud_run_v2_service.api.name
}

output "cloud_run_service_url" {
  description = "Public URL for the Cloud Run API service."
  value       = google_cloud_run_v2_service.api.uri
}

output "cloud_sql_connection_name" {
  description = "Cloud SQL connection name."
  value       = google_sql_database_instance.postgres.connection_name
}

output "cloud_sql_private_ip" {
  description = "Private IP address of the Cloud SQL instance."
  value       = google_sql_database_instance.postgres.private_ip_address
}

output "cloud_sql_database_name" {
  description = "Application database name."
  value       = google_sql_database.app.name
}

output "app_data_bucket_name" {
  description = "GCS bucket for source bundles, uploads, and artifacts."
  value       = google_storage_bucket.app_data.name
}

output "runtime_service_account_email" {
  description = "Runtime service account used by Cloud Run."
  value       = google_service_account.runtime.email
}

output "secret_names" {
  description = "Secret Manager secret container names created by the stack."
  value       = [for secret in google_secret_manager_secret.runtime : secret.secret_id]
}
