"""The same assistant, packaged for Amazon Bedrock AgentCore Runtime.

AgentCore Runtime is not offered in eu-north-1, the only region this AWS organisation allows, so production runs the
assistant on Lambda (agent/handler.py). This entrypoint wraps the same answer() function in the Runtime contract
(HTTP on port 8080: GET /ping, POST /invocations) and CI builds it for linux/arm64 and checks the contract, so it can
be deployed to Runtime in any region that offers it, with no code change.
"""
from bedrock_agentcore.runtime import BedrockAgentCoreApp

from handler import answer

app = BedrockAgentCoreApp()


@app.entrypoint
def invoke(payload):
    case_id = str(payload.get("case_id", ""))[:40]
    message = str(payload.get("message", ""))[:1000]
    if not case_id or not message:
        return {"error": "case_id and message are required"}
    return answer(case_id, str(payload.get("session_id") or "default")[:64], message)


if __name__ == "__main__":
    app.run()
