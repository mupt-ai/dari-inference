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
