terraform {
  required_version = ">= 1.6"
  required_providers {
    helm = {
      source  = "hashicorp/helm"
      version = "~> 3.0"
    }
  }
}

variable "namespace" {
  type    = string
  default = "agentgate"
}
variable "origin" {
  type = string
  validation {
    condition     = can(regex("^https://[a-zA-Z0-9.-]+(:[0-9]+)?$", var.origin))
    error_message = "Provide an HTTPS origin without a path."
  }
}
variable "image" {
  type = string
}
variable "existing_secret" {
  type = string
}

variable "trust_config_map" {
  type    = string
  default = ""
}
variable "workload_service_account" {
  type    = string
  default = ""
}

resource "helm_release" "agentgate" {
  name             = "agentgate"
  namespace        = var.namespace
  chart            = "${path.module}/../helm/agentgate"
  atomic           = true
  create_namespace = false
  values = [yamlencode({
    image                  = var.image
    existingSecret         = var.existing_secret
    origin                 = var.origin
    trustConfigMap         = var.trust_config_map
    workloadServiceAccount = var.workload_service_account
  })]
}
