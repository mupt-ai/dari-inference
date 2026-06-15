output "bucket_name" {
  description = "GCS bucket that holds the standalone landing page build output."
  value       = google_storage_bucket.landing_page.name
}

output "hostnames" {
  description = "Configured public hostnames for the standalone landing page."
  value       = var.hostnames
}

output "base_url" {
  description = "Preferred public base URL for the landing page."
  value       = length(var.hostnames) == 0 ? null : "https://${var.hostnames[0]}"
}

output "backend_bucket_id" {
  description = "Backend bucket resource ID to attach to the shared LB's URL map."
  value       = google_compute_backend_bucket.landing_page.id
}

output "ssl_certificate_ids" {
  description = "Managed SSL certificate resource IDs for landing page hostnames, to attach to the shared LB's HTTPS proxy."
  value       = [for cert in google_compute_managed_ssl_certificate.landing_page : cert.id]
}
