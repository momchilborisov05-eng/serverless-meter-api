variable "name" {
  description = "Table name."
  type        = string
}

variable "deletion_protection" {
  description = "Block table deletion. Keep true outside throwaway environments."
  type        = bool
  default     = true
}

variable "point_in_time_recovery" {
  description = "Continuous backups with restore to any second in the last 35 days."
  type        = bool
  default     = true
}

variable "tags" {
  description = "Tags added to the table."
  type        = map(string)
  default     = {}
}
