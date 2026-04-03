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

output "db_migration_job_name" {
  description = "Cloud Run database migration job name."
  value       = google_cloud_run_v2_job.db_migrate.name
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

output "cloud_sql_user_name" {
  description = "Application database user name."
  value       = google_sql_user.app.name
}

output "app_data_bucket_name" {
  description = "GCS bucket for source bundles, uploads, and artifacts."
  value       = google_storage_bucket.app_data.name
}

output "database_password_secret_name" {
  description = "Secret Manager secret containing the database password."
  value       = google_secret_manager_secret.database_password.secret_id
}

output "api_service_account_email" {
  description = "Service account used by the Cloud Run API service."
  value       = google_service_account.api.email
}

output "db_migration_service_account_email" {
  description = "Service account used by the Cloud Run database migration job."
  value       = google_service_account.db_migration.email
}

output "secret_names" {
  description = "Secret Manager secret container names created by the stack."
  value = sort(concat(
    [for secret in google_secret_manager_secret.runtime : secret.secret_id],
    [google_secret_manager_secret.database_password.secret_id],
  ))
}
