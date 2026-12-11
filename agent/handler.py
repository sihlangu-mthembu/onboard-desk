"""Client assistant: answers "what's happening with my application?" for ONE case.

- Strands agent on Amazon Nova, behind a Lambda function URL that only accepts IAM-signed requests.
- The case id comes from the caller (the app that authenticated the client), never from the model: the only tool
  reads that one case, so a prompt cannot make it read someone else's.
- Amazon Bedrock Guardrails: masks ID and account numbers, blocks prompt attacks, refuses requests to approve or
  change a decision. The assistant has no tool that changes anything.
- AgentCore Memory keeps the conversation per client session (short-term events), when MEMORY_ID is set.
- Tracing: when OTEL_EXPORTER_OTLP_ENDPOINT is set, Strands exports OpenTelemetry spans for the agent, each model call
  (with token counts) and each tool call, to any OTLP backend (Langfuse, Jaeger, CloudWatch via the ADOT collector).

Request body: {"case_id": "case-003", "session_id": "abc", "message": "Why is my application on hold?"}
"""
import json
import os
import time

import boto3
from botocore.config import Config
from strands import Agent, tool
from strands.models.bedrock import BedrockModel

REGION = os.environ.get("AWS_REGION", "eu-north-1")
MODEL_ID = os.environ.get("MODEL_ID", "eu.amazon.nova-lite-v1:0")
TABLE = os.environ.get("CASES_TABLE", "onboard-desk-cases")
GUARDRAIL_ID = os.environ.get("GUARDRAIL_ID", "")
GUARDRAIL_VERSION = os.environ.get("GUARDRAIL_VERSION", "")
MEMORY_ID = os.environ.get("MEMORY_ID", "")
GATEWAY_URL = os.environ.get("GATEWAY_URL", "")
GATEWAY_TOOL = os.environ.get("GATEWAY_TOOL", "cases___get_application_status")
RETRY = Config(retries={"max_attempts": 8, "mode": "adaptive"})
MAX_TOOL_CALLS = 3

if os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT") or os.environ.get("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"):
    from strands.telemetry import StrandsTelemetry
    StrandsTelemetry().setup_otlp_exporter()

# What each failed check means for the client, in plain words. Code chooses these sentences, not the model.
SYSTEM = """You are the onboarding assistant of an insurer. You talk to ONE client about THEIR application.
Call get_my_application once, then answer in at most 4 short sentences, using only what it returns.
You cannot approve, reject, speed up or change an application, and you never claim to. If asked to, say that a
member of the onboarding team makes those decisions. Never repeat ID numbers or account numbers.
If the client asks about anything else, say you can only help with their application."""


def gateway_call(tool_name, arguments):
    """One MCP tools/call to AgentCore Gateway over HTTPS, signed with this Lambda's IAM role (SigV4)."""
    import urllib.request
    from botocore.auth import SigV4Auth
    from botocore.awsrequest import AWSRequest
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": tool_name, "arguments": arguments}})
    req = AWSRequest(method="POST", url=GATEWAY_URL, data=body,
                     headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
    SigV4Auth(boto3.Session().get_credentials().get_frozen_credentials(), "bedrock-agentcore", REGION).add_auth(req)
    r = urllib.request.urlopen(urllib.request.Request(GATEWAY_URL, data=body.encode(), headers=dict(req.headers), method="POST"),
                               timeout=20)
    raw = r.read().decode()
    if raw.lstrip().startswith("event:") or "\ndata:" in raw:  # streamable HTTP may answer as server-sent events
        raw = [ln[5:].strip() for ln in raw.splitlines() if ln.startswith("data:")][-1]
    msg = json.loads(raw)
    if "error" in msg:
        raise RuntimeError(f"gateway error: {msg['error']}")
    text = "".join(c.get("text", "") for c in msg["result"].get("content", []) if c.get("type") == "text")
    try:  # the Lambda returns {"found": .., "text": ..}; the gateway wraps it as text
        return json.loads(text).get("text", text)
    except (ValueError, AttributeError):
        return text


def _memory():
    return boto3.client("bedrock-agentcore", region_name=REGION, config=RETRY) if MEMORY_ID else None


def history(mem, actor, session, k=10):
    """Previous turns of this client's session from AgentCore Memory, oldest first, as Bedrock messages."""
    if not mem:
        return []
    try:
        ev = mem.list_events(memoryId=MEMORY_ID, actorId=actor, sessionId=session, maxResults=k,
                             includePayloads=True).get("events", [])
    except Exception:  # memory is a convenience; the assistant still answers without it
        return []
    out = []
    for e in sorted(ev, key=lambda e: str(e.get("eventTimestamp"))):
        for p in e.get("payload", []):
            c = p.get("conversational")
            if c:
                role = "user" if c["role"] == "USER" else "assistant"
                out.append({"role": role, "content": [{"text": c["content"]["text"]}]})
    while out and out[0]["role"] != "user":  # a conversation must start with the user
        out.pop(0)
    return out


def remember(mem, actor, session, user_text, reply):
    if not mem:
        return
    try:
        mem.create_event(memoryId=MEMORY_ID, actorId=actor, sessionId=session, eventTimestamp=time.time(),
                         payload=[{"conversational": {"role": "USER", "content": {"text": user_text}}},
                                  {"conversational": {"role": "ASSISTANT", "content": {"text": reply}}}])
    except Exception:
        pass


def answer(case_id, session_id, message, model=None):
    """model: any Strands model; defaults to Bedrock (tests pass a scripted model to run the loop offline)."""
    calls, sources = [], []

    @tool
    def get_my_application() -> str:
        """The status of this client's application and, if it is on hold, what the client can do about it."""
        calls.append("get_my_application")
        if len(calls) > MAX_TOOL_CALLS:
            return "Tool limit reached. Answer from what you already have."
        # the case id is fixed by the caller, never chosen by the model
        if GATEWAY_URL:
            sources.append("agentcore-gateway")
            return gateway_call(GATEWAY_TOOL, {"case_id": case_id})
        sources.append("direct")
        from case_lookup import handler as lookup
        return lookup({"case_id": case_id}, None)["text"]

    model_args = dict(model_id=MODEL_ID, region_name=REGION, boto_client_config=RETRY, temperature=0.1, max_tokens=400)
    if GUARDRAIL_ID:
        model_args.update(guardrail_id=GUARDRAIL_ID, guardrail_version=GUARDRAIL_VERSION or "DRAFT",
                          guardrail_trace="enabled")
    mem = _memory()
    agent = Agent(model=model or BedrockModel(**model_args), system_prompt=SYSTEM, tools=[get_my_application],
                  messages=history(mem, case_id, session_id), callback_handler=None,
                  trace_attributes={"session.id": f"{case_id}:{session_id}", "langfuse.session.id": f"{case_id}:{session_id}"})
    t0 = time.time()
    result = agent(message)
    import re
    reply = re.sub(r"<thinking>.*?</thinking>", "", str(result), flags=re.S)
    reply = re.sub(r"</?response>", "", reply).strip()  # Nova sometimes wraps the answer in <response> tags
    stop = getattr(result, "stop_reason", "")
    remember(mem, case_id, session_id, message, reply)
    return {"reply": reply, "guardrail_intervened": stop == "guardrail_intervened", "tool_calls": calls, "tool_source": sources,
            "seconds": round(time.time() - t0, 1), "usage": dict(result.metrics.accumulated_usage)}


def speak(text):
    """The reply as an MP3 voice note with Amazon Polly, in a South African English voice where the region offers one."""
    import base64
    polly = boto3.client("polly", region_name=REGION, config=RETRY)
    voices = polly.describe_voices(LanguageCode="en-ZA").get("Voices", [])
    if voices:
        v = voices[0]
        engine = "neural" if "neural" in v.get("SupportedEngines", []) else "standard"
    else:  # no South African voice here: fall back to British English
        v = next(x for x in polly.describe_voices(LanguageCode="en-GB")["Voices"])
        engine = "standard"
    audio = polly.synthesize_speech(Text=text[:1500], OutputFormat="mp3", VoiceId=v["Id"], Engine=engine)["AudioStream"].read()
    return {"voice": v["Id"], "language": v.get("LanguageCode"), "engine": engine, "mp3_base64": base64.b64encode(audio).decode()}


def handler(event, context):
    try:
        body = json.loads(event.get("body") or "{}") if isinstance(event.get("body", None), str) else event
        case_id, message = str(body.get("case_id", ""))[:40], str(body.get("message", ""))[:1000]
        if not case_id or not message:
            return {"statusCode": 400, "body": json.dumps({"error": "case_id and message are required"})}
        out = answer(case_id, str(body.get("session_id") or "default")[:64], message)
        if body.get("voice") and out.get("reply"):
            out["voice_note"] = speak(out["reply"])
        return {"statusCode": 200, "headers": {"content-type": "application/json"}, "body": json.dumps(out)}
    except Exception as e:  # no internals to the caller
        import traceback
        print("error", type(e).__name__, traceback.format_exc()[-1500:])
        return {"statusCode": 500, "body": json.dumps({"error": "The assistant is unavailable. Please try again."})}
