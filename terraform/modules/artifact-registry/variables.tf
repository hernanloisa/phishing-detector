variable "region" {
  description = "Region for the Artifact Registry repository."
  type        = string
}

variable "repository_id" {
  description = "Repository id, e.g. \"infra-cloud-template\"."
  type        = string
}

variable "project_id" {
  description = "GCP project id, only used to compose the repository_url output."
  type        = string
}

variable "cleanup_keep_recent" {
  description = "TFI: versions always kept by the cleanup policy. 0 = no cleanup policy at all (the class envs)."
  type        = number
  default     = 0
}

variable "cleanup_older_than_days" {
  description = "TFI: versions older than this are deleted, unless a KEEP rule saves them."
  type        = number
  default     = 7
}

variable "cleanup_keep_tag_prefixes" {
  description = "TFI: tags that are never deleted (release tags vX.Y.Z)."
  type        = list(string)
  default     = ["v"]
}
