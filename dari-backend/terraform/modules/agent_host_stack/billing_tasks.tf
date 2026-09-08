locals {
  billing_tasks_service_account_id        = "dari-billing-tasks"
  billing_finalization_task_queue_name    = "dari-billing-finalize-${var.environment}"
  billing_finalization_task_path          = "/internal/tasks/routing-billing/finalize"
  billing_tasks_query_params              = "source=cloud-tasks"
  billing_tasks_api_host                  = trimprefix(google_cloud_run_v2_service.api.uri, "https://")
  billing_finalization_task_oidc_audience = "${local.public_api_base_url}${local.billing_finalization_task_path}"
  cloud_tasks_service_agent_email         = "service-${data.google_project.current.number}@gcp-sa-cloudtasks.iam.gserviceaccount.com"
}

# This identity signs requests only. It deliberately has no project roles,
# secret access, database access, KMS access, or Cloud Run runtime role. The
# API only verifies its tokens; routing is the sole task creator.
resource "google_service_account" "billing_tasks" {
  account_id   = local.billing_tasks_service_account_id
  display_name = "Dari billing task signer (${var.environment})"
  description  = "Unprivileged OIDC signer for billing Cloud Tasks."
  project      = var.project_id

  depends_on = [google_project_service.required]
}

resource "google_cloud_tasks_queue" "billing_finalization" {
  name     = local.billing_finalization_task_queue_name
  project  = var.project_id
  location = var.region

  rate_limits {
    max_dispatches_per_second = 100
    max_concurrent_dispatches = 100
  }

  retry_config {
    max_attempts       = 100
    max_retry_duration = "2592000s"
    min_backoff        = "1s"
    max_backoff        = "300s"
    max_doublings      = 8
  }

  stackdriver_logging_config {
    sampling_ratio = 1.0
  }

  http_target {
    http_method = "POST"

    uri_override {
      scheme                    = "HTTPS"
      host                      = local.billing_tasks_api_host
      port                      = "443"
      uri_override_enforce_mode = "ALWAYS"

      path_override {
        path = local.billing_finalization_task_path
      }

      query_override {
        query_params = local.billing_tasks_query_params
      }
    }

    header_overrides {
      header {
        key   = "Content-Type"
        value = "application/json"
      }
    }

    oidc_token {
      service_account_email = google_service_account.billing_tasks.email
      audience              = local.billing_finalization_task_oidc_audience
    }
  }

  depends_on = [
    google_project_service.required,
    google_service_account_iam_member.billing_tasks_cloud_tasks_service_agent_token_creator,
    google_service_account_iam_member.billing_tasks_cloud_tasks_service_agent_user,
  ]
}

# Routing may create only finalization work.
resource "google_cloud_tasks_queue_iam_member" "billing_finalization_routing_enqueuer" {
  project  = var.project_id
  location = var.region
  name     = google_cloud_tasks_queue.billing_finalization.name
  role     = "roles/cloudtasks.enqueuer"
  member   = "serviceAccount:${google_service_account.routing.email}"
}

# CreateTask callers must be allowed to attach the queue's fixed OIDC identity.
# Service Account User does not let routing mint arbitrary tokens.
resource "google_service_account_iam_member" "billing_tasks_routing_user" {
  service_account_id = google_service_account.billing_tasks.name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${google_service_account.routing.email}"
}

# Cloud Tasks itself mints the queue's OIDC token at dispatch. Google documents
# Service Account User for its service agent; Token Creator matches the Cloud
# Scheduler convention elsewhere in this module so dispatch never depends on a
# permission the documentation leaves implicit.
resource "google_service_account_iam_member" "billing_tasks_cloud_tasks_service_agent_user" {
  service_account_id = google_service_account.billing_tasks.name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${local.cloud_tasks_service_agent_email}"

  depends_on = [google_project_service.required]
}

resource "google_service_account_iam_member" "billing_tasks_cloud_tasks_service_agent_token_creator" {
  service_account_id = google_service_account.billing_tasks.name
  role               = "roles/iam.serviceAccountTokenCreator"
  member             = "serviceAccount:${local.cloud_tasks_service_agent_email}"

  depends_on = [google_project_service.required]
}
