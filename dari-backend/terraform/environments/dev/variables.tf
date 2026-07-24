variable "project_id" {
  description = "Dev project ID."
  type        = string
  default     = "dari-agent-host-dev"
}

variable "region" {
  description = "Primary region for dev."
  type        = string
  default     = "us-central1"
}

variable "environment" {
  description = "Environment name."
  type        = string
  default     = "dev"
}

variable "db_tier" {
  description = "Cloud SQL machine tier for dev."
  type        = string
  default     = "db-custom-1-3840"
}

variable "cloud_run_image" {
  description = "Cloud Run image for dev."
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
}

variable "routing_cloud_run_image" {
  description = "Dari routing Cloud Run image for dev."
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
}

variable "routing_grpo_policy_endpoint" {
  description = "HTTPS endpoint for the dev GRPO routing policy service."
  type        = string

  validation {
    condition     = can(regex("^https://[^[:space:]]+$", var.routing_grpo_policy_endpoint))
    error_message = "routing_grpo_policy_endpoint must be a non-empty HTTPS URL."
  }
}

variable "routing_grpo_policy_model" {
  description = "Model identifier served by the dev GRPO routing policy endpoint."
  type        = string

  validation {
    condition     = trimspace(var.routing_grpo_policy_model) != ""
    error_message = "routing_grpo_policy_model must be non-empty."
  }
}

variable "routing_grpo_policy_token" {
  description = "Bearer token for the dev GRPO routing policy service."
  type        = string
  default     = null
  sensitive   = true
}

variable "session_worker_pool_image" {
  description = "Cloud Run TypeScript Flue worker pool image for dev."
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/worker-pool"
}


variable "db_migration_image" {
  description = "Database migration image for dev."
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
}

variable "cloud_run_min_instances" {
  description = "Minimum Cloud Run instances in dev."
  type        = number
  default     = 0
}

variable "cloud_run_max_instances" {
  description = "Maximum Cloud Run instances in dev."
  type        = number
  default     = 2
}

variable "routing_cloud_run_min_instances" {
  description = "Minimum Dari routing Cloud Run instances in dev."
  type        = number
  default     = 0
}

variable "routing_cloud_run_max_instances" {
  description = "Maximum Dari routing Cloud Run instances in dev."
  type        = number
  default     = 2
}

variable "supabase_url" {
  description = "Supabase project URL for the dev API service."
  type        = string
  default     = "https://yfvkbiteydpnffwozqhe.supabase.co"
}

variable "supabase_publishable_key" {
  description = "Supabase publishable key for the dev API service."
  type        = string
  default     = "sb_publishable_7jjhnXR4l2hBJKyCQkGs3g_Tb0AR71p"
}

variable "resend_api_key" {
  description = "Resend API key for sending dev organization invitation emails."
  type        = string
  default     = null
  sensitive   = true
}

variable "worker_pool_manual_instance_count" {
  description = "Manual Cloud Run Flue worker pool instance count in dev."
  type        = number
  default     = 1
}

variable "api_hostname" {
  description = "Public hostname for the dev API load balancer."
  type        = string
  default     = "dev-api.dari.dev"
}

variable "routing_hostname" {
  description = "Public hostname for the dev Dari routing load balancer."
  type        = string
  default     = "dev-routing.dari.dev"
}

variable "web_hostname" {
  description = "Public hostname for the dev authenticated app frontend. Set to null to skip provisioning the app frontend backend bucket + managed SSL cert."
  type        = string
  default     = "dev-app.dari.dev"
}

variable "landing_page_hostnames" {
  description = "Public dev hostnames served by the standalone landing page bucket."
  type        = list(string)
  default     = []
}

variable "temporal_cloud_enabled" {
  description = "Whether to manage the dev Temporal Cloud namespace."
  type        = bool
  default     = true
}

variable "temporal_namespace_name" {
  description = "Override for the dev Temporal Cloud namespace name. Defaults to the GCP project ID when null."
  type        = string
  default     = null
}

variable "temporal_namespace_regions" {
  description = "Temporal Cloud region codes for the dev namespace."
  type        = list(string)
  default     = ["gcp-us-central1"]
}

variable "temporal_namespace_retention_days" {
  description = "Workflow retention period in days for the dev Temporal Cloud namespace."
  type        = number
  default     = 14
}

variable "temporal_namespace_delete_protection" {
  description = "Whether to enable delete protection on the dev Temporal Cloud namespace."
  type        = bool
  default     = true
}

variable "temporal_namespace_api_key_auth" {
  description = "Whether to enable API key authentication on the dev Temporal Cloud namespace."
  type        = bool
  default     = true
}

variable "temporal_api_key" {
  description = "Legacy bootstrap Temporal Cloud API key input retained for compatibility with existing CI env vars."
  type        = string
  default     = null
  sensitive   = true
}

variable "manage_runtime_secret_versions" {
  description = "Whether Terraform should create Secret Manager versions containing runtime secret values. Disable in PR plans that intentionally omit runtime provider keys."
  type        = bool
  default     = true
}

variable "e2b_api_key" {
  description = "E2B API key for dev sandbox-backed execution and managed E2B fallback."
  type        = string
  default     = null
  sensitive   = true
}

variable "modal_token" {
  description = "Modal token value (<token_id>:<token_secret>) for dev managed Modal sandbox fallback."
  type        = string
  default     = null
  sensitive   = true
}

variable "fireworks_api_key" {
  description = "Fireworks API key for dev managed Fireworks fallback."
  type        = string
  default     = null
  sensitive   = true
}

variable "openai_api_key" {
  description = "OpenAI API key for dev managed OpenAI fallback."
  type        = string
  default     = null
  sensitive   = true
}

variable "anthropic_api_key" {
  description = "Anthropic API key for dev managed Anthropic fallback."
  type        = string
  default     = null
  sensitive   = true
}

variable "meta_ai_api_key" {
  description = "Meta AI API key for dev managed Meta fallback."
  type        = string
  default     = null
  sensitive   = true
}

variable "stripe_secret_key" {
  description = "Stripe secret key for dev credit purchases."
  type        = string
  default     = null
  sensitive   = true
}

variable "stripe_webhook_secret" {
  description = "Stripe webhook endpoint secret for dev credit purchase fulfillment."
  type        = string
  default     = null
  sensitive   = true
}

variable "stripe_monthly_subscription_price_id" {
  description = "Stripe test-mode recurring Price ID for the $200/mo subscription."
  type        = string
  default     = "price_1TUvK1GSgSt20I56kjoV7QmQ"
}

variable "sentry_dsn_api" {
  description = "Sentry DSN for the dev API service. Not secret; configure through GitHub environment/repository variables."
  type        = string
  default     = null
}

variable "sentry_dsn_worker" {
  description = "Sentry DSN for the dev session worker. Not secret; configure through GitHub environment/repository variables."
  type        = string
  default     = null
}

variable "sentry_dsn_routing" {
  description = "Sentry DSN for the dev routing service. Not secret; configure through GitHub environment/repository variables."
  type        = string
  default     = null
}
