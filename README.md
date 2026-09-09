# Billing service

Consumes billing orders from RabbitMQ and saves them in PostgreSQL.

## Setup

Use Python 3.12. Run these commands from this repository:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
```

To run the application, copy `.env.example` to `.env`, configure and start its dependencies as described in the example, then run `.venv/bin/python server.py`.

## Tests

Unit tests need no running databases or network services:

```bash
.venv/bin/python -m pytest -q
```

Unit coverage: Order persistence before acknowledgment, malformed message rejection, database rollback/requeue, and RabbitMQ reconnection.

Integration coverage: The real consumer rejects a malformed message, then persists and acknowledges a valid order using PostgreSQL and RabbitMQ.

Build and health-check the service while starting its disposable test dependencies:

```bash
docker compose  -f compose.test.yaml up -d --build --wait --wait-timeout 120
.venv/bin/python -m pytest -q -m integration
```

For a standalone checkout or GitLab job, supply equivalent running dependencies using these test-only variables:

| Variable                 | Local test default                                                               |
| ------------------------ | -------------------------------------------------------------------------------- |
| `TEST_DATABASE_URL`      | `postgresql+psycopg2://test_user:test_password@127.0.0.1:15432/code_keeper_test` |
| `TEST_RABBITMQ_HOST`     | `127.0.0.1`                                                                      |
| `TEST_RABBITMQ_PORT`     | `15673`                                                                          |
| `TEST_RABBITMQ_USER`     | `test_user`                                                                      |
| `TEST_RABBITMQ_PASSWORD` | `test_password`                                                                  |

The database must already exist, its name must end in `_test`, and the test user needs permission to create schemas. Each test creates and removes its own schema. RabbitMQ tests use a unique queue per test and delete it afterward. Unavailable dependencies fail the integration tests rather than silently skipping them.

Tests disable dotenv loading and set application configuration before imports. They do not read your `.env`. In GitLab, set the database and RabbitMQ test variables to the service aliases and internal ports `5432` and `5672`.

To run both groups and produce a JUnit report for GitLab:

```bash
.venv/bin/python -m pytest -q -m "unit or integration" --junitxml=junit.xml
```

The GitLab pipeline runs both test groups in one job and publishes one JUnit
report.

When finished:

```bash
docker compose  -f compose.test.yaml down -v
```

The test database and broker storage are temporary. Run pytest separately in each service repository because each application uses the Python package name `app`.

## GitLab CI/CD

The repository pipeline follows this promotion path:

```text
Build -> Unit and integration tests -> Dependency and source scans
      -> Containerize -> Deploy staging -> Approval -> Deploy production
```

Branch pushes and merge requests compile, test, audit dependencies, and build the container.
When a branch already has an open merge request, GitLab creates only the merge
request pipeline. Merge request images are built locally by rootless BuildKit and
are not pushed. SonarQube Community Build runs only on the protected default
branch because it does not support merge-request analysis.

Only a protected default-branch pipeline receives Docker Hub or AWS credentials.
It pushes `yelmach/billing-app:$CI_COMMIT_SHA`, deploys that image to staging, and
waits for the ECS service to become healthy. Production remains blocked at
`approve_production`; after a Maintainer runs it, production receives the exact
same commit image. Dependency auditing runs with every normal pipeline. When it
reports a vulnerability, update the affected pin, run both test suites, and
promote the change through a merge request. Review the pinned CI tool images
during the same regular maintenance pass.

The test job starts PostgreSQL and RabbitMQ as disposable GitLab services.
Their dummy credentials are test-only and are intentionally defined in the
pipeline.

### Required project variables

The root Code Keeper Ansible playbook configures these GitLab variables:

| Variable | Protection |
| --- | --- |
| `DOCKERHUB_TOKEN` | Protected and masked |
| `AWS_ACCESS_KEY_ID` | Protected and masked |
| `AWS_SECRET_ACCESS_KEY` | Protected and masked |
| `SONAR_HOST_URL` | Unprotected internal URL |
| `SONAR_TOKEN` | Protected, masked, and scoped to this Sonar project |

The public Docker Hub username (`yelmach`), AWS region (`eu-west-2`), application
name, and SonarQube project key are defined directly in `.gitlab-ci.yml`.

The Sonar token is scoped to this Code Keeper project. Registry, AWS, and Sonar
credentials never enter an unprotected pipeline.

### Deployment and rollback

`scripts/deploy_ecs.sh` registers a new
`code-keeper-<environment>-billing-app` task-definition revision after changing
only the `billing-app` image. It updates the matching ECS service, waits for
stability, and verifies that the new revision completed as the primary deployment.
ECS keeps the previous task running until the replacement is healthy. If its health
check fails, the ECS deployment circuit breaker rolls back and the pipeline fails
before production approval.

For a failed pipeline, inspect the pytest report, SonarQube quality gate, BuildKit
output, or ECS service events for its failing stage. Do not retry a production job
from a different pipeline; rerun the complete protected-branch pipeline so staging
validates the image first.
