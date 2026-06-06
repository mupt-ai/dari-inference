resource "google_service_account" "routing" {
  account_id   = local.routing_service_account_id
  display_name = "Dari routing (${var.environment})"
  description  = "Runtime identity used by the Dari routing Cloud Run service."
  project      = var.project_id

  depends_on = [google_project_service.required]
}

resource "google_secret_manager_secret_iam_member" "routing_openai_api_key_access" {
  count = local.routing_selector_uses_openai_secret ? 1 : 0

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

    containers {
      image = var.routing_cloud_run_image

      env {
        name  = "DARI_ENV"
        value = var.environment
      }

      env {
        name  = "DARI_BACKEND_INTERNAL_URL"
        value = google_cloud_run_v2_service.api.uri
      }

      env {
        name  = "DARI_ROUTING_INTERNAL_TOKEN"
        value = random_password.routing_internal_token.result
      }

      env {
        name  = "DARI_ROUTING_SELECTOR_MODEL"
        value = "openai/gpt-4.1-mini"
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
    }
  }

  depends_on = [
    google_artifact_registry_repository.main,
    google_cloud_run_v2_service.api,
    google_secret_manager_secret_iam_member.routing_openai_api_key_access,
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
