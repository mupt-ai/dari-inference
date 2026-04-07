terraform {
  required_version = ">= 1.5.0"

  required_providers {
    temporalcloud = {
      source  = "temporalio/temporalcloud"
      version = "~> 1.3"
    }
  }
}

locals {
  runtime_api_key_enabled = var.api_key_auth
  runtime_service_account_name = coalesce(
    var.runtime_service_account_name,
    "${var.namespace_name}-runtime",
  )
  runtime_service_account_description = coalesce(
    var.runtime_service_account_description,
    "Runtime SDK client for the ${var.namespace_name} namespace.",
  )
  runtime_api_key_display_name = coalesce(
    var.runtime_api_key_display_name,
    "${var.namespace_name}-runtime",
  )
  runtime_api_key_description = coalesce(
    var.runtime_api_key_description,
    "Runtime API key for the ${var.namespace_name} namespace.",
  )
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

resource "temporalcloud_service_account" "runtime" {
  count = local.runtime_api_key_enabled ? 1 : 0

  name        = local.runtime_service_account_name
  description = local.runtime_service_account_description

  namespace_scoped_access = {
    namespace_id = temporalcloud_namespace.this.id
    permission   = var.runtime_service_account_permission
  }
}

resource "temporalcloud_apikey" "runtime" {
  count = local.runtime_api_key_enabled ? 1 : 0

  display_name = local.runtime_api_key_display_name
  description  = local.runtime_api_key_description
  owner_type   = "service-account"
  owner_id     = temporalcloud_service_account.runtime[0].id
  expiry_time  = var.runtime_api_key_expiry_time
  disabled     = false
}
