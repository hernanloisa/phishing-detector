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
