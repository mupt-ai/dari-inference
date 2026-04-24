output "bucket_name" {
  description = "GCS bucket that holds the static frontend build output."
  value       = google_storage_bucket.web.name
}

output "web_hostname" {
  description = "Configured public hostname for the frontend (null when the load balancer is not provisioned)."
  value       = var.web_hostname
}

output "web_load_balancer_ip_address" {
  description = "Reserved global IPv4 address for the frontend load balancer. Point an A record at this from your DNS provider."
  value       = try(google_compute_global_address.web_lb[0].address, null)
}

output "web_base_url" {
  description = "Preferred public base URL for the frontend."
  value       = var.web_hostname == null ? null : "https://${var.web_hostname}"
}

output "managed_ssl_certificate_name" {
  description = "Name of the Google-managed SSL certificate for the frontend hostname."
  value       = try(google_compute_managed_ssl_certificate.web_lb[0].name, null)
}
