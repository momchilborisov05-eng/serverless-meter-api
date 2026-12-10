output "name" {
  description = "Table name."
  value       = aws_dynamodb_table.this.name
}

output "arn" {
  description = "Table ARN."
  value       = aws_dynamodb_table.this.arn
}

output "gsi1_arn" {
  description = "ARN of the readings-by-day index, for IAM policies."
  value       = "${aws_dynamodb_table.this.arn}/index/GSI1"
}
