output "bucket_name" {
  description = "GCS bucket that holds the static frontend build output."
  value       = google_storage_bucket.web.name
}

output "web_hostname" {
  description = "Configured primary public hostname for the frontend (null when the backend bucket is not provisioned)."
  value       = var.web_hostname
}

output "web_hostnames" {
  description = "All configured public hostnames for the frontend."
  value       = var.web_hostname == null ? [] : distinct(concat([var.web_hostname], var.additional_web_hostnames))
}

output "web_base_url" {
  description = "Preferred public base URL for the frontend."
  value       = var.web_hostname == null ? null : "https://${var.web_hostname}"
}

# Plugs into the shared front-door URL map's host_rule in `agent_host_stack`.
output "backend_bucket_id" {
  description = "Backend bucket resource ID to attach to the shared LB's URL map. Null when the frontend is not provisioned."
  value       = try(google_compute_backend_bucket.web_lb[0].id, null)
}

# Attached to the shared front-door HTTPS proxy alongside the API cert.
output "ssl_certificate_id" {
  description = "Managed SSL certificate resource ID for the primary frontend hostname, to attach to the shared LB's HTTPS proxy. Null when the frontend is not provisioned."
  value       = try(google_compute_managed_ssl_certificate.web_lb[0].id, null)
}

output "ssl_certificate_ids" {
  description = "Managed SSL certificate resource IDs for additional frontend hostnames, to attach to the shared LB's HTTPS proxy. Empty when no additional hostnames are configured."
  value       = [for cert in google_compute_managed_ssl_certificate.additional_web_lb : cert.id]
}
