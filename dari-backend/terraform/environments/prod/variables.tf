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

variable "link_relay_cloud_run_image" {
  description = "Dari Link relay Cloud Run image for prod: a routing image."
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
  description = "Bearer token for the prod GRPO routing policy service."
  type        = string
  default     = null
  sensitive   = true
}

variable "routing_jev_api_key" {
  description = "API key for the prod TypeSafe Jev selector."
  type        = string
  default     = null
  sensitive   = true
}

variable "db_migration_image" {
  description = "Database migration image for prod."
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
}

variable "public_eval_sync_image" {
  description = "Public benchmark sync image for prod."
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
}

variable "cloud_run_min_instances" {
  description = "Minimum Cloud Run instances in prod. Two, so a scale-up under load isn't served by a lone instance while new ones cold start."
  type        = number
  default     = 2
}

variable "cloud_run_max_instances" {
  description = "Maximum API instances in prod; bounded by the rollout DB connection budget."
  type        = number
  default     = 8
}

variable "routing_cloud_run_min_instances" {
  description = "Minimum Dari routing Cloud Run instances in prod."
  type        = number
  default     = 1
}

variable "routing_memory_limit" {
  description = "Memory limit for each Dari routing Cloud Run instance in prod."
  type        = string
  default     = "1Gi"
}

variable "routing_cloud_run_max_instances" {
  description = "Maximum Dari routing Cloud Run instances in prod (no direct DB connections)."
  type        = number
  default     = 16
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

variable "link_relay_hostname" {
  description = "Public hostname users' computers connect to the prod Dari Link relay at."
  type        = string
  default     = "relay.dari.dev"
}

variable "web_hostname" {
  description = "Public hostname for the prod authenticated app frontend. Set to null to skip provisioning the app frontend backend bucket + managed SSL cert."
  type        = string
  default     = "app.dari.dev"
}

variable "console_hostnames" {
  description = "Public prod hostnames served by the developer console bucket."
  type        = list(string)
  default     = ["console.dari.dev"]
}

variable "link_app_hostnames" {
  description = "Public prod hostnames served by the consumer app (Plans & Keys, Connected Apps) bucket."
  type        = list(string)
  default     = ["link.dari.dev"]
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

variable "business_landing_page_hostnames" {
  description = "Public prod hostnames served by the usedari.com landing page bucket."
  type        = list(string)
  default     = ["usedari.com", "www.usedari.com"]
}

variable "web_ssl_certificate_name" {
  description = "Managed SSL certificate resource name for the prod web frontend. Change this when changing web_hostname so Terraform can create the replacement certificate before detaching and deleting the previous certificate."
  type        = string
  default     = "agent-host-web-prod-lb-app-dari-dev-cert"
}

variable "manage_runtime_secret_versions" {
  description = "Whether Terraform should create Secret Manager versions containing runtime secret values. Disable in PR plans that intentionally omit runtime provider keys."
  type        = bool
  default     = true
}

variable "e2b_api_key" {
  description = "E2B API key retained in Secret Manager for the prod environment; not consumed by any running service."
  type        = string
  default     = null
  sensitive   = true
}

variable "modal_token" {
  description = "Modal token (<token_id>:<token_secret>) retained in Secret Manager for the prod environment; not consumed by any running service."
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

variable "xai_api_key" {
  description = "xAI API key for prod managed xAI fallback."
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
  description = "Stripe prod recurring Price ID for the Autorouting plan. The plan is $20/mo."
  type        = string
  default     = "price_1UH2zoK02ZQnX56eQYHcvATo"
}

variable "stripe_complimentary_coupon_id" {
  description = "Stripe prod Coupon ID for complimentary Pro subscriptions."
  type        = string
  default     = "dari_complimentary_pro"
}

variable "sentry_dsn_api" {
  description = "Sentry DSN for the prod API service. Not secret; configure through GitHub environment/repository variables."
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

variable "aws_assume_role_principal_arn" {
  description = "ARN of the prod routing AWS principal that assumes customer Bedrock roles. Not secret; null hides the AWS Role credential type."
  type        = string
  default     = null
}

variable "aws_assume_role_access_key_id" {
  description = "Access key ID for the prod routing AWS principal."
  type        = string
  default     = null
  sensitive   = true
}

variable "aws_assume_role_secret_access_key" {
  description = "Secret access key for the prod routing AWS principal."
  type        = string
  default     = null
  sensitive   = true
}
