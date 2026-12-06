terraform {
  required_version = ">= 1.5.0"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.7"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

data "google_project" "current" {
  project_id = var.project_id
}

locals {
  api_service_name                    = "agent-host-api"
  routing_service_name                = "dari-routing"
  db_migration_job_name               = "agent-host-db-migrate"
  public_eval_sync_job_name           = "agent-host-public-eval-sync"
  public_eval_sync_scheduled_job_name = "agent-host-public-eval-sync-scheduled"
  public_eval_sync_scheduler_name     = "agent-host-public-eval-sync-daily"
  eval_sync_scheduler_account_id      = "agent-host-eval-sync-sched"
  cloud_scheduler_service_agent_email = "service-${data.google_project.current.number}@gcp-sa-cloudscheduler.iam.gserviceaccount.com"
  artifact_registry_repo_id           = "agent-host"
  api_service_account_id              = "agent-host-api"
  routing_service_account_id          = "dari-routing"
  worker_service_account_id           = "agent-host-worker"
  cloud_sql_instance_name             = "agent-host-postgres"
  cloud_sql_database_name             = "agent_host"
  cloud_sql_app_user_name             = "agent_host_app"
  credentials_key_ring_name           = "agent-host-credentials"
  credentials_crypto_key_name         = "runtime-credentials"
  db_password_secret_name             = "agent-host-database-password"
  resend_api_key_secret_name          = "agent-host-resend-api-key"
  network_name                        = "agent-host-network"
  subnet_name                         = "agent-host-subnet"
  connector_name                      = "agent-host-vpc-connector"
  private_service_range_name          = "agent-host-private-services"
  app_bucket_name                     = "${var.project_id}-agent-host-data"
  routing_logs_bucket_name            = "${var.project_id}-dari-routing-logs"
  api_lb_prefix                       = "agent-host-api-${var.environment}-lb"
  api_lb_ip_name                      = "${local.api_lb_prefix}-ip"
  api_lb_neg_name                     = "${local.api_lb_prefix}-neg"
  api_lb_backend_name                 = "${local.api_lb_prefix}-backend"
  api_lb_certificate_name             = "${local.api_lb_prefix}-cert"
  routing_lb_configured               = var.api_hostname != null && var.routing_hostname != null
  routing_lb_neg_name                 = "${local.api_lb_prefix}-routing-neg"
  routing_lb_backend_name             = "${local.api_lb_prefix}-routing-backend"
  routing_lb_certificate_name         = "${local.api_lb_prefix}-routing-cert"
  api_lb_url_map_name                 = "${local.api_lb_prefix}-url-map"
  api_lb_http_redirect_name           = "${local.api_lb_prefix}-http-redirect"
  api_lb_https_proxy_name             = "${local.api_lb_prefix}-https-proxy"
  api_lb_http_proxy_name              = "${local.api_lb_prefix}-http-proxy"
  api_lb_https_rule_name              = "${local.api_lb_prefix}-https-forwarding-rule"
  api_lb_http_rule_name               = "${local.api_lb_prefix}-http-forwarding-rule"
  public_routing_base_url             = local.routing_lb_configured ? "https://${var.routing_hostname}" : null
  web_origin                          = var.web_hostname == null ? null : "https://${var.web_hostname}"
  web_hostnames                       = var.web_hostname == null ? [] : [var.web_hostname]
  web_origins                         = [for hostname in local.web_hostnames : "https://${hostname}"]
  landing_page_hostnames              = distinct(var.landing_page_hostnames)
  landing_page_origins                = [for hostname in local.landing_page_hostnames : "https://${hostname}"]
  landing_page_lb_configured          = var.landing_page_backend_bucket_id != null && length(local.landing_page_hostnames) > 0
  business_landing_page_hostnames     = distinct(var.business_landing_page_hostnames)
  business_landing_page_lb_configured = var.business_landing_page_backend_bucket_id != null && length(local.business_landing_page_hostnames) > 0
  console_hostnames                   = distinct(var.console_hostnames)
  console_origins                     = [for hostname in local.console_hostnames : "https://${hostname}"]
  console_lb_configured               = var.console_backend_bucket_id != null && length(local.console_hostnames) > 0
  link_app_hostnames                  = distinct(var.link_app_hostnames)
  link_app_origins                    = [for hostname in local.link_app_hostnames : "https://${hostname}"]
  link_app_lb_configured              = var.link_app_backend_bucket_id != null && length(local.link_app_hostnames) > 0
  effective_cors_allow_origins = distinct(concat(
    local.web_origins,
    local.console_origins,
    local.link_app_origins,
    local.landing_page_origins,
    var.additional_cors_allow_origins,
  ))
  supabase_configured                  = var.supabase_url != null && var.supabase_publishable_key != null
  resend_invitation_email_configured   = var.resend_api_key != null && var.resend_api_key != ""
  e2b_runtime_uses_api_key             = var.e2b_api_key != null && var.e2b_api_key != ""
  modal_runtime_uses_token             = var.modal_token != null && var.modal_token != ""
  fireworks_runtime_uses_api_key       = var.fireworks_api_key != null && var.fireworks_api_key != ""
  openai_runtime_uses_api_key          = var.openai_api_key != null && var.openai_api_key != ""
  routing_selector_uses_openai_secret  = contains(var.secret_names, "OPENAI_API_KEY")
  routing_grpo_policy_uses_token       = contains(var.secret_names, "DARI_ROUTING_GRPO_POLICY_TOKEN")
  routing_grpo_policy_token_configured = var.routing_grpo_policy_token != null && var.routing_grpo_policy_token != ""
  routing_jev_uses_api_key             = contains(var.secret_names, "DARI_ROUTING_JEV_API_KEY")
  routing_jev_api_key_configured       = var.routing_jev_api_key != null && var.routing_jev_api_key != ""
  routing_jev_api_key_mounted          = local.routing_jev_uses_api_key && (local.routing_jev_api_key_configured || !var.manage_runtime_secret_versions)
  aws_assume_role_uses_secrets         = contains(var.secret_names, "DARI_AWS_ASSUME_ROLE_ACCESS_KEY_ID") && contains(var.secret_names, "DARI_AWS_ASSUME_ROLE_SECRET_ACCESS_KEY")
  aws_assume_role_keys_configured      = var.aws_assume_role_access_key_id != null && var.aws_assume_role_access_key_id != "" && var.aws_assume_role_secret_access_key != null && var.aws_assume_role_secret_access_key != ""
  aws_assume_role_principal_configured = var.aws_assume_role_principal_arn != null && var.aws_assume_role_principal_arn != ""
  # Bind routing AssumeRole secrets only when a version will exist: Terraform writes one from the keys, or versions are managed out of band.
  aws_assume_role_secrets_mounted        = local.aws_assume_role_uses_secrets && (local.aws_assume_role_keys_configured || !var.manage_runtime_secret_versions)
  anthropic_runtime_uses_api_key         = var.anthropic_api_key != null && var.anthropic_api_key != ""
  meta_runtime_uses_api_key              = var.meta_ai_api_key != null && var.meta_ai_api_key != ""
  xai_runtime_uses_api_key               = var.xai_api_key != null && var.xai_api_key != ""
  posthog_runtime_uses_api_key           = var.posthog_api_key != null && var.posthog_api_key != ""
  stripe_runtime_configured              = var.stripe_secret_key != null && var.stripe_secret_key != ""
  stripe_webhook_configured              = var.stripe_webhook_secret != null && var.stripe_webhook_secret != ""
  stripe_monthly_subscription_configured = var.stripe_monthly_subscription_price_id != null && var.stripe_monthly_subscription_price_id != ""
  stripe_complimentary_coupon_configured = var.stripe_complimentary_coupon_id != null && var.stripe_complimentary_coupon_id != ""
  sentry_api_dsn_configured              = var.sentry_dsn_api != null
  sentry_routing_dsn_configured          = var.sentry_dsn_routing != null

  required_services = toset(concat(
    [
      "artifactregistry.googleapis.com",
      "cloudbuild.googleapis.com",
      "cloudresourcemanager.googleapis.com",
      "cloudscheduler.googleapis.com",
      "cloudtasks.googleapis.com",
      "cloudkms.googleapis.com",
      "compute.googleapis.com",
      "iam.googleapis.com",
      "run.googleapis.com",
      "secretmanager.googleapis.com",
      "servicenetworking.googleapis.com",
      "sqladmin.googleapis.com",
      "storage.googleapis.com",
      "vpcaccess.googleapis.com",
    ],
    var.human_database_readers_group_email == null ? [] : [
      "iap.googleapis.com",
      "oslogin.googleapis.com",
    ],
  ))
}

resource "google_project_service" "required" {
  for_each           = local.required_services
  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

resource "google_compute_network" "main" {
  name                    = local.network_name
  project                 = var.project_id
  auto_create_subnetworks = false

  depends_on = [google_project_service.required]
}

resource "google_compute_subnetwork" "main" {
  name          = local.subnet_name
  project       = var.project_id
  region        = var.region
  network       = google_compute_network.main.id
  ip_cidr_range = var.network_cidr
}

resource "google_compute_global_address" "private_service_range" {
  name          = local.private_service_range_name
  project       = var.project_id
  purpose       = "VPC_PEERING"
  address_type  = "INTERNAL"
  prefix_length = var.private_service_cidr_prefix_length
  network       = google_compute_network.main.id
}

resource "google_service_networking_connection" "private_vpc_connection" {
  network                 = google_compute_network.main.id
  service                 = "servicenetworking.googleapis.com"
  reserved_peering_ranges = [google_compute_global_address.private_service_range.name]
}

resource "google_vpc_access_connector" "main" {
  name          = local.connector_name
  project       = var.project_id
  region        = var.region
  network       = google_compute_network.main.name
  ip_cidr_range = var.vpc_connector_cidr

  min_instances = 2
  max_instances = 3

  depends_on = [google_project_service.required]
}

resource "google_artifact_registry_repository" "main" {
  project       = var.project_id
  location      = var.region
  repository_id = local.artifact_registry_repo_id
  format        = "DOCKER"
  description   = "Docker images for Agent Host (${var.environment})."

  depends_on = [google_project_service.required]
}

resource "google_storage_bucket" "app_data" {
  name                        = local.app_bucket_name
  project                     = var.project_id
  location                    = var.region
  storage_class               = "STANDARD"
  uniform_bucket_level_access = true

  versioning {
    enabled = true
  }

  depends_on = [google_project_service.required]
}

# Routing log blobs are write-once and never mutated, so versioning (unlike
# app_data) would only duplicate storage; no lifecycle rule because blobs are
# retained indefinitely by design.
resource "google_storage_bucket" "routing_logs" {
  name                        = local.routing_logs_bucket_name
  project                     = var.project_id
  location                    = var.region
  storage_class               = "STANDARD"
  uniform_bucket_level_access = true

  depends_on = [google_project_service.required]
}

resource "google_secret_manager_secret" "runtime" {
  for_each = toset(var.secret_names)

  project   = var.project_id
  secret_id = each.value

  replication {
    auto {}
  }

  depends_on = [google_project_service.required]
}

resource "google_secret_manager_secret" "database_password" {
  project   = var.project_id
  secret_id = local.db_password_secret_name

  replication {
    auto {}
  }

  depends_on = [google_project_service.required]
}

resource "google_secret_manager_secret" "resend_api_key" {
  count = local.resend_invitation_email_configured ? 1 : 0

  project   = var.project_id
  secret_id = local.resend_api_key_secret_name

  replication {
    auto {}
  }

  depends_on = [google_project_service.required]
}

resource "random_password" "database_password" {
  length  = 32
  special = false
}

resource "random_password" "routing_internal_token" {
  length  = 32
  special = false
}

# Signs the Dari Link pages' cookies on every routing instance.
resource "random_password" "link_session_secret" {
  length  = 48
  special = false
}

resource "google_service_account" "api" {
  account_id   = local.api_service_account_id
  display_name = "Agent Host API (${var.environment})"
  description  = "Runtime identity used by the Cloud Run API service."
  project      = var.project_id

  depends_on = [google_project_service.required]
}

resource "google_service_account" "worker" {
  account_id   = local.worker_service_account_id
  display_name = "Agent Host worker (${var.environment})"
  description  = "Runtime identity used by the Cloud Run worker pools and db migration job."
  project      = var.project_id

  depends_on = [google_project_service.required]
}

resource "google_storage_bucket_iam_member" "api_bucket_access" {
  bucket = google_storage_bucket.app_data.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.api.email}"
}

resource "google_storage_bucket_iam_member" "api_routing_logs_bucket_access" {
  bucket = google_storage_bucket.routing_logs.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.api.email}"
}

resource "google_storage_bucket_iam_member" "worker_bucket_access" {
  bucket = google_storage_bucket.app_data.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.worker.email}"
}

resource "google_project_iam_member" "api_cloudsql_client" {
  project = var.project_id
  role    = "roles/cloudsql.client"
  member  = "serviceAccount:${google_service_account.api.email}"
}

resource "google_project_iam_member" "worker_cloudsql_client" {
  project = var.project_id
  role    = "roles/cloudsql.client"
  member  = "serviceAccount:${google_service_account.worker.email}"
}

resource "google_service_account_iam_member" "api_self_token_creator" {
  service_account_id = google_service_account.api.name
  role               = "roles/iam.serviceAccountTokenCreator"
  member             = "serviceAccount:${google_service_account.api.email}"
}

resource "google_secret_manager_secret_iam_member" "api_secret_access" {
  for_each = google_secret_manager_secret.runtime

  project   = var.project_id
  secret_id = each.value.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.api.email}"
}

resource "google_secret_manager_secret_iam_member" "worker_secret_access" {
  for_each = google_secret_manager_secret.runtime

  project   = var.project_id
  secret_id = each.value.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.worker.email}"
}

resource "google_secret_manager_secret_iam_member" "api_database_password_access" {
  project   = var.project_id
  secret_id = google_secret_manager_secret.database_password.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.api.email}"
}

resource "google_secret_manager_secret_iam_member" "api_resend_api_key_access" {
  count = local.resend_invitation_email_configured ? 1 : 0

  project   = var.project_id
  secret_id = google_secret_manager_secret.resend_api_key[0].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.api.email}"
}

resource "google_secret_manager_secret_iam_member" "worker_database_password_access" {
  project   = var.project_id
  secret_id = google_secret_manager_secret.database_password.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.worker.email}"
}

resource "google_kms_key_ring" "credentials" {
  name     = local.credentials_key_ring_name
  location = var.region
  project  = var.project_id

  depends_on = [google_project_service.required]
}

resource "google_kms_crypto_key" "credentials" {
  name            = local.credentials_crypto_key_name
  key_ring        = google_kms_key_ring.credentials.id
  rotation_period = "7776000s"

  purpose = "ENCRYPT_DECRYPT"
}

resource "google_kms_crypto_key_iam_member" "api_credentials_access" {
  crypto_key_id = google_kms_crypto_key.credentials.id
  role          = "roles/cloudkms.cryptoKeyEncrypterDecrypter"
  member        = "serviceAccount:${google_service_account.api.email}"
}

resource "google_kms_crypto_key_iam_member" "worker_credentials_access" {
  crypto_key_id = google_kms_crypto_key.credentials.id
  role          = "roles/cloudkms.cryptoKeyEncrypterDecrypter"
  member        = "serviceAccount:${google_service_account.worker.email}"
}

resource "google_sql_database_instance" "postgres" {
  project             = var.project_id
  name                = local.cloud_sql_instance_name
  region              = var.region
  database_version    = "POSTGRES_16"
  deletion_protection = var.db_deletion_protection

  settings {
    edition           = var.db_edition
    tier              = var.db_tier
    availability_type = var.db_availability_type
    disk_size         = var.db_disk_size_gb
    disk_type         = "PD_SSD"

    backup_configuration {
      enabled                        = var.db_backup_enabled
      point_in_time_recovery_enabled = var.db_point_in_time_recovery_enabled
    }

    insights_config {
      query_insights_enabled  = true
      query_plans_per_minute  = 5
      query_string_length     = 4500
      record_application_tags = true
      record_client_address   = false
    }

    dynamic "database_flags" {
      for_each = var.human_database_readers_group_email == null ? [] : [true]

      content {
        name  = "cloudsql.iam_authentication"
        value = "on"
      }
    }

    ip_configuration {
      ipv4_enabled                                  = false
      private_network                               = google_compute_network.main.id
      enable_private_path_for_google_cloud_services = true
    }
  }

  depends_on = [google_service_networking_connection.private_vpc_connection]
}

resource "google_sql_database" "app" {
  project  = var.project_id
  name     = local.cloud_sql_database_name
  instance = google_sql_database_instance.postgres.name
}

resource "google_sql_user" "app" {
  project  = var.project_id
  instance = google_sql_database_instance.postgres.name
  name     = local.cloud_sql_app_user_name
  password = random_password.database_password.result
}

resource "google_secret_manager_secret_version" "database_password" {
  secret      = google_secret_manager_secret.database_password.id
  secret_data = random_password.database_password.result
}

resource "google_secret_manager_secret_version" "resend_api_key" {
  count = var.manage_runtime_secret_versions && local.resend_invitation_email_configured ? 1 : 0

  secret      = google_secret_manager_secret.resend_api_key[0].id
  secret_data = var.resend_api_key
}

resource "google_secret_manager_secret_version" "e2b_api_key" {
  count = var.manage_runtime_secret_versions && local.e2b_runtime_uses_api_key ? 1 : 0

  secret      = google_secret_manager_secret.runtime["E2B_API_KEY"].id
  secret_data = var.e2b_api_key
}

resource "google_secret_manager_secret_version" "modal_token" {
  count = var.manage_runtime_secret_versions && local.modal_runtime_uses_token ? 1 : 0

  secret      = google_secret_manager_secret.runtime["MODAL_TOKEN"].id
  secret_data = var.modal_token
}

resource "google_secret_manager_secret_version" "fireworks_api_key" {
  count = var.manage_runtime_secret_versions && local.fireworks_runtime_uses_api_key ? 1 : 0

  secret      = google_secret_manager_secret.runtime["FIREWORKS_API_KEY"].id
  secret_data = var.fireworks_api_key
}

resource "google_secret_manager_secret_version" "openai_api_key" {
  count = var.manage_runtime_secret_versions && local.openai_runtime_uses_api_key ? 1 : 0

  secret      = google_secret_manager_secret.runtime["OPENAI_API_KEY"].id
  secret_data = var.openai_api_key
}

resource "google_secret_manager_secret_version" "routing_grpo_policy_token" {
  count = var.manage_runtime_secret_versions && local.routing_grpo_policy_uses_token && local.routing_grpo_policy_token_configured ? 1 : 0

  secret      = google_secret_manager_secret.runtime["DARI_ROUTING_GRPO_POLICY_TOKEN"].id
  secret_data = var.routing_grpo_policy_token
}

resource "google_secret_manager_secret_version" "routing_jev_api_key" {
  count = var.manage_runtime_secret_versions && local.routing_jev_uses_api_key && local.routing_jev_api_key_configured ? 1 : 0

  secret      = google_secret_manager_secret.runtime["DARI_ROUTING_JEV_API_KEY"].id
  secret_data = var.routing_jev_api_key
}

resource "google_secret_manager_secret_version" "aws_assume_role_access_key_id" {
  count = var.manage_runtime_secret_versions && local.aws_assume_role_uses_secrets && local.aws_assume_role_keys_configured ? 1 : 0

  secret      = google_secret_manager_secret.runtime["DARI_AWS_ASSUME_ROLE_ACCESS_KEY_ID"].id
  secret_data = var.aws_assume_role_access_key_id
}

resource "google_secret_manager_secret_version" "aws_assume_role_secret_access_key" {
  count = var.manage_runtime_secret_versions && local.aws_assume_role_uses_secrets && local.aws_assume_role_keys_configured ? 1 : 0

  secret      = google_secret_manager_secret.runtime["DARI_AWS_ASSUME_ROLE_SECRET_ACCESS_KEY"].id
  secret_data = var.aws_assume_role_secret_access_key
}

resource "google_secret_manager_secret_version" "anthropic_api_key" {
  count = var.manage_runtime_secret_versions && local.anthropic_runtime_uses_api_key ? 1 : 0

  secret      = google_secret_manager_secret.runtime["ANTHROPIC_API_KEY"].id
  secret_data = var.anthropic_api_key
}

resource "google_secret_manager_secret_version" "meta_ai_api_key" {
  count = var.manage_runtime_secret_versions && local.meta_runtime_uses_api_key ? 1 : 0

  secret      = google_secret_manager_secret.runtime["META_AI_API_KEY"].id
  secret_data = var.meta_ai_api_key
}

resource "google_secret_manager_secret_version" "xai_api_key" {
  count = var.manage_runtime_secret_versions && local.xai_runtime_uses_api_key ? 1 : 0

  secret      = google_secret_manager_secret.runtime["XAI_API_KEY"].id
  secret_data = var.xai_api_key
}

resource "google_secret_manager_secret_version" "posthog_api_key" {
  count = var.manage_runtime_secret_versions && local.posthog_runtime_uses_api_key ? 1 : 0

  secret      = google_secret_manager_secret.runtime["POSTHOG_API_KEY"].id
  secret_data = var.posthog_api_key
}

resource "google_secret_manager_secret_version" "stripe_secret_key" {
  count = var.manage_runtime_secret_versions && local.stripe_runtime_configured ? 1 : 0

  secret      = google_secret_manager_secret.runtime["STRIPE_SECRET_KEY"].id
  secret_data = var.stripe_secret_key
}

resource "google_secret_manager_secret_version" "stripe_webhook_secret" {
  count = var.manage_runtime_secret_versions && local.stripe_webhook_configured ? 1 : 0

  secret      = google_secret_manager_secret.runtime["STRIPE_WEBHOOK_SECRET"].id
  secret_data = var.stripe_webhook_secret
}

# Transitional only: Sentry DSNs are now injected into Cloud Run as plain env
# vars, but keep the existing Secret Manager versions managed until the legacy
# secrets are intentionally removed in a follow-up cleanup.
resource "google_secret_manager_secret_version" "sentry_dsn_api" {
  count = local.sentry_api_dsn_configured ? 1 : 0

  secret      = google_secret_manager_secret.runtime["SENTRY_DSN_API"].id
  secret_data = var.sentry_dsn_api
}

resource "google_cloud_run_v2_service" "api" {
  name     = local.api_service_name
  project  = var.project_id
  location = var.region
  ingress  = "INGRESS_TRAFFIC_ALL"

  lifecycle {
    ignore_changes = [
      scaling,
    ]
    precondition {
      condition     = var.api_request_concurrency <= var.api_database_pool_size
      error_message = "API request concurrency must not exceed its bounded DB pool."
    }
    precondition {
      condition     = local.api_rollout_connection_ceiling + local.routing_rollout_connection_ceiling + local.link_relay_rollout_connection_ceiling <= var.database_connection_budget
      error_message = "Two API and two routing revisions plus an overshoot instance of each, and two Link relay revisions, exceed the database connection budget. Reduce max instances or pool sizes."
    }
    precondition {
      condition     = var.cloud_run_min_instances >= 0 && var.cloud_run_max_instances >= max(1, var.cloud_run_min_instances) && floor(var.cloud_run_max_instances) == var.cloud_run_max_instances
      error_message = "API scaling requires integer max >= min and max >= 1."
    }
  }

  template {
    service_account                  = google_service_account.api.email
    timeout                          = "1800s"
    max_instance_request_concurrency = var.api_request_concurrency
    # Gen2 reads the many small files a Python import touches far faster than gen1.
    execution_environment = "EXECUTION_ENVIRONMENT_GEN2"

    scaling {
      min_instance_count = var.cloud_run_min_instances
      max_instance_count = var.cloud_run_max_instances
    }

    vpc_access {
      connector = google_vpc_access_connector.main.id
      egress    = "PRIVATE_RANGES_ONLY"
    }

    containers {
      image = var.cloud_run_image

      resources {
        limits = {
          memory = var.api_memory_limit
        }
        # Routing calls this service with a 5 s deadline; a new instance must be up well inside it.
        startup_cpu_boost = true
      }

      env {
        name  = "OBJECT_STORE_BACKEND"
        value = "gcs"
      }

      env {
        name  = "ROUTING_LOG_BUCKET"
        value = google_storage_bucket.routing_logs.name
      }

      dynamic "env" {
        for_each = length(var.allowed_user_emails) == 0 ? [] : [join(",", var.allowed_user_emails)]

        content {
          name  = "DARI_ALLOWED_USER_EMAILS"
          value = env.value
        }
      }

      dynamic "env" {
        for_each = length(local.effective_cors_allow_origins) == 0 ? [] : [join(",", local.effective_cors_allow_origins)]

        content {
          name  = "CORS_ALLOW_ORIGINS"
          value = env.value
        }
      }

      dynamic "env" {
        for_each = local.supabase_configured ? [var.supabase_url] : []

        content {
          name  = "SUPABASE_URL"
          value = env.value
        }
      }

      dynamic "env" {
        for_each = local.supabase_configured ? [var.supabase_publishable_key] : []

        content {
          name  = "SUPABASE_PUBLISHABLE_KEY"
          value = env.value
        }
      }

      dynamic "env" {
        for_each = local.resend_invitation_email_configured ? [var.manage_runtime_secret_versions ? google_secret_manager_secret_version.resend_api_key[0].version : "latest"] : []

        content {
          name = "RESEND_API_KEY"

          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.resend_api_key[0].secret_id
              version = env.value
            }
          }
        }
      }

      env {
        name  = "DATABASE_HOST"
        value = google_sql_database_instance.postgres.private_ip_address
      }

      env {
        name  = "DATABASE_NAME"
        value = google_sql_database.app.name
      }

      env {
        name  = "DATABASE_USER"
        value = google_sql_user.app.name
      }

      env {
        name  = "DATABASE_PORT"
        value = "5432"
      }

      env {
        name  = "DATABASE_POOL_SIZE"
        value = tostring(var.api_database_pool_size)
      }

      env {
        name  = "DATABASE_MAX_OVERFLOW"
        value = "0"
      }

      env {
        name  = "DATABASE_POOL_TIMEOUT"
        value = "1"
      }

      env {
        name  = "CREDENTIALS_KMS_KEY_NAME"
        value = google_kms_crypto_key.credentials.id
      }

      env {
        name = "DATABASE_PASSWORD"

        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.database_password.secret_id
            version = "latest"
          }
        }
      }

      dynamic "env" {
        for_each = local.fireworks_runtime_uses_api_key ? [var.manage_runtime_secret_versions ? google_secret_manager_secret_version.fireworks_api_key[0].version : "latest"] : []

        content {
          name = "FIREWORKS_API_KEY"

          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.runtime["FIREWORKS_API_KEY"].secret_id
              version = env.value
            }
          }
        }
      }

      dynamic "env" {
        for_each = local.openai_runtime_uses_api_key ? [var.manage_runtime_secret_versions ? google_secret_manager_secret_version.openai_api_key[0].version : "latest"] : []

        content {
          name = "OPENAI_API_KEY"

          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.runtime["OPENAI_API_KEY"].secret_id
              version = env.value
            }
          }
        }
      }

      dynamic "env" {
        for_each = local.anthropic_runtime_uses_api_key ? [var.manage_runtime_secret_versions ? google_secret_manager_secret_version.anthropic_api_key[0].version : "latest"] : []

        content {
          name = "ANTHROPIC_API_KEY"

          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.runtime["ANTHROPIC_API_KEY"].secret_id
              version = env.value
            }
          }
        }
      }

      dynamic "env" {
        for_each = local.meta_runtime_uses_api_key ? [var.manage_runtime_secret_versions ? google_secret_manager_secret_version.meta_ai_api_key[0].version : "latest"] : []

        content {
          name = "META_AI_API_KEY"

          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.runtime["META_AI_API_KEY"].secret_id
              version = env.value
            }
          }
        }
      }

      dynamic "env" {
        for_each = local.xai_runtime_uses_api_key ? [var.manage_runtime_secret_versions ? google_secret_manager_secret_version.xai_api_key[0].version : "latest"] : []

        content {
          name = "XAI_API_KEY"

          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.runtime["XAI_API_KEY"].secret_id
              version = env.value
            }
          }
        }
      }

      env {
        name  = "DARI_ENV"
        value = var.environment
      }

      env {
        name  = "DARI_ROUTING_INTERNAL_TOKEN"
        value = random_password.routing_internal_token.result
      }

      # The routing service checks provider API keys before the API saves them.
      dynamic "env" {
        for_each = local.public_routing_base_url == null ? [] : [local.public_routing_base_url]

        content {
          name  = "DARI_ROUTING_URL"
          value = env.value
        }
      }

      dynamic "env" {
        for_each = local.aws_assume_role_principal_configured ? [var.aws_assume_role_principal_arn] : []

        content {
          name  = "DARI_AWS_ASSUME_ROLE_PRINCIPAL_ARN"
          value = env.value
        }
      }

      dynamic "env" {
        for_each = local.sentry_api_dsn_configured ? [var.sentry_dsn_api] : []

        content {
          name  = "SENTRY_DSN"
          value = env.value
        }
      }

      dynamic "env" {
        for_each = local.posthog_runtime_uses_api_key ? [var.manage_runtime_secret_versions ? google_secret_manager_secret_version.posthog_api_key[0].version : "latest"] : []

        content {
          name = "POSTHOG_API_KEY"

          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.runtime["POSTHOG_API_KEY"].secret_id
              version = env.value
            }
          }
        }
      }

      dynamic "env" {
        for_each = var.posthog_host == null ? [] : [var.posthog_host]

        content {
          name  = "POSTHOG_HOST"
          value = env.value
        }
      }

      dynamic "env" {
        for_each = local.web_origin == null ? [] : [local.web_origin]

        content {
          name  = "DARI_WEB_APP_URL"
          value = env.value
        }
      }

      dynamic "env" {
        for_each = local.stripe_runtime_configured ? [var.manage_runtime_secret_versions ? google_secret_manager_secret_version.stripe_secret_key[0].version : "latest"] : []

        content {
          name = "STRIPE_SECRET_KEY"

          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.runtime["STRIPE_SECRET_KEY"].secret_id
              version = env.value
            }
          }
        }
      }

      dynamic "env" {
        for_each = local.stripe_webhook_configured ? [var.manage_runtime_secret_versions ? google_secret_manager_secret_version.stripe_webhook_secret[0].version : "latest"] : []

        content {
          name = "STRIPE_WEBHOOK_SECRET"

          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.runtime["STRIPE_WEBHOOK_SECRET"].secret_id
              version = env.value
            }
          }
        }
      }

      dynamic "env" {
        for_each = local.stripe_monthly_subscription_configured ? [var.stripe_monthly_subscription_price_id] : []

        content {
          name  = "STRIPE_MONTHLY_SUBSCRIPTION_PRICE_ID"
          value = env.value
        }
      }

      dynamic "env" {
        for_each = local.stripe_complimentary_coupon_configured ? [var.stripe_complimentary_coupon_id] : []

        content {
          name  = "STRIPE_COMPLIMENTARY_COUPON_ID"
          value = env.value
        }
      }
    }
  }

  depends_on = [
    google_artifact_registry_repository.main,
    google_project_iam_member.api_cloudsql_client,
    google_kms_crypto_key_iam_member.api_credentials_access,

    google_secret_manager_secret_iam_member.api_database_password_access,
    google_secret_manager_secret_iam_member.api_secret_access,
    google_secret_manager_secret_version.database_password,
    google_storage_bucket_iam_member.api_bucket_access,
    google_storage_bucket_iam_member.api_routing_logs_bucket_access,
  ]
}

resource "google_cloud_run_v2_job" "db_migrate" {
  name                = local.db_migration_job_name
  project             = var.project_id
  location            = var.region
  deletion_protection = false

  template {
    template {
      service_account = google_service_account.worker.email
      # Room for a migration that rewrites a column across routing_requests.
      timeout     = "1800s"
      max_retries = 0

      vpc_access {
        connector = google_vpc_access_connector.main.id
        egress    = "PRIVATE_RANGES_ONLY"
      }

      containers {
        image   = var.db_migration_image
        command = ["alembic"]
        args    = ["-c", "libs/db/alembic.ini", "upgrade", "head"]

        env {
          name  = "DATABASE_HOST"
          value = google_sql_database_instance.postgres.private_ip_address
        }

        env {
          name  = "DATABASE_NAME"
          value = google_sql_database.app.name
        }

        env {
          name  = "DATABASE_USER"
          value = google_sql_user.app.name
        }

        env {
          name  = "DATABASE_PORT"
          value = "5432"
        }

        env {
          name = "DATABASE_PASSWORD"

          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.database_password.secret_id
              version = "latest"
            }
          }
        }
      }
    }
  }

  depends_on = [
    google_artifact_registry_repository.main,
    google_project_iam_member.worker_cloudsql_client,
    google_secret_manager_secret_iam_member.worker_database_password_access,
    google_secret_manager_secret_version.database_password,
  ]
}

resource "google_cloud_run_v2_job" "public_eval_sync" {
  name                = local.public_eval_sync_job_name
  project             = var.project_id
  location            = var.region
  deletion_protection = false

  lifecycle {
    ignore_changes = [
      template[0].template[0].containers[0].image,
    ]
  }

  template {
    template {
      service_account = google_service_account.worker.email
      timeout         = "1800s"
      max_retries     = 2

      vpc_access {
        connector = google_vpc_access_connector.main.id
        egress    = "PRIVATE_RANGES_ONLY"
      }

      containers {
        image   = var.public_eval_sync_image
        command = ["python"]
        args    = ["-m", "dari_benchmark_sync", "--strict"]

        env {
          name  = "DATABASE_HOST"
          value = google_sql_database_instance.postgres.private_ip_address
        }

        env {
          name  = "DATABASE_NAME"
          value = google_sql_database.app.name
        }

        env {
          name  = "DATABASE_USER"
          value = google_sql_user.app.name
        }

        env {
          name  = "DATABASE_PORT"
          value = "5432"
        }

        env {
          name = "DATABASE_PASSWORD"

          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.database_password.secret_id
              version = "latest"
            }
          }
        }
      }
    }
  }

  depends_on = [
    google_artifact_registry_repository.main,
    google_project_iam_member.worker_cloudsql_client,
    google_secret_manager_secret_iam_member.worker_database_password_access,
    google_secret_manager_secret_version.database_password,
  ]
}

# Keep the reusable/manual sync job strict. The daily scheduler gets a separate
# non-strict job so it can use the narrower Cloud Run invoker permission.
resource "google_cloud_run_v2_job" "public_eval_sync_scheduled" {
  name                = local.public_eval_sync_scheduled_job_name
  project             = var.project_id
  location            = var.region
  deletion_protection = false

  lifecycle {
    ignore_changes = [
      template[0].template[0].containers[0].image,
    ]
  }

  template {
    template {
      service_account = google_service_account.worker.email
      timeout         = "1800s"
      max_retries     = 2

      vpc_access {
        connector = google_vpc_access_connector.main.id
        egress    = "PRIVATE_RANGES_ONLY"
      }

      containers {
        image   = var.public_eval_sync_image
        command = ["python"]
        args    = ["-m", "dari_benchmark_sync"]

        env {
          name  = "DATABASE_HOST"
          value = google_sql_database_instance.postgres.private_ip_address
        }

        env {
          name  = "DATABASE_NAME"
          value = google_sql_database.app.name
        }

        env {
          name  = "DATABASE_USER"
          value = google_sql_user.app.name
        }

        env {
          name  = "DATABASE_PORT"
          value = "5432"
        }

        env {
          name = "DATABASE_PASSWORD"

          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.database_password.secret_id
              version = "latest"
            }
          }
        }
      }
    }
  }

  depends_on = [
    google_artifact_registry_repository.main,
    google_project_iam_member.worker_cloudsql_client,
    google_secret_manager_secret_iam_member.worker_database_password_access,
    google_secret_manager_secret_version.database_password,
  ]
}

resource "google_service_account" "public_eval_sync_scheduler" {
  account_id   = local.eval_sync_scheduler_account_id
  display_name = "Agent Host scheduled jobs (${var.environment})"
  description  = "Cloud Scheduler identity that triggers periodic Agent Host jobs."
  project      = var.project_id

  depends_on = [google_project_service.required]
}

resource "google_cloud_run_v2_job_iam_member" "public_eval_sync_scheduler_invoker" {
  name     = google_cloud_run_v2_job.public_eval_sync_scheduled.name
  project  = var.project_id
  location = var.region
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.public_eval_sync_scheduler.email}"
}

resource "google_service_account_iam_member" "public_eval_sync_scheduler_service_agent_user" {
  service_account_id = google_service_account.public_eval_sync_scheduler.name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${local.cloud_scheduler_service_agent_email}"

  depends_on = [google_project_service.required]
}

resource "google_service_account_iam_member" "public_eval_sync_scheduler_service_agent_token_creator" {
  service_account_id = google_service_account.public_eval_sync_scheduler.name
  role               = "roles/iam.serviceAccountTokenCreator"
  member             = "serviceAccount:${local.cloud_scheduler_service_agent_email}"

  depends_on = [google_project_service.required]
}

resource "google_cloud_scheduler_job" "public_eval_sync_daily" {
  name        = local.public_eval_sync_scheduler_name
  project     = var.project_id
  region      = var.region
  description = "Runs the public benchmark eval sync job daily."
  schedule    = "0 14 * * *"
  time_zone   = "Etc/UTC"

  http_target {
    http_method = "POST"
    uri         = "https://run.googleapis.com/v2/projects/${var.project_id}/locations/${var.region}/jobs/${google_cloud_run_v2_job.public_eval_sync_scheduled.name}:run"

    oauth_token {
      service_account_email = google_service_account.public_eval_sync_scheduler.email
    }
  }

  depends_on = [
    google_cloud_run_v2_job_iam_member.public_eval_sync_scheduler_invoker,
    google_project_service.required,
    google_service_account_iam_member.public_eval_sync_scheduler_service_agent_token_creator,
    google_service_account_iam_member.public_eval_sync_scheduler_service_agent_user,
  ]
}

resource "google_cloud_run_v2_service_iam_member" "public_invoker" {
  name     = google_cloud_run_v2_service.api.name
  project  = var.project_id
  location = var.region
  role     = "roles/run.invoker"
  member   = "allUsers"
}

resource "google_compute_global_address" "api_lb" {
  count = var.api_hostname == null ? 0 : 1

  name    = local.api_lb_ip_name
  project = var.project_id
}

resource "google_compute_region_network_endpoint_group" "api_lb" {
  count = var.api_hostname == null ? 0 : 1

  name                  = local.api_lb_neg_name
  project               = var.project_id
  region                = var.region
  network_endpoint_type = "SERVERLESS"

  cloud_run {
    service = google_cloud_run_v2_service.api.name
  }
}

resource "google_compute_backend_service" "api_lb" {
  count = var.api_hostname == null ? 0 : 1

  name                  = local.api_lb_backend_name
  project               = var.project_id
  protocol              = "HTTPS"
  load_balancing_scheme = "EXTERNAL"

  backend {
    group = google_compute_region_network_endpoint_group.api_lb[0].id
  }

  log_config {
    enable      = true
    sample_rate = 1.0
  }
}

resource "google_compute_managed_ssl_certificate" "api_lb" {
  count = var.api_hostname == null ? 0 : 1

  name    = local.api_lb_certificate_name
  project = var.project_id

  managed {
    domains = [var.api_hostname]
  }
}

# Shared front-door URL map. The API is the default backend; optional static
# frontend buckets get their own host_rule → path_matcher → backend bucket.
#
# Despite the `api_lb_*` naming (kept to avoid resource-address churn), this
# URL map may route traffic for API, app, landing page, and routing hostnames.
resource "google_compute_url_map" "api_lb" {
  count = var.api_hostname == null ? 0 : 1

  name            = local.api_lb_url_map_name
  project         = var.project_id
  default_service = google_compute_backend_service.api_lb[0].id

  dynamic "host_rule" {
    for_each = var.web_backend_bucket_id == null ? [] : [1]
    content {
      hosts        = local.web_hostnames
      path_matcher = "web"
    }
  }

  dynamic "path_matcher" {
    for_each = var.web_backend_bucket_id == null ? [] : [1]
    content {
      name            = "web"
      default_service = var.web_backend_bucket_id

      # Keep this path matcher free of default_custom_error_response_policy:
      # the shared front door uses the classic EXTERNAL load balancing scheme,
      # and GCP rejects custom error response policies on that scheme.
    }
  }

  dynamic "host_rule" {
    for_each = local.console_lb_configured ? [1] : []
    content {
      hosts        = local.console_hostnames
      path_matcher = "console"
    }
  }

  dynamic "path_matcher" {
    for_each = local.console_lb_configured ? [1] : []
    content {
      name            = "console"
      default_service = var.console_backend_bucket_id
    }
  }

  dynamic "host_rule" {
    for_each = local.link_app_lb_configured ? [1] : []
    content {
      hosts        = local.link_app_hostnames
      path_matcher = "link-app"
    }
  }

  dynamic "path_matcher" {
    for_each = local.link_app_lb_configured ? [1] : []
    content {
      name            = "link-app"
      default_service = var.link_app_backend_bucket_id
    }
  }

  dynamic "host_rule" {
    for_each = local.landing_page_lb_configured ? [1] : []
    content {
      hosts        = local.landing_page_hostnames
      path_matcher = "landing-page"
    }
  }

  dynamic "path_matcher" {
    for_each = local.landing_page_lb_configured ? [1] : []
    content {
      name            = "landing-page"
      default_service = var.landing_page_backend_bucket_id
    }
  }

  dynamic "host_rule" {
    for_each = local.business_landing_page_lb_configured ? [1] : []
    content {
      hosts        = local.business_landing_page_hostnames
      path_matcher = "business-landing-page"
    }
  }

  dynamic "path_matcher" {
    for_each = local.business_landing_page_lb_configured ? [1] : []
    content {
      name            = "business-landing-page"
      default_service = var.business_landing_page_backend_bucket_id
    }
  }

  dynamic "host_rule" {
    for_each = local.routing_lb_configured ? [1] : []
    content {
      hosts        = [var.routing_hostname]
      path_matcher = "routing"
    }
  }

  dynamic "path_matcher" {
    for_each = local.routing_lb_configured ? [1] : []
    content {
      name            = "routing"
      default_service = google_compute_backend_service.routing_lb[0].id
    }
  }

  dynamic "host_rule" {
    for_each = local.link_relay_lb_configured ? [1] : []
    content {
      hosts        = [var.link_relay_hostname]
      path_matcher = "link-relay"
    }
  }

  dynamic "path_matcher" {
    for_each = local.link_relay_lb_configured ? [1] : []
    content {
      name            = "link-relay"
      default_service = google_compute_backend_service.link_relay_lb[0].id
    }
  }

}

resource "google_compute_url_map" "api_lb_http_redirect" {
  count = var.api_hostname == null ? 0 : 1

  name    = local.api_lb_http_redirect_name
  project = var.project_id

  default_url_redirect {
    https_redirect         = true
    redirect_response_code = "MOVED_PERMANENTLY_DEFAULT"
    strip_query            = false
  }
}

# Shared HTTPS proxy. Attaches the API cert plus — when set — the frontend
# certs owned by the static frontend modules. A target HTTPS proxy can hold up
# to ~15 certs; SNI picks the right one per hostname.
resource "google_compute_target_https_proxy" "api_lb" {
  count = var.api_hostname == null ? 0 : 1

  name    = local.api_lb_https_proxy_name
  project = var.project_id
  url_map = google_compute_url_map.api_lb[0].id
  ssl_certificates = distinct(concat(
    [google_compute_managed_ssl_certificate.api_lb[0].id],
    var.web_ssl_certificate_id == null ? [] : [var.web_ssl_certificate_id],
    var.console_ssl_certificate_ids,
    var.link_app_ssl_certificate_ids,
    var.landing_page_ssl_certificate_ids,
    var.business_landing_page_ssl_certificate_ids,
    local.routing_lb_configured ? [google_compute_managed_ssl_certificate.routing_lb[0].id] : [],
    local.link_relay_lb_configured ? [google_compute_managed_ssl_certificate.link_relay_lb[0].id] : [],
  ))
}

resource "google_compute_target_http_proxy" "api_lb_http_redirect" {
  count = var.api_hostname == null ? 0 : 1

  name    = local.api_lb_http_proxy_name
  project = var.project_id
  url_map = google_compute_url_map.api_lb_http_redirect[0].id
}

resource "google_compute_global_forwarding_rule" "api_lb_https" {
  count = var.api_hostname == null ? 0 : 1

  name                  = local.api_lb_https_rule_name
  project               = var.project_id
  ip_address            = google_compute_global_address.api_lb[0].id
  ip_protocol           = "TCP"
  load_balancing_scheme = "EXTERNAL"
  port_range            = "443"
  target                = google_compute_target_https_proxy.api_lb[0].id
}

resource "google_compute_global_forwarding_rule" "api_lb_http_redirect" {
  count = var.api_hostname == null ? 0 : 1

  name                  = local.api_lb_http_rule_name
  project               = var.project_id
  ip_address            = google_compute_global_address.api_lb[0].id
  ip_protocol           = "TCP"
  load_balancing_scheme = "EXTERNAL"
  port_range            = "80"
  target                = google_compute_target_http_proxy.api_lb_http_redirect[0].id
}
