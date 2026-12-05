# Runtime secrets live in Secrets Manager and reach the containers as env vars.
# Terraform creates the JWT secret and the database URL. The two LLM keys start as
# the placeholder "unset" (treated as no key); put real values in from your own
# terminal, never through a file in the repo:
#   aws secretsmanager put-secret-value --secret-id claimpilot/anthropic-api-key --secret-string "$KEY"

resource "random_password" "jwt" {
  length  = 64
  special = false
}

resource "aws_secretsmanager_secret" "database_url" {
  name                    = "${var.project}/database-url"
  recovery_window_in_days = 0
}

resource "aws_secretsmanager_secret_version" "database_url" {
  secret_id = aws_secretsmanager_secret.database_url.id
  secret_string = format(
    "postgresql+psycopg://%s:%s@%s/%s?sslmode=require",
    aws_db_instance.main.username,
    random_password.db.result,
    aws_db_instance.main.endpoint,
    aws_db_instance.main.db_name,
  )
}

resource "aws_secretsmanager_secret" "jwt" {
  name                    = "${var.project}/jwt-secret"
  recovery_window_in_days = 0
}

resource "aws_secretsmanager_secret_version" "jwt" {
  secret_id     = aws_secretsmanager_secret.jwt.id
  secret_string = random_password.jwt.result
}

# Password for the demo users the seed step creates. Read it with:
#   aws secretsmanager get-secret-value --secret-id claimpilot/demo-password --query SecretString --output text
resource "random_password" "demo" {
  length  = 20
  special = false
}

resource "aws_secretsmanager_secret" "demo_password" {
  name                    = "${var.project}/demo-password"
  recovery_window_in_days = 0
}

resource "aws_secretsmanager_secret_version" "demo_password" {
  secret_id     = aws_secretsmanager_secret.demo_password.id
  secret_string = random_password.demo.result
}

resource "aws_secretsmanager_secret" "llm" {
  for_each                = toset(["anthropic-api-key", "groq-api-key"])
  name                    = "${var.project}/${each.key}"
  recovery_window_in_days = 0
}

resource "aws_secretsmanager_secret_version" "llm" {
  for_each      = aws_secretsmanager_secret.llm
  secret_id     = each.value.id
  secret_string = "unset"

  # The real key is set outside Terraform so it never enters the state file.
  lifecycle {
    ignore_changes = [secret_string]
  }
}
