output "id" {
  value = temporalcloud_namespace.this.id
}

output "name" {
  value = temporalcloud_namespace.this.name
}

output "regions" {
  value = temporalcloud_namespace.this.regions
}

output "grpc_endpoint" {
  value = temporalcloud_namespace.this.endpoints.grpc_address
}

output "mtls_grpc_endpoint" {
  value = temporalcloud_namespace.this.endpoints.mtls_grpc_address
}

output "web_address" {
  value = temporalcloud_namespace.this.endpoints.web_address
}

output "runtime_service_account_id" {
  value = try(temporalcloud_service_account.runtime[0].id, null)
}

output "runtime_api_key_id" {
  value = try(temporalcloud_apikey.runtime[0].id, null)
}

output "runtime_api_key_token" {
  value     = try(temporalcloud_apikey.runtime[0].token, null)
  sensitive = true
}
