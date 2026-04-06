variable "namespace_name" {
  description = "Temporal Cloud namespace name."
  type        = string
}

variable "regions" {
  description = "Temporal Cloud region codes for the namespace."
  type        = list(string)

  validation {
    condition     = length(var.regions) >= 1 && length(var.regions) <= 2
    error_message = "Temporal Cloud namespaces must specify one or two regions."
  }
}

variable "retention_days" {
  description = "Temporal Cloud workflow retention period in days."
  type        = number

  validation {
    condition     = var.retention_days >= 1
    error_message = "Temporal Cloud retention_days must be at least 1."
  }
}

variable "api_key_auth" {
  description = "Whether to enable API key authentication for the namespace."
  type        = bool
}

variable "enable_delete_protection" {
  description = "Whether to enable Temporal Cloud namespace delete protection."
  type        = bool
}
