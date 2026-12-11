"""Read-only probe: which services can this account use, and where?

The AWS organisation's SCP limits regions per service. An error that says "explicit deny in a service control policy"
means the organisation blocks it; "no identity-based policy allows" means only our own role lacks the permission
(fixable by re-running aws/bootstrap.sh). Every call here is a list/describe call or a 1-pixel Textract read.
Writes results/aws/probe.json.
"""
import base64
import json
import os

import boto3
from botocore.config import Config

CFG = Config(connect_timeout=5, read_timeout=20, retries={"max_attempts": 1})

# 1x1 white PNG for a Textract read (costs one page)
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4//8/AAX+Av4N70a4AAAAAElFTkSuQmCC")
REGIONS = ["eu-north-1"]
CALLS = {
    "textract": lambda c: c.detect_document_text(Document={"Bytes": PNG}),
    "bedrock-agentcore-control": lambda c: c.list_agent_runtimes(maxResults=1),
    "ecr": lambda c: c.describe_repositories(maxResults=1),
    "ecs": lambda c: c.list_clusters(maxResults=1),
    "stepfunctions": lambda c: c.list_state_machines(maxResults=1),
    "bedrock": lambda c: c.list_guardrails(maxResults=1),
    "lambda": lambda c: c.list_functions(MaxItems=1),
    "s3": lambda c: c.list_buckets(MaxBuckets=1),
    "cloudwatch": lambda c: c.list_dashboards(),
    "dynamodb": lambda c: c.list_tables(Limit=1),
    "translate": lambda c: c.translate_text(Text="Your application is on hold.", SourceLanguageCode="en", TargetLanguageCode="af"),
    "polly": lambda c: c.describe_voices(),
    "rekognition": lambda c: c.detect_text(Image={"Bytes": PNG}),
    "transcribe": lambda c: c.list_transcription_jobs(MaxResults=1),
    "comprehend": lambda c: c.detect_pii_entities(Text="Call 0821234567", LanguageCode="en"),
}


def verdict(e):
    m = str(e)
    if "service control policy" in m:
        return "BLOCKED by organisation (SCP)"
    if "identity-based policy" in m or "AccessDenied" in m or "not authorized" in m:
        return "allowed by organisation; our role lacks permission"
    if "Could not connect" in m or "EndpointConnectionError" in type(e).__name__:
        return "service not offered in this region"
    return f"other: {type(e).__name__}: {m[:160]}"


out = {}
for region in REGIONS:
    for svc, call in CALLS.items():
        try:
            call(boto3.client(svc, region_name=region, config=CFG))
            v = "OK"
        except Exception as e:  # noqa: BLE001
            v = verdict(e)
        out.setdefault(svc, {})[region] = v
        print(f"{svc:28s} {region:13s} {v}", flush=True)
os.makedirs("results/aws", exist_ok=True)
json.dump(out, open("results/aws/probe.json", "w"), indent=1)
