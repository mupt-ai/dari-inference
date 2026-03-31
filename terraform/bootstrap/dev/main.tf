module "bootstrap" {
  source = "../../modules/bootstrap"

  environment                 = "dev"
  github_owner                = "mupt-ai"
  github_repo                 = "agent-host"
  project_id                  = "dari-agent-host-dev"
  terraform_state_bucket_name = "dari-agent-host-dev-tfstate"
}

output "project_id" {
  value = module.bootstrap.project_id
}

output "project_number" {
  value = module.bootstrap.project_number
}

output "terraform_service_account_email" {
  value = module.bootstrap.terraform_service_account_email
}

output "workload_identity_provider_name" {
  value = module.bootstrap.workload_identity_provider_name
}
