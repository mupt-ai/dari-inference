terraform {
  required_version = ">= 1.5.0"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
    temporalcloud = {
      source  = "temporalio/temporalcloud"
      version = "~> 1.3"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

provider "temporalcloud" {}

module "agent_host_stack" {
  source = "../../modules/agent_host_stack"

  api_hostname                       = var.api_hostname
  web_hostname                       = var.web_hostname
  web_backend_bucket_id              = module.web_frontend.backend_bucket_id
  web_ssl_certificate_id             = module.web_frontend.ssl_certificate_id
  landing_page_hostnames             = var.landing_page_hostnames
  landing_page_backend_bucket_id     = module.landing_page.backend_bucket_id
  landing_page_ssl_certificate_ids   = module.landing_page.ssl_certificate_ids
  db_migration_image                 = var.db_migration_image
  cloud_run_image                    = var.cloud_run_image
  cloud_run_max_instances            = var.cloud_run_max_instances
  cloud_run_min_instances            = var.cloud_run_min_instances
  routing_hostname                   = var.routing_hostname
  routing_cloud_run_image            = var.routing_cloud_run_image
  routing_cloud_run_max_instances    = var.routing_cloud_run_max_instances
  routing_cloud_run_min_instances    = var.routing_cloud_run_min_instances
  routing_grpo_policy_endpoint       = var.routing_grpo_policy_endpoint
  routing_grpo_policy_model          = var.routing_grpo_policy_model
  routing_grpo_policy_token          = var.routing_grpo_policy_token
  session_worker_pool_image          = var.session_worker_pool_image
  worker_pool_manual_instance_count  = var.worker_pool_manual_instance_count
  db_availability_type               = "ZONAL"
  db_backup_enabled                  = true
  db_deletion_protection             = true
  db_disk_size_gb                    = 50
  db_edition                         = "ENTERPRISE"
  db_point_in_time_recovery_enabled  = true
  db_tier                            = var.db_tier
  environment                        = var.environment
  network_cidr                       = "10.20.0.0/24"
  private_service_cidr_prefix_length = 16
  project_id                         = var.project_id
  region                             = var.region
  supabase_publishable_key           = var.supabase_publishable_key
  resend_api_key                     = var.resend_api_key
  supabase_url                       = var.supabase_url
  secret_names = concat(
    ["OPENAI_API_KEY", "ANTHROPIC_API_KEY", "FIREWORKS_API_KEY", "META_AI_API_KEY", "INTERNAL_API_TOKEN", "DARI_ROUTING_GRPO_POLICY_TOKEN"],
    ["E2B_API_KEY", "MODAL_TOKEN", "PREPARED_RUNTIME_REGISTRY_SERVICE_ACCOUNT_JSON"],
    ["SENTRY_DSN_API", "SENTRY_DSN_WORKER"],
    ["POSTHOG_API_KEY"],
    ["STRIPE_SECRET_KEY", "STRIPE_WEBHOOK_SECRET"],
    var.temporal_namespace_api_key_auth ? ["TEMPORAL_API_KEY"] : [],
  )
  sentry_dsn_api                       = var.sentry_dsn_api
  sentry_dsn_routing                   = var.sentry_dsn_routing
  sentry_dsn_worker                    = var.sentry_dsn_worker
  manage_runtime_secret_versions       = var.manage_runtime_secret_versions
  e2b_api_key                          = var.e2b_api_key
  modal_token                          = var.modal_token
  fireworks_api_key                    = var.fireworks_api_key
  openai_api_key                       = var.openai_api_key
  anthropic_api_key                    = var.anthropic_api_key
  meta_ai_api_key                      = var.meta_ai_api_key
  posthog_api_key                      = var.posthog_api_key
  stripe_secret_key                    = var.stripe_secret_key
  stripe_webhook_secret                = var.stripe_webhook_secret
  stripe_monthly_subscription_price_id = var.stripe_monthly_subscription_price_id
  temporal_address                     = try(module.temporal_cloud_namespace[0].grpc_endpoint, null)
  temporal_api_key = (
    var.temporal_namespace_api_key_auth
    ? try(module.temporal_cloud_namespace[0].runtime_api_key_token, null)
    : null
  )
  # Temporal Cloud SDK auth expects the fully qualified namespace ID.
  temporal_namespace       = try(module.temporal_cloud_namespace[0].id, null)
  temporal_require_api_key = var.temporal_namespace_api_key_auth
  temporal_task_queue      = "dari-sessions-${var.environment}"
  vpc_connector_cidr       = "10.21.0.0/28"
}

module "temporal_cloud_namespace" {
  count = var.temporal_cloud_enabled ? 1 : 0

  source = "../../modules/temporal_cloud_namespace"

  api_key_auth             = var.temporal_namespace_api_key_auth
  enable_delete_protection = var.temporal_namespace_delete_protection
  namespace_name           = coalesce(var.temporal_namespace_name, var.project_id)
  regions                  = var.temporal_namespace_regions
  retention_days           = var.temporal_namespace_retention_days
}

moved {
  from = module.web_frontend.google_compute_managed_ssl_certificate.additional_web_lb["dari.dev"]
  to   = module.landing_page.google_compute_managed_ssl_certificate.landing_page["dari.dev"]
}

moved {
  from = module.web_frontend.google_compute_managed_ssl_certificate.additional_web_lb["www.dari.dev"]
  to   = module.landing_page.google_compute_managed_ssl_certificate.landing_page["www.dari.dev"]
}

module "web_frontend" {
  source = "../../modules/web_frontend_stack"

  project_id               = var.project_id
  region                   = var.region
  environment              = var.environment
  web_hostname             = var.web_hostname
  web_ssl_certificate_name = var.web_ssl_certificate_name
}

module "landing_page" {
  source = "../../modules/landing_page_stack"

  project_id                  = var.project_id
  region                      = var.region
  environment                 = var.environment
  hostnames                   = var.landing_page_hostnames
  ssl_certificate_name_prefix = var.landing_page_ssl_certificate_name_prefix
}
