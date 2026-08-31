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

moved {
  from = google_project_service.compute
  to   = google_project_service.compute[0]
}

moved {
  from = google_project_service.storage
  to   = google_project_service.storage[0]
}

locals {
  bucket_name                 = var.site_name == "landing" ? "${var.project_id}-landing-page" : "${var.project_id}-${var.site_name}-landing-page"
  lb_prefix                   = var.site_name == "landing" ? "agent-host-landing-${var.environment}-lb" : "agent-host-${var.site_name}-${var.environment}-lb"
  lb_backend_name             = "${local.lb_prefix}-backend"
  ssl_certificate_name_prefix = coalesce(var.ssl_certificate_name_prefix, local.lb_prefix)
  hostnames                   = toset(var.hostnames)
}

resource "google_project_service" "compute" {
  count = var.manage_project_services ? 1 : 0

  project            = var.project_id
  service            = "compute.googleapis.com"
  disable_on_destroy = false
}

resource "google_project_service" "storage" {
  count = var.manage_project_services ? 1 : 0

  project            = var.project_id
  service            = "storage.googleapis.com"
  disable_on_destroy = false
}

# Standalone static landing page bucket. CI syncs a static site bundle here
# independently from the authenticated app frontend bundle.
resource "google_storage_bucket" "landing_page" {
  name                        = local.bucket_name
  project                     = var.project_id
  location                    = var.bucket_location
  storage_class               = "STANDARD"
  uniform_bucket_level_access = true
  force_destroy               = false

  website {
    main_page_suffix = "index.html"
    not_found_page   = var.not_found_page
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

resource "google_storage_bucket_iam_member" "public_read" {
  bucket = google_storage_bucket.landing_page.name
  role   = "roles/storage.objectViewer"
  member = "allUsers"
}

resource "google_compute_backend_bucket" "landing_page" {
  name        = local.lb_backend_name
  project     = var.project_id
  bucket_name = google_storage_bucket.landing_page.name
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

resource "google_compute_managed_ssl_certificate" "landing_page" {
  for_each = local.hostnames

  name    = "${local.ssl_certificate_name_prefix}-${replace(each.value, ".", "-")}-cert"
  project = var.project_id

  managed {
    domains = [each.value]
  }

  lifecycle {
    create_before_destroy = true
  }
}
