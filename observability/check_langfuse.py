"""Read the traces back from Langfuse's public API and check what arrived: the assistant's agent run (model calls with
token counts, the tool call) and the portal's case (request, rules engine, assistant reply).
Usage: python observability/check_langfuse.py http://localhost:3000 <public key> <secret key>
"""
import base64
import json
import sys
import time
import urllib.error
import urllib.request

base, pk, sk = sys.argv[1:4]
project = sys.argv[4] if len(sys.argv) > 4 else "onboard-desk"
HEADERS = {"Authorization": f"Bearer {sk}", "langfuse-project-id": project}
BASIC = {"Authorization": "Basic " + base64.b64encode(f"{pk}:{sk}".encode()).decode()}
shown = False


def get(path, headers):
    req = urllib.request.Request(base + path, headers=headers)
    return json.load(urllib.request.urlopen(req, timeout=20))


def usage_of(o):
    u = o.get("usageDetails") or o.get("usage_details") or o.get("usage") or {}
    if isinstance(u, str):
        u = json.loads(u)
    return u


def observations():
    """Langfuse v4 read path: /api/public/v2/observations (rows, one per span), grouped by trace id."""
    global shown
    rows = []
    for fields in ("core,basic,usage,model", None):
        q = "/api/public/v2/observations?limit=200" + (f"&fields={fields}" if fields else "")
        try:
            body = get(q, HEADERS)
            rows = body.get("data", body if isinstance(body, list) else [])
            break
        except urllib.error.HTTPError as e:
            last = e
    else:
        raise last
    if rows and not shown:
        print("observation fields:", sorted(rows[0].keys()))
        shown = True
    return [{"trace": o.get("traceId") or o.get("trace_id"), "name": o.get("name"), "type": o.get("type"),
             "model": o.get("providedModelName") or o.get("model"), "usage": usage_of(o)} for o in rows]


need = {"agent run": lambda o: (o["name"] or "").startswith("invoke_agent"),
        "model call with tokens": lambda o: o["name"] == "chat" and 812 in [v for k, v in (o["usage"] or {}).items() if "input" in k],
        "tool call": lambda o: "get_my_application" in (o["name"] or ""),
        "portal request": lambda o: (o["name"] or "").startswith("POST /api/demo/cases"),
        "rules engine": lambda o: o["name"] in ("rules.validate", "fica_rules_engine"),
        "assistant reply": lambda o: o["name"] == "assistant.reply"}
obs = []
for attempt in range(30):
    try:
        obs = observations()
    except Exception as e:  # Langfuse still starting, or ingestion not finished
        print("waiting:", e)
    if obs and all(any(f(o) for o in obs) for f in need.values()):
        break
    time.sleep(5)

found = {k: next((o for o in obs if f(o)), None) for k, f in need.items()}
print("observations received:", sorted({(o["type"], o["name"]) for o in obs}))
for k, o in found.items():
    print(("PASS " if o else "FAIL ") + k, json.dumps(o) if o else "")
json.dump({"observations": obs, "found": {k: bool(v) for k, v in found.items()}}, open("langfuse-check.json", "w"), indent=1)
sys.exit(0 if all(found.values()) else 1)
