terraform {
  required_version = ">= 1.5.0"

  required_providers {
    temporalcloud = {
      source  = "temporalio/temporalcloud"
      version = "~> 1.3"
    }
  }
}

resource "temporalcloud_namespace" "this" {
  name           = var.namespace_name
  regions        = var.regions
  retention_days = var.retention_days
  api_key_auth   = var.api_key_auth

  namespace_lifecycle = {
    enable_delete_protection = var.enable_delete_protection
  }
}
