resource "google_service_account" "routing" {
  account_id   = local.routing_service_account_id
  display_name = "Dari routing (${var.environment})"
  description  = "Runtime identity used by the Dari routing Cloud Run service."
  project      = var.project_id

  depends_on = [google_project_service.required]
}

resource "google_project_iam_member" "routing_cloudsql_client" {
  project = var.project_id
  role    = "roles/cloudsql.client"
  member  = "serviceAccount:${google_service_account.routing.email}"
}

resource "google_secret_manager_secret_iam_member" "routing_database_password_access" {
  project   = var.project_id
  secret_id = google_secret_manager_secret.database_password.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.routing.email}"
}

resource "google_secret_manager_secret_iam_member" "routing_openai_api_key_access" {
  count = local.openai_runtime_uses_api_key ? 1 : 0

  project   = var.project_id
  secret_id = google_secret_manager_secret.runtime["OPENAI_API_KEY"].secret_id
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
      template[0].containers[0].image,
      scaling,
    ]
  }

  template {
    service_account = google_service_account.routing.email
    timeout         = "1800s"

    scaling {
      min_instance_count = var.routing_cloud_run_min_instances
      max_instance_count = var.routing_cloud_run_max_instances
    }

    vpc_access {
      connector = google_vpc_access_connector.main.id
      egress    = "PRIVATE_RANGES_ONLY"
    }

    containers {
      image = var.routing_cloud_run_image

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

      env {
        name  = "DARI_ENV"
        value = var.environment
      }

      dynamic "env" {
        for_each = local.public_routing_base_url == null ? [] : [local.public_routing_base_url]

        content {
          name  = "PUBLIC_ROUTING_BASE_URL"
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
        for_each = local.sentry_routing_dsn_configured ? [var.sentry_dsn_routing] : []

        content {
          name  = "SENTRY_DSN"
          value = env.value
        }
      }

      dynamic "env" {
        for_each = local.openai_runtime_uses_api_key ? [var.manage_runtime_secret_versions ? google_secret_manager_secret_version.openai_api_key[0].version : "latest"] : []

        content {
          name = "DARI_ROUTING_SELECTOR_PROVIDER_API_KEY"

          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.runtime["OPENAI_API_KEY"].secret_id
              version = env.value
            }
          }
        }
      }
    }
  }

  depends_on = [
    google_artifact_registry_repository.main,
    google_project_iam_member.routing_cloudsql_client,

    google_secret_manager_secret_iam_member.routing_database_password_access,
    google_secret_manager_secret_iam_member.routing_openai_api_key_access,
    google_secret_manager_secret_version.database_password,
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
