output "artifact_registry_repository_url" {
  value = module.agent_host_stack.artifact_registry_repository_url
}

output "cloud_run_service_url" {
  value = module.agent_host_stack.cloud_run_service_url
}

output "routing_service_url" {
  value = module.agent_host_stack.routing_service_url
}

output "session_worker_pool_name" {
  value = module.agent_host_stack.session_worker_pool_name
}


output "api_base_url" {
  value = module.agent_host_stack.api_base_url
}

output "api_v1_base_url" {
  value = module.agent_host_stack.api_v1_base_url
}

output "routing_base_url" {
  value = module.agent_host_stack.routing_base_url
}

output "routing_v1_base_url" {
  value = module.agent_host_stack.routing_v1_base_url
}

output "api_hostname" {
  value = module.agent_host_stack.api_hostname
}

output "routing_hostname" {
  value = module.agent_host_stack.routing_hostname
}

output "api_load_balancer_ip_address" {
  value = module.agent_host_stack.api_load_balancer_ip_address
}

output "routing_load_balancer_ip_address" {
  value = module.agent_host_stack.routing_load_balancer_ip_address
}

output "db_migration_job_name" {
  value = module.agent_host_stack.db_migration_job_name
}

output "benchmark_replay_backfill_job_name" {
  value = module.agent_host_stack.benchmark_replay_backfill_job_name
}

output "cloud_sql_connection_name" {
  value = module.agent_host_stack.cloud_sql_connection_name
}

output "cloud_sql_database_name" {
  value = module.agent_host_stack.cloud_sql_database_name
}

output "cloud_sql_user_name" {
  value = module.agent_host_stack.cloud_sql_user_name
}

output "cloud_sql_private_ip" {
  value = module.agent_host_stack.cloud_sql_private_ip
}

output "app_data_bucket_name" {
  value = module.agent_host_stack.app_data_bucket_name
}

output "router_trace_artifacts_bucket_name" {
  value = google_storage_bucket.router_trace_artifacts.name
}

output "router_trace_artifacts_bucket_uri" {
  value = "gs://${google_storage_bucket.router_trace_artifacts.name}"
}

output "router_trace_artifacts_object_prefixes" {
  value = {
    run_root                 = "runs/<run_id>/"
    turns                    = "runs/<run_id>/turns/"
    trajectories             = "runs/<run_id>/trajectories/"
    materialized_contexts    = "runs/<run_id>/materialized-contexts/"
    sandbox_trajectories     = "runs/<run_id>/swebench/sandbox-trajectories/"
    raw_swebench_eval_logs   = "runs/<run_id>/swebench/eval-logs/"
    raw_swebench_predictions = "runs/<run_id>/swebench/predictions/"
  }
}

output "database_password_secret_name" {
  value = module.agent_host_stack.database_password_secret_name
}

output "runtime_service_account_email" {
  value = module.agent_host_stack.runtime_service_account_email
}

output "api_service_account_email" {
  value = module.agent_host_stack.api_service_account_email
}

output "routing_service_account_email" {
  value = module.agent_host_stack.routing_service_account_email
}

output "worker_service_account_email" {
  value = module.agent_host_stack.worker_service_account_email
}

output "secret_names" {
  value = module.agent_host_stack.secret_names
}

output "temporal_namespace_id" {
  value = try(module.temporal_cloud_namespace[0].id, null)
}

output "temporal_namespace_name" {
  value = try(module.temporal_cloud_namespace[0].name, null)
}

output "temporal_namespace_regions" {
  value = try(module.temporal_cloud_namespace[0].regions, null)
}

output "temporal_grpc_endpoint" {
  value = try(module.temporal_cloud_namespace[0].grpc_endpoint, null)
}

output "temporal_mtls_grpc_endpoint" {
  value = try(module.temporal_cloud_namespace[0].mtls_grpc_endpoint, null)
}

output "temporal_web_address" {
  value = try(module.temporal_cloud_namespace[0].web_address, null)
}

output "web_frontend_bucket_name" {
  value = module.web_frontend.bucket_name
}

output "web_frontend_hostname" {
  value = module.web_frontend.web_hostname
}

output "web_frontend_hostnames" {
  value = module.web_frontend.web_hostnames
}

# Same IP as api_load_balancer_ip_address — the API and web share one front door.
output "web_frontend_load_balancer_ip_address" {
  value = module.agent_host_stack.web_load_balancer_ip_address
}

output "web_frontend_base_url" {
  value = module.web_frontend.web_base_url
}

output "web_frontend_url_map_name" {
  value = module.agent_host_stack.web_url_map_name
}

output "landing_page_bucket_name" {
  value = module.landing_page.bucket_name
}

output "landing_page_hostnames" {
  value = module.landing_page.hostnames
}

output "landing_page_base_url" {
  value = module.landing_page.base_url
}

output "landing_page_load_balancer_ip_address" {
  value = module.agent_host_stack.landing_page_load_balancer_ip_address
}

output "landing_page_url_map_name" {
  value = module.agent_host_stack.landing_page_url_map_name
}
