# Class 3 (Docker) / class 4 (CI/CD): where `ci.yml` pushes the images, using
# Workload Identity Federation (no JSON keys, see the .github/workflows).
#
# TFI stage 8: optional cleanup policy, so every merge to main does not add
# ~130 MB forever. Off by default (cleanup_keep_recent = 0): the class envs
# (dev, prod) do not change. Artifact Registry applies DELETE, then KEEP wins.

resource "google_artifact_registry_repository" "this" {
  location      = var.region
  repository_id = var.repository_id
  description   = "Docker images for the catedra repo template (servicio patron, model, pow)."
  format        = "DOCKER"

  labels = {
    managed_by = "opentofu"
  }

  cleanup_policy_dry_run = var.cleanup_keep_recent > 0 ? false : null

  # Delete what is older than N days...
  dynamic "cleanup_policies" {
    for_each = var.cleanup_keep_recent > 0 ? [1] : []
    content {
      id     = "delete-older-than-${var.cleanup_older_than_days}d"
      action = "DELETE"
      condition {
        tag_state  = "ANY"
        older_than = "${var.cleanup_older_than_days * 86400}s"
      }
    }
  }

  # ...but always keep the most recent versions (something to deploy or roll back to)...
  dynamic "cleanup_policies" {
    for_each = var.cleanup_keep_recent > 0 ? [1] : []
    content {
      id     = "keep-most-recent"
      action = "KEEP"
      most_recent_versions {
        keep_count = var.cleanup_keep_recent
      }
    }
  }

  # ...and every release tag (vX.Y.Z), which never expires.
  dynamic "cleanup_policies" {
    for_each = var.cleanup_keep_recent > 0 && length(var.cleanup_keep_tag_prefixes) > 0 ? [1] : []
    content {
      id     = "keep-release-tags"
      action = "KEEP"
      condition {
        tag_state    = "TAGGED"
        tag_prefixes = var.cleanup_keep_tag_prefixes
      }
    }
  }
}
