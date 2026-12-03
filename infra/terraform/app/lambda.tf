# API on Lambda, in front of CloudFront, with RDS stopped until a request.
# There is no load balancer and no NAT gateway. See docs/adr/022-lambda-idle-demo.md.

resource "aws_ssm_parameter" "public_url" {
  count = local.use_lambda ? 1 : 0

  name  = "/${local.name}/public-url"
  type  = "String"
  value = local.api_url
}

resource "aws_ssm_parameter" "idle" {
  count = local.use_lambda ? 1 : 0

  name  = "/${local.name}/last-request"
  type  = "String"
  value = "0"

  lifecycle {
    ignore_changes = [value]
  }
}

resource "aws_iam_role" "lambda" {
  count = local.use_lambda ? 1 : 0

  name = "${local.name}-api-lambda"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "lambda" {
  count = local.use_lambda ? 1 : 0

  name = "api"
  role = aws_iam_role.lambda[0].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "arn:${data.aws_partition.current.partition}:logs:${var.region}:${local.account_id}:*"
      },
      {
        Effect   = "Allow"
        Action   = ["secretsmanager:GetSecretValue"]
        Resource = concat([aws_secretsmanager_secret.db.arn, aws_secretsmanager_secret.app.arn], local.daraja_secret_arns)
      },
      {
        Effect   = "Allow"
        Action   = ["rds:DescribeDBInstances", "rds:StartDBInstance", "rds:StopDBInstance"]
        Resource = aws_db_instance.main.arn
      },
      {
        Effect = "Allow"
        Action = ["ssm:GetParameter", "ssm:PutParameter"]
        Resource = [
          aws_ssm_parameter.idle[0].arn,
          "arn:${data.aws_partition.current.partition}:ssm:${var.region}:${local.account_id}:parameter/${local.name}/public-url",
        ]
      },
      {
        Effect   = "Allow"
        Action   = ["events:EnableRule", "events:DisableRule"]
        Resource = aws_cloudwatch_event_rule.outbox[0].arn
      },
      {
        Effect = "Allow"
        Action = [
          "ecr:GetDownloadUrlForLayer",
          "ecr:BatchGetImage",
          "ecr:BatchCheckLayerAvailability",
        ]
        Resource = data.aws_ecr_repository.api.arn
      },
    ]
  })
}

resource "aws_lambda_function" "api" {
  count = local.use_lambda ? 1 : 0

  function_name = "${local.name}-api"
  role          = aws_iam_role.lambda[0].arn
  package_type  = "Image"
  image_uri     = local.api_image
  timeout       = 120
  memory_size   = 1024
  architectures = ["x86_64"]

  image_config {
    command = ["lambda"]
  }

  environment {
    variables = {
      SANDBOX_MODE                 = "true"
      DB_HOST                      = aws_db_instance.main.address
      DB_PORT                      = "5432"
      DB_NAME                      = "xmoney"
      DB_SSLMODE                   = "require"
      DB_IDENTIFIER                = aws_db_instance.main.identifier
      DB_SECRET_ARN                = aws_secretsmanager_secret.db.arn
      PUBLIC_URL_PARAMETER         = "/${local.name}/public-url"
      TRUSTED_PROXY_HOPS           = "1"
      CONSOLE_MONEY_MOVING_ENABLED = "false"
      ORIGIN_VERIFY                = random_password.origin_verify.result
      IDLE_PARAMETER               = aws_ssm_parameter.idle[0].name
      IDLE_SECONDS                 = tostring(var.idle_seconds)
      WORKER_RULE                  = aws_cloudwatch_event_rule.outbox[0].name
      PAYMENT_RAILS                = jsonencode(local.rails)
    }
  }

  # GitHub Actions publishes a new image. Terraform keeps the wiring.
  lifecycle {
    ignore_changes = [image_uri]
  }

  depends_on = [aws_iam_role_policy.lambda]
}

resource "aws_lambda_function_url" "api" {
  count = local.use_lambda ? 1 : 0

  function_name      = aws_lambda_function.api[0].function_name
  authorization_type = "NONE"
}

resource "aws_cloudwatch_event_rule" "outbox" {
  count = local.use_lambda ? 1 : 0

  name                = "${local.name}-outbox"
  description         = "One outbox poll. Enabled only while RDS is up."
  schedule_expression = "rate(1 minute)"
  state               = "DISABLED"

  # The API enables this while RDS is up. Apply must not force it back off.
  lifecycle {
    ignore_changes = [state]
  }
}

resource "aws_cloudwatch_event_target" "outbox" {
  count = local.use_lambda ? 1 : 0

  rule  = aws_cloudwatch_event_rule.outbox[0].name
  arn   = aws_lambda_function.api[0].arn
  input = jsonencode({ task = "outbox" })
}

resource "aws_cloudwatch_event_rule" "idle" {
  count = local.use_lambda ? 1 : 0

  name                = "${local.name}-idle"
  description         = "Stop RDS after the demo goes quiet."
  schedule_expression = "rate(15 minutes)"
}

resource "aws_cloudwatch_event_target" "idle" {
  count = local.use_lambda ? 1 : 0

  rule  = aws_cloudwatch_event_rule.idle[0].name
  arn   = aws_lambda_function.api[0].arn
  input = jsonencode({ task = "idle" })
}

resource "aws_lambda_permission" "outbox" {
  count = local.use_lambda ? 1 : 0

  statement_id  = "OutboxSchedule"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.api[0].function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.outbox[0].arn
}

resource "aws_lambda_permission" "idle" {
  count = local.use_lambda ? 1 : 0

  statement_id  = "IdleSchedule"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.api[0].function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.idle[0].arn
}
