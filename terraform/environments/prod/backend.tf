terraform {
  backend "gcs" {
    bucket = "dari-agent-host-prod-tfstate"
    prefix = "terraform/environments/prod"
  }
}
