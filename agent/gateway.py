"""Create (once) the AgentCore Gateway that serves the case lookup as an MCP tool; print its URL and tool name.

Inbound auth is AWS_IAM: only SigV4-signed callers with bedrock-agentcore:InvokeGateway (the assistant's role) get in.
Outbound, the gateway invokes the Lambda with its own role. AgentCore Gateway is offered in eu-north-1.
Usage: python agent/gateway.py <gateway_role_arn> <case_lookup_lambda_arn>
"""
import json
import sys
import time

import boto3

ROLE, LAMBDA = sys.argv[1], sys.argv[2]
NAME, TARGET, TOOL = "onboard-desk-cases", "cases", "get_application_status"
c = boto3.client("bedrock-agentcore-control", region_name="eu-north-1")
gw = next((g for g in c.list_gateways(maxResults=100).get("items", []) if g["name"] == NAME), None)
if gw:
    gid = gw["gatewayId"]
else:
    for attempt in range(6):  # the role Terraform just made can take a few seconds to be assumable
        try:
            gid = c.create_gateway(name=NAME, roleArn=ROLE, protocolType="MCP", authorizerType="AWS_IAM",
                                   description="Case lookup for the onboarding assistant")["gatewayId"]
            break
        except c.exceptions.ValidationException as e:
            print("create_gateway:", str(e)[:200], file=sys.stderr)
            time.sleep(15)
    else:
        sys.exit("could not create the gateway")
for _ in range(60):
    g = c.get_gateway(gatewayIdentifier=gid)
    if g["status"] == "READY":
        break
    if g["status"] == "FAILED":
        sys.exit(f"gateway FAILED: {g.get('statusReasons')}")
    time.sleep(5)
schema = [{"name": TOOL, "description": "Status of one onboarding application and what the client can do about it.",
           "inputSchema": {"type": "object", "properties": {"case_id": {"type": "string", "description": "Application id"}},
                           "required": ["case_id"]}}]
cfg = {"mcp": {"lambda": {"lambdaArn": LAMBDA, "toolSchema": {"inlinePayload": schema}}}}
creds = [{"credentialProviderType": "GATEWAY_IAM_ROLE"}]
t = next((t for t in c.list_gateway_targets(gatewayIdentifier=gid, maxResults=100).get("items", []) if t["name"] == TARGET), None)
if t:
    c.update_gateway_target(gatewayIdentifier=gid, targetId=t["targetId"], name=TARGET, targetConfiguration=cfg,
                            credentialProviderConfigurations=creds)
    tid = t["targetId"]
else:
    tid = c.create_gateway_target(gatewayIdentifier=gid, name=TARGET, targetConfiguration=cfg,
                                  credentialProviderConfigurations=creds)["targetId"]
for _ in range(60):
    st = c.get_gateway_target(gatewayIdentifier=gid, targetId=tid)["status"]
    if st == "READY":
        break
    if st == "FAILED":
        sys.exit("gateway target FAILED")
    time.sleep(5)
print(json.dumps({"url": g["gatewayUrl"], "tool": f"{TARGET}___{TOOL}", "gateway_id": gid}))
