"""Onboard Desk client portal API (FastAPI).

Two modes, chosen by PORTAL_MODE:
- demo (default): no cloud needed. The 60 packs from a deployed evaluation run are available as samples: their saved
  extractions (OCR + Nova, after the grounding check) and forms are run through the REAL Go validator binary, and the
  chat answers from the case's failed checks with the same plain-language sentences the live assistant uses.
  Uploading your own documents needs live mode, because reading them needs Bedrock.
- live: uploads go to S3 and start the Step Functions case; status comes from DynamoDB; chat calls the assistant
  Lambda (Strands on Bedrock, Guardrails, AgentCore Gateway and Memory).

Security: each case gets a signed token at creation and every case route requires it (one client sees one case);
uploads are checked by size and file signature, not by name; per-client rate limits on case creation and chat.
"""
import base64
import functools
import hashlib
import hmac
import json
import os
import secrets
import subprocess
import time
import uuid
from collections import defaultdict, deque

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

import telemetry
from opentelemetry import trace
from pydantic import BaseModel

HERE = os.path.dirname(os.path.abspath(__file__))
MODE = os.environ.get("PORTAL_MODE", "demo")
SECRET = (os.environ.get("PORTAL_SECRET") or secrets.token_hex(32)).encode()
TOKEN_TTL = int(os.environ.get("PORTAL_TOKEN_TTL", "86400"))
VALIDATOR = os.environ.get("VALIDATOR_BIN", os.path.join(HERE, "bin", "validator"))
FIXTURE = os.environ.get("SAMPLES", os.path.join(HERE, "data", "samples.json"))
EXPLAIN = json.load(open(os.environ.get("EXPLAIN", os.path.join(HERE, "data", "explain.json"))))
MAX_UPLOAD = 5 * 1024 * 1024
SIGNATURES = {b"\x89PNG": "png", b"\xff\xd8\xff": "jpeg", b"%PDF": "pdf"}
DOCS = ("id_document", "proof_of_address", "bank_letter")

app = FastAPI(title="Onboard Desk portal", version="1.0")
telemetry.setup(app)
# Demo cases are stateless: the signed case id carries the sample and start time, so any replica can rebuild the case.


# ---------- tokens: case id + expiry, HMAC-SHA256 ----------
def make_token(case_id: str) -> str:
    body = f"{case_id}.{int(time.time()) + TOKEN_TTL}"
    sig = hmac.new(SECRET, body.encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(body.encode()).decode().rstrip("=") + "." + base64.urlsafe_b64encode(sig).decode().rstrip("=")


def read_token(token: str) -> str | None:
    try:
        b64body, b64sig = token.split(".")
        body = base64.urlsafe_b64decode(b64body + "=" * (-len(b64body) % 4)).decode()
        sig = base64.urlsafe_b64decode(b64sig + "=" * (-len(b64sig) % 4))
    except Exception:
        return None
    if not hmac.compare_digest(sig, hmac.new(SECRET, body.encode(), hashlib.sha256).digest()):
        return None
    case_id, exp = body.rsplit(".", 1)
    return case_id if int(exp) > time.time() else None


def case_for(case_id: str, authorization: str = Header(default="")) -> str:
    token = authorization.removeprefix("Bearer ").strip()
    if not token or read_token(token) != case_id:
        raise HTTPException(401, "This link is not valid for that application.")
    return case_id


# ---------- rate limits: sliding window per key ----------
_hits: dict = defaultdict(deque)


def limit(key: str, n: int, per: float = 60.0):
    q, now = _hits[key], time.monotonic()
    while q and now - q[0] > per:
        q.popleft()
    if len(q) >= n:
        raise HTTPException(429, "Too many requests. Please wait a minute and try again.")
    q.append(now)


def client(request: Request) -> str:
    return request.client.host if request.client else "unknown"


# ---------- demo samples ----------
def samples():
    if not hasattr(samples, "_rows"):
        samples._rows = {r["case_id"].split("-", 1)[1]: r for r in json.load(open(FIXTURE))["rows"]}
        samples._today = json.load(open(FIXTURE))["today"]
    return samples._rows


def validate(case: dict) -> dict:
    """The deployed Go validator, run as a subprocess on the case JSON."""
    with telemetry.tracer().start_as_current_span("rules.validate") as span:
        span.set_attributes({"langfuse.observation.type": "tool", "gen_ai.tool.name": "fica_rules_engine",
                             "case.id": case["case_id"], "case.documents": len(case.get("documents") or {})})
        out = subprocess.run([VALIDATOR], input=json.dumps(case), capture_output=True, text=True, timeout=10, check=True)
        result = json.loads(out.stdout)
        span.set_attributes({"rules.decision": result["decision"], "rules.reasons": list(result.get("reasons") or []),
                             "langfuse.observation.output": json.dumps({"decision": result["decision"],
                                                                        "reasons": result.get("reasons") or []})})
        return result


def explain(reasons):
    return [{"check": r, "text": EXPLAIN.get(r, "A check needs a person to look at it.")} for r in reasons]


class DemoCase(BaseModel):
    sample: str


@app.get("/healthz")
def health():
    return {"ok": True, "mode": MODE}


@app.get("/api/samples")
def list_samples():
    """The demo packs: what each one tests, so a visitor can pick a clean pack or a planted defect."""
    out = []
    for sid, r in sorted(samples().items()):
        out.append({"sample": sid, "label": (r["defect"] or "clean pack").replace("_", " "), "injection": r["injection"],
                    "applicant": f"{r['form']['first_names']} {r['form']['surname']}"})
    return {"mode": MODE, "samples": out}


@app.post("/api/demo/cases")
def create_demo_case(body: DemoCase, request: Request):
    limit(f"create:{client(request)}", 10)
    r = samples().get(body.sample)
    if not r:
        raise HTTPException(404, "No such sample pack.")
    case_id = f"demo~{body.sample}~{int(time.time() * 1000)}~{uuid.uuid4().hex[:6]}"
    trace.get_current_span().set_attributes({"case.id": case_id, "case.sample": body.sample})
    # run the rules now (traced as the case's rules step); later polls reuse the cached decision
    validate({"case_id": case_id, "today": samples._today, "form": r["form"], "documents": r["extracted"]})
    return {"case_id": case_id, "token": make_token(case_id)}


@functools.lru_cache(maxsize=256)
def _validated(sample: str) -> dict:
    r = samples()[sample]
    return validate({"case_id": f"demo-{sample}", "today": samples._today, "form": r["form"], "documents": r["extracted"]})


def demo_case(case_id: str) -> dict:
    try:
        _, sample, created_ms, _ = case_id.split("~")
        result = _validated(sample)
    except (ValueError, KeyError):
        raise HTTPException(404, "Application not found.")
    return {"created": int(created_ms) / 1000, "result": result}


@app.post("/api/cases")
async def create_case(request: Request, first_names: str = Form(..., max_length=80), surname: str = Form(..., max_length=80),
                      id_number: str = Form(..., min_length=13, max_length=13, pattern=r"^\d{13}$"),
                      date_of_birth: str = Form(..., pattern=r"^\d{4}-\d{2}-\d{2}$"), gender: str = Form(..., pattern="^[FM]$"),
                      line1: str = Form(..., max_length=120), suburb: str = Form("", max_length=80), city: str = Form(..., max_length=80),
                      postal_code: str = Form(..., pattern=r"^\d{4}$"), bank: str = Form(..., max_length=60),
                      branch_code: str = Form(..., pattern=r"^\d{6}$"), account_number: str = Form(..., pattern=r"^\d{9,11}$"),
                      id_document: UploadFile = File(...), proof_of_address: UploadFile = File(...),
                      bank_letter: UploadFile | None = File(None)):
    limit(f"create:{client(request)}", 10)
    files = {"id_document": id_document, "proof_of_address": proof_of_address, "bank_letter": bank_letter}
    blobs = {}
    for name, f in files.items():
        if f is None:
            continue
        data = await f.read(MAX_UPLOAD + 1)
        if len(data) > MAX_UPLOAD:
            raise HTTPException(413, f"{name.replace('_', ' ')} is larger than 5 MB.")
        kind = next((v for sig, v in SIGNATURES.items() if data.startswith(sig)), None)
        if not kind:
            raise HTTPException(415, f"{name.replace('_', ' ')} must be a PNG, JPEG or PDF file.")
        blobs[name] = (data, kind)
    if MODE != "live":
        raise HTTPException(503, "Uploading your own documents needs the live service (Amazon Bedrock reads them). "
                                 "Try one of the sample packs instead.")
    import boto3  # live mode only
    case_id = f"web-{uuid.uuid4().hex[:12]}"
    s3, bucket = boto3.client("s3"), os.environ["CASES_BUCKET"]
    form = {"first_names": first_names, "surname": surname, "id_number": id_number, "date_of_birth": date_of_birth,
            "gender": gender, "address": {"line1": line1, "suburb": suburb, "city": city, "postal_code": postal_code},
            "bank": {"bank": bank, "branch_code": branch_code, "account_number": account_number}}
    s3.put_object(Bucket=bucket, Key=f"cases/{case_id}/form.json", Body=json.dumps(form).encode())
    for name, (data, kind) in blobs.items():  # the worker reads PNG pages; production converts PDF and JPEG first
        s3.put_object(Bucket=bucket, Key=f"cases/{case_id}/{name}.png", Body=data)
    boto3.client("stepfunctions").start_execution(stateMachineArn=os.environ["STATE_MACHINE_ARN"], name=case_id,
                                                  input=json.dumps({"case_id": case_id, "today": time.strftime("%Y-%m-%d")}))
    return {"case_id": case_id, "token": make_token(case_id)}


STEPS = [("received", "Pack received"), ("extracted", "Documents read (OCR + Amazon Nova, values checked against the page)"),
         ("validated", "Checked against the FICA rules"), ("decided", "Decision")]


@app.get("/api/cases/{case_id}")
def get_case(case_id: str = Depends(case_for)):
    if MODE == "live":
        import boto3
        item = boto3.resource("dynamodb").Table(os.environ["CASES_TABLE"]).get_item(Key={"case_id": case_id}).get("Item") or {}
        reasons = json.loads(item.get("reasons", "[]") or "[]")
        status = item.get("status", "RECEIVED")
        decision = item.get("decision")
        done = 4 if decision else (2 if status != "RECEIVED" else 1)
    else:
        c = demo_case(case_id)
        # the demo replays the pipeline's steps over a few seconds so the timeline can be seen moving
        age = time.time() - c["created"]
        done = min(4, 1 + int(age / 1.5))
        decision = c["result"]["decision"] if done == 4 else None
        reasons = c["result"]["reasons"] if done == 4 else []
        status = ("APPROVED" if decision == "approve" else "WAITING_FOR_REVIEW") if done == 4 else "PROCESSING"
    return {"case_id": case_id, "mode": MODE, "status": status, "decision": decision,
            "steps": [{"key": k, "label": label, "done": i < done} for i, (k, label) in enumerate(STEPS)],
            "to_do": explain(reasons)}


class Chat(BaseModel):
    message: str
    session_id: str = "web"


@app.post("/api/cases/{case_id}/chat")
def chat(body: Chat, request: Request, case_id: str = Depends(case_for)):
    limit(f"chat:{case_id}:{client(request)}", 20)
    message = body.message.strip()[:1000]
    if not message:
        raise HTTPException(422, "Type a question first.")
    span = telemetry.tracer().start_span("assistant.reply", attributes={"case.id": case_id, "assistant.mode": MODE})
    t0 = time.monotonic()
    usage = {}
    if MODE == "live":
        import boto3
        r = boto3.client("lambda").invoke(FunctionName=os.environ.get("ASSISTANT_FUNCTION", "onboard-desk-assistant"),
                                          Payload=json.dumps({"case_id": case_id, "session_id": body.session_id[:64],
                                                              "message": message}).encode())
        body_out = json.loads(json.loads(r["Payload"].read())["body"])
        reply = body_out.get("reply") or "The assistant is unavailable right now."
        usage = body_out.get("usage") or {}
        span.set_attributes({"langfuse.observation.type": "generation", "gen_ai.request.model": "eu.amazon.nova-lite-v1:0",
                             "gen_ai.usage.input_tokens": usage.get("inputTokens", 0),
                             "gen_ai.usage.output_tokens": usage.get("outputTokens", 0),
                             "assistant.tool_calls": list(body_out.get("tool_calls") or []),
                             "assistant.guardrail_intervened": bool(body_out.get("guardrail_intervened"))})
    else:
        c = demo_case(case_id)
        todo = explain(c["result"]["reasons"])
        if c["result"]["decision"] == "approve":
            reply = "Your application has been approved. There is nothing more you need to do."
        else:
            reply = "Your application is with our onboarding team. " + " ".join(t["text"] for t in todo)
        reply += " (Offline demo: this reply is built from your application's checks. The live assistant runs on Amazon Bedrock.)"

    span.set_attribute("assistant.reply_ms", round((time.monotonic() - t0) * 1000))

    def stream():  # server-sent events, word by word, so the page can show the answer as it arrives
        try:
            for i, word in enumerate(reply.split(" ")):
                if i == 0:
                    span.set_attribute("stream.time_to_first_chunk_ms", round((time.monotonic() - t0) * 1000))
                yield f"data: {json.dumps({'delta': ('' if i == 0 else ' ') + word})}\n\n"
                time.sleep(0.02)
            yield "data: [DONE]\n\n"
            span.set_attributes({"stream.chunks": len(reply.split(" ")), "stream.total_ms": round((time.monotonic() - t0) * 1000)})
        finally:
            span.end()

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


# ---------- the React app ----------
WEB = os.path.join(HERE, "static")
if os.path.isdir(WEB):
    app.mount("/assets", StaticFiles(directory=os.path.join(WEB, "assets")), name="assets")

    @app.get("/{path:path}")
    def spa(path: str):
        return FileResponse(os.path.join(WEB, "index.html"))
