output "app_url" {
  description = "The deployed app (web and API) over HTTPS."
  value       = "https://${aws_cloudfront_distribution.main.domain_name}"
}

output "ecr_repository_url" {
  value = aws_ecr_repository.app.repository_url
}

output "deploy_role_arn" {
  description = "Set as the AWS_DEPLOY_ROLE_ARN repository variable in GitHub."
  value       = aws_iam_role.deploy.arn
}

# Everything the deploy workflow needs, as one JSON value for a GitHub variable.
output "deploy_config" {
  description = "Set as the DEPLOY_CONFIG repository variable in GitHub (terraform output -json deploy_config)."
  value = {
    app_url           = "https://${aws_cloudfront_distribution.main.domain_name}"
    region            = var.region
    ecr_repository    = aws_ecr_repository.app.repository_url
    cluster           = aws_ecs_cluster.main.name
    api_service       = aws_ecs_service.api.name
    worker_service    = aws_ecs_service.worker.name
    api_family        = aws_ecs_task_definition.app["api"].family
    worker_family     = aws_ecs_task_definition.app["worker"].family
    migrate_family    = aws_ecs_task_definition.app["migrate"].family
    subnets           = join(",", aws_subnet.public[*].id)
    security_group    = aws_security_group.tasks.id
    web_bucket        = aws_s3_bucket.web.bucket
    distribution_id   = aws_cloudfront_distribution.main.id
    migrate_log_group = aws_cloudwatch_log_group.app["migrate"].name
  }
}

output "documents_bucket" {
  value = aws_s3_bucket.documents.bucket
}
