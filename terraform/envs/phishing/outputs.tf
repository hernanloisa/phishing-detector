output "artifact_registry_url" {
  description = "Prefix of the images: <this>/phishing:<commit sha>."
  value       = module.artifact_registry.repository_url
}

output "registry_bucket" {
  description = "Model registry: gs://<this>/registry/<version>/ and gs://<this>/known/."
  value       = google_storage_bucket.registry.name
}

output "runtime_service_account" {
  description = "Google service account of the pods (annotation of the Kubernetes service account)."
  value       = google_service_account.runtime.email
}

output "gke_get_credentials" {
  description = "Command that points kubectl at the cluster."
  value       = var.enable_gke ? "gcloud container clusters get-credentials ${module.gke[0].cluster_name} --zone ${var.zone} --project ${var.project_id}" : null
}

# Stage 8: the repository variables of GitHub Actions (identifiers, not secrets).
output "github_workload_identity_provider" {
  description = "GCP_WORKLOAD_IDENTITY_PROVIDER"
  value       = google_iam_workload_identity_pool_provider.github.name
}

output "github_publisher_service_account" {
  description = "GCP_SERVICE_ACCOUNT"
  value       = google_service_account.ci_publisher.email
}

output "github_deployer_service_account" {
  description = "GCP_DEPLOY_SERVICE_ACCOUNT"
  value       = google_service_account.ci_deployer.email
}
