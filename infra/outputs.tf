output "bucket" { value = aws_s3_bucket.cases.bucket }
output "state_machine_arn" { value = aws_sfn_state_machine.case.arn }
output "review_queue_url" { value = aws_sqs_queue.review.url }
output "cases_table" { value = aws_dynamodb_table.cases.name }
output "worker_repository" { value = aws_ecr_repository.worker.repository_url }
output "assistant_url" { value = aws_lambda_function_url.assistant.function_url }
output "guardrail_id" { value = aws_bedrock_guardrail.assistant.guardrail_id }
output "guardrail_version" { value = aws_bedrock_guardrail_version.assistant.version }
