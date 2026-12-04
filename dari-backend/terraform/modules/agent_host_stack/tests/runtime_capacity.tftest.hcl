# Offline plan tests. Terraform >= 1.7 is needed for mock providers.
mock_provider "google" {}
mock_provider "random" {}

variables {
  project_id                         = "capacity-test"
  region                             = "us-central1"
  environment                        = "prod"
  db_tier                            = "db-custom-2-7680"
  db_edition                         = "ENTERPRISE"
  db_availability_type               = "ZONAL"
  db_disk_size_gb                    = 50
  db_backup_enabled                  = true
  db_point_in_time_recovery_enabled  = true
  db_deletion_protection             = true
  cloud_run_image                    = "example.test/api:test"
  routing_cloud_run_image            = "example.test/routing:test"
  link_relay_cloud_run_image         = "example.test/routing:test"
  routing_grpo_policy_endpoint       = "https://policy.example.test"
  routing_grpo_policy_model          = "test"
  db_migration_image                 = "example.test/migrate:test"
  public_eval_sync_image             = "example.test/sync:test"
  cloud_run_min_instances            = 1
  cloud_run_max_instances            = 8
  routing_cloud_run_min_instances    = 1
  routing_cloud_run_max_instances    = 16
  network_cidr                       = "10.0.0.0/16"
  private_service_cidr_prefix_length = 16
  vpc_connector_cidr                 = "10.8.0.0/28"
  secret_names                       = ["DATABASE_PASSWORD", "DARI_ROUTING_INTERNAL_TOKEN"]
  manage_runtime_secret_versions     = false
}

run "bounded_production_capacity" {
  command = plan
  assert {
    condition     = local.api_rollout_connection_ceiling == 68
    error_message = "Prod rollout must budget 2 * 8 * 4 plus one overshoot pool."
  }
  assert {
    condition     = local.routing_rollout_connection_ceiling == 264 && local.api_rollout_connection_ceiling + local.routing_rollout_connection_ceiling <= var.database_connection_budget
    error_message = "Prod routing rollout must budget 2 * 16 * (2 + 6) plus one overshoot instance, within the shared budget."
  }
  assert {
    condition = length([for env in google_cloud_run_v2_service.routing.template[0].containers[0].env : env if
      (env.name == "DARI_ACTIVITY_DATABASE_POOL_SIZE" && env.value == "2") ||
    (env.name == "DARI_ROUTING_DATABASE_POOL_SIZE" && env.value == "6")]) == 2
    error_message = "Routing pools must match the budgeted sizes."
  }
  assert {
    condition     = google_cloud_run_v2_service.api.template[0].max_instance_request_concurrency == 4 && google_cloud_run_v2_service.routing.template[0].max_instance_request_concurrency == 16
    error_message = "Set explicit DB-aware API and stream-aware routing concurrency."
  }
  assert {
    condition     = length([for env in google_cloud_run_v2_service.api.template[0].containers[0].env : env if env.name == "DATABASE_MAX_OVERFLOW" && env.value == "0"]) == 1
    error_message = "API pools must disable overflow."
  }
  assert {
    condition     = local.api_rollout_connection_ceiling + local.routing_rollout_connection_ceiling + local.link_relay_rollout_connection_ceiling <= var.database_connection_budget
    error_message = "The Link relay's pool must fit the shared budget too."
  }
  assert {
    condition = (
      google_cloud_run_v2_service.link_relay.template[0].scaling[0].min_instance_count == 1 &&
      google_cloud_run_v2_service.link_relay.template[0].scaling[0].max_instance_count == 1 &&
      google_cloud_run_v2_service.link_relay.template[0].containers[0].resources[0].cpu_idle == false &&
      google_cloud_run_v2_service.link_relay.template[0].timeout == "3600s"
    )
    error_message = "The Link relay holds every computer's connection: exactly one always-on instance with hour-long connections."
  }
}

run "reject_pool_queueing_concurrency" {
  command = plan
  variables {
    api_request_concurrency = 5
  }
  expect_failures = [google_cloud_run_v2_service.api]
}

run "reject_unsafe_instance_cap" {
  command = plan
  variables {
    cloud_run_max_instances = 10
  }
  expect_failures = [google_cloud_run_v2_service.api]
}

run "reject_unsafe_routing_pools" {
  command = plan
  variables {
    routing_database_pool_size = 7
  }
  expect_failures = [google_cloud_run_v2_service.api]
}

run "routing_reads_managed_keys" {
  command = plan
  variables {
    secret_names      = ["DATABASE_PASSWORD", "DARI_ROUTING_INTERNAL_TOKEN", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"]
    anthropic_api_key = "test-anthropic-key"
  }
  assert {
    condition     = length([for env in google_cloud_run_v2_service.routing.template[0].containers[0].env : env if env.name == "DARI_MANAGED_ANTHROPIC_API_KEY"]) == 1
    error_message = "Routing must receive the managed Anthropic key resolve serves."
  }
  assert {
    condition     = toset(keys(google_secret_manager_secret_iam_member.routing_managed_key_access)) == toset(["ANTHROPIC_API_KEY", "OPENAI_API_KEY"])
    error_message = "Routing must read exactly the managed keys in use and the selector's OpenAI key."
  }
}
