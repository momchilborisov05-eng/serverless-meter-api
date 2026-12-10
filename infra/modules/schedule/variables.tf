variable "name" {
  description = "Name of the EventBridge rule."
  type        = string
}

variable "description" {
  description = "Description of the rule."
  type        = string
  default     = ""
}

variable "schedule_expression" {
  description = "When the rule fires, as an EventBridge cron() or rate() expression (UTC)."
  type        = string
}

variable "enabled" {
  description = "Whether the rule fires."
  type        = bool
  default     = true
}

variable "function_name" {
  description = "Name of the Lambda function the rule invokes."
  type        = string
}

variable "function_arn" {
  description = "ARN of the Lambda function the rule invokes."
  type        = string
}

variable "maximum_event_age_in_seconds" {
  description = "How long EventBridge keeps retrying to deliver an event to the function."
  type        = number
  default     = 3600
}

variable "maximum_retry_attempts" {
  description = "How often EventBridge retries a failed delivery to the function."
  type        = number
  default     = 4
}

variable "tags" {
  description = "Tags added to the rule."
  type        = map(string)
  default     = {}
}
