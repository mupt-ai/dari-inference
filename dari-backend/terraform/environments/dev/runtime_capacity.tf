variable "api_request_concurrency" {
  description = "API requests per instance; must not exceed the bounded DB pool."
  type        = number
  default     = 8
}

variable "api_database_pool_size" {
  description = "DB connections per API process, with zero overflow."
  type        = number
  default     = 10
}

variable "database_connection_budget" {
  description = "API and routing rollout connection budget, excluding Cloud SQL reserves and other consumers; verify against SHOW max_connections before raising."
  type        = number
  default     = 100
}

variable "routing_request_concurrency" {
  description = "Routing requests per instance, including provider streams."
  type        = number
  default     = 16
}
