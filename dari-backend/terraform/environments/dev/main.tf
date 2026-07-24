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

locals {
  router_trace_artifacts_bucket_name    = "${var.project_id}-router-trace-artifacts"
  router_trace_artifacts_retention_days = 60
}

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
  db_deletion_protection             = false
  db_disk_size_gb                    = 20
  db_edition                         = "ENTERPRISE"
  db_point_in_time_recovery_enabled  = false
  db_tier                            = var.db_tier
  environment                        = var.environment
  network_cidr                       = "10.10.0.0/24"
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
  vpc_connector_cidr       = "10.11.0.0/28"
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

module "web_frontend" {
  source = "../../modules/web_frontend_stack"

  project_id   = var.project_id
  region       = var.region
  environment  = var.environment
  web_hostname = var.web_hostname
}

module "landing_page" {
  source = "../../modules/landing_page_stack"

  project_id  = var.project_id
  region      = var.region
  environment = var.environment
  hostnames   = var.landing_page_hostnames
}

resource "google_storage_bucket" "router_trace_artifacts" {
  name                        = local.router_trace_artifacts_bucket_name
  project                     = var.project_id
  location                    = var.region
  storage_class               = "STANDARD"
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = false

  labels = {
    env     = var.environment
    purpose = "router_trace_artifacts"
  }

  versioning {
    enabled = true
  }

  lifecycle_rule {
    action {
      type = "Delete"
    }

    condition {
      age = local.router_trace_artifacts_retention_days
    }
  }

  lifecycle_rule {
    action {
      type = "Delete"
    }

    condition {
      num_newer_versions = 3
    }
  }

  # The stack module enables storage.googleapis.com; keep this dev-only bucket
  # in the dev root without declaring the same project service twice.
  depends_on = [module.agent_host_stack]
}
