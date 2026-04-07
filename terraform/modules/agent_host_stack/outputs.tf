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

output "api_base_url" {
  description = "Preferred public base URL for the API."
  value = (
    var.api_hostname == null
    ? google_cloud_run_v2_service.api.uri
    : "https://${var.api_hostname}"
  )
}

output "api_v1_base_url" {
  description = "Preferred public base URL for versioned API requests."
  value = (
    var.api_hostname == null
    ? "${google_cloud_run_v2_service.api.uri}/v1"
    : "https://${var.api_hostname}/v1"
  )
}

output "api_hostname" {
  description = "Configured public hostname for the API load balancer."
  value       = var.api_hostname
}

output "api_load_balancer_ip_address" {
  description = "Reserved global IPv4 address for the API load balancer."
  value       = try(google_compute_global_address.api_lb[0].address, null)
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

output "runtime_service_account_email" {
  description = "Runtime service account used by Cloud Run."
  value       = google_service_account.runtime.email
}

output "worker_cluster_name" {
  description = "GKE Autopilot worker cluster name."
  value       = google_container_cluster.worker.name
}

output "worker_cluster_location" {
  description = "GKE Autopilot worker cluster location."
  value       = google_container_cluster.worker.location
}

output "worker_runtime_service_account_email" {
  description = "Runtime service account used by the worker deployment."
  value       = google_service_account.worker_runtime.email
}

output "temporal_task_queue" {
  description = "Temporal task queue used by runtime services."
  value       = local.temporal_task_queue
}

output "secret_names" {
  description = "Secret Manager secret container names created by the stack."
  value = sort(concat(
    [for secret in google_secret_manager_secret.runtime : secret.secret_id],
    [google_secret_manager_secret.database_password.secret_id],
  ))
}
