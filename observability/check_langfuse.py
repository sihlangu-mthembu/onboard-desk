"""Read the traces back from Langfuse's public API and check what arrived: the assistant's agent run (model calls with
token counts, the tool call) and the portal's case (request, rules engine, assistant reply).
Usage: python observability/check_langfuse.py http://localhost:3000 <public key> <secret key>
"""
import base64
import json
import sys
import time
import urllib.request

base, pk, sk = sys.argv[1:4]
auth = "Basic " + base64.b64encode(f"{pk}:{sk}".encode()).decode()


def get(path):
    req = urllib.request.Request(base + path, headers={"Authorization": auth})
    return json.load(urllib.request.urlopen(req, timeout=20))


def observations():
    out = []
    for t in get("/api/public/traces?limit=50")["data"]:
        full = get(f"/api/public/traces/{t['id']}")
        for o in full.get("observations", []):
            out.append({"trace": t["id"], "trace_name": t.get("name"), "name": o.get("name"), "type": o.get("type"),
                        "model": o.get("model"), "usage": o.get("usageDetails") or o.get("usage"),
                        "latency_s": o.get("latency")})
    return out


need = {"agent run": lambda o: (o["name"] or "").startswith("invoke_agent"),
        "model call with tokens": lambda o: o["name"] == "chat" and (o["usage"] or {}).get("input") == 812,
        "tool call": lambda o: o["name"] == "execute_tool get_my_application",
        "portal request": lambda o: (o["name"] or "").startswith("POST /api/demo/cases"),
        "rules engine": lambda o: o["name"] == "rules.validate",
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
for k, o in found.items():
    print(("PASS " if o else "FAIL ") + k, json.dumps(o) if o else "")
json.dump({"observations": obs, "found": {k: bool(v) for k, v in found.items()}}, open("langfuse-check.json", "w"), indent=1)
sys.exit(0 if all(found.values()) else 1)
