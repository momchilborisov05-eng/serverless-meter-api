# Every AWS call goes to LocalStack.
#
# Credentials come from the environment: AWS_ACCESS_KEY_ID=test and
# AWS_SECRET_ACCESS_KEY=test (LocalStack accepts any value). allowed_account_ids is a
# second guard: Terraform stops if the endpoint reports any account other than the
# LocalStack default, so this root module cannot change a real AWS account.
provider "aws" {
  region = var.region

  allowed_account_ids         = ["000000000000"]
  skip_credentials_validation = true
  skip_metadata_api_check     = true

  endpoints {
    apigateway = var.localstack_endpoint
    cloudwatch = var.localstack_endpoint
    dynamodb   = var.localstack_endpoint
    events     = var.localstack_endpoint
    iam        = var.localstack_endpoint
    lambda     = var.localstack_endpoint
    logs       = var.localstack_endpoint
    sns        = var.localstack_endpoint
    sqs        = var.localstack_endpoint
    sts        = var.localstack_endpoint
  }

  default_tags {
    tags = {
      project     = "serverless-meter-api"
      environment = "local"
      managed_by  = "terraform"
    }
  }
}

# The same settings without default_tags, used only by the alarms module.
#
# LocalStack 4.14.0 keeps the Tags of a PutMetricAlarm call inside the stored alarm.
# When the provider then reads the alarm with DescribeAlarms (Smithy RPC v2 CBOR),
# LocalStack cannot encode that extra field and answers 500 InternalError, so
# Terraform retries until it times out. Alarms created without tags read back fine.
# A root module for a real AWS account does not need this second provider.
provider "aws" {
  alias  = "untagged"
  region = var.region

  allowed_account_ids         = ["000000000000"]
  skip_credentials_validation = true
  skip_metadata_api_check     = true

  endpoints {
    apigateway = var.localstack_endpoint
    cloudwatch = var.localstack_endpoint
    dynamodb   = var.localstack_endpoint
    events     = var.localstack_endpoint
    iam        = var.localstack_endpoint
    lambda     = var.localstack_endpoint
    logs       = var.localstack_endpoint
    sns        = var.localstack_endpoint
    sqs        = var.localstack_endpoint
    sts        = var.localstack_endpoint
  }
}
