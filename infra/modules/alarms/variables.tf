variable "name" {
  description = "Prefix for the SNS topic and alarm names."
  type        = string
}

variable "function_names" {
  description = "Lambda functions to watch, keyed by a short label (for example ingest = \"meter-api-local-ingest\"). Each gets an alarm on its Errors metric."
  type        = map(string)
}

variable "dead_letter_queue_names" {
  description = "SQS dead-letter queues to watch, keyed by a short label. Each gets an alarm when a message is waiting."
  type        = map(string)
  default     = {}
}

variable "error_threshold" {
  description = "Number of function errors within one period that raises the alarm."
  type        = number
  default     = 1
}

variable "period_seconds" {
  description = "Length of one evaluation period in seconds."
  type        = number
  default     = 300
}

variable "tags" {
  description = "Tags added to every resource of the module."
  type        = map(string)
  default     = {}
}
