#!/usr/bin/env bash
# Run a one-off ECS task with the image's entrypoint role ($1: migrate | seed-demo),
# wait for it, print its logs, and fail if the container did not exit 0.
# Expects the env set by .github/workflows/deploy.yml (CLUSTER, MIGRATE_TD, ...).
set -euo pipefail
role="$1"

task=$(aws ecs run-task --cluster "$CLUSTER" --task-definition "$MIGRATE_TD" \
  --launch-type FARGATE \
  --network-configuration "awsvpcConfiguration={subnets=[$SUBNETS],securityGroups=[$SECURITY_GROUP],assignPublicIp=ENABLED}" \
  --overrides "{\"containerOverrides\":[{\"name\":\"migrate\",\"command\":[\"$role\"]}]}" \
  --query 'tasks[0].taskArn' --output text)
echo "started $role task $task"

aws ecs wait tasks-stopped --cluster "$CLUSTER" --tasks "$task"

task_id="${task##*/}"
aws logs get-log-events --log-group-name "$MIGRATE_LOG_GROUP" \
  --log-stream-name "migrate/migrate/$task_id" --query 'events[].message' --output text \
  | tr '\t' '\n' || echo "(no logs)"

code=$(aws ecs describe-tasks --cluster "$CLUSTER" --tasks "$task" \
  --query 'tasks[0].containers[0].exitCode' --output text)
reason=$(aws ecs describe-tasks --cluster "$CLUSTER" --tasks "$task" \
  --query 'tasks[0].stoppedReason' --output text)
if [ "$code" != "0" ]; then
  echo "::error::$role failed (exit code $code): $reason"
  exit 1
fi
echo "$role finished"
