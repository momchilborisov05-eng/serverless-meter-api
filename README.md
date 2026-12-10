# serverless-meter-api

[![CI](https://github.com/momchilborisov05-eng/serverless-meter-api/actions/workflows/ci.yml/badge.svg)](https://github.com/momchilborisov05-eng/serverless-meter-api/actions/workflows/ci.yml)

A small backend for heat and water meter readings. Meter gateways send cumulative register
readings to an HTTP API. The API stores them in DynamoDB and returns them by meter and time
range. A nightly job turns the readings into daily consumption per meter and flags days that
look like a leak or a fault.

It is written in Python 3.12 (AWS Lambda, Pydantic, AWS Lambda Powertools) and every piece of
infrastructure is defined in Terraform.

## Scope: what this is and what it is not

The stack is applied to [LocalStack](https://github.com/localstack/localstack) in CI on every
push, tested over HTTP, and destroyed again. **It has not been deployed to a real AWS account.**

There are no AWS credentials in this repository or its workflow. CI uses LocalStack's dummy
credentials (`test` / `test`), and the Terraform provider refuses to run against any account
other than the LocalStack default (`000000000000`).

Results of CI run
[48513944018](https://github.com/momchilborisov05-eng/serverless-meter-api/actions/runs/48513944018):

| Check | Result |
| --- | --- |
| Unit tests (pytest, moto) | 149 passed, 100% line and branch coverage (582 statements, 80 branches) |
| ruff, mypy (strict) | no findings, mypy checked 36 source files |
| terraform fmt, validate, tflint | passed for the 5 modules and the root module |
| checkov 3.4.14 | 205 passed, 0 failed, 45 skipped inline (reasons below) |
| LocalStack 4.14.0 | `terraform apply` created 57 resources, 14 end-to-end tests passed over HTTP, `terraform destroy` removed all 57 |

## Architecture

```mermaid
flowchart LR
    client["Meter gateway or API client"] -->|"HTTPS + X-API-Key"| apigw["API Gateway REST API<br/>stage v1, API key, usage plan"]
    apigw -->|"POST /readings"| ingest["Lambda: ingest"]
    apigw -->|"GET /meters/{meterId}/..."| query["Lambda: query"]
    apigw -->|"GET /health"| health["Lambda: health"]
    ingest -->|"TransactWriteItems, GetItem"| table[("DynamoDB table<br/>GSI1: readings by day")]
    query -->|"Query"| table
    schedule["EventBridge rule<br/>daily at 00:15 UTC"] --> rollup["Lambda: rollup"]
    rollup -->|"Query, PutItem"| table
    rollup -. "failed async invokes" .-> dlq["SQS dead-letter queue"]
    alarms["CloudWatch alarms<br/>function errors, DLQ depth"] --> sns["SNS topic"]
```

Each function has its own IAM role. A role can write its own log group, send X-Ray traces,
and call only the DynamoDB actions below:

| Function | Trigger | DynamoDB permissions |
| --- | --- | --- |
| `health` | `GET /health` | none |
| `ingest` | `POST /readings` | `PutItem`, `GetItem` on the table (a `TransactWriteItems` put is checked as `PutItem`) |
| `query` | `GET /meters/{meterId}/readings`, `GET /meters/{meterId}/daily` | `Query` on the table |
| `rollup` | EventBridge schedule, or a manual invoke | `Query` on the table and on GSI1, `PutItem` on the table |

## API

Every route needs the API key in the `X-API-Key` header. Requests without a valid key get
`403`. The usage plan sets throttling and a daily quota per key.

| Method and path | What it does | Responses |
| --- | --- | --- |
| `POST /readings` | Stores one reading. Idempotent on the client's `readingId`. | `201` stored, `200` exact replay (header `Idempotent-Replayed: true`), `400` invalid, `409` `readingId` reused with different data, `503` write contention (retry with the same id) |
| `GET /meters/{meterId}/readings` | Readings of one meter in time order. Query: `from`, `to` (ISO 8601, range `[from, to)`), `limit` (1 to 500, default 100), `nextToken` | `200`, `400` |
| `GET /meters/{meterId}/daily` | Daily rollups of one meter. Query: `from`, `to` (dates, both inclusive), `limit` (1 to 366, default 31), `nextToken` | `200`, `400` |
| `GET /health` | Liveness. Does not touch DynamoDB. | `200` |

A reading is the meter's cumulative register value, like a car odometer:

```http
POST /v1/readings
X-API-Key: <key>
Content-Type: application/json

{"readingId": "r-0001", "meterId": "heat-001", "meterType": "heat",
 "takenAt": "2026-12-08T10:15:00Z", "value": 1234.5}
```

```json
{"readingId": "r-0001", "meterId": "heat-001", "meterType": "heat",
 "takenAt": "2026-12-08T10:15:00.000Z", "value": 1234.5, "unit": "kWh",
 "receivedAt": "2026-12-09T12:00:00.000Z"}
```

`meterType` is `heat` (unit kWh) or `water` (unit m3). Ids are 1 to 64 characters of
letters, digits, `_`, `.` and `-`. A `takenAt` more than 5 minutes in the future is rejected.

Errors always have the same shape, and validation errors name each field:

```json
{"error": {"code": "VALIDATION_ERROR", "message": "The request is not valid.",
           "details": [{"field": "value", "message": "Input should be greater than or equal to 0"}],
           "requestId": "..."}}
```

List responses are `{"meterId": "...", "items": [...], "nextToken": "..." | null}`. The
`nextToken` is checked against the meter and the item type, so a token from one meter
cannot be used to page through another.

## Data model

One DynamoDB table (on-demand) with one global secondary index:

| Item | PK | SK | GSI1PK | GSI1SK |
| --- | --- | --- | --- | --- |
| Reading | `METER#<meterId>` | `READING#<takenAt>#<readingId>` | `DAY#<date>` | `METER#<meterId>#<takenAt>#<readingId>` |
| Reading id guard | `READINGID#<readingId>` | `READINGID` | | |
| Daily rollup | `METER#<meterId>` | `DAILY#<date>` | | |

- Readings of a meter in a time range: one `Query` on PK with `SK BETWEEN`.
- All readings of one UTC day for the rollup: one `Query` on GSI1. The index only projects
  the four fields the rollup reads.
- Idempotency: the reading and its guard item are written in one `TransactWriteItems` call
  with `attribute_not_exists` conditions. The guard stores a hash of the payload, so an
  exact replay returns the stored reading (`200`) and a different payload under the same
  `readingId` is a conflict (`409`).

## Daily rollup and spike rule

The rollup runs at 00:15 UTC and processes the previous UTC day. For every meter with
readings that day, consumption is the last register value of the day minus the last value
before the day. Each day gets a quality label:

- `complete`: the previous reading is from the day before.
- `first_day`: there is no earlier reading, so only usage within the day is counted.
- `spans_gap`: the previous reading is older, so the number covers more than one day.
- `counter_decreased`: the register went down (reset or replaced meter), so consumption is unknown.

A day is a spike when its consumption is more than 3 times the median of the `complete` days
in the 7 days before it, with at least 3 such days. The median ignores one odd day in the
history. The factor and window are Terraform variables.

Re-running a day overwrites its rollup items, so a backfill after late readings is safe. A
manual run takes `{"date": "YYYY-MM-DD"}`. Days that are not over yet are refused.

## Repository layout

```text
src/meter_api/          application code (handlers, models, repository, rollup logic)
tests/unit/             unit tests with moto (DynamoDB in memory)
tests/e2e/              end-to-end tests against the stack on LocalStack
scripts/build_lambda.py builds build/lambda.zip with Linux wheels, deterministic hash
infra/modules/          dynamodb, lambda, api, schedule, alarms
infra/envs/local/       root module: the full stack, pointed at LocalStack
.github/workflows/ci.yml
```

## Run it locally

You need Python 3.12 and pip 25.1 or newer. For the full stack you also need Docker and
Terraform 1.10 or newer.

Checks and unit tests (no Docker needed):

```bash
python -m venv .venv && source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e . --group dev
ruff check . && ruff format --check . && mypy && pytest --cov
```

The full stack on LocalStack, the same steps as the CI job:

```bash
docker run --detach --name localstack -p 127.0.0.1:4566:4566 \
  -e LAMBDA_RUNTIME_ENVIRONMENT_TIMEOUT=60 \
  -v /var/run/docker.sock:/var/run/docker.sock localstack/localstack:4.14.0
python scripts/build_lambda.py

export AWS_ACCESS_KEY_ID=test AWS_SECRET_ACCESS_KEY=test
export AWS_DEFAULT_REGION=eu-central-1 AWS_ENDPOINT_URL=http://localhost:4566

cd infra/envs/local
terraform init && terraform apply
export E2E_API_BASE_URL="$(terraform output -raw api_base_url)"
export E2E_API_KEY="$(terraform output -raw api_key)"
export E2E_ROLLUP_FUNCTION="$(terraform output -raw rollup_function_name)"
cd ../../..

curl -H "X-API-Key: $E2E_API_KEY" "$E2E_API_BASE_URL/health"
pytest tests/e2e -m e2e -v

terraform -chdir=infra/envs/local destroy
```

## CI

The workflow in `.github/workflows/ci.yml` has four jobs:

| Job | What it runs |
| --- | --- |
| Python | `ruff check`, `ruff format --check`, `mypy` (strict), unit tests with coverage (fails under 95%) |
| Terraform | `terraform fmt -check`, `terraform validate` for every module and the root, `tflint` with the AWS ruleset |
| IaC security scan | `checkov` over `infra/`, fails on any failed check |
| LocalStack | starts LocalStack, builds the zip, `terraform apply`, end-to-end tests over HTTP, `terraform destroy` |

The LocalStack job only runs after the other three pass.

### Accepted checkov findings

These checks are skipped inline in the `.tf` files, each with its reason:

| Check | Why it is skipped here |
| --- | --- |
| Customer managed KMS keys (`CKV_AWS_119`, `CKV_AWS_158`, `CKV_AWS_173`, `CKV2_AWS_73`) | Data is encrypted with AWS managed keys. A customer managed key adds cost and a key policy. |
| Lambda in a VPC (`CKV_AWS_117`) | The functions only call DynamoDB over HTTPS. A VPC would need NAT or endpoints. |
| Reserved concurrency (`CKV_AWS_115`) | Fails on new accounts with a concurrency quota of 10. API throttling limits traffic instead. |
| Dead-letter queue on API functions (`CKV_AWS_116`) | Only async invokes use a DLQ. The scheduled rollup has one. |
| Code signing (`CKV_AWS_272`) | Out of scope. The zip is built in CI from this repository. |
| One-year log retention (`CKV_AWS_338`) | Retention is a variable to keep log storage cheap. |
| WAF, client certificate, response cache (`CKV2_AWS_29`, `CKV2_AWS_51`, `CKV_AWS_120`, `CKV_AWS_225`) | No fixed-cost extras. The API key, usage plan and throttling limit abuse. |
| Request validation in API Gateway (`CKV2_AWS_53`) | Pydantic validates in the Lambda and returns field-level errors. |

## Design notes

**REST API instead of HTTP API.** The design called for an API Gateway HTTP API. LocalStack
Community, the free image used in CI, does not include API Gateway v2, so the stack uses a
REST API. That also brings API keys and usage plans. On real AWS an HTTP API is cheaper per
request. Switching would need a JWT or Lambda authorizer in place of API keys. The handlers
could stay as they are with payload format 1.0.

**Pinned versions.** `localstack/localstack:4.14.0` is the last LocalStack image that runs
without an auth token. The AWS provider in `infra/envs/local` is pinned to 6.34.0, a release
from the same weeks, so it does not call APIs that image does not know. The modules
themselves accept any AWS provider 6.x.

**Alarms are untagged on LocalStack.** LocalStack 4.14.0 saves the tags sent with
`PutMetricAlarm` inside the alarm record. When Terraform reads the alarm back with
`DescribeAlarms`, over the CBOR protocol the AWS provider uses for CloudWatch, LocalStack
cannot encode that extra field and returns a 500 error, so the apply never finishes.
`infra/envs/local` therefore gives the alarms module a second provider without
`default_tags`. The module itself still tags its resources, and a root module for a real
account does not need the second provider.

**Same zip for every function.** One package holds all handlers. Each function points at its
own handler and has its own role, so sharing the code does not share permissions.

## What would change for a real AWS deploy

1. **No stored keys in CI.** Add an IAM OIDC identity provider for
   `token.actions.githubusercontent.com` and a deploy role whose trust policy only accepts
   this repository's `main` branch (`sub` = `repo:<owner>/serverless-meter-api:ref:refs/heads/main`).
   The workflow gets `permissions: id-token: write` and uses
   `aws-actions/configure-aws-credentials` with `role-to-assume`. Pull requests would only run
   `terraform plan` with a read-only role.
2. **Remote state with locking.** Keep state in a versioned, encrypted S3 bucket with public
   access blocked. Terraform 1.10 and newer can lock with a lock file in the same bucket;
   older setups use a DynamoDB lock table instead:

   ```hcl
   terraform {
     backend "s3" {
       bucket       = "<state-bucket>"
       key          = "serverless-meter-api/prod.tfstate"
       region       = "eu-central-1"
       encrypt      = true
       use_lockfile = true # or: dynamodb_table = "<lock-table>"
     }
   }
   ```

3. **A new root module** such as `infra/envs/prod`: no LocalStack endpoints, table deletion
   protection on, longer log retention, an email or chat subscription on the alarm topic,
   and `manage_account_logging_role = false` if the account already has an API Gateway
   logging role.
4. **Release flow.** `terraform plan` on pull requests, `apply` on `main` behind a GitHub
   environment with a required reviewer.
5. **Edge.** A custom domain with an ACM certificate, and AWS WAF if the API is public.

## License

MIT
