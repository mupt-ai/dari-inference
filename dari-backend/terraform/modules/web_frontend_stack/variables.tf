variable "project_id" {
  description = "GCP project ID hosting the frontend bucket and load balancer."
  type        = string
}

variable "region" {
  description = "Default GCP region for the provider. The bucket itself is multi-region (see bucket_location)."
  type        = string
}

variable "environment" {
  description = "Environment name (dev, prod). Used for naming load balancer resources."
  type        = string
}

variable "web_hostname" {
  description = "Primary public hostname for the web frontend (e.g. deploy.dari.dev). Set to null to skip provisioning the load balancer + managed SSL cert."
  type        = string
  default     = null
}

variable "additional_web_hostnames" {
  description = "Additional public hostnames that should serve the same web frontend bucket. Each hostname gets its own managed SSL certificate."
  type        = list(string)
  default     = []
}

variable "web_ssl_certificate_name" {
  description = "Managed SSL certificate resource name for the web frontend. Change this when changing web_hostname so Terraform can create the replacement certificate before detaching and deleting the old certificate."
  type        = string
  default     = null
}

variable "bucket_location" {
  description = "GCS bucket location. Use a multi-region (US, EU, ASIA) for global delivery via Cloud CDN."
  type        = string
  default     = "US"
}
