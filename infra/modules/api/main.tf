# API Gateway REST API with Lambda proxy integrations.
#
# Every route needs an API key (X-API-Key header). The key belongs to a usage plan that
# sets throttling and a daily quota. Each route has its own Lambda permission, limited to
# that method and path on this stage.

locals {
  functions = tomap(var.functions)

  routes = {
    health = {
      method             = "GET"
      resource_id        = aws_api_gateway_resource.health.id
      source_path        = "/health"
      function           = "health"
      request_parameters = {}
    }
    create_reading = {
      method             = "POST"
      resource_id        = aws_api_gateway_resource.readings.id
      source_path        = "/readings"
      function           = "ingest"
      request_parameters = {}
    }
    list_readings = {
      method             = "GET"
      resource_id        = aws_api_gateway_resource.meter_readings.id
      source_path        = "/meters/*/readings"
      function           = "query"
      request_parameters = { "method.request.path.meterId" = true }
    }
    list_daily = {
      method             = "GET"
      resource_id        = aws_api_gateway_resource.meter_daily.id
      source_path        = "/meters/*/daily"
      function           = "query"
      request_parameters = { "method.request.path.meterId" = true }
    }
  }

  access_log_format = jsonencode({
    requestId        = "$context.requestId"
    requestTime      = "$context.requestTime"
    sourceIp         = "$context.identity.sourceIp"
    apiKeyId         = "$context.identity.apiKeyId"
    httpMethod       = "$context.httpMethod"
    resourcePath     = "$context.resourcePath"
    status           = "$context.status"
    responseLength   = "$context.responseLength"
    latencyMs        = "$context.responseLatency"
    integrationError = "$context.integrationErrorMessage"
  })
}

resource "aws_api_gateway_rest_api" "this" {
  name           = var.name
  description    = "Meter readings API: ingest readings, list readings and daily rollups."
  api_key_source = "HEADER"

  endpoint_configuration {
    types = ["REGIONAL"]
  }

  tags = var.tags

  lifecycle {
    create_before_destroy = true
  }
}

# ------------------------------------------------------------------------------ routes

resource "aws_api_gateway_resource" "health" {
  rest_api_id = aws_api_gateway_rest_api.this.id
  parent_id   = aws_api_gateway_rest_api.this.root_resource_id
  path_part   = "health"
}

resource "aws_api_gateway_resource" "readings" {
  rest_api_id = aws_api_gateway_rest_api.this.id
  parent_id   = aws_api_gateway_rest_api.this.root_resource_id
  path_part   = "readings"
}

resource "aws_api_gateway_resource" "meters" {
  rest_api_id = aws_api_gateway_rest_api.this.id
  parent_id   = aws_api_gateway_rest_api.this.root_resource_id
  path_part   = "meters"
}

resource "aws_api_gateway_resource" "meter" {
  rest_api_id = aws_api_gateway_rest_api.this.id
  parent_id   = aws_api_gateway_resource.meters.id
  path_part   = "{meterId}"
}

resource "aws_api_gateway_resource" "meter_readings" {
  rest_api_id = aws_api_gateway_rest_api.this.id
  parent_id   = aws_api_gateway_resource.meter.id
  path_part   = "readings"
}

resource "aws_api_gateway_resource" "meter_daily" {
  rest_api_id = aws_api_gateway_rest_api.this.id
  parent_id   = aws_api_gateway_resource.meter.id
  path_part   = "daily"
}

resource "aws_api_gateway_method" "this" {
  # checkov:skip=CKV2_AWS_53:Bodies and query strings are validated in the Lambda with Pydantic, which returns field-level error messages.
  for_each = local.routes

  rest_api_id        = aws_api_gateway_rest_api.this.id
  resource_id        = each.value.resource_id
  http_method        = each.value.method
  authorization      = "NONE"
  api_key_required   = true
  request_parameters = each.value.request_parameters
}

resource "aws_api_gateway_integration" "this" {
  for_each = local.routes

  rest_api_id             = aws_api_gateway_rest_api.this.id
  resource_id             = each.value.resource_id
  http_method             = aws_api_gateway_method.this[each.key].http_method
  type                    = "AWS_PROXY"
  integration_http_method = "POST"
  uri                     = local.functions[each.value.function].invoke_arn
}

resource "aws_lambda_permission" "api" {
  for_each = local.routes

  statement_id  = "AllowApiGateway_${each.key}"
  action        = "lambda:InvokeFunction"
  function_name = local.functions[each.value.function].name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_api_gateway_rest_api.this.execution_arn}/${aws_api_gateway_stage.this.stage_name}/${each.value.method}${each.value.source_path}"
}

# ------------------------------------------------------------------- deployment and stage

resource "aws_api_gateway_deployment" "this" {
  rest_api_id = aws_api_gateway_rest_api.this.id

  # Redeploy whenever a route, method or integration changes.
  triggers = {
    redeployment = sha1(jsonencode([
      aws_api_gateway_resource.health.id,
      aws_api_gateway_resource.readings.id,
      aws_api_gateway_resource.meter_readings.id,
      aws_api_gateway_resource.meter_daily.id,
      aws_api_gateway_method.this,
      aws_api_gateway_integration.this,
    ]))
  }

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_cloudwatch_log_group" "access" {
  # checkov:skip=CKV_AWS_158:Logs are encrypted with the CloudWatch Logs service key. A customer managed KMS key adds cost and a key policy to maintain.
  # checkov:skip=CKV_AWS_338:Retention is a variable (default 30 days) to keep log storage cheap. Raise it where an audit rule asks for a year.
  name              = "/aws/apigateway/${var.name}/access"
  retention_in_days = var.log_retention_days
  tags              = var.tags
}

# API Gateway creates this group on its own for execution logs, without retention.
# Creating it here first gives it a retention period and puts it under Terraform.
resource "aws_cloudwatch_log_group" "execution" {
  # checkov:skip=CKV_AWS_158:Logs are encrypted with the CloudWatch Logs service key. A customer managed KMS key adds cost and a key policy to maintain.
  # checkov:skip=CKV_AWS_338:Retention is a variable (default 30 days) to keep log storage cheap. Raise it where an audit rule asks for a year.
  name              = "API-Gateway-Execution-Logs_${aws_api_gateway_rest_api.this.id}/${var.stage_name}"
  retention_in_days = var.log_retention_days
  tags              = var.tags
}

resource "aws_api_gateway_stage" "this" {
  # checkov:skip=CKV_AWS_120:No response cache: readings change all the time and a cache cluster is billed per hour.
  # checkov:skip=CKV2_AWS_29:No WAF in this project to keep the fixed cost at zero. The API key, usage plan and throttling limit abuse.
  # checkov:skip=CKV2_AWS_51:Client certificates authenticate API Gateway to HTTP backends. The backends here are Lambda functions.
  rest_api_id          = aws_api_gateway_rest_api.this.id
  deployment_id        = aws_api_gateway_deployment.this.id
  stage_name           = var.stage_name
  xray_tracing_enabled = true

  access_log_settings {
    destination_arn = aws_cloudwatch_log_group.access.arn
    format          = local.access_log_format
  }

  tags = var.tags

  depends_on = [aws_api_gateway_account.this, aws_cloudwatch_log_group.execution]
}

resource "aws_api_gateway_method_settings" "all" {
  # checkov:skip=CKV_AWS_225:No response cache: readings change all the time and a cache cluster is billed per hour.
  rest_api_id = aws_api_gateway_rest_api.this.id
  stage_name  = aws_api_gateway_stage.this.stage_name
  method_path = "*/*"

  settings {
    metrics_enabled        = true
    logging_level          = "ERROR"
    data_trace_enabled     = false
    throttling_rate_limit  = var.throttle_rate_limit
    throttling_burst_limit = var.throttle_burst_limit
  }
}

# ------------------------------------------------------------------ API key and usage plan

resource "aws_api_gateway_api_key" "this" {
  name        = "${var.name}-client"
  description = "Key for meter gateways and API clients."
  enabled     = true
  tags        = var.tags
}

resource "aws_api_gateway_usage_plan" "this" {
  name        = var.name
  description = "Throttling and daily quota for API key clients."

  api_stages {
    api_id = aws_api_gateway_rest_api.this.id
    stage  = aws_api_gateway_stage.this.stage_name
  }

  throttle_settings {
    rate_limit  = var.throttle_rate_limit
    burst_limit = var.throttle_burst_limit
  }

  quota_settings {
    limit  = var.daily_quota
    period = "DAY"
  }

  tags = var.tags
}

resource "aws_api_gateway_usage_plan_key" "this" {
  key_id        = aws_api_gateway_api_key.this.id
  key_type      = "API_KEY"
  usage_plan_id = aws_api_gateway_usage_plan.this.id
}

# --------------------------------------------------- account setting for API Gateway logs

data "aws_iam_policy_document" "api_gateway_assume_role" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["apigateway.amazonaws.com"]
    }
  }
}

# Scoped to the log groups of this API instead of the broad AWS managed policy
# (AmazonAPIGatewayPushToCloudWatchLogs). Widen it if more APIs share the account.
data "aws_iam_policy_document" "account_logging" {
  statement {
    sid     = "WriteApiLogs"
    actions = ["logs:CreateLogStream", "logs:DescribeLogStreams", "logs:PutLogEvents"]
    resources = [
      aws_cloudwatch_log_group.access.arn,
      "${aws_cloudwatch_log_group.access.arn}:*",
      aws_cloudwatch_log_group.execution.arn,
      "${aws_cloudwatch_log_group.execution.arn}:*",
    ]
  }
}

resource "aws_iam_role" "account_logging" {
  count = var.manage_account_logging_role ? 1 : 0

  name               = "${var.name}-apigateway-logs"
  description        = "Lets API Gateway write access and execution logs to CloudWatch."
  assume_role_policy = data.aws_iam_policy_document.api_gateway_assume_role.json
  tags               = var.tags
}

resource "aws_iam_role_policy" "account_logging" {
  count = var.manage_account_logging_role ? 1 : 0

  name   = "${var.name}-apigateway-logs"
  role   = aws_iam_role.account_logging[0].id
  policy = data.aws_iam_policy_document.account_logging.json
}

resource "aws_api_gateway_account" "this" {
  count = var.manage_account_logging_role ? 1 : 0

  cloudwatch_role_arn = aws_iam_role.account_logging[0].arn

  depends_on = [aws_iam_role_policy.account_logging]
}
