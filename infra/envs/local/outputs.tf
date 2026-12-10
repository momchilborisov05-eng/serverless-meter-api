output "api_base_url" {
  description = "Base URL of the API on LocalStack. Append a route, for example /health."
  value       = "${var.localstack_endpoint}/restapis/${module.api.rest_api_id}/${module.api.stage_name}/_user_request_"
}

output "api_key" {
  description = "Client API key, sent in the X-API-Key header."
  value       = module.api.api_key
  sensitive   = true
}

output "table_name" {
  description = "DynamoDB table name."
  value       = module.table.name
}

output "rollup_function_name" {
  description = "Name of the rollup function, for manual runs and backfills."
  value       = module.rollup_function.function_name
}

output "alarm_topic_arn" {
  description = "SNS topic that receives the alarms."
  value       = module.alarms.topic_arn
}
