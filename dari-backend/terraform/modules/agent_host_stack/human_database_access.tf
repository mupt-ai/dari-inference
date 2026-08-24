locals {
  human_database_access_enabled = var.human_database_readers_group_email != null
  human_database_access_zone    = coalesce(var.human_database_access_zone, "${var.region}-a")
  database_bastion_name         = "agent-host-db-bastion"
  database_bastion_network_tag  = "agent-host-db-bastion"
  database_readers_member       = local.human_database_access_enabled ? "group:${var.human_database_readers_group_email}" : null
}

resource "google_compute_instance" "database_bastion" {
  count = local.human_database_access_enabled ? 1 : 0

  project                   = var.project_id
  zone                      = local.human_database_access_zone
  name                      = local.database_bastion_name
  machine_type              = "e2-micro"
  allow_stopping_for_update = true
  can_ip_forward            = false
  deletion_protection       = var.db_deletion_protection
  tags                      = [local.database_bastion_network_tag]

  boot_disk {
    auto_delete = true

    initialize_params {
      image = "projects/debian-cloud/global/images/family/debian-12"
      size  = 10
      type  = "pd-balanced"
    }
  }

  network_interface {
    subnetwork = google_compute_subnetwork.main.id
  }

  # An empty scope set explicitly creates the VM without a service account.
  service_account {
    scopes = []
  }

  metadata = {
    "block-project-ssh-keys" = "TRUE"
    "enable-oslogin"         = "TRUE"
    "serial-port-enable"     = "FALSE"
  }

  metadata_startup_script = templatefile(
    "${path.module}/templates/database_bastion_startup.sh.tftpl",
    { database_private_ip = google_sql_database_instance.postgres.private_ip_address },
  )

  shielded_instance_config {
    enable_integrity_monitoring = true
    enable_secure_boot          = true
    enable_vtpm                 = true
  }

  scheduling {
    automatic_restart   = true
    on_host_maintenance = "MIGRATE"
    provisioning_model  = "STANDARD"
  }

  labels = {
    environment = var.environment
    purpose     = "database-forwarding"
  }

  depends_on = [google_project_service.required]
}

resource "google_compute_firewall" "database_bastion_iap_ssh" {
  count = local.human_database_access_enabled ? 1 : 0

  project       = var.project_id
  name          = "agent-host-db-bastion-iap-ssh"
  network       = google_compute_network.main.name
  direction     = "INGRESS"
  priority      = 900
  source_ranges = ["35.235.240.0/20"]
  target_tags   = [local.database_bastion_network_tag]

  allow {
    protocol = "tcp"
    ports    = ["22"]
  }
}

resource "google_compute_firewall" "database_bastion_database_egress" {
  count = local.human_database_access_enabled ? 1 : 0

  project            = var.project_id
  name               = "agent-host-db-bastion-database-egress"
  network            = google_compute_network.main.name
  direction          = "EGRESS"
  priority           = 900
  destination_ranges = ["${google_sql_database_instance.postgres.private_ip_address}/32"]
  target_tags        = [local.database_bastion_network_tag]

  allow {
    protocol = "tcp"
    ports    = ["5432"]
  }
}

resource "google_compute_firewall" "database_bastion_deny_other_egress" {
  count = local.human_database_access_enabled ? 1 : 0

  project            = var.project_id
  name               = "agent-host-db-bastion-deny-other-egress"
  network            = google_compute_network.main.name
  direction          = "EGRESS"
  priority           = 1000
  destination_ranges = ["0.0.0.0/0"]
  target_tags        = [local.database_bastion_network_tag]

  deny {
    protocol = "all"
  }
}

resource "google_iap_tunnel_instance_iam_member" "database_readers" {
  count = local.human_database_access_enabled ? 1 : 0

  project  = var.project_id
  zone     = local.human_database_access_zone
  instance = google_compute_instance.database_bastion[0].name
  role     = "roles/iap.tunnelResourceAccessor"
  member   = local.database_readers_member
}

resource "google_project_iam_member" "database_readers_os_login" {
  count = local.human_database_access_enabled ? 1 : 0

  project = var.project_id
  role    = "roles/compute.osLogin"
  member  = local.database_readers_member
}

resource "google_project_iam_member" "database_readers_cloudsql_login" {
  count = local.human_database_access_enabled ? 1 : 0

  project = var.project_id
  role    = "roles/cloudsql.instanceUser"
  member  = local.database_readers_member
}

resource "google_sql_user" "database_readers" {
  count = local.human_database_access_enabled ? 1 : 0

  project  = var.project_id
  instance = google_sql_database_instance.postgres.name
  name     = var.human_database_readers_group_email
  type     = "CLOUD_IAM_GROUP"
}

resource "google_storage_bucket_iam_member" "database_readers_routing_logs" {
  count = local.human_database_access_enabled ? 1 : 0

  bucket = google_storage_bucket.routing_logs.name
  role   = "roles/storage.objectViewer"
  member = local.database_readers_member
}
