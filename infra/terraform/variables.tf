variable "project" {
  description = "Name prefix for every resource."
  type        = string
  default     = "claimpilot"
}

variable "region" {
  description = "Main AWS region. Mumbai keeps claim documents in India."
  type        = string
  default     = "ap-south-1"
}

variable "github_repository" {
  description = "owner/name of the GitHub repository allowed to deploy through OIDC."
  type        = string
  default     = "AnujKaiprath04/ClaimPilot"
}

variable "create_github_oidc_provider" {
  description = "Set false if the account already has the token.actions.githubusercontent.com provider."
  type        = bool
  default     = true
}

variable "image_tag" {
  description = "Image tag for the first task definitions. Later deploys register new revisions from CI."
  type        = string
  default     = "bootstrap"
}

variable "api_count" {
  description = "Number of API tasks."
  type        = number
  default     = 1
}

variable "worker_count" {
  description = "Number of claim worker tasks (run on Fargate Spot)."
  type        = number
  default     = 1
}

variable "worker_threads" {
  description = "Claim worker threads inside each worker task."
  type        = number
  default     = 2
}

variable "db_instance_class" {
  description = "RDS instance class."
  type        = string
  default     = "db.t4g.micro"
}

variable "db_allocated_storage" {
  description = "RDS storage in GB."
  type        = number
  default     = 20
}

variable "db_deletion_protection" {
  description = "Protect the database from terraform destroy. Turn off before tearing down."
  type        = bool
  default     = false
}

variable "enable_waf" {
  description = "Attach a WAF web ACL (per-IP rate limit and IP reputation list) to CloudFront. About $7 a month."
  type        = bool
  default     = true
}

variable "waf_rate_limit" {
  description = "Requests per IP in any 5-minute window before WAF blocks it."
  type        = number
  default     = 1000
}

variable "budget_email" {
  description = "If set, AWS Budgets emails this address at 80% and 100% of monthly_budget_usd."
  type        = string
  default     = ""
}

variable "monthly_budget_usd" {
  description = "Monthly cost budget for the alert."
  type        = number
  default     = 60
}

variable "log_retention_days" {
  description = "CloudWatch log retention."
  type        = number
  default     = 14
}
