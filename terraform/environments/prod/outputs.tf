output "artifact_registry_repository_url" {
  value = module.agent_host_stack.artifact_registry_repository_url
}

output "cloud_run_service_url" {
  value = module.agent_host_stack.cloud_run_service_url
}

output "api_base_url" {
  value = module.agent_host_stack.api_base_url
}

output "api_v1_base_url" {
  value = module.agent_host_stack.api_v1_base_url
}

output "api_hostname" {
  value = module.agent_host_stack.api_hostname
}

output "api_load_balancer_ip_address" {
  value = module.agent_host_stack.api_load_balancer_ip_address
}

output "db_migration_job_name" {
  value = module.agent_host_stack.db_migration_job_name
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

output "database_password_secret_name" {
  value = module.agent_host_stack.database_password_secret_name
}

output "runtime_service_account_email" {
  value = module.agent_host_stack.runtime_service_account_email
}

output "secret_names" {
  value = module.agent_host_stack.secret_names
}
