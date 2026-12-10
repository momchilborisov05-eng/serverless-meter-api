# One Lambda function with its own role, log group and (optionally) dead-letter queue.
# The role can only write to its own log group, send traces, use the DynamoDB actions
# listed in var.dynamodb_statements on the ARNs listed there, and send to its own queue.

resource "aws_cloudwatch_log_group" "this" {
  # checkov:skip=CKV_AWS_158:Logs are encrypted with the CloudWatch Logs service key. A customer managed KMS key adds cost and a key policy to maintain.
  # checkov:skip=CKV_AWS_338:Retention is a variable (default 30 days) to keep log storage cheap. Raise it where an audit rule asks for a year.
  name              = "/aws/lambda/${var.name}"
  retention_in_days = var.log_retention_days
  tags              = var.tags
}

data "aws_iam_policy_document" "assume_role" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "this" {
  name               = var.name
  description        = "Execution role of the ${var.name} function."
  assume_role_policy = data.aws_iam_policy_document.assume_role.json
  tags               = var.tags
}

data "aws_iam_policy_document" "permissions" {
  statement {
    sid       = "WriteOwnLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.this.arn}:*"]
  }

  # X-Ray trace upload actions do not support resource-level permissions.
  statement {
    sid       = "SendTraces"
    actions   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords"]
    resources = ["*"]
  }

  dynamic "statement" {
    for_each = var.dynamodb_statements

    content {
      sid       = "DynamoDb${statement.key}"
      actions   = statement.value.actions
      resources = statement.value.resources
    }
  }

  dynamic "statement" {
    for_each = aws_sqs_queue.dead_letter

    content {
      sid       = "SendToDeadLetterQueue"
      actions   = ["sqs:SendMessage"]
      resources = [statement.value.arn]
    }
  }
}

resource "aws_iam_role_policy" "this" {
  name   = "${var.name}-permissions"
  role   = aws_iam_role.this.id
  policy = data.aws_iam_policy_document.permissions.json
}

resource "aws_sqs_queue" "dead_letter" {
  # checkov:skip=CKV2_AWS_73:Encrypted with SQS managed keys (SSE-SQS). The queue holds only rollup trigger events, no meter data.
  count = var.dead_letter_queue ? 1 : 0

  name                      = "${var.name}-dlq"
  message_retention_seconds = 1209600
  sqs_managed_sse_enabled   = true
  tags                      = var.tags
}

resource "aws_lambda_function" "this" {
  # checkov:skip=CKV_AWS_115:No reserved concurrency: it fails on new accounts with the default quota of 10. Traffic is limited by the API usage plan and stage throttling.
  # checkov:skip=CKV_AWS_116:A dead-letter queue only applies to asynchronous invokes. It is enabled for the scheduled rollup (var.dead_letter_queue); API functions are invoked synchronously.
  # checkov:skip=CKV_AWS_117:No VPC: the functions only call DynamoDB over its public HTTPS endpoint, and a VPC would need NAT or endpoints.
  # checkov:skip=CKV_AWS_173:Environment variables hold only the table name and tuning values, no secrets.
  # checkov:skip=CKV_AWS_272:Code signing is out of scope for this project; the zip is built in CI from the repository.
  function_name    = var.name
  description      = var.description
  role             = aws_iam_role.this.arn
  handler          = var.handler
  runtime          = var.runtime
  architectures    = ["x86_64"]
  filename         = var.package_path
  source_code_hash = filebase64sha256(var.package_path)
  memory_size      = var.memory_size
  timeout          = var.timeout

  environment {
    variables = var.environment
  }

  tracing_config {
    mode = "Active"
  }

  dynamic "dead_letter_config" {
    for_each = aws_sqs_queue.dead_letter

    content {
      target_arn = dead_letter_config.value.arn
    }
  }

  tags = var.tags

  depends_on = [
    aws_cloudwatch_log_group.this,
    aws_iam_role_policy.this,
  ]
}
