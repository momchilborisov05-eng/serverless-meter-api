variable "name" {
  description = "API name. Also used for the access log group, usage plan and API key."
  type        = string
}

variable "stage_name" {
  description = "Stage name, the first segment of every URL path."
  type        = string
  default     = "v1"
}

variable "functions" {
  description = "The Lambda functions behind the routes, by role: health, ingest (POST /readings) and query (GET /meters/{meterId}/...)."
  type = object({
    health = object({ name = string, invoke_arn = string })
    ingest = object({ name = string, invoke_arn = string })
    query  = object({ name = string, invoke_arn = string })
  })
}

variable "throttle_rate_limit" {
  description = "Steady-state requests per second allowed for the API key (usage plan) and per method (stage)."
  type        = number
  default     = 50
}

variable "throttle_burst_limit" {
  description = "Burst size allowed for the API key (usage plan) and per method (stage)."
  type        = number
  default     = 100
}

variable "daily_quota" {
  description = "Requests per day allowed for the API key."
  type        = number
  default     = 100000
}

variable "log_retention_days" {
  description = "How long CloudWatch keeps the access logs."
  type        = number
  default     = 30
}

variable "manage_account_logging_role" {
  description = "Create the account-wide IAM role that lets API Gateway write logs. There is one such setting per account and region, so set this to false if another stack already manages it."
  type        = bool
  default     = true
}

variable "tags" {
  description = "Tags added to every resource of the module."
  type        = map(string)
  default     = {}
}
