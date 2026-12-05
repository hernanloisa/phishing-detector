variable "project_id" {
  description = "GCP project id. No default on purpose: never hardcode it."
  type        = string
}

variable "billing_account" {
  description = "Billing account id (XXXXXX-XXXXXX-XXXXXX) for the budget alert."
  type        = string
}

variable "region" {
  description = "GCP region. The course uses us-central1 (Iowa) everywhere."
  type        = string
  default     = "us-central1"
}

variable "zone" {
  description = "GCP zone of the (zonal, cheaper) GKE cluster."
  type        = string
  default     = "us-central1-a"
}

variable "budget_usd" {
  description = "Monthly budget in USD; e-mails at 50%, 90% and 100%."
  type        = number
  default     = 20
}

variable "enable_gke" {
  description = "Create the GKE cluster. It costs money while it exists: turn it off when not in use (false + apply)."
  type        = bool
  default     = false
}

variable "machine_type" {
  description = "Node type: e2-standard-2 (2 vCPU, 8 GB) fits the API, the stream workers and PostgreSQL."
  type        = string
  default     = "e2-standard-2"
}

variable "max_node_count" {
  description = "Cap of the node pool autoscaler, so an HPA test cannot burn the budget."
  type        = number
  default     = 3
}

variable "k8s_namespace" {
  description = "Namespace where the phishing chart is installed."
  type        = string
  default     = "default"
}

variable "k8s_service_account" {
  description = "Kubernetes service account of the phishing pods (created by the chart)."
  type        = string
  default     = "phishing"
}

variable "github_repository" {
  description = "owner/name of the GitHub repository allowed to authenticate (Workload Identity Federation)."
  type        = string
}
