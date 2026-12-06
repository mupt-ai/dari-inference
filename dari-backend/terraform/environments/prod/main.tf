terraform {
  required_version = ">= 1.5.0"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

module "agent_host_stack" {
  source = "../../modules/agent_host_stack"

  api_hostname                              = var.api_hostname
  web_hostname                              = var.web_hostname
  web_backend_bucket_id                     = module.web_frontend.backend_bucket_id
  web_ssl_certificate_id                    = module.web_frontend.ssl_certificate_id
  console_hostnames                         = var.console_hostnames
  console_backend_bucket_id                 = module.console.backend_bucket_id
  console_ssl_certificate_ids               = module.console.ssl_certificate_ids
  link_app_hostnames                        = var.link_app_hostnames
  link_app_backend_bucket_id                = module.link_app.backend_bucket_id
  link_app_ssl_certificate_ids              = module.link_app.ssl_certificate_ids
  landing_page_hostnames                    = var.landing_page_hostnames
  landing_page_backend_bucket_id            = module.landing_page.backend_bucket_id
  landing_page_ssl_certificate_ids          = module.landing_page.ssl_certificate_ids
  business_landing_page_hostnames           = var.business_landing_page_hostnames
  business_landing_page_backend_bucket_id   = module.business_landing_page.backend_bucket_id
  business_landing_page_ssl_certificate_ids = module.business_landing_page.ssl_certificate_ids
  public_eval_sync_image                    = var.public_eval_sync_image
  db_migration_image                        = var.db_migration_image
  cloud_run_image                           = var.cloud_run_image
  cloud_run_max_instances                   = var.cloud_run_max_instances
  cloud_run_min_instances                   = var.cloud_run_min_instances
  api_request_concurrency                   = var.api_request_concurrency
  api_database_pool_size                    = var.api_database_pool_size
  database_connection_budget                = var.database_connection_budget
  routing_request_concurrency               = var.routing_request_concurrency
  routing_hostname                          = var.routing_hostname
  link_relay_hostname                       = var.link_relay_hostname
  routing_cloud_run_image                   = var.routing_cloud_run_image
  link_relay_cloud_run_image                = var.link_relay_cloud_run_image
  routing_cloud_run_max_instances           = var.routing_cloud_run_max_instances
  routing_cloud_run_min_instances           = var.routing_cloud_run_min_instances
  routing_memory_limit                      = var.routing_memory_limit
  routing_grpo_policy_endpoint              = var.routing_grpo_policy_endpoint
  routing_grpo_policy_model                 = var.routing_grpo_policy_model
  routing_grpo_policy_timeout_ms            = var.routing_grpo_policy_timeout_ms
  routing_grpo_policy_token                 = var.routing_grpo_policy_token
  routing_jev_api_key                       = var.routing_jev_api_key
  db_availability_type                      = "ZONAL"
  db_backup_enabled                         = true
  db_deletion_protection                    = true
  db_disk_size_gb                           = 50
  db_edition                                = "ENTERPRISE"
  db_point_in_time_recovery_enabled         = true
  db_tier                                   = var.db_tier
  environment                               = var.environment
  human_database_access_zone                = "us-central1-a"
  human_database_readers_group_email        = "production-db-readers@mupt.ai"
  network_cidr                              = "10.20.0.0/24"
  private_service_cidr_prefix_length        = 16
  project_id                                = var.project_id
  region                                    = var.region
  supabase_publishable_key                  = var.supabase_publishable_key
  resend_api_key                            = var.resend_api_key
  supabase_url                              = var.supabase_url
  secret_names = concat(
    ["OPENAI_API_KEY", "ANTHROPIC_API_KEY", "FIREWORKS_API_KEY", "META_AI_API_KEY", "XAI_API_KEY", "INTERNAL_API_TOKEN", "DARI_ROUTING_GRPO_POLICY_TOKEN", "DARI_ROUTING_JEV_API_KEY"],
    ["DARI_AWS_ASSUME_ROLE_ACCESS_KEY_ID", "DARI_AWS_ASSUME_ROLE_SECRET_ACCESS_KEY"],
    ["E2B_API_KEY", "MODAL_TOKEN"],
    ["SENTRY_DSN_API"],
    ["POSTHOG_API_KEY"],
    ["STRIPE_SECRET_KEY", "STRIPE_WEBHOOK_SECRET"],
  )
  sentry_dsn_api                       = var.sentry_dsn_api
  sentry_dsn_routing                   = var.sentry_dsn_routing
  manage_runtime_secret_versions       = var.manage_runtime_secret_versions
  e2b_api_key                          = var.e2b_api_key
  modal_token                          = var.modal_token
  fireworks_api_key                    = var.fireworks_api_key
  openai_api_key                       = var.openai_api_key
  anthropic_api_key                    = var.anthropic_api_key
  meta_ai_api_key                      = var.meta_ai_api_key
  xai_api_key                          = var.xai_api_key
  posthog_api_key                      = var.posthog_api_key
  stripe_secret_key                    = var.stripe_secret_key
  stripe_webhook_secret                = var.stripe_webhook_secret
  stripe_monthly_subscription_price_id = var.stripe_monthly_subscription_price_id
  stripe_complimentary_coupon_id       = var.stripe_complimentary_coupon_id
  aws_assume_role_principal_arn        = var.aws_assume_role_principal_arn
  aws_assume_role_access_key_id        = var.aws_assume_role_access_key_id
  aws_assume_role_secret_access_key    = var.aws_assume_role_secret_access_key
  vpc_connector_cidr                   = "10.21.0.0/28"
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

# The developer console: a static bundle with the app's single-page fallback.
module "console" {
  source = "../../modules/landing_page_stack"

  project_id              = var.project_id
  region                  = var.region
  environment             = var.environment
  site_name               = "console"
  hostnames               = var.console_hostnames
  manage_project_services = false
}

# Dari for the people using it: a static bundle with the app's single-page fallback.
module "link_app" {
  source = "../../modules/landing_page_stack"

  project_id              = var.project_id
  region                  = var.region
  environment             = var.environment
  site_name               = "link-app"
  hostnames               = var.link_app_hostnames
  manage_project_services = false
}

module "landing_page" {
  source = "../../modules/landing_page_stack"

  project_id                  = var.project_id
  region                      = var.region
  environment                 = var.environment
  hostnames                   = var.landing_page_hostnames
  ssl_certificate_name_prefix = var.landing_page_ssl_certificate_name_prefix
}

module "business_landing_page" {
  source = "../../modules/landing_page_stack"

  project_id              = var.project_id
  region                  = var.region
  environment             = var.environment
  site_name               = "usedari"
  hostnames               = var.business_landing_page_hostnames
  not_found_page          = "404.html"
  manage_project_services = false
}
