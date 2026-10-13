# One Uvicorn process/pool per API instance. Routing has no direct DB pool.
# Budget for two full API revisions plus one extra pool for Cloud Run's
# temporary max-instance overshoot. The remaining slots cover jobs, operators,
# Cloud SQL reserved sessions, and additional overshoot; this is not a DB-QPS guarantee.
variable "api_request_concurrency" {
  description = "API requests per instance; scale before requests queue for DB checkout."
  type        = number
  default     = 8
  validation {
    condition     = var.api_request_concurrency >= 1 && var.api_request_concurrency <= 1000 && floor(var.api_request_concurrency) == var.api_request_concurrency
    error_message = "api_request_concurrency must be an integer in [1, 1000]."
  }
}

variable "routing_request_concurrency" {
  description = "Routing requests per instance, including long-lived provider streams."
  type        = number
  default     = 16
  validation {
    condition     = var.routing_request_concurrency >= 1 && var.routing_request_concurrency <= 1000 && floor(var.routing_request_concurrency) == var.routing_request_concurrency
    error_message = "routing_request_concurrency must be an integer in [1, 1000]."
  }
}

variable "api_database_pool_size" {
  description = "Maximum DB connections per API process; overflow is disabled."
  type        = number
  default     = 10
  validation {
    condition     = var.api_database_pool_size >= 1 && floor(var.api_database_pool_size) == var.api_database_pool_size
    error_message = "api_database_pool_size must be a positive integer."
  }
}

variable "database_connection_budget" {
  description = "Connection slots allocated to API revisions, excluding DB reserves and all other consumers. Recheck SHOW max_connections when changing tier."
  type        = number
  default     = 200
  validation {
    condition     = var.database_connection_budget >= 1 && floor(var.database_connection_budget) == var.database_connection_budget
    error_message = "database_connection_budget must be a positive integer."
  }
}

locals {
  api_rollout_connection_ceiling = (2 * var.cloud_run_max_instances + 1) * var.api_database_pool_size
}
