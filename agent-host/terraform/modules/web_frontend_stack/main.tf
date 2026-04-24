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

locals {
  bucket_name           = "${var.project_id}-web-frontend"
  lb_prefix             = "agent-host-web-${var.environment}-lb"
  lb_ip_name            = "${local.lb_prefix}-ip"
  lb_backend_name       = "${local.lb_prefix}-backend"
  lb_certificate_name   = "${local.lb_prefix}-cert"
  lb_url_map_name       = "${local.lb_prefix}-url-map"
  lb_http_redirect_name = "${local.lb_prefix}-http-redirect"
  lb_https_proxy_name   = "${local.lb_prefix}-https-proxy"
  lb_http_proxy_name    = "${local.lb_prefix}-http-proxy"
  lb_https_rule_name    = "${local.lb_prefix}-https-forwarding-rule"
  lb_http_rule_name     = "${local.lb_prefix}-http-forwarding-rule"
}

resource "google_project_service" "compute" {
  project            = var.project_id
  service            = "compute.googleapis.com"
  disable_on_destroy = false
}

resource "google_project_service" "storage" {
  project            = var.project_id
  service            = "storage.googleapis.com"
  disable_on_destroy = false
}

# Static-site bucket. Vite output (`dist/`) is rsynced here by CI.
# The website block makes GCS serve `index.html` for the bucket root and for
# any path that does not resolve to an object — required for SPA client-side
# routing (e.g. `/dashboard/foo` must hand the request to React Router).
resource "google_storage_bucket" "web" {
  name                        = local.bucket_name
  project                     = var.project_id
  location                    = var.bucket_location
  storage_class               = "STANDARD"
  uniform_bucket_level_access = true
  force_destroy               = false

  website {
    main_page_suffix = "index.html"
    not_found_page   = "index.html"
  }

  cors {
    origin          = ["*"]
    method          = ["GET", "HEAD", "OPTIONS"]
    response_header = ["*"]
    max_age_seconds = 3600
  }

  versioning {
    enabled = true
  }

  lifecycle_rule {
    condition {
      num_newer_versions = 5
    }
    action {
      type = "Delete"
    }
  }

  depends_on = [google_project_service.storage]
}

# Public read access so the load balancer's serverless backend bucket (and
# the bucket's own website endpoint) can serve objects to the world.
resource "google_storage_bucket_iam_member" "public_read" {
  bucket = google_storage_bucket.web.name
  role   = "roles/storage.objectViewer"
  member = "allUsers"
}

resource "google_compute_global_address" "web_lb" {
  count = var.web_hostname == null ? 0 : 1

  name    = local.lb_ip_name
  project = var.project_id

  depends_on = [google_project_service.compute]
}

# Backend bucket fronts the GCS bucket through Cloud CDN. Cache settings:
# Vite emits content-hashed asset filenames under `dist/assets/` so the JS/CSS
# bundles are immutable per build; `index.html` itself MUST NOT be cached for
# long or stale shells will keep loading deleted asset hashes after a deploy.
# The CI step that uploads sets per-object Cache-Control to back this up.
resource "google_compute_backend_bucket" "web_lb" {
  count = var.web_hostname == null ? 0 : 1

  name        = local.lb_backend_name
  project     = var.project_id
  bucket_name = google_storage_bucket.web.name
  enable_cdn  = true

  cdn_policy {
    cache_mode                   = "CACHE_ALL_STATIC"
    client_ttl                   = 3600
    default_ttl                  = 3600
    max_ttl                      = 86400
    negative_caching             = true
    serve_while_stale            = 86400
    request_coalescing           = true
    signed_url_cache_max_age_sec = 0

    negative_caching_policy {
      code = 404
      ttl  = 60
    }
  }
}

resource "google_compute_managed_ssl_certificate" "web_lb" {
  count = var.web_hostname == null ? 0 : 1

  name    = local.lb_certificate_name
  project = var.project_id

  managed {
    domains = [var.web_hostname]
  }
}

resource "google_compute_url_map" "web_lb" {
  count = var.web_hostname == null ? 0 : 1

  name            = local.lb_url_map_name
  project         = var.project_id
  default_service = google_compute_backend_bucket.web_lb[0].id
}

resource "google_compute_url_map" "web_lb_http_redirect" {
  count = var.web_hostname == null ? 0 : 1

  name    = local.lb_http_redirect_name
  project = var.project_id

  default_url_redirect {
    https_redirect         = true
    redirect_response_code = "MOVED_PERMANENTLY_DEFAULT"
    strip_query            = false
  }
}

resource "google_compute_target_https_proxy" "web_lb" {
  count = var.web_hostname == null ? 0 : 1

  name             = local.lb_https_proxy_name
  project          = var.project_id
  url_map          = google_compute_url_map.web_lb[0].id
  ssl_certificates = [google_compute_managed_ssl_certificate.web_lb[0].id]
}

resource "google_compute_target_http_proxy" "web_lb_http_redirect" {
  count = var.web_hostname == null ? 0 : 1

  name    = local.lb_http_proxy_name
  project = var.project_id
  url_map = google_compute_url_map.web_lb_http_redirect[0].id
}

resource "google_compute_global_forwarding_rule" "web_lb_https" {
  count = var.web_hostname == null ? 0 : 1

  name                  = local.lb_https_rule_name
  project               = var.project_id
  ip_address            = google_compute_global_address.web_lb[0].id
  ip_protocol           = "TCP"
  load_balancing_scheme = "EXTERNAL"
  port_range            = "443"
  target                = google_compute_target_https_proxy.web_lb[0].id
}

resource "google_compute_global_forwarding_rule" "web_lb_http_redirect" {
  count = var.web_hostname == null ? 0 : 1

  name                  = local.lb_http_rule_name
  project               = var.project_id
  ip_address            = google_compute_global_address.web_lb[0].id
  ip_protocol           = "TCP"
  load_balancing_scheme = "EXTERNAL"
  port_range            = "80"
  target                = google_compute_target_http_proxy.web_lb_http_redirect[0].id
}
