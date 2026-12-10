terraform {
  required_version = ">= 1.10"

  required_providers {
    aws = {
      source = "hashicorp/aws"
      # Pinned to a release from the same weeks as the LocalStack image used in CI
      # (localstack/localstack:4.14.0), so the provider does not call APIs that image lacks.
      version = "= 6.34.0"
    }
  }

  # State stays on disk here: the stack is thrown away after every CI run.
  # For a shared AWS environment use the S3 backend described in the README.
}
