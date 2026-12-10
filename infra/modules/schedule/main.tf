# EventBridge rule that invokes a Lambda function on a schedule.
#
# EventBridge invokes the function asynchronously. Retries of a failing function and its
# dead-letter queue are configured on the function (modules/lambda); the retry policy here
# only covers delivering the event to the function.

resource "aws_cloudwatch_event_rule" "this" {
  name                = var.name
  description         = var.description
  schedule_expression = var.schedule_expression
  state               = var.enabled ? "ENABLED" : "DISABLED"
  tags                = var.tags
}

resource "aws_cloudwatch_event_target" "this" {
  rule      = aws_cloudwatch_event_rule.this.name
  target_id = "invoke-${var.function_name}"
  arn       = var.function_arn

  retry_policy {
    maximum_event_age_in_seconds = var.maximum_event_age_in_seconds
    maximum_retry_attempts       = var.maximum_retry_attempts
  }
}

resource "aws_lambda_permission" "events" {
  statement_id  = "AllowEventBridge_${var.name}"
  action        = "lambda:InvokeFunction"
  function_name = var.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.this.arn
}
