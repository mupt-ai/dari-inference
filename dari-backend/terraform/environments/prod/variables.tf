variable "project_id" {
  description = "Prod project ID."
  type        = string
  default     = "dari-agent-host-prod"
}

variable "region" {
  description = "Primary region for prod."
  type        = string
  default     = "us-central1"
}

variable "environment" {
  description = "Environment name."
  type        = string
  default     = "prod"
}

variable "db_tier" {
  description = "Cloud SQL machine tier for prod."
  type        = string
  default     = "db-custom-2-7680"
}

variable "cloud_run_image" {
  description = "Cloud Run image for prod."
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
}

variable "routing_cloud_run_image" {
  description = "Dari routing Cloud Run image for prod."
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
}

variable "routing_grpo_policy_endpoint" {
  description = "HTTPS endpoint for the prod GRPO routing policy service."
  type        = string

  validation {
    condition     = can(regex("^https://[^[:space:]]+$", var.routing_grpo_policy_endpoint))
    error_message = "routing_grpo_policy_endpoint must be a non-empty HTTPS URL."
  }
}

variable "routing_grpo_policy_model" {
  description = "Model identifier served by the prod GRPO routing policy endpoint."
  type        = string

  validation {
    condition     = trimspace(var.routing_grpo_policy_model) != ""
    error_message = "routing_grpo_policy_model must be non-empty."
  }
}

variable "routing_grpo_policy_token" {
  description = "Bearer token for the prod GRPO routing policy service."
  type        = string
  default     = null
  sensitive   = true
}

variable "session_worker_pool_image" {
  description = "Cloud Run TypeScript Flue worker pool image for prod."
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/worker-pool"
}


variable "db_migration_image" {
  description = "Database migration image for prod."
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
}

variable "cloud_run_min_instances" {
  description = "Minimum Cloud Run instances in prod."
  type        = number
  default     = 1
}

variable "cloud_run_max_instances" {
  description = "Maximum Cloud Run instances in prod."
  type        = number
  default     = 4
}

variable "routing_cloud_run_min_instances" {
  description = "Minimum Dari routing Cloud Run instances in prod."
  type        = number
  default     = 1
}

variable "routing_cloud_run_max_instances" {
  description = "Maximum Dari routing Cloud Run instances in prod."
  type        = number
  default     = 4
}

variable "supabase_url" {
  description = "Supabase project URL for the prod API service."
  type        = string
  default     = "https://auth.dari.dev"
}

variable "supabase_publishable_key" {
  description = "Supabase publishable key for the prod API service."
  type        = string
  default     = "sb_publishable_weKof78q7YflbXcsv9KPZA_-YxjoW55"
}

variable "resend_api_key" {
  description = "Resend API key for sending prod organization invitation emails."
  type        = string
  default     = null
  sensitive   = true
}

variable "worker_pool_manual_instance_count" {
  description = "Manual Cloud Run Flue worker pool instance count in prod."
  type        = number
  default     = 3
}

variable "api_hostname" {
  description = "Public hostname for the prod API load balancer."
  type        = string
  default     = "api.dari.dev"
}

variable "routing_hostname" {
  description = "Public hostname for the prod Dari routing load balancer."
  type        = string
  default     = "routing.dari.dev"
}

variable "web_hostname" {
  description = "Public hostname for the prod authenticated app frontend. Set to null to skip provisioning the app frontend backend bucket + managed SSL cert."
  type        = string
  default     = "app.dari.dev"
}

variable "landing_page_hostnames" {
  description = "Public prod hostnames served by the standalone landing page bucket."
  type        = list(string)
  default     = ["dari.dev", "www.dari.dev"]
}

variable "landing_page_ssl_certificate_name_prefix" {
  description = "Managed SSL certificate name prefix for landing page hostnames. Defaults to the previous web prefix so existing certificates can move modules without replacement."
  type        = string
  default     = "agent-host-web-prod-lb"
}

variable "web_ssl_certificate_name" {
  description = "Managed SSL certificate resource name for the prod web frontend. Change this when changing web_hostname so Terraform can create the replacement certificate before detaching and deleting the previous certificate."
  type        = string
  default     = "agent-host-web-prod-lb-app-dari-dev-cert"
}

variable "temporal_cloud_enabled" {
  description = "Whether to manage the prod Temporal Cloud namespace."
  type        = bool
  default     = true
}

variable "temporal_namespace_name" {
  description = "Override for the prod Temporal Cloud namespace name. Defaults to the GCP project ID when null."
  type        = string
  default     = null
}

variable "temporal_namespace_regions" {
  description = "Temporal Cloud region codes for the prod namespace."
  type        = list(string)
  default     = ["gcp-us-central1"]
}

variable "temporal_namespace_retention_days" {
  description = "Workflow retention period in days for the prod Temporal Cloud namespace."
  type        = number
  default     = 14
}

variable "temporal_namespace_delete_protection" {
  description = "Whether to enable delete protection on the prod Temporal Cloud namespace."
  type        = bool
  default     = true
}

variable "temporal_namespace_api_key_auth" {
  description = "Whether to enable API key authentication on the prod Temporal Cloud namespace."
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
  description = "E2B API key for prod sandbox-backed execution and managed E2B fallback."
  type        = string
  default     = null
  sensitive   = true
}

variable "modal_token" {
  description = "Modal token value (<token_id>:<token_secret>) for prod managed Modal sandbox fallback."
  type        = string
  default     = null
  sensitive   = true
}

variable "fireworks_api_key" {
  description = "Fireworks API key for prod managed Fireworks fallback."
  type        = string
  default     = null
  sensitive   = true
}

variable "openai_api_key" {
  description = "OpenAI API key for prod managed OpenAI fallback."
  type        = string
  default     = null
  sensitive   = true
}

variable "anthropic_api_key" {
  description = "Anthropic API key for prod managed Anthropic fallback."
  type        = string
  default     = null
  sensitive   = true
}

variable "meta_ai_api_key" {
  description = "Meta AI API key for prod managed Meta fallback."
  type        = string
  default     = null
  sensitive   = true
}

variable "stripe_secret_key" {
  description = "Stripe secret key for prod credit purchases."
  type        = string
  default     = null
  sensitive   = true
}

variable "stripe_webhook_secret" {
  description = "Stripe webhook endpoint secret for prod credit purchase fulfillment."
  type        = string
  default     = null
  sensitive   = true
}

variable "stripe_monthly_subscription_price_id" {
  description = "Stripe prod recurring Price ID for the $200/mo subscription."
  type        = string
  default     = "price_1TUv3CK02ZQnX56eBc5EMdaG"
}

variable "sentry_dsn_api" {
  description = "Sentry DSN for the prod API service. Not secret; configure through GitHub environment/repository variables."
  type        = string
  default     = null
}

variable "sentry_dsn_worker" {
  description = "Sentry DSN for the prod session worker. Not secret; configure through GitHub environment/repository variables."
  type        = string
  default     = null
}

variable "sentry_dsn_routing" {
  description = "Sentry DSN for the prod routing service. Not secret; configure through GitHub environment/repository variables."
  type        = string
  default     = null
}

variable "posthog_api_key" {
  description = "PostHog project API key for prod telemetry emission. Setting this enables emission; leave null to keep telemetry off."
  type        = string
  default     = null
  sensitive   = true
}
