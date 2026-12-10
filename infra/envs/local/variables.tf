variable "region" {
  description = "Region name sent to LocalStack."
  type        = string
  default     = "eu-central-1"
}

variable "localstack_endpoint" {
  description = "LocalStack edge endpoint."
  type        = string
  default     = "http://localhost:4566"
}

variable "name_prefix" {
  description = "Prefix of every resource name."
  type        = string
  default     = "meter-api-local"
}

variable "lambda_package_path" {
  description = "Lambda zip built by scripts/build_lambda.py. Defaults to build/lambda.zip in the repository root."
  type        = string
  default     = null
}

variable "log_retention_days" {
  description = "Retention of the Lambda and API Gateway log groups."
  type        = number
  default     = 7
}

variable "log_level" {
  description = "Log level of the Lambda functions (POWERTOOLS_LOG_LEVEL)."
  type        = string
  default     = "INFO"
}

variable "rollup_schedule" {
  description = "When the daily rollup runs (UTC). It always rolls up the previous day."
  type        = string
  default     = "cron(15 0 * * ? *)"
}

variable "spike_factor" {
  description = "A day is a spike when its consumption is above this factor times the median of recent complete days."
  type        = number
  default     = 3
}

variable "spike_window_days" {
  description = "How many days before the rolled-up day form the baseline."
  type        = number
  default     = 7
}
