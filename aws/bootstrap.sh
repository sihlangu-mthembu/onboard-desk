#!/usr/bin/env bash
# One-off setup for github.com/sihlangu-mthembu/onboard-desk (run by bootstrap.sh, or alone in AWS CloudShell).
# Creates or updates: IAM role onboard-desk-github that only that repository can assume, scoped to onboard-desk-*
# resources, and a versioned, private S3 bucket for its Terraform state. Safe to re-run.
#
# Regions: eu-north-1 (Stockholm) for S3, DynamoDB, Lambda, ECS, Step Functions, Bedrock; eu-central-1 (Frankfurt)
# for Textract and Bedrock AgentCore Runtime, which Stockholm does not offer.
set -euo pipefail
REPO="sihlangu-mthembu/onboard-desk"
REPO_WITH_IDS="sihlangu-mthembu@214540732/onboard-desk@1491856350"
REGION="eu-north-1"
ROLE=onboard-desk-github
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
PROVIDER="arn:aws:iam::$ACCOUNT:oidc-provider/token.actions.githubusercontent.com"
STATE_BUCKET="onboard-desk-tfstate-$ACCOUNT"

cat > /tmp/od-trust.json <<JSON
{"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Federated": "$PROVIDER"},
  "Action": "sts:AssumeRoleWithWebIdentity",
  "Condition": {"StringEquals": {"token.actions.githubusercontent.com:aud": "sts.amazonaws.com"},
                "StringLike": {"token.actions.githubusercontent.com:sub": ["repo:$REPO:*", "repo:$REPO_WITH_IDS:*"]}}}]}
JSON

cat > /tmp/od-policy.json <<JSON
{"Version": "2012-10-17", "Statement": [
 {"Sid": "Buckets", "Effect": "Allow", "Action": ["s3:*"],
  "Resource": ["arn:aws:s3:::onboard-desk-*", "arn:aws:s3:::onboard-desk-*/*"]},
 {"Sid": "ProjectRoles", "Effect": "Allow",
  "Action": ["iam:CreateRole", "iam:DeleteRole", "iam:GetRole", "iam:TagRole", "iam:UntagRole", "iam:UpdateRole",
             "iam:PutRolePolicy", "iam:GetRolePolicy", "iam:DeleteRolePolicy", "iam:ListRolePolicies",
             "iam:ListAttachedRolePolicies", "iam:AttachRolePolicy", "iam:DetachRolePolicy", "iam:ListInstanceProfilesForRole",
             "iam:UpdateAssumeRolePolicy", "iam:PassRole"],
  "Resource": "arn:aws:iam::$ACCOUNT:role/onboard-desk-*"},
 {"Sid": "ServiceLinkedRoles", "Effect": "Allow", "Action": ["iam:CreateServiceLinkedRole", "iam:GetRole"],
  "Resource": "arn:aws:iam::$ACCOUNT:role/aws-service-role/*"},
 {"Sid": "Functions", "Effect": "Allow", "Action": ["lambda:*"], "Resource": "arn:aws:lambda:*:$ACCOUNT:function:onboard-desk-*"},
 {"Sid": "Workflow", "Effect": "Allow", "Action": ["states:*"],
  "Resource": ["arn:aws:states:*:$ACCOUNT:stateMachine:onboard-desk-*", "arn:aws:states:*:$ACCOUNT:execution:onboard-desk-*:*"]},
 {"Sid": "WorkflowTasks", "Effect": "Allow",
  "Action": ["states:SendTaskSuccess", "states:SendTaskFailure", "states:ListStateMachines"], "Resource": "*"},
 {"Sid": "Containers", "Effect": "Allow", "Action": ["ecs:*"], "Resource": "*"},
 {"Sid": "Images", "Effect": "Allow", "Action": ["ecr:*"], "Resource": "arn:aws:ecr:*:$ACCOUNT:repository/onboard-desk-*"},
 {"Sid": "ImageLogin", "Effect": "Allow", "Action": ["ecr:GetAuthorizationToken"], "Resource": "*"},
 {"Sid": "Network", "Effect": "Allow",
  "Action": ["ec2:Describe*", "ec2:CreateSecurityGroup", "ec2:DeleteSecurityGroup", "ec2:AuthorizeSecurityGroupEgress",
             "ec2:AuthorizeSecurityGroupIngress", "ec2:RevokeSecurityGroupEgress", "ec2:RevokeSecurityGroupIngress",
             "ec2:CreateTags"], "Resource": "*"},
 {"Sid": "Tables", "Effect": "Allow", "Action": ["dynamodb:*"], "Resource": "arn:aws:dynamodb:*:$ACCOUNT:table/onboard-desk-*"},
 {"Sid": "ReviewQueue", "Effect": "Allow", "Action": ["sqs:*"], "Resource": "arn:aws:sqs:*:$ACCOUNT:onboard-desk-*"},
 {"Sid": "Models", "Effect": "Allow",
  "Action": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream", "bedrock:Converse", "bedrock:ConverseStream",
             "bedrock:GetInferenceProfile", "bedrock:ListInferenceProfiles", "bedrock:GetFoundationModel",
             "bedrock:CreateGuardrail", "bedrock:UpdateGuardrail", "bedrock:DeleteGuardrail", "bedrock:GetGuardrail",
             "bedrock:ListGuardrails", "bedrock:CreateGuardrailVersion", "bedrock:ApplyGuardrail",
             "bedrock:TagResource", "bedrock:UntagResource", "bedrock:ListTagsForResource"], "Resource": "*"},
 {"Sid": "AgentCore", "Effect": "Allow", "Action": ["bedrock-agentcore:*"], "Resource": "*"},
 {"Sid": "Documents", "Effect": "Allow",
  "Action": ["textract:DetectDocumentText", "textract:AnalyzeDocument", "textract:AnalyzeID"], "Resource": "*"},
 {"Sid": "Monitoring", "Effect": "Allow",
  "Action": ["cloudwatch:*", "sns:CreateTopic", "sns:DeleteTopic", "sns:GetTopicAttributes", "sns:SetTopicAttributes",
             "sns:Subscribe", "sns:Unsubscribe", "sns:GetSubscriptionAttributes", "sns:ListSubscriptionsByTopic",
             "sns:TagResource", "sns:ListTagsForResource", "xray:PutTraceSegments", "xray:PutTelemetryRecords"],
  "Resource": "*"},
 {"Sid": "Logs", "Effect": "Allow", "Action": ["logs:*"], "Resource": "*"},
 {"Sid": "Budget", "Effect": "Allow", "Action": ["budgets:*"], "Resource": "*"},
 {"Sid": "BudgetEmail", "Effect": "Allow", "Action": ["ssm:GetParameter", "ssm:GetParameters"],
  "Resource": ["arn:aws:ssm:*:$ACCOUNT:parameter/tender-radar/budget-email", "arn:aws:ssm:*:$ACCOUNT:parameter/onboard-desk/*"]},
 {"Sid": "Identity", "Effect": "Allow", "Action": ["sts:GetCallerIdentity"], "Resource": "*"}]}
JSON

if aws iam get-role --role-name "$ROLE" >/dev/null 2>&1; then
  aws iam update-assume-role-policy --role-name "$ROLE" --policy-document file:///tmp/od-trust.json
else
  aws iam create-role --role-name "$ROLE" --assume-role-policy-document file:///tmp/od-trust.json \
    --description "GitHub Actions for $REPO, scoped to onboard-desk-* resources" >/dev/null
fi
aws iam put-role-policy --role-name "$ROLE" --policy-name onboard-desk-project --policy-document file:///tmp/od-policy.json

if ! aws s3api head-bucket --bucket "$STATE_BUCKET" 2>/dev/null; then
  aws s3api create-bucket --bucket "$STATE_BUCKET" --region "$REGION" \
    --create-bucket-configuration LocationConstraint="$REGION" >/dev/null
  aws s3api put-bucket-versioning --bucket "$STATE_BUCKET" --versioning-configuration Status=Enabled
  aws s3api put-public-access-block --bucket "$STATE_BUCKET" --public-access-block-configuration \
    BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
  echo "Created Terraform state bucket $STATE_BUCKET"
fi

echo "Checking Textract in Frankfurt ..."
aws textract detect-document-text --region eu-central-1 \
  --document "Bytes=iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4//8/AAX+Av4N70a4AAAAAElFTkSuQmCC" \
  --query 'DocumentMetadata.Pages' --output text >/dev/null && echo "Textract OK" || echo "Textract test failed: send a screenshot"
echo "DONE. Role: arn:aws:iam::$ACCOUNT:role/$ROLE   State bucket: $STATE_BUCKET"
