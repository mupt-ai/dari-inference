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
  bucket_name         = "${var.project_id}-web-frontend"
  lb_prefix           = "agent-host-web-${var.environment}-lb"
  lb_backend_name     = "${local.lb_prefix}-backend"
  lb_certificate_name = coalesce(var.web_ssl_certificate_name, "${local.lb_prefix}-cert")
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

# Public read access so the shared load balancer's backend bucket (and the
# bucket's own website endpoint) can serve objects to the world.
resource "google_storage_bucket_iam_member" "public_read" {
  bucket = google_storage_bucket.web.name
  role   = "roles/storage.objectViewer"
  member = "allUsers"
}

# Backend bucket fronts the GCS bucket through Cloud CDN. Cache settings:
# Vite emits content-hashed asset filenames under `dist/assets/` so the JS/CSS
# bundles are immutable per build; `index.html` itself MUST NOT be cached for
# long or stale shells will keep loading deleted asset hashes after a deploy.
# The CI step that uploads sets per-object Cache-Control to back this up.
#
# This backend bucket is attached to the shared front-door URL map owned by
# `agent_host_stack` via a host_rule for `var.web_hostname`. The SSL cert
# below is attached to the same LB's HTTPS proxy.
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

  depends_on = [google_project_service.compute]
}

resource "google_compute_managed_ssl_certificate" "web_lb" {
  count = var.web_hostname == null ? 0 : 1

  name    = local.lb_certificate_name
  project = var.project_id

  managed {
    domains = [var.web_hostname]
  }

  lifecycle {
    create_before_destroy = true
  }
}

resource "google_compute_managed_ssl_certificate" "additional_web_lb" {
  for_each = var.web_hostname == null ? toset([]) : toset(var.additional_web_hostnames)

  name    = "${local.lb_prefix}-${replace(each.value, ".", "-")}-cert"
  project = var.project_id

  managed {
    domains = [each.value]
  }

  lifecycle {
    create_before_destroy = true
  }
}
