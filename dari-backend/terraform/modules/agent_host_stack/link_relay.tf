# The Dari Link relay: users' computers keep a WebSocket open to it, and the
# routing service tunnels Link requests for the plans on those computers
# through it. One always-on instance holds every connection, so the routing
# service always finds a computer where it is connected. It runs the routing
# image (deployed with it) with DARI_ROUTING_ROLE=link-relay, as the routing
# service account.
locals {
  link_relay_service_name   = "dari-link-relay"
  link_relay_lb_configured  = var.api_hostname != null && var.link_relay_hostname != null
  link_relay_public_url     = local.link_relay_lb_configured ? "https://${var.link_relay_hostname}" : google_cloud_run_v2_service.link_relay.uri
  link_relay_lb_neg_name    = "${local.api_lb_prefix}-link-relay-neg"
  link_relay_lb_backend     = "${local.api_lb_prefix}-link-relay-backend"
  link_relay_lb_certificate = "${local.api_lb_prefix}-link-relay-cert"
  # Presence and plan writes only; one revision at a time plus a rollout's second.
  link_relay_database_pool_size         = 2
  link_relay_rollout_connection_ceiling = 2 * local.link_relay_database_pool_size
}

# Proves the routing service to the relay on every tunneled call.
resource "random_password" "link_relay_secret" {
  length  = 48
  special = false
}

resource "google_cloud_run_v2_service" "link_relay" {
  name     = local.link_relay_service_name
  project  = var.project_id
  location = var.region
  ingress  = "INGRESS_TRAFFIC_ALL"

  template {
    service_account = google_service_account.routing.email
    # A computer's connection lasts until this, then it reconnects.
    timeout = "3600s"
    # Each connected computer is one request held open: at most this many
    # computers are connected at once.
    max_instance_request_concurrency = 1000

    scaling {
      min_instance_count = 1
      max_instance_count = 1
    }

    vpc_access {
      connector = google_vpc_access_connector.main.id
      egress    = "PRIVATE_RANGES_ONLY"
    }

    containers {
      image = var.link_relay_cloud_run_image

      # WebSockets: plain HTTP/1.1.
      ports {
        name           = "http1"
        container_port = 8080
      }

      resources {
        # Connections need CPU between requests: pings and presence writes.
        cpu_idle = false
        limits = {
          cpu    = "1"
          memory = "1Gi"
        }
      }

      env {
        name  = "DARI_ENV"
        value = var.environment
      }

      env {
        name  = "DARI_ROUTING_ROLE"
        value = "link-relay"
      }

      dynamic "env" {
        for_each = local.sentry_routing_dsn_configured ? [var.sentry_dsn_routing] : []

        content {
          name  = "SENTRY_DSN"
          value = env.value
        }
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
        value = tostring(local.link_relay_database_pool_size)
      }

      env {
        name  = "DARI_LINK_RELAY_SECRET"
        value = random_password.link_relay_secret.result
      }
    }
  }

  depends_on = [
    google_artifact_registry_repository.main,
    google_secret_manager_secret_iam_member.routing_service_database_url_access,
  ]
}

# Computers connect from anywhere; each proves itself with its device token
# or its user's Dari key, and the routing service with the relay secret.
resource "google_cloud_run_v2_service_iam_member" "link_relay_public_invoker" {
  name     = google_cloud_run_v2_service.link_relay.name
  project  = var.project_id
  location = var.region
  role     = "roles/run.invoker"
  member   = "allUsers"
}

resource "google_compute_region_network_endpoint_group" "link_relay_lb" {
  count = local.link_relay_lb_configured ? 1 : 0

  name                  = local.link_relay_lb_neg_name
  project               = var.project_id
  region                = var.region
  network_endpoint_type = "SERVERLESS"

  cloud_run {
    service = google_cloud_run_v2_service.link_relay.name
  }
}

resource "google_compute_backend_service" "link_relay_lb" {
  count = local.link_relay_lb_configured ? 1 : 0

  name                  = local.link_relay_lb_backend
  project               = var.project_id
  protocol              = "HTTPS"
  load_balancing_scheme = "EXTERNAL"

  backend {
    group = google_compute_region_network_endpoint_group.link_relay_lb[0].id
  }

  log_config {
    enable      = true
    sample_rate = 1.0
  }
}

resource "google_compute_managed_ssl_certificate" "link_relay_lb" {
  count = local.link_relay_lb_configured ? 1 : 0

  name    = local.link_relay_lb_certificate
  project = var.project_id

  managed {
    domains = [var.link_relay_hostname]
  }
}
