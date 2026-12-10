output "rest_api_id" {
  description = "REST API id."
  value       = aws_api_gateway_rest_api.this.id
}

output "stage_name" {
  description = "Stage name."
  value       = aws_api_gateway_stage.this.stage_name
}

output "invoke_url" {
  description = "Base URL of the stage on AWS (https://<id>.execute-api.<region>.amazonaws.com/<stage>)."
  value       = aws_api_gateway_stage.this.invoke_url
}

output "api_key" {
  description = "Value of the client API key, sent in the X-API-Key header."
  value       = aws_api_gateway_api_key.this.value
  sensitive   = true
}

output "access_log_group_name" {
  description = "CloudWatch log group with one JSON line per request."
  value       = aws_cloudwatch_log_group.access.name
}
