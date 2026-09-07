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

output "routing_service_name" {
  description = "Cloud Run Dari routing service name."
  value       = google_cloud_run_v2_service.routing.name
}

output "cloud_run_service_url" {
  description = "Public URL for the Cloud Run API service."
  value       = google_cloud_run_v2_service.api.uri
}

output "routing_service_url" {
  description = "Public URL for the Cloud Run Dari routing service."
  value       = google_cloud_run_v2_service.routing.uri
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

output "routing_base_url" {
  description = "Preferred public base URL for the Dari routing service."
  value = (
    local.routing_lb_configured
    ? "https://${var.routing_hostname}"
    : google_cloud_run_v2_service.routing.uri
  )
}

output "routing_v1_base_url" {
  description = "Preferred public base URL for versioned Dari routing requests."
  value = (
    local.routing_lb_configured
    ? "https://${var.routing_hostname}/v1"
    : "${google_cloud_run_v2_service.routing.uri}/v1"
  )
}

output "api_hostname" {
  description = "Configured public hostname for the API load balancer."
  value       = var.api_hostname
}

output "routing_hostname" {
  description = "Configured public hostname for the Dari routing load balancer."
  value       = var.routing_hostname
}

output "api_load_balancer_ip_address" {
  description = "Reserved global IPv4 address for the shared front-door load balancer (API + web)."
  value       = try(google_compute_global_address.api_lb[0].address, null)
}

output "routing_load_balancer_ip_address" {
  description = "Reserved global IPv4 address the routing hostname should point at. Same IP as the API LB. Null when var.routing_hostname is unset."
  value       = local.routing_lb_configured ? try(google_compute_global_address.api_lb[0].address, null) : null
}

output "web_load_balancer_ip_address" {
  description = "Reserved global IPv4 address the web frontend hostname should point at. Same IP as the API LB — both share one front-door. Null when var.web_hostname is unset."
  value       = var.web_hostname == null ? null : try(google_compute_global_address.api_lb[0].address, null)
}

output "web_url_map_name" {
  description = "Name of the shared URL map that hosts the web host_rule. Used by CI to invalidate CDN cache on deploy."
  value       = var.web_hostname == null ? null : try(google_compute_url_map.api_lb[0].name, null)
}

output "landing_page_load_balancer_ip_address" {
  description = "Reserved global IPv4 address the landing page hostnames should point at. Same IP as the API LB. Null when no landing page hostnames are set."
  value       = length(local.landing_page_hostnames) == 0 ? null : try(google_compute_global_address.api_lb[0].address, null)
}

output "landing_page_url_map_name" {
  description = "Name of the shared URL map that hosts the landing page host_rule. Used by CI to invalidate CDN cache on deploy."
  value       = local.landing_page_lb_configured ? try(google_compute_url_map.api_lb[0].name, null) : null
}

output "business_landing_page_load_balancer_ip_address" {
  description = "Reserved global IPv4 address the business landing page hostnames should point at. Same IP as the shared front door."
  value       = length(local.business_landing_page_hostnames) == 0 ? null : try(google_compute_global_address.api_lb[0].address, null)
}

output "business_landing_page_url_map_name" {
  description = "Name of the shared URL map that hosts the business landing page host rule."
  value       = local.business_landing_page_lb_configured ? try(google_compute_url_map.api_lb[0].name, null) : null
}

output "db_migration_job_name" {
  description = "Cloud Run database migration job name."
  value       = google_cloud_run_v2_job.db_migrate.name
}

output "public_eval_sync_job_name" {
  description = "Cloud Run public benchmark eval sync job name."
  value       = google_cloud_run_v2_job.public_eval_sync.name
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

output "human_database_bastion_name" {
  description = "Private IAP forwarding VM name when human database access is enabled."
  value       = try(google_compute_instance.database_bastion[0].name, null)
}

output "human_database_bastion_zone" {
  description = "Private IAP forwarding VM zone when human database access is enabled."
  value       = local.human_database_access_enabled ? local.human_database_access_zone : null
}

output "app_data_bucket_name" {
  description = "GCS bucket for source bundles, uploads, and artifacts."
  value       = google_storage_bucket.app_data.name
}

output "database_password_secret_name" {
  description = "Secret Manager secret containing the database password."
  value       = google_secret_manager_secret.database_password.secret_id
}

output "credentials_kms_key_name" {
  description = "Cloud KMS crypto key used to encrypt runtime credentials."
  value       = google_kms_crypto_key.credentials.id
}

output "runtime_service_account_email" {
  description = "Worker runtime service account used by Cloud Run worker pools."
  value       = google_service_account.worker.email
}

output "api_service_account_email" {
  description = "API runtime service account used by the Cloud Run API service."
  value       = google_service_account.api.email
}

output "routing_service_account_email" {
  description = "Routing runtime service account used by the Cloud Run Dari routing service."
  value       = google_service_account.routing.email
}

output "billing_task_oidc_service_account_email" {
  description = "Unprivileged service account whose path-bound OIDC tokens authenticate billing task requests."
  value       = google_service_account.billing_tasks.email
}

output "billing_finalization_task_queue_name" {
  description = "Cloud Tasks queue for durable canonical billing finalization."
  value       = google_cloud_tasks_queue.billing_finalization.name
}

output "metronome_delivery_task_queue_name" {
  description = "Cloud Tasks queue for isolated Metronome event delivery."
  value       = google_cloud_tasks_queue.metronome_delivery.name
}

output "worker_service_account_email" {
  description = "Worker runtime service account used by the Cloud Run worker pools and db migration job."
  value       = google_service_account.worker.email
}

output "secret_names" {
  description = "Secret Manager secret container names created by the stack."
  value = sort(concat(
    [for secret in google_secret_manager_secret.runtime : secret.secret_id],
    [google_secret_manager_secret.database_password.secret_id],
  ))
}
