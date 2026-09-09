#!/bin/sh
set -eu

environment=${1:-}
image_uri=${2:-}
app_name=billing-app

case "$environment" in
  staging|production) ;;
  *)
    echo "Usage: $0 <staging|production> <image-uri>" >&2
    exit 2
    ;;
esac

if [ -z "$image_uri" ]; then
  echo "An image URI is required." >&2
  exit 2
fi

: "${AWS_DEFAULT_REGION:?AWS_DEFAULT_REGION is required}"
command -v aws >/dev/null 2>&1 || { echo "aws is required." >&2; exit 2; }
command -v jq >/dev/null 2>&1 || { echo "jq is required." >&2; exit 2; }

export AWS_PAGER=""
cluster="code-keeper-${environment}-cluster"
service="code-keeper-${environment}-${app_name}"
family="$service"
container_name="$app_name"
work_directory=$(mktemp -d)
trap 'rm -rf "$work_directory"' EXIT HUP INT TERM

service_status=$(aws ecs describe-services \
  --cluster "$cluster" \
  --services "$service" \
  --query 'services[0].status' \
  --output text)

if [ "$service_status" != "ACTIVE" ]; then
  echo "ECS service $service is not active in cluster $cluster." >&2
  exit 1
fi

latest_task_definition=$(aws ecs list-task-definitions \
  --family-prefix "$family" \
  --status ACTIVE \
  --sort DESC \
  --max-items 1 \
  --query 'taskDefinitionArns[0]' \
  --output text)

if [ -z "$latest_task_definition" ] || [ "$latest_task_definition" = "None" ]; then
  echo "No active task definition exists for family $family." >&2
  exit 1
fi

aws ecs describe-task-definition \
  --task-definition "$latest_task_definition" \
  --query taskDefinition \
  --output json > "$work_directory/current-task-definition.json"

container_count=$(jq --arg name "$container_name" \
  '[.containerDefinitions[] | select(.name == $name)] | length' \
  "$work_directory/current-task-definition.json")

if [ "$container_count" -ne 1 ]; then
  echo "Expected exactly one container named $container_name; found $container_count." >&2
  exit 1
fi

jq --arg name "$container_name" --arg image "$image_uri" '
  del(
    .compatibilities,
    .deregisteredAt,
    .registeredAt,
    .registeredBy,
    .requiresAttributes,
    .revision,
    .status,
    .taskDefinitionArn
  )
  | .containerDefinitions |= map(
      if .name == $name then .image = $image else . end
    )
' "$work_directory/current-task-definition.json" \
  > "$work_directory/new-task-definition.json"

new_task_definition=$(aws ecs register-task-definition \
  --cli-input-json "file://$work_directory/new-task-definition.json" \
  --query 'taskDefinition.taskDefinitionArn' \
  --output text)

echo "Deploying $image_uri to $service."
aws ecs update-service \
  --cluster "$cluster" \
  --service "$service" \
  --task-definition "$new_task_definition" \
  --output json > /dev/null

if ! aws ecs wait services-stable --cluster "$cluster" --services "$service"; then
  echo "ECS did not report a stable deployment for $service." >&2
  exit 1
fi

primary_task_definition=$(aws ecs describe-services \
  --cluster "$cluster" \
  --services "$service" \
  --query "services[0].deployments[?status=='PRIMARY'].taskDefinition | [0]" \
  --output text)

primary_rollout_state=$(aws ecs describe-services \
  --cluster "$cluster" \
  --services "$service" \
  --query "services[0].deployments[?status=='PRIMARY'].rolloutState | [0]" \
  --output text)

if [ "$primary_task_definition" != "$new_task_definition" ] || [ "$primary_rollout_state" != "COMPLETED" ]; then
  echo "Deployment failed or ECS rolled back $service." >&2
  exit 1
fi

echo "Deployment completed: $service now uses $new_task_definition."
