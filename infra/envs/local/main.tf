# The whole stack: table, four functions, REST API, daily schedule and alarms.
# Every function gets its own role with only the DynamoDB actions it calls.

locals {
  name         = var.name_prefix
  package_path = coalesce(var.lambda_package_path, "${path.module}/../../../build/lambda.zip")

  base_environment = {
    POWERTOOLS_SERVICE_NAME = "meter-api"
    POWERTOOLS_LOG_LEVEL    = var.log_level
  }

  data_environment = merge(local.base_environment, {
    TABLE_NAME = module.table.name
  })
}

module "table" {
  source = "../../modules/dynamodb"

  name                   = "${local.name}-readings"
  deletion_protection    = false # thrown away after every CI run
  point_in_time_recovery = true
}

# ---------------------------------------------------------------------------- functions

module "health_function" {
  source = "../../modules/lambda"

  name               = "${local.name}-health"
  description        = "GET /health"
  handler            = "meter_api.handlers.health.handler"
  package_path       = local.package_path
  memory_size        = 128
  environment        = local.base_environment
  log_retention_days = var.log_retention_days
}

module "ingest_function" {
  source = "../../modules/lambda"

  name               = "${local.name}-ingest"
  description        = "POST /readings"
  handler            = "meter_api.handlers.ingest.handler"
  package_path       = local.package_path
  environment        = local.data_environment
  log_retention_days = var.log_retention_days

  # The reading and its readingId guard are written in one TransactWriteItems call,
  # which IAM checks as PutItem. GetItem reads the stored reading on a replay.
  dynamodb_statements = [
    {
      actions   = ["dynamodb:PutItem", "dynamodb:GetItem"]
      resources = [module.table.arn]
    },
  ]
}

module "query_function" {
  source = "../../modules/lambda"

  name               = "${local.name}-query"
  description        = "GET /meters/{meterId}/readings and GET /meters/{meterId}/daily"
  handler            = "meter_api.handlers.query.handler"
  package_path       = local.package_path
  environment        = local.data_environment
  log_retention_days = var.log_retention_days

  dynamodb_statements = [
    {
      actions   = ["dynamodb:Query"]
      resources = [module.table.arn]
    },
  ]
}

module "rollup_function" {
  source = "../../modules/lambda"

  name               = "${local.name}-rollup"
  description        = "Daily consumption per meter and spike flags"
  handler            = "meter_api.handlers.rollup.handler"
  package_path       = local.package_path
  memory_size        = 512
  timeout            = 120
  log_retention_days = var.log_retention_days
  dead_letter_queue  = true

  environment = merge(local.data_environment, {
    SPIKE_FACTOR      = tostring(var.spike_factor)
    SPIKE_WINDOW_DAYS = tostring(var.spike_window_days)
  })

  # Reads the day's readings through GSI1 and earlier readings and rollups from the
  # table, then writes one rollup item per meter.
  dynamodb_statements = [
    {
      actions   = ["dynamodb:Query"]
      resources = [module.table.arn, module.table.gsi1_arn]
    },
    {
      actions   = ["dynamodb:PutItem"]
      resources = [module.table.arn]
    },
  ]
}

# ---------------------------------------------------------------------- API and schedule

module "api" {
  source = "../../modules/api"

  name               = local.name
  log_retention_days = var.log_retention_days

  functions = {
    health = {
      name       = module.health_function.function_name
      invoke_arn = module.health_function.invoke_arn
    }
    ingest = {
      name       = module.ingest_function.function_name
      invoke_arn = module.ingest_function.invoke_arn
    }
    query = {
      name       = module.query_function.function_name
      invoke_arn = module.query_function.invoke_arn
    }
  }
}

module "rollup_schedule" {
  source = "../../modules/schedule"

  name                = "${local.name}-daily-rollup"
  description         = "Roll up the previous UTC day for every meter."
  schedule_expression = var.rollup_schedule
  function_name       = module.rollup_function.function_name
  function_arn        = module.rollup_function.arn
}

# ------------------------------------------------------------------------------ alarms

module "alarms" {
  source = "../../modules/alarms"

  # Untagged on purpose: see the "untagged" provider in providers.tf.
  providers = {
    aws = aws.untagged
  }

  name = local.name

  function_names = {
    health = module.health_function.function_name
    ingest = module.ingest_function.function_name
    query  = module.query_function.function_name
    rollup = module.rollup_function.function_name
  }

  dead_letter_queue_names = {
    rollup = module.rollup_function.dead_letter_queue_name
  }
}
