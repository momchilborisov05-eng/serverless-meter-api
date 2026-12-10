variable "name" {
  description = "Function name. Also used for the IAM role, the log group and the dead-letter queue."
  type        = string
}

variable "description" {
  description = "Function description."
  type        = string
  default     = ""
}

variable "handler" {
  description = "Python handler path, for example meter_api.handlers.ingest.handler."
  type        = string
}

variable "package_path" {
  description = "Path to the deployment zip built by scripts/build_lambda.py."
  type        = string
}

variable "runtime" {
  description = "Lambda runtime. The zip is built for this Python version."
  type        = string
  default     = "python3.12"
}

variable "memory_size" {
  description = "Memory in MB."
  type        = number
  default     = 256
}

variable "timeout" {
  description = "Timeout in seconds."
  type        = number
  default     = 10
}

variable "environment" {
  description = "Environment variables for the function."
  type        = map(string)
  default     = {}
}

variable "log_retention_days" {
  description = "How long CloudWatch keeps the function logs."
  type        = number
  default     = 30
}

variable "dynamodb_statements" {
  description = "DynamoDB permissions of the function role: each entry allows some actions on some table or index ARNs. Empty means no DynamoDB access at all."
  type = list(object({
    actions   = list(string)
    resources = list(string)
  }))
  default = []
}

variable "dead_letter_queue" {
  description = "Create an SQS dead-letter queue for failed asynchronous invocations. Only useful for functions that are invoked asynchronously, like the scheduled rollup."
  type        = bool
  default     = false
}

variable "tags" {
  description = "Tags added to every resource of the module."
  type        = map(string)
  default     = {}
}
