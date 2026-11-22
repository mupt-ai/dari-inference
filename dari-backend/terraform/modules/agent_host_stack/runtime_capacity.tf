# One Uvicorn process/pool per API instance; each routing instance holds an
# Activity reader pool and a routing writer pool. Budget for two full revisions
# of each service plus one extra instance of each for Cloud Run's temporary
# max-instance overshoot. The remaining slots cover jobs, operators,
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

variable "routing_activity_database_pool_size" {
  description = "Maximum Activity reader DB connections per routing instance."
  type        = number
  default     = 2
  validation {
    condition     = var.routing_activity_database_pool_size >= 1 && floor(var.routing_activity_database_pool_size) == var.routing_activity_database_pool_size
    error_message = "routing_activity_database_pool_size must be a positive integer."
  }
}

variable "routing_database_pool_size" {
  description = "Maximum routing writer DB connections per routing instance."
  type        = number
  default     = 3
  validation {
    condition     = var.routing_database_pool_size >= 1 && floor(var.routing_database_pool_size) == var.routing_database_pool_size
    error_message = "routing_database_pool_size must be a positive integer."
  }
}

variable "database_connection_budget" {
  description = "Connection slots allocated to API and routing revisions, excluding DB reserves and all other consumers. Recheck SHOW max_connections when changing tier."
  type        = number
  default     = 340
  validation {
    condition     = var.database_connection_budget >= 1 && floor(var.database_connection_budget) == var.database_connection_budget
    error_message = "database_connection_budget must be a positive integer."
  }
}

locals {
  api_rollout_connection_ceiling     = (2 * var.cloud_run_max_instances + 1) * var.api_database_pool_size
  routing_rollout_connection_ceiling = (2 * var.routing_cloud_run_max_instances + 1) * (var.routing_activity_database_pool_size + var.routing_database_pool_size)
}
