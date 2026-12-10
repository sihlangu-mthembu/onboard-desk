"""Create (once) the AgentCore Memory the assistant uses for short-term conversation history; print its id.

AgentCore Memory is offered in eu-north-1 (AgentCore Runtime is not, so the assistant itself runs on Lambda).
"""
import sys
import time

import boto3

REGION, NAME = "eu-north-1", "onboard_desk_assistant"
c = boto3.client("bedrock-agentcore-control", region_name=REGION)
found = [m for m in c.list_memories(maxResults=100).get("memories", []) if m.get("id", "").startswith(NAME)]
if found:
    mid = found[0]["id"]
else:
    mid = c.create_memory(name=NAME, description="Onboarding assistant: conversation turns per client session",
                          eventExpiryDuration=30)["memory"]["id"]
for _ in range(60):
    status = c.get_memory(memoryId=mid)["memory"]["status"]
    if status == "ACTIVE":
        break
    if status == "FAILED":
        sys.exit(f"memory {mid} FAILED")
    time.sleep(10)
print(mid)
