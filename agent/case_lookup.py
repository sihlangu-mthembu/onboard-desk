"""Case lookup, served to the assistant as an MCP tool through Amazon Bedrock AgentCore Gateway.

The gateway calls this Lambda with the tool's arguments as the event. It returns the status of ONE case and, for each
failed check, a plain-language sentence chosen by code (explain.json), never written by a model.
"""
import json
import os

import boto3

TABLE = os.environ.get("CASES_TABLE", "onboard-desk-cases")
EXPLAIN = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "explain.json")))
STATUS = {"RECEIVED": "received and being processed", "APPROVED": "approved", "WAITING_FOR_REVIEW":
          "with our onboarding team for review", "REJECTED": "not approved", "MORE_INFO": "waiting for more information from you",
          "ERROR": "delayed by a processing problem; our team has been alerted"}


def handler(event, context):
    case_id = str((event or {}).get("case_id", ""))[:40]
    if not case_id:
        return {"found": False, "text": "No application id was given."}
    item = boto3.resource("dynamodb").Table(TABLE).get_item(Key={"case_id": case_id}).get("Item")
    if not item:
        return {"found": False, "text": "No application found for this client."}
    reasons = json.loads(item.get("reasons", "[]") or "[]")
    lines = [f"Status: {STATUS.get(item.get('status', ''), 'being processed')}."]
    lines += [f"- {EXPLAIN.get(r, 'A check needs a person to look at it.')}" for r in reasons]
    return {"found": True, "text": "\n".join(lines)}
