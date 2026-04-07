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

variable "runtime_service_account_name" {
  description = "Name for the namespace-scoped Temporal Cloud runtime service account."
  type        = string
  default     = null
}

variable "runtime_service_account_description" {
  description = "Description for the namespace-scoped Temporal Cloud runtime service account."
  type        = string
  default     = null
}

variable "runtime_service_account_permission" {
  description = "Namespace permission granted to the runtime service account."
  type        = string
  default     = "write"

  validation {
    condition     = contains(["admin", "write", "read"], lower(var.runtime_service_account_permission))
    error_message = "runtime_service_account_permission must be one of admin, write, or read."
  }
}

variable "runtime_api_key_display_name" {
  description = "Display name for the runtime API key."
  type        = string
  default     = null
}

variable "runtime_api_key_description" {
  description = "Description for the runtime API key."
  type        = string
  default     = null
}

variable "runtime_api_key_expiry_time" {
  description = "Expiry time for the runtime API key in RFC3339 format. Keep this within Temporal Cloud's current max allowed expiry window."
  type        = string
  default     = "2028-01-01T00:00:00Z"
}
