# Stage 8: identity of GitHub Actions in GCP, without keys (Workload Identity
# Federation). GitHub signs a short-lived token per run ("I am a workflow of <repository> on <ref>"); GCP checks it and lends a service account for that
# run only. Nothing is stored in GitHub that could leak.
#
#   phishing-ci-publisher  pushes images to the "phishing" repository, nothing else
#   phishing-ci-deployer   deploys workloads into GKE (container.developer), only from the main branch; it cannot change the infrastructure

resource "google_iam_workload_identity_pool" "github" {
  workload_identity_pool_id = "phishing-github"
  display_name              = "TFI GitHub Actions"
  description               = "OIDC tokens of the phishing-detector repository."

  depends_on = [google_project_service.apis]
}

resource "google_iam_workload_identity_pool_provider" "github" {
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = "github"
  display_name                       = "GitHub OIDC"

  attribute_mapping = {
    "google.subject"       = "assertion.sub"
    "attribute.repository" = "assertion.repository"
    "attribute.ref"        = "assertion.ref"
  }
  # Tokens of any other repository are rejected before any permission is checked.
  attribute_condition = "assertion.repository == '${var.github_repository}'"

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
}

locals {
  github_principals = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github.name}"
}

# --- publish: push images ------------------------------------------------------

resource "google_service_account" "ci_publisher" {
  account_id   = "phishing-ci-publisher"
  display_name = "TFI CI: push images to the phishing repository"

  depends_on = [google_project_service.apis]
}

resource "google_artifact_registry_repository_iam_member" "ci_publisher_writes" {
  location   = var.region
  repository = module.artifact_registry.repository_id
  role       = "roles/artifactregistry.writer"
  member     = "serviceAccount:${google_service_account.ci_publisher.email}"
}

# Any workflow run of the repository (the provider already filters it).
resource "google_service_account_iam_member" "ci_publisher_from_github" {
  service_account_id = google_service_account.ci_publisher.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "${local.github_principals}/attribute.repository/${var.github_repository}"
}

# --- deploy: helm upgrade in GKE -----------------------------------------------

resource "google_service_account" "ci_deployer" {
  account_id   = "phishing-ci-deployer"
  display_name = "TFI CI: deploy workloads into GKE (no infrastructure changes)"

  depends_on = [google_project_service.apis]
}

resource "google_project_iam_member" "ci_deployer_deploys" {
  project = var.project_id
  role    = "roles/container.developer"
  member  = "serviceAccount:${google_service_account.ci_deployer.email}"
}

# Only runs on the main branch can deploy: not a pull request, not another branch.
resource "google_service_account_iam_member" "ci_deployer_from_main" {
  service_account_id = google_service_account.ci_deployer.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "${local.github_principals}/attribute.ref/refs/heads/main"
}
