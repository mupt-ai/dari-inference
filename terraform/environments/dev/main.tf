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

module "agent_host_stack" {
  source = "../../modules/agent_host_stack"

  api_hostname                       = var.api_hostname
  db_migration_image                 = var.db_migration_image
  cloud_run_image                    = var.cloud_run_image
  cloud_run_max_instances            = var.cloud_run_max_instances
  cloud_run_min_instances            = var.cloud_run_min_instances
  db_availability_type               = "ZONAL"
  db_backup_enabled                  = true
  db_deletion_protection             = false
  db_disk_size_gb                    = 20
  db_edition                         = "ENTERPRISE"
  db_point_in_time_recovery_enabled  = false
  db_tier                            = var.db_tier
  environment                        = var.environment
  network_cidr                       = "10.10.0.0/24"
  private_service_cidr_prefix_length = 16
  project_id                         = var.project_id
  region                             = var.region
  secret_names                       = ["OPENAI_API_KEY", "INTERNAL_API_TOKEN"]
  vpc_connector_cidr                 = "10.11.0.0/28"
}
