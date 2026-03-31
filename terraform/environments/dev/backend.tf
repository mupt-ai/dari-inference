terraform {
  backend "gcs" {
    bucket = "dari-agent-host-dev-tfstate"
    prefix = "terraform/environments/dev"
  }
}
