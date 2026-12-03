# TFI: remote state in the same tfstate bucket as the classes, under its own prefix. The bucket name comes from backend.hcl (NOT committed).
terraform {
  backend "gcs" {
    # bucket = "<project-id>-tfstate"  # comes from backend.hcl (see backend.hcl.example)
    prefix = "phishing-detector/phishing"
  }
}
