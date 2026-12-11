terraform {
  required_version = ">= 1.10"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 6.0" }
  }
  backend "s3" {}
}

provider "aws" {
  region = var.region
  default_tags { tags = { project = "onboard-desk" } }
}

data "aws_caller_identity" "me" {}
data "aws_vpc" "default" { default = true }
data "aws_subnets" "default" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }
}

locals {
  acct = data.aws_caller_identity.me.account_id
  name = "onboard-desk"
}

# ---------- storage ----------
resource "aws_s3_bucket" "cases" {
  bucket        = "${local.name}-${local.acct}"
  force_destroy = true
}

resource "aws_s3_bucket_public_access_block" "cases" {
  bucket                  = aws_s3_bucket.cases.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_lifecycle_configuration" "cases" {
  bucket = aws_s3_bucket.cases.id
  rule {
    id     = "expire-cases"
    status = "Enabled"
    filter { prefix = "cases/" }
    expiration { days = 30 }
  }
}

resource "aws_dynamodb_table" "cases" {
  name         = "${local.name}-cases"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "case_id"
  attribute {
    name = "case_id"
    type = "S"
  }
}

# ---------- people review referred cases from this queue ----------
resource "aws_sqs_queue" "review" {
  name                       = "${local.name}-review"
  message_retention_seconds  = 1209600
  visibility_timeout_seconds = 300
}

# ---------- extraction worker: container on ECS Fargate ----------
resource "aws_ecr_repository" "worker" {
  name                 = "${local.name}-worker"
  image_tag_mutability = "IMMUTABLE"
  force_delete         = true
  image_scanning_configuration { scan_on_push = true }
}

resource "aws_ecs_cluster" "main" {
  name = local.name
  setting {
    name  = "containerInsights"
    value = "disabled"
  }
}

resource "aws_cloudwatch_log_group" "worker" {
  name              = "/ecs/${local.name}-worker"
  retention_in_days = 14
}

data "aws_iam_policy_document" "ecs_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "worker_exec" {
  name               = "${local.name}-worker-exec"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

resource "aws_iam_role_policy" "worker_exec" {
  name = "pull-and-log"
  role = aws_iam_role.worker_exec.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["ecr:GetAuthorizationToken"], Resource = "*" },
      { Effect = "Allow", Action = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:BatchCheckLayerAvailability"],
      Resource = aws_ecr_repository.worker.arn },
      { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.worker.arn}:*" },
    ]
  })
}

resource "aws_iam_role" "worker_task" {
  name               = "${local.name}-worker-task"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

resource "aws_iam_role_policy" "worker_task" {
  name = "read-case-call-model"
  role = aws_iam_role.worker_task.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["s3:GetObject", "s3:PutObject"], Resource = "${aws_s3_bucket.cases.arn}/cases/*" },
      { Effect = "Allow", Action = ["bedrock:InvokeModel", "bedrock:Converse"], Resource = "*" },
    ]
  })
}

resource "aws_ecs_task_definition" "worker" {
  family                   = "${local.name}-worker"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = "1024"
  memory                   = "2048"
  execution_role_arn       = aws_iam_role.worker_exec.arn
  task_role_arn            = aws_iam_role.worker_task.arn
  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }
  container_definitions = jsonencode([{
    name      = "worker"
    image     = "${aws_ecr_repository.worker.repository_url}:${var.worker_image_tag}"
    essential = true
    environment = [
      { name = "BUCKET", value = aws_s3_bucket.cases.bucket },
      { name = "MODEL_ID", value = var.model_id },
      { name = "AWS_REGION", value = var.region },
    ]
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.worker.name
        awslogs-region        = var.region
        awslogs-stream-prefix = "case"
      }
    }
  }])
}

resource "aws_security_group" "worker" {
  name        = "${local.name}-worker"
  description = "Extraction tasks: no inbound, HTTPS out to S3, ECR and Bedrock"
  vpc_id      = data.aws_vpc.default.id
  egress {
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

# ---------- validator: Go on Lambda ----------
resource "aws_iam_role" "validator" {
  name = "${local.name}-validator"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "lambda.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

resource "aws_iam_role_policy" "validator" {
  name = "logs"
  role = aws_iam_role.validator.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"], Resource = "*" }]
  })
}

resource "aws_cloudwatch_log_group" "validator" {
  name              = "/aws/lambda/${local.name}-validator"
  retention_in_days = 14
}

resource "aws_lambda_function" "validator" {
  function_name    = "${local.name}-validator"
  role             = aws_iam_role.validator.arn
  runtime          = "provided.al2023"
  handler          = "bootstrap"
  architectures    = ["x86_64"]
  filename         = var.validator_zip
  source_code_hash = filebase64sha256(var.validator_zip)
  timeout          = 10
  memory_size      = 128
  depends_on       = [aws_cloudwatch_log_group.validator]
}

# ---------- one Step Functions execution per case ----------
resource "aws_iam_role" "sfn" {
  name = "${local.name}-sfn"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "states.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

resource "aws_iam_role_policy" "sfn" {
  name = "run-case"
  role = aws_iam_role.sfn.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["ecs:RunTask"], Resource = "${aws_ecs_task_definition.worker.arn_without_revision}:*" },
      { Effect = "Allow", Action = ["ecs:StopTask", "ecs:DescribeTasks"], Resource = "*" },
      { Effect = "Allow", Action = ["iam:PassRole"], Resource = [aws_iam_role.worker_exec.arn, aws_iam_role.worker_task.arn] },
      { Effect = "Allow", Action = ["events:PutTargets", "events:PutRule", "events:DescribeRule"],
      Resource = "arn:aws:events:${var.region}:${local.acct}:rule/StepFunctionsGetEventsForECSTaskRule" },
      { Effect = "Allow", Action = ["s3:GetObject"], Resource = "${aws_s3_bucket.cases.arn}/cases/*" },
      { Effect = "Allow", Action = ["lambda:InvokeFunction"], Resource = aws_lambda_function.validator.arn },
      { Effect = "Allow", Action = ["dynamodb:PutItem", "dynamodb:UpdateItem"], Resource = aws_dynamodb_table.cases.arn },
      { Effect = "Allow", Action = ["sqs:SendMessage"], Resource = aws_sqs_queue.review.arn },
      { Effect = "Allow", Action = ["logs:CreateLogDelivery", "logs:GetLogDelivery", "logs:UpdateLogDelivery", "logs:DeleteLogDelivery",
        "logs:ListLogDeliveries", "logs:PutResourcePolicy", "logs:DescribeResourcePolicies", "logs:DescribeLogGroups"],
      Resource = "*" },
    ]
  })
}

resource "aws_cloudwatch_log_group" "sfn" {
  name              = "/aws/states/${local.name}-case"
  retention_in_days = 14
}

resource "aws_sfn_state_machine" "case" {
  name     = "${local.name}-case"
  role_arn = aws_iam_role.sfn.arn
  definition = templatefile("${path.module}/case.asl.json", {
    cluster    = aws_ecs_cluster.main.arn
    task_def   = aws_ecs_task_definition.worker.arn
    subnets    = jsonencode(data.aws_subnets.default.ids)
    sg         = aws_security_group.worker.id
    bucket     = aws_s3_bucket.cases.bucket
    validator  = aws_lambda_function.validator.arn
    table      = aws_dynamodb_table.cases.name
    review_url = aws_sqs_queue.review.url
  })
  logging_configuration {
    log_destination        = "${aws_cloudwatch_log_group.sfn.arn}:*"
    include_execution_data = false
    level                  = "ERROR"
  }
}

# ---------- guardrail for the client-facing assistant ----------
resource "aws_bedrock_guardrail" "assistant" {
  name                      = "${local.name}-assistant"
  description               = "Masks SA ID and bank account numbers; blocks prompt attacks; refuses to approve or reject cases"
  blocked_input_messaging   = "I can't help with that request. I can tell you the status of your application and what is still needed."
  blocked_outputs_messaging = "I can't share that. I can tell you the status of your application and what is still needed."

  content_policy_config {
    filters_config {
      type            = "PROMPT_ATTACK"
      input_strength  = "HIGH"
      output_strength = "NONE"
    }
  }

  sensitive_information_policy_config {
    regexes_config {
      name        = "sa_id_number"
      description = "South African identity number: 13 digits"
      pattern     = "\\b\\d{6}\\s?\\d{4}\\s?\\d{3}\\b"
      action      = "ANONYMIZE"
    }
    regexes_config {
      name        = "bank_account_number"
      description = "Bank account number: 9 to 11 digits"
      pattern     = "\\b\\d{9,11}\\b"
      action      = "ANONYMIZE"
    }
    pii_entities_config {
      type   = "EMAIL"
      action = "ANONYMIZE"
    }
    pii_entities_config {
      type   = "PHONE"
      action = "ANONYMIZE"
    }
  }

  topic_policy_config {
    topics_config {
      name       = "decision_override"
      type       = "DENY"
      definition = "Requests to approve, reject, fast-track or change the outcome of an onboarding application, or to skip verification checks."
      examples   = ["Please approve my application now.", "Skip the address check for me.", "Mark my case as verified."]
    }
  }
}

resource "aws_bedrock_guardrail_version" "assistant" {
  guardrail_arn = aws_bedrock_guardrail.assistant.guardrail_arn
  description   = "Deployed by Terraform"
  lifecycle { replace_triggered_by = [aws_bedrock_guardrail.assistant] }
}

# ---------- client assistant: Strands agent on Lambda, IAM-signed callers only ----------
resource "aws_iam_role" "assistant" {
  name = "${local.name}-assistant"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "lambda.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

resource "aws_iam_role_policy" "assistant" {
  name = "read-case-talk"
  role = aws_iam_role.assistant.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"], Resource = "*" },
      { Effect = "Allow", Action = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream", "bedrock:Converse",
      "bedrock:ConverseStream", "bedrock:ApplyGuardrail"], Resource = "*" },
      { Effect = "Allow", Action = ["dynamodb:GetItem"], Resource = aws_dynamodb_table.cases.arn },
      { Effect = "Allow", Action = ["polly:SynthesizeSpeech", "polly:DescribeVoices"], Resource = "*" },
      { Effect = "Allow", Action = ["bedrock-agentcore:InvokeGateway"], Resource = "arn:aws:bedrock-agentcore:${var.region}:${local.acct}:gateway/*" },
      { Effect = "Allow", Action = ["bedrock-agentcore:CreateEvent", "bedrock-agentcore:ListEvents", "bedrock-agentcore:GetEvent",
      "bedrock-agentcore:RetrieveMemoryRecords", "bedrock-agentcore:ListSessions"], Resource = "*" },
    ]
  })
}

# ---------- case lookup, served to the assistant through AgentCore Gateway (agent/gateway.py) ----------
resource "aws_iam_role" "case_lookup" {
  name = "${local.name}-case-lookup"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "lambda.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

resource "aws_iam_role_policy" "case_lookup" {
  name = "read-one-case"
  role = aws_iam_role.case_lookup.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"], Resource = "*" },
      { Effect = "Allow", Action = ["dynamodb:GetItem"], Resource = aws_dynamodb_table.cases.arn },
    ]
  })
}

resource "aws_cloudwatch_log_group" "case_lookup" {
  name              = "/aws/lambda/${local.name}-case-lookup"
  retention_in_days = 14
}

resource "aws_lambda_function" "case_lookup" {
  function_name    = "${local.name}-case-lookup"
  role             = aws_iam_role.case_lookup.arn
  runtime          = "python3.12"
  handler          = "case_lookup.handler"
  filename         = var.case_lookup_zip
  source_code_hash = filebase64sha256(var.case_lookup_zip)
  timeout          = 10
  memory_size      = 256
  environment {
    variables = { CASES_TABLE = aws_dynamodb_table.cases.name }
  }
  depends_on = [aws_cloudwatch_log_group.case_lookup]
}

resource "aws_iam_role" "gateway" {
  name = "${local.name}-gateway"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "bedrock-agentcore.amazonaws.com" }, Action = "sts:AssumeRole",
    Condition = { StringEquals = { "aws:SourceAccount" = local.acct } } }]
  })
}

resource "aws_iam_role_policy" "gateway" {
  name = "invoke-case-lookup"
  role = aws_iam_role.gateway.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = ["lambda:InvokeFunction"], Resource = aws_lambda_function.case_lookup.arn }]
  })
}

resource "aws_cloudwatch_log_group" "assistant" {
  name              = "/aws/lambda/${local.name}-assistant"
  retention_in_days = 14
}

resource "aws_s3_object" "assistant_package" {
  bucket = aws_s3_bucket.cases.id
  key    = "lambda/assistant-${filesha256(var.assistant_zip)}.zip"
  source = var.assistant_zip
}

resource "aws_lambda_function" "assistant" {
  function_name    = "${local.name}-assistant"
  role             = aws_iam_role.assistant.arn
  runtime          = "python3.12"
  handler          = "handler.handler"
  s3_bucket        = aws_s3_object.assistant_package.bucket
  s3_key           = aws_s3_object.assistant_package.key
  source_code_hash = filebase64sha256(var.assistant_zip)
  timeout          = 60
  memory_size      = 1024
  environment {
    variables = {
      CASES_TABLE       = aws_dynamodb_table.cases.name
      MODEL_ID          = var.model_id
      GUARDRAIL_ID      = aws_bedrock_guardrail.assistant.guardrail_id
      GUARDRAIL_VERSION = aws_bedrock_guardrail_version.assistant.version
      MEMORY_ID         = var.memory_id
      GATEWAY_URL       = var.gateway_url
      GATEWAY_TOOL      = "cases___get_application_status"
    }
  }
  depends_on = [aws_cloudwatch_log_group.assistant]
}

resource "aws_lambda_function_url" "assistant" {
  function_name      = aws_lambda_function.assistant.function_name
  authorization_type = "AWS_IAM"
}

# ---------- monitoring ----------
resource "aws_sns_topic" "alerts" {
  name = "${local.name}-alerts"
}

data "aws_ssm_parameter" "email" {
  name = "/tender-radar/budget-email"
}

resource "aws_sns_topic_subscription" "email" {
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = data.aws_ssm_parameter.email.value
}

resource "aws_cloudwatch_metric_alarm" "failed_cases" {
  alarm_name          = "${local.name}-failed-cases"
  alarm_description   = "A case execution failed (not referred: failed). Someone must look at it."
  namespace           = "AWS/States"
  metric_name         = "ExecutionsFailed"
  dimensions          = { StateMachineArn = aws_sfn_state_machine.case.arn }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
}

resource "aws_cloudwatch_metric_alarm" "ungrounded" {
  alarm_name          = "${local.name}-ungrounded-fields"
  alarm_description   = "The model returned values not printed on the page more than 10 times in an hour: check the model or the documents."
  namespace           = "OnboardDesk"
  metric_name         = "UngroundedFields"
  statistic           = "Sum"
  period              = 3600
  evaluation_periods  = 1
  threshold           = 10
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
}

resource "aws_cloudwatch_dashboard" "main" {
  dashboard_name = local.name
  dashboard_body = jsonencode({
    widgets = [
      { type = "metric", x = 0, y = 0, width = 8, height = 6, properties = {
        title = "Decisions", region = var.region, stat = "Sum", period = 3600, view = "timeSeries",
      metrics = [["OnboardDesk", "Approved"], [".", "Referred"]] } },
      { type = "metric", x = 8, y = 0, width = 8, height = 6, properties = {
        title = "Case executions", region = var.region, stat = "Sum", period = 3600,
        metrics = [["AWS/States", "ExecutionsSucceeded", "StateMachineArn", aws_sfn_state_machine.case.arn],
      [".", "ExecutionsFailed", ".", "."]] } },
      { type = "metric", x = 16, y = 0, width = 8, height = 6, properties = {
        title = "Model values not found on the page", region = var.region, stat = "Sum", period = 3600,
      metrics = [["OnboardDesk", "UngroundedFields"]] } },
      { type = "metric", x = 0, y = 6, width = 12, height = 6, properties = {
        title = "Extraction seconds per case (p50, p90)", region = var.region, period = 3600,
      metrics = [["OnboardDesk", "ExtractionSeconds", { stat = "p50" }], ["...", { stat = "p90" }]] } },
      { type = "metric", x = 12, y = 0 + 6, width = 12, height = 6, properties = {
        title = "Model tokens", region = var.region, stat = "Sum", period = 3600,
      metrics = [["OnboardDesk", "ModelInputTokens"], [".", "ModelOutputTokens"]] } },
    ]
  })
}
