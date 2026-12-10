variable "region" {
  description = "The only region this AWS organisation allows"
  type        = string
  default     = "eu-north-1"
}

variable "model_id" {
  description = "Bedrock model for extraction and the assistant (EU cross-region inference profile)"
  type        = string
  default     = "eu.amazon.nova-lite-v1:0"
}

variable "worker_image_tag" {
  description = "Tag of the extraction worker image in ECR (the git commit)"
  type        = string
}

variable "validator_zip" {
  type    = string
  default = "../build/validator.zip"
}

variable "assistant_zip" {
  type    = string
  default = "../build/assistant.zip"
}

variable "memory_id" {
  description = "AgentCore Memory id, created by agent/memory.py (empty: the assistant runs without memory)"
  type        = string
  default     = ""
}

variable "case_lookup_zip" {
  type    = string
  default = "../build/case_lookup.zip"
}

variable "gateway_url" {
  description = "AgentCore Gateway URL, created by agent/gateway.py (empty: the assistant reads the case directly)"
  type        = string
  default     = ""
}
