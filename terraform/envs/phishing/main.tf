# TFI environment: the phishing domain checker on GCP. It reuses the template
# modules (network, artifact-registry, gke) and adds what this case needs:
#   - a bucket for the model registry (the pods download model.version from it)
#   - a runtime service account that can only READ that bucket, used by the pods through Workload Identity (no downloaded keys)
#   - a monthly budget alert
# Nothing project-specific is hardcoded: it comes from phishing.tfvars and
# backend.hcl, both git-ignored.

terraform {
  required_version = ">= 1.6"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 5.0"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region

  # The Billing Budgets API charges its quota to a project; with personal credentials it must be told which one, or the budget fails to create.
  user_project_override = true
  billing_project       = var.project_id
}

locals {
  name_prefix = "phishing"
}

# APIs this environment uses. Never disabled on destroy: the classes use them too.
resource "google_project_service" "apis" {
  for_each = toset([
    "compute.googleapis.com",
    "container.googleapis.com",
    "artifactregistry.googleapis.com",
    "storage.googleapis.com",
    "iam.googleapis.com",
    "cloudresourcemanager.googleapis.com",
    "billingbudgets.googleapis.com",
    "iamcredentials.googleapis.com", # GitHub Actions: short-lived tokens
    "sts.googleapis.com",            # GitHub Actions: token exchange
  ])
  service            = each.value
  disable_on_destroy = false
}

module "network" {
  source = "../../modules/network"

  name_prefix = local.name_prefix
  region      = var.region

  depends_on = [google_project_service.apis]
}

# Its own repository: the TFI images do not mix with the classes' ones.
module "artifact_registry" {
  source = "../../modules/artifact-registry"

  project_id    = var.project_id
  region        = var.region
  repository_id = "phishing"

  # Stage 8: CI pushes ~130 MB per merge to main. Keep the 5 most recent
  # versions and every vX.Y.Z tag; delete the rest after 7 days.
  cleanup_keep_recent = 5

  depends_on = [google_project_service.apis]
}

module "gke" {
  source = "../../modules/gke"
  count  = var.enable_gke ? 1 : 0

  name                      = "${local.name_prefix}-gke"
  zone                      = var.zone
  environment               = "dev"
  network_id                = module.network.network_id
  subnetwork_id             = module.network.subnetwork_id
  machine_type              = var.machine_type
  max_node_count            = var.max_node_count
  workload_identity_project = var.project_id
}

# --- model registry -----

resource "google_storage_bucket" "registry" {
  name     = "${var.project_id}-phishing-registry"
  location = var.region

  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"

  # The registry never overwrites a version; object versioning also keeps any replaced or deleted file recoverable.
  versioning {
    enabled = true
  }

  labels = {
    app        = "phishing"
    managed_by = "terraform"
  }

  depends_on = [google_project_service.apis]
}

# --- identity of the pods (least privilege) -------

resource "google_service_account" "runtime" {
  account_id   = "phishing-runtime"
  display_name = "TFI phishing pods: read the model registry"

  depends_on = [google_project_service.apis]
}

resource "google_storage_bucket_iam_member" "runtime_reads_registry" {
  bucket = google_storage_bucket.registry.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${google_service_account.runtime.email}"
}

# Workload Identity: the Kubernetes service account <namespace>/<name> acts as phishing-runtime. Only with the cluster: its identity pool exists only then.
resource "google_service_account_iam_member" "runtime_workload_identity" {
  count = var.enable_gke ? 1 : 0

  service_account_id = google_service_account.runtime.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "serviceAccount:${var.project_id}.svc.id.goog[${var.k8s_namespace}/${var.k8s_service_account}]"

  depends_on = [module.gke]
}

# --- budget alert -----

# The project number for the budget filter. No depends_on on the APIs: with
# it, every change to that list would show the budget as "changed".
data "google_project" "this" {}

resource "google_billing_budget" "monthly" {
  billing_account = var.billing_account
  display_name    = "phishing-detector monthly"

  budget_filter {
    projects = ["projects/${data.google_project.this.number}"]
  }

  amount {
    specified_amount {
      currency_code = "USD"
      units         = tostring(var.budget_usd)
    }
  }

  # E-mails go to the billing account admins (the default notification).
  threshold_rules {
    threshold_percent = 0.5
  }
  threshold_rules {
    threshold_percent = 0.9
  }
  threshold_rules {
    threshold_percent = 1.0
  }

  depends_on = [google_project_service.apis]
}
