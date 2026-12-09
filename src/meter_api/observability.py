"""Structured JSON logging (AWS Lambda Powertools)."""

from aws_lambda_powertools import Logger

logger = Logger(service="meter-api")
