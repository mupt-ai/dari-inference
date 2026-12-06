variable "project_id" {
  description = "GCP project ID."
  type        = string
}

variable "region" {
  description = "Primary region for regional services."
  type        = string
}

variable "environment" {
  description = "Environment name."
  type        = string
}

variable "db_tier" {
  description = "Cloud SQL machine tier."
  type        = string
}

variable "db_edition" {
  description = "Cloud SQL edition."
  type        = string
}

variable "db_availability_type" {
  description = "Cloud SQL availability type."
  type        = string
}

variable "db_disk_size_gb" {
  description = "Cloud SQL disk size in GB."
  type        = number
}

variable "db_backup_enabled" {
  description = "Whether Cloud SQL automated backups are enabled."
  type        = bool
}

variable "db_point_in_time_recovery_enabled" {
  description = "Whether point-in-time recovery is enabled for Cloud SQL."
  type        = bool
}

variable "db_deletion_protection" {
  description = "Whether Terraform should protect the Cloud SQL instance from deletion."
  type        = bool
}

variable "cloud_run_image" {
  description = "Container image for the Cloud Run service."
  type        = string
}

variable "routing_cloud_run_image" {
  description = "Container image for the Dari routing Cloud Run service."
  type        = string
}

variable "link_relay_cloud_run_image" {
  description = "Container image for the Dari Link relay Cloud Run service: a routing image."
  type        = string
}

variable "routing_grpo_policy_endpoint" {
  description = "HTTPS endpoint for the GRPO routing policy service."
  type        = string

  validation {
    condition     = can(regex("^https://[^[:space:]]+$", var.routing_grpo_policy_endpoint))
    error_message = "routing_grpo_policy_endpoint must be a non-empty HTTPS URL."
  }
}

variable "routing_grpo_policy_model" {
  description = "Model identifier served by the GRPO routing policy endpoint."
  type        = string

  validation {
    condition     = trimspace(var.routing_grpo_policy_model) != ""
    error_message = "routing_grpo_policy_model must be non-empty."
  }
}

variable "routing_grpo_policy_timeout_ms" {
  description = "Optional per-request timeout in milliseconds for the GRPO routing policy endpoint; empty uses the runtime default."
  type        = string
  default     = ""

  validation {
    condition     = var.routing_grpo_policy_timeout_ms == "" || can(regex("^[1-9][0-9]*$", var.routing_grpo_policy_timeout_ms))
    error_message = "routing_grpo_policy_timeout_ms must be empty or a positive integer."
  }
}

variable "routing_grpo_policy_token" {
  description = "Bearer token used by the routing service to authenticate to the GRPO policy endpoint."
  type        = string
  default     = null
  sensitive   = true
}

variable "routing_jev_api_key" {
  description = "API key for the TypeSafe Jev selector. Stored in Secret Manager for the routing service."
  type        = string
  default     = null
  sensitive   = true
}

variable "db_migration_image" {
  description = "Container image for the Cloud Run database migration job."
  type        = string
}

variable "public_eval_sync_image" {
  description = "Container image for the Cloud Run public benchmark sync jobs."
  type        = string
}

variable "cloud_run_min_instances" {
  description = "Minimum Cloud Run instances."
  type        = number
}

variable "api_memory_limit" {
  description = "Memory limit for each Cloud Run API instance."
  type        = string
  default     = "1Gi"

  validation {
    condition     = can(regex("^[1-9][0-9]*(Mi|Gi)$", var.api_memory_limit))
    error_message = "api_memory_limit must be a Cloud Run memory quantity such as 512Mi or 1Gi."
  }
}

variable "cloud_run_max_instances" {
  description = "Maximum Cloud Run instances."
  type        = number
}

variable "routing_cloud_run_min_instances" {
  description = "Minimum Cloud Run instances for the Dari routing service."
  type        = number
}

variable "routing_memory_limit" {
  description = "Memory limit for each Dari routing Cloud Run instance."
  type        = string
  default     = "1Gi"

  validation {
    condition     = can(regex("^[1-9][0-9]*(Mi|Gi)$", var.routing_memory_limit))
    error_message = "routing_memory_limit must be a Cloud Run memory quantity such as 512Mi or 1Gi."
  }
}

variable "routing_cloud_run_max_instances" {
  description = "Maximum Cloud Run instances for the Dari routing service."
  type        = number
}

variable "supabase_url" {
  description = "Optional Supabase project URL exposed to the API service."
  type        = string
  default     = null
}

variable "supabase_publishable_key" {
  description = "Optional Supabase publishable key exposed to the API service."
  type        = string
  default     = null
}

variable "resend_api_key" {
  description = "Optional Resend API key used by the API service to send organization invitation emails from noreply@dari.dev."
  type        = string
  default     = null
  sensitive   = true
}

variable "manage_runtime_secret_versions" {
  description = "Whether Terraform should create Secret Manager versions containing runtime secret values. Disable in PR plans to validate containers, IAM, and Cloud Run secret refs without requiring runtime secret material."
  type        = bool
  default     = true
}

variable "e2b_api_key" {
  description = "E2B API key retained in Secret Manager; not consumed by any running service."
  type        = string
  default     = null
  sensitive   = true
}

variable "modal_token" {
  description = "Modal token (<token_id>:<token_secret>) retained in Secret Manager; not consumed by any running service."
  type        = string
  default     = null
  sensitive   = true
}

variable "fireworks_api_key" {
  description = "Fireworks API key exposed to the app as the Dari-managed Fireworks fallback key."
  type        = string
  default     = null
  sensitive   = true
}

variable "openai_api_key" {
  description = "OpenAI API key exposed to the app as the Dari-managed OpenAI fallback key."
  type        = string
  default     = null
  sensitive   = true
}

variable "anthropic_api_key" {
  description = "Anthropic API key exposed to the app as the Dari-managed Anthropic fallback key."
  type        = string
  default     = null
  sensitive   = true
}

variable "meta_ai_api_key" {
  description = "Meta AI API key exposed to the app as the Dari-managed Meta fallback key."
  type        = string
  default     = null
  sensitive   = true
}

variable "xai_api_key" {
  description = "xAI API key exposed to the app as the Dari-managed xAI fallback key."
  type        = string
  default     = null
  sensitive   = true
}

variable "posthog_api_key" {
  description = "PostHog project API key made available to the API and routing service for product-analytics emission. Setting this enables emission; leave null to keep telemetry off."
  type        = string
  default     = null
  sensitive   = true
}

variable "posthog_host" {
  description = "Optional PostHog host override (defaults to https://us.i.posthog.com when null)."
  type        = string
  default     = null
}

variable "stripe_secret_key" {
  description = "Stripe secret key used by the API to create credit-purchase Checkout sessions."
  type        = string
  default     = null
  sensitive   = true
}

variable "stripe_webhook_secret" {
  description = "Stripe webhook endpoint secret used by the API to verify incoming Stripe webhooks."
  type        = string
  default     = null
  sensitive   = true
}

variable "stripe_monthly_subscription_price_id" {
  description = "Stripe recurring Price ID used by the API to create monthly subscription Checkout sessions."
  type        = string
  default     = null
}

variable "stripe_complimentary_coupon_id" {
  description = "Stripe Coupon ID (100% off, forever) the API applies to subscriptions for complimentary Pro."
  type        = string
  default     = null
}

variable "api_hostname" {
  description = "Optional public hostname served through a global HTTPS load balancer for the API."
  type        = string
  default     = null
}

variable "routing_hostname" {
  description = "Optional public hostname served through the shared global HTTPS load balancer for the Dari routing service."
  type        = string
  default     = null
}

variable "link_relay_hostname" {
  description = "Optional public hostname served through the shared global HTTPS load balancer for the Dari Link relay, which users' computers connect to."
  type        = string
  default     = null
}

# ------------------------------------------------------------------------
# Shared front-door inputs: the API, authenticated app frontend, and
# standalone landing page share one global HTTPS load balancer with host-based
# routing. These inputs wire backend buckets + managed SSL certs into this
# stack's URL map + HTTPS proxy.
# ------------------------------------------------------------------------

variable "web_hostname" {
  description = "Optional public hostname for the authenticated static app frontend (e.g. app.dari.dev). When set, added as a host_rule on the shared LB's URL map pointing at var.web_backend_bucket_id."
  type        = string
  default     = null
}

variable "web_backend_bucket_id" {
  description = "Backend bucket resource ID (from web_frontend_stack) to serve traffic for var.web_hostname."
  type        = string
  default     = null
}

variable "web_ssl_certificate_id" {
  description = "Managed SSL certificate resource ID (from web_frontend_stack) for var.web_hostname. Attached alongside the API cert on the shared HTTPS proxy."
  type        = string
  default     = null
}

variable "console_hostnames" {
  description = "Public hostnames for the developer console (e.g. console.dari.dev). Routed to var.console_backend_bucket_id and allowed to call the API."
  type        = list(string)
  default     = []
}

variable "console_backend_bucket_id" {
  description = "Backend bucket resource ID (from landing_page_stack) serving console_hostnames."
  type        = string
  default     = null
}

variable "console_ssl_certificate_ids" {
  description = "Managed SSL certificate resource IDs for console_hostnames."
  type        = list(string)
  default     = []
}

variable "link_app_hostnames" {
  description = "Public hostnames for the consumer app (e.g. link.dari.dev). Routed to var.link_app_backend_bucket_id and allowed to call the API."
  type        = list(string)
  default     = []
}

variable "link_app_backend_bucket_id" {
  description = "Backend bucket resource ID (from landing_page_stack) serving link_app_hostnames."
  type        = string
  default     = null
}

variable "link_app_ssl_certificate_ids" {
  description = "Managed SSL certificate resource IDs for link_app_hostnames."
  type        = list(string)
  default     = []
}

variable "landing_page_hostnames" {
  description = "Public hostnames for the standalone landing page (e.g. dari.dev and www.dari.dev)."
  type        = list(string)
  default     = []
}

variable "landing_page_backend_bucket_id" {
  description = "Backend bucket resource ID (from landing_page_stack) to serve traffic for landing_page_hostnames."
  type        = string
  default     = null
}

variable "landing_page_ssl_certificate_ids" {
  description = "Managed SSL certificate resource IDs (from landing_page_stack) for landing_page_hostnames. Attached alongside the API cert on the shared HTTPS proxy."
  type        = list(string)
  default     = []
}

variable "business_landing_page_hostnames" {
  description = "Public hostnames routed to the standalone business landing page."
  type        = list(string)
  default     = []
}

variable "business_landing_page_backend_bucket_id" {
  description = "Backend bucket resource ID serving business_landing_page_hostnames."
  type        = string
  default     = null
}

variable "business_landing_page_ssl_certificate_ids" {
  description = "Managed SSL certificate resource IDs for business_landing_page_hostnames."
  type        = list(string)
  default     = []
}

variable "additional_cors_allow_origins" {
  description = "Extra origins to add to the API's CORS allowlist beyond the web frontend. Use for local dev hosts like http://localhost:5173."
  type        = list(string)
  default     = []
}

variable "allowed_user_emails" {
  description = "Only these emails may sign in to the API. Empty lets anyone sign in."
  type        = list(string)
  default     = []
}

variable "network_cidr" {
  description = "CIDR range for the primary subnet."
  type        = string
}

variable "private_service_cidr_prefix_length" {
  description = "Prefix length for the private service access range."
  type        = number
}

variable "vpc_connector_cidr" {
  description = "CIDR range for the Serverless VPC Access connector."
  type        = string
}

variable "human_database_readers_group_email" {
  description = "Optional Google Workspace group granted read-only production diagnostics through Cloud SQL IAM and the retained routing-log bucket."
  type        = string
  default     = null

  validation {
    condition = var.human_database_readers_group_email == null ? true : (
      length(var.human_database_readers_group_email) <= 63 &&
      can(regex("^[^@[:space:]]+@[^@[:space:]]+$", var.human_database_readers_group_email))
    )
    error_message = "human_database_readers_group_email must be null or a valid group email no longer than 63 characters."
  }
}

variable "human_database_access_zone" {
  description = "Optional zone for the private human database forwarding VM. Defaults to the primary region's a zone."
  type        = string
  default     = null

  validation {
    condition     = var.human_database_access_zone == null ? true : can(regex("^[a-z]+-[a-z0-9]+[0-9]-[a-z]$", var.human_database_access_zone))
    error_message = "human_database_access_zone must be null or a valid Google Cloud zone such as us-central1-a."
  }
}

variable "secret_names" {
  description = "Secret Manager secret container names to create."
  type        = list(string)
}

variable "sentry_dsn_api" {
  description = "Sentry DSN for the API service. Null disables Sentry for the service. DSNs are not secrets and are injected as plain env vars."
  type        = string
  default     = null
}

variable "sentry_dsn_routing" {
  description = "Sentry DSN for the routing service. Null disables Sentry for the service. DSNs are not secrets and are injected as plain env vars."
  type        = string
  default     = null
}

variable "aws_assume_role_principal_arn" {
  description = "ARN of the AWS principal the routing service uses for sts:AssumeRole on customer Bedrock roles. Shown to customers for their trust policy; null disables AWS Role credentials."
  type        = string
  default     = null
}

variable "aws_assume_role_access_key_id" {
  description = "Access key ID for the AWS principal in aws_assume_role_principal_arn. Stored in Secret Manager for the routing service."
  type        = string
  default     = null
  sensitive   = true
}

variable "aws_assume_role_secret_access_key" {
  description = "Secret access key for the AWS principal in aws_assume_role_principal_arn. Stored in Secret Manager for the routing service."
  type        = string
  default     = null
  sensitive   = true
}
