variable "project_id" {
  description = "GCP project ID hosting the landing page bucket and load balancer resources."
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

variable "site_name" {
  description = "Stable short name used to distinguish multiple standalone sites in the same project. Keep the default for the existing dari.dev landing page."
  type        = string
  default     = "landing"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]*$", var.site_name))
    error_message = "site_name must start with a lowercase letter and contain only lowercase letters, digits, and hyphens."
  }
}

variable "hostnames" {
  description = "Public hostnames for the standalone landing page. Each hostname gets its own managed SSL certificate."
  type        = list(string)
  default     = []
}

variable "ssl_certificate_name_prefix" {
  description = "Prefix for managed SSL certificate resource names. Keep stable when moving existing certs between modules."
  type        = string
  default     = null
}

variable "bucket_location" {
  description = "GCS bucket location. Use a multi-region (US, EU, ASIA) for global delivery via Cloud CDN."
  type        = string
  default     = "US"
}

variable "not_found_page" {
  description = "Object served when a requested path does not exist."
  type        = string
  default     = "index.html"
}

variable "manage_project_services" {
  description = "Whether this module instance owns enabling the shared Compute and Storage APIs. Disable for additional sites in the same project."
  type        = bool
  default     = true
}
