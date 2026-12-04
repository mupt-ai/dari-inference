# Activity: the routing service reads the request log over its own
# read-only login. The role it is granted (routing_activity_reader) and its
# grants come from the database migrations, which run after this apply.
resource "random_password" "routing_activity_database_password" {
  length  = 32
  special = false
}

resource "google_sql_user" "routing_activity" {
  project  = var.project_id
  instance = google_sql_database_instance.postgres.name
  name     = "routing_activity"
  password = random_password.routing_activity_database_password.result
}

resource "google_secret_manager_secret" "routing_activity_database_url" {
  project   = var.project_id
  secret_id = "dari-routing-activity-database-url"

  replication {
    auto {}
  }

  depends_on = [google_project_service.required]
}

resource "google_secret_manager_secret_version" "routing_activity_database_url" {
  secret      = google_secret_manager_secret.routing_activity_database_url.id
  secret_data = "postgres://${google_sql_user.routing_activity.name}:${random_password.routing_activity_database_password.result}@${google_sql_database_instance.postgres.private_ip_address}:5432/${google_sql_database.app.name}"
}

resource "google_secret_manager_secret_iam_member" "routing_activity_database_url_access" {
  project   = var.project_id
  secret_id = google_secret_manager_secret.routing_activity_database_url.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.routing.email}"
}

# Direct reads and writes: the routing service's own login. The role it is
# granted (routing_service_writer) and its grants come from the database
# migrations, which run after this apply.
resource "random_password" "routing_service_database_password" {
  length  = 32
  special = false
}

resource "google_sql_user" "routing_service" {
  project  = var.project_id
  instance = google_sql_database_instance.postgres.name
  name     = "routing_service"
  password = random_password.routing_service_database_password.result
}

resource "google_secret_manager_secret" "routing_service_database_url" {
  project   = var.project_id
  secret_id = "dari-routing-service-database-url"

  replication {
    auto {}
  }

  depends_on = [google_project_service.required]
}

resource "google_secret_manager_secret_version" "routing_service_database_url" {
  secret      = google_secret_manager_secret.routing_service_database_url.id
  secret_data = "postgres://${google_sql_user.routing_service.name}:${random_password.routing_service_database_password.result}@${google_sql_database_instance.postgres.private_ip_address}:5432/${google_sql_database.app.name}"
}

resource "google_secret_manager_secret_iam_member" "routing_service_database_url_access" {
  project   = var.project_id
  secret_id = google_secret_manager_secret.routing_service_database_url.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.routing.email}"
}

resource "google_kms_crypto_key_iam_member" "routing_credentials_access" {
  crypto_key_id = google_kms_crypto_key.credentials.id
  role          = "roles/cloudkms.cryptoKeyEncrypterDecrypter"
  member        = "serviceAccount:${google_service_account.routing.email}"
}

resource "google_storage_bucket_iam_member" "routing_routing_logs_bucket_access" {
  bucket = google_storage_bucket.routing_logs.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.routing.email}"
}

resource "google_service_account" "routing" {
  account_id   = local.routing_service_account_id
  display_name = "Dari routing (${var.environment})"
  description  = "Runtime identity used by the Dari routing Cloud Run service."
  project      = var.project_id

  depends_on = [google_project_service.required]
}

# The selector's OpenAI key and the Dari-managed provider keys resolve hands
# to managed-key requests, each read only when it is in use. Which keys are
# configured is not itself secret.
locals {
  routing_managed_key_secrets = nonsensitive(toset([for name, used in {
    OPENAI_API_KEY    = local.routing_selector_uses_openai_secret || local.openai_runtime_uses_api_key
    FIREWORKS_API_KEY = local.fireworks_runtime_uses_api_key
    ANTHROPIC_API_KEY = local.anthropic_runtime_uses_api_key
    META_AI_API_KEY   = local.meta_runtime_uses_api_key
    XAI_API_KEY       = local.xai_runtime_uses_api_key
  } : name if used]))
}

resource "google_secret_manager_secret_iam_member" "routing_managed_key_access" {
  for_each = local.routing_managed_key_secrets

  project   = var.project_id
  secret_id = google_secret_manager_secret.runtime[each.value].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.routing.email}"
}

moved {
  from = google_secret_manager_secret_iam_member.routing_openai_api_key_access[0]
  to   = google_secret_manager_secret_iam_member.routing_managed_key_access["OPENAI_API_KEY"]
}

resource "google_secret_manager_secret_iam_member" "routing_grpo_policy_token_access" {
  count = local.routing_grpo_policy_uses_token ? 1 : 0

  project   = var.project_id
  secret_id = google_secret_manager_secret.runtime["DARI_ROUTING_GRPO_POLICY_TOKEN"].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.routing.email}"
}

resource "google_secret_manager_secret_iam_member" "routing_jev_api_key_access" {
  count = local.routing_jev_uses_api_key ? 1 : 0

  project   = var.project_id
  secret_id = google_secret_manager_secret.runtime["DARI_ROUTING_JEV_API_KEY"].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.routing.email}"
}

resource "google_secret_manager_secret_iam_member" "routing_aws_assume_role_secret_access" {
  for_each = local.aws_assume_role_uses_secrets ? toset(["DARI_AWS_ASSUME_ROLE_ACCESS_KEY_ID", "DARI_AWS_ASSUME_ROLE_SECRET_ACCESS_KEY"]) : toset([])

  project   = var.project_id
  secret_id = google_secret_manager_secret.runtime[each.value].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.routing.email}"
}

resource "google_secret_manager_secret_iam_member" "routing_posthog_api_key_access" {
  count = local.posthog_runtime_uses_api_key ? 1 : 0

  project   = var.project_id
  secret_id = google_secret_manager_secret.runtime["POSTHOG_API_KEY"].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.routing.email}"
}

resource "google_cloud_run_v2_service" "routing" {
  name     = local.routing_service_name
  project  = var.project_id
  location = var.region
  ingress  = "INGRESS_TRAFFIC_ALL"

  lifecycle {
    ignore_changes = [
      scaling,
    ]
  }

  template {
    service_account                  = google_service_account.routing.email
    timeout                          = "1800s"
    max_instance_request_concurrency = var.routing_request_concurrency

    scaling {
      min_instance_count = var.routing_cloud_run_min_instances
      max_instance_count = var.routing_cloud_run_max_instances
    }

    # Only the database's private address goes through the connector;
    # provider traffic leaves directly.
    vpc_access {
      connector = google_vpc_access_connector.main.id
      egress    = "PRIVATE_RANGES_ONLY"
    }

    containers {
      image = var.routing_cloud_run_image

      ports {
        name           = "h2c"
        container_port = 8080
      }

      resources {
        limits = {
          memory = var.routing_memory_limit
        }
      }

      env {
        name  = "DARI_ENV"
        value = var.environment
      }

      env {
        name  = "DARI_ROUTING_HTTP2"
        value = "1"
      }

      dynamic "env" {
        for_each = local.sentry_routing_dsn_configured ? [var.sentry_dsn_routing] : []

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

      env {
        name  = "DARI_ROUTING_INTERNAL_TOKEN"
        value = random_password.routing_internal_token.result
      }

      env {
        name = "DARI_ACTIVITY_DATABASE_URL"

        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.routing_activity_database_url.secret_id
            version = google_secret_manager_secret_version.routing_activity_database_url.version
          }
        }
      }

      env {
        name  = "DARI_ACTIVITY_DATABASE_POOL_SIZE"
        value = tostring(var.routing_activity_database_pool_size)
      }

      env {
        name = "DARI_ROUTING_DATABASE_URL"

        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.routing_service_database_url.secret_id
            version = google_secret_manager_secret_version.routing_service_database_url.version
          }
        }
      }

      env {
        name  = "DARI_ROUTING_DATABASE_POOL_SIZE"
        value = tostring(var.routing_database_pool_size)
      }

      env {
        name  = "CREDENTIALS_KMS_KEY_NAME"
        value = google_kms_crypto_key.credentials.id
      }

      # Activity verifies dashboard sessions against Supabase, as the API does.
      dynamic "env" {
        for_each = local.supabase_configured ? [var.supabase_url] : []

        content {
          name  = "SUPABASE_URL"
          value = env.value
        }
      }

      env {
        name  = "OBJECT_STORE_BACKEND"
        value = "gcs"
      }

      env {
        name  = "ROUTING_LOG_BUCKET"
        value = google_storage_bucket.routing_logs.name
      }

      # Dari Link's sign-in by text message: Supabase texts the code, the API stores the user.
      dynamic "env" {
        for_each = local.supabase_configured ? [var.supabase_publishable_key] : []

        content {
          name  = "SUPABASE_PUBLISHABLE_KEY"
          value = env.value
        }
      }

      env {
        name  = "DARI_API_URL"
        value = google_cloud_run_v2_service.api.uri
      }

      env {
        name  = "DARI_LINK_SESSION_SECRET"
        value = random_password.link_session_secret.result
      }

      # Dari Link's plans on users' computers: the relay the routing service
      # tunnels through (directly, by its Cloud Run URL), the address the
      # computers connect to, and where they pair.
      env {
        name  = "DARI_LINK_RELAY_URL"
        value = google_cloud_run_v2_service.link_relay.uri
      }

      env {
        name  = "DARI_LINK_RELAY_PUBLIC_URL"
        value = local.link_relay_public_url
      }

      env {
        name  = "DARI_LINK_RELAY_SECRET"
        value = random_password.link_relay_secret.result
      }

      dynamic "env" {
        for_each = local.public_routing_base_url == null ? [] : [local.public_routing_base_url]

        content {
          name  = "DARI_ROUTING_PUBLIC_URL"
          value = env.value
        }
      }

      # Where the Dari Link pages send a user to sign in with Dari.
      dynamic "env" {
        for_each = local.web_origin == null ? [] : [local.web_origin]

        content {
          name  = "DARI_WEB_APP_URL"
          value = env.value
        }
      }

      env {
        name  = "DARI_CONVERSATION_TITLE_MODEL"
        value = "openai/gpt-5.6-luna"
      }

      dynamic "env" {
        for_each = local.routing_selector_uses_openai_secret ? [var.manage_runtime_secret_versions && local.openai_runtime_uses_api_key ? google_secret_manager_secret_version.openai_api_key[0].version : "latest"] : []

        content {
          name = "DARI_ROUTING_SELECTOR_API_KEY"

          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.runtime["OPENAI_API_KEY"].secret_id
              version = env.value
            }
          }
        }
      }

      # Dari-managed provider key, served to managed-key resolves. Prefixed:
      # the provider library reads the bare name as an ambient fallback.
      dynamic "env" {
        for_each = local.fireworks_runtime_uses_api_key ? [var.manage_runtime_secret_versions ? google_secret_manager_secret_version.fireworks_api_key[0].version : "latest"] : []

        content {
          name = "DARI_MANAGED_FIREWORKS_API_KEY"

          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.runtime["FIREWORKS_API_KEY"].secret_id
              version = env.value
            }
          }
        }
      }

      # Dari-managed provider key, served to managed-key resolves. Prefixed:
      # the provider library reads the bare name as an ambient fallback.
      dynamic "env" {
        for_each = local.openai_runtime_uses_api_key ? [var.manage_runtime_secret_versions ? google_secret_manager_secret_version.openai_api_key[0].version : "latest"] : []

        content {
          name = "DARI_MANAGED_OPENAI_API_KEY"

          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.runtime["OPENAI_API_KEY"].secret_id
              version = env.value
            }
          }
        }
      }

      # Dari-managed provider key, served to managed-key resolves. Prefixed:
      # the provider library reads the bare name as an ambient fallback.
      dynamic "env" {
        for_each = local.anthropic_runtime_uses_api_key ? [var.manage_runtime_secret_versions ? google_secret_manager_secret_version.anthropic_api_key[0].version : "latest"] : []

        content {
          name = "DARI_MANAGED_ANTHROPIC_API_KEY"

          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.runtime["ANTHROPIC_API_KEY"].secret_id
              version = env.value
            }
          }
        }
      }

      # Dari-managed provider key, served to managed-key resolves. Prefixed:
      # the provider library reads the bare name as an ambient fallback.
      dynamic "env" {
        for_each = local.meta_runtime_uses_api_key ? [var.manage_runtime_secret_versions ? google_secret_manager_secret_version.meta_ai_api_key[0].version : "latest"] : []

        content {
          name = "DARI_MANAGED_META_AI_API_KEY"

          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.runtime["META_AI_API_KEY"].secret_id
              version = env.value
            }
          }
        }
      }

      # Dari-managed provider key, served to managed-key resolves. Prefixed:
      # the provider library reads the bare name as an ambient fallback.
      dynamic "env" {
        for_each = local.xai_runtime_uses_api_key ? [var.manage_runtime_secret_versions ? google_secret_manager_secret_version.xai_api_key[0].version : "latest"] : []

        content {
          name = "DARI_MANAGED_XAI_API_KEY"

          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.runtime["XAI_API_KEY"].secret_id
              version = env.value
            }
          }
        }
      }

      env {
        name  = "DARI_ROUTING_GRPO_POLICY_ENDPOINT"
        value = var.routing_grpo_policy_endpoint
      }

      env {
        name  = "DARI_ROUTING_GRPO_POLICY_MODEL"
        value = var.routing_grpo_policy_model
      }

      dynamic "env" {
        for_each = var.routing_grpo_policy_timeout_ms == "" ? [] : [var.routing_grpo_policy_timeout_ms]

        content {
          name  = "DARI_ROUTING_GRPO_POLICY_TIMEOUT_MS"
          value = env.value
        }
      }

      dynamic "env" {
        for_each = local.routing_grpo_policy_uses_token ? [var.manage_runtime_secret_versions && local.routing_grpo_policy_token_configured ? google_secret_manager_secret_version.routing_grpo_policy_token[0].version : "latest"] : []

        content {
          name = "DARI_ROUTING_GRPO_POLICY_TOKEN"

          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.runtime["DARI_ROUTING_GRPO_POLICY_TOKEN"].secret_id
              version = env.value
            }
          }
        }
      }

      dynamic "env" {
        for_each = local.routing_jev_api_key_mounted ? [var.manage_runtime_secret_versions && local.routing_jev_api_key_configured ? google_secret_manager_secret_version.routing_jev_api_key[0].version : "latest"] : []

        content {
          name = "DARI_ROUTING_JEV_API_KEY"

          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.runtime["DARI_ROUTING_JEV_API_KEY"].secret_id
              version = env.value
            }
          }
        }
      }

      dynamic "env" {
        for_each = local.aws_assume_role_secrets_mounted ? [var.manage_runtime_secret_versions ? google_secret_manager_secret_version.aws_assume_role_access_key_id[0].version : "latest"] : []

        content {
          name = "DARI_AWS_ASSUME_ROLE_ACCESS_KEY_ID"

          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.runtime["DARI_AWS_ASSUME_ROLE_ACCESS_KEY_ID"].secret_id
              version = env.value
            }
          }
        }
      }

      dynamic "env" {
        for_each = local.aws_assume_role_secrets_mounted ? [var.manage_runtime_secret_versions ? google_secret_manager_secret_version.aws_assume_role_secret_access_key[0].version : "latest"] : []

        content {
          name = "DARI_AWS_ASSUME_ROLE_SECRET_ACCESS_KEY"

          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.runtime["DARI_AWS_ASSUME_ROLE_SECRET_ACCESS_KEY"].secret_id
              version = env.value
            }
          }
        }
      }

    }
  }

  depends_on = [
    google_artifact_registry_repository.main,
    google_cloud_run_v2_service.api,
    google_kms_crypto_key_iam_member.routing_credentials_access,
    google_secret_manager_secret_iam_member.routing_activity_database_url_access,
    google_secret_manager_secret_iam_member.routing_aws_assume_role_secret_access,
    google_secret_manager_secret_iam_member.routing_grpo_policy_token_access,
    google_secret_manager_secret_iam_member.routing_jev_api_key_access,
    google_secret_manager_secret_iam_member.routing_managed_key_access,
    google_secret_manager_secret_iam_member.routing_posthog_api_key_access,
    google_secret_manager_secret_iam_member.routing_service_database_url_access,
    google_storage_bucket_iam_member.routing_routing_logs_bucket_access,
  ]
}

resource "google_cloud_run_v2_service_iam_member" "routing_public_invoker" {
  name     = google_cloud_run_v2_service.routing.name
  project  = var.project_id
  location = var.region
  role     = "roles/run.invoker"
  member   = "allUsers"
}

resource "google_compute_region_network_endpoint_group" "routing_lb" {
  count = local.routing_lb_configured ? 1 : 0

  name                  = local.routing_lb_neg_name
  project               = var.project_id
  region                = var.region
  network_endpoint_type = "SERVERLESS"

  cloud_run {
    service = google_cloud_run_v2_service.routing.name
  }
}

resource "google_compute_backend_service" "routing_lb" {
  count = local.routing_lb_configured ? 1 : 0

  name                  = local.routing_lb_backend_name
  project               = var.project_id
  protocol              = "HTTPS"
  load_balancing_scheme = "EXTERNAL"

  backend {
    group = google_compute_region_network_endpoint_group.routing_lb[0].id
  }

  log_config {
    enable      = true
    sample_rate = 1.0
  }
}

resource "google_compute_managed_ssl_certificate" "routing_lb" {
  count = local.routing_lb_configured ? 1 : 0

  name    = local.routing_lb_certificate_name
  project = var.project_id

  managed {
    domains = [var.routing_hostname]
  }
}
