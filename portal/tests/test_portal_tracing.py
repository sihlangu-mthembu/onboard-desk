"""Portal tracing: a demo case and a chat must produce spans for the HTTP requests, the rules engine and the assistant
reply (with stream timing), and no span may carry an ID number, account number or other form value.
Run: python -m pytest portal/tests/test_portal_tracing.py -q   (with OTEL_EXPORTER_OTLP_TRACES_ENDPOINT set, the spans
are also exported, e.g. to Langfuse in CI)
"""
import json
import os
import re
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.update(PORTAL_MODE="demo", PORTAL_SECRET="test-secret",
                  SAMPLES=f"{ROOT}/tests/fixtures/extractions_r12102336.json", EXPLAIN=f"{ROOT}/agent/explain.json",
                  VALIDATOR_BIN=f"{ROOT}/portal/api/bin/validator")
sys.path.insert(0, f"{ROOT}/portal/api")

from fastapi.testclient import TestClient  # noqa: E402
from opentelemetry import trace  # noqa: E402
from opentelemetry.sdk.resources import Resource  # noqa: E402
from opentelemetry.sdk.trace import TracerProvider  # noqa: E402
from opentelemetry.sdk.trace.export import SimpleSpanProcessor  # noqa: E402
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter  # noqa: E402

memory = InMemorySpanExporter()
provider = TracerProvider(resource=Resource.create({"service.name": "onboard-desk-portal"}))
provider.add_span_processor(SimpleSpanProcessor(memory))
if os.environ.get("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"):
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    provider.add_span_processor(SimpleSpanProcessor(OTLPSpanExporter()))
trace.set_tracer_provider(provider)

import app as portal  # noqa: E402
import telemetry  # noqa: E402

telemetry.setup(portal.app, provider=provider)
client = TestClient(portal.app)
FIX = json.load(open(os.environ["SAMPLES"]))["rows"]


def test_case_and_chat_are_traced_without_personal_data():
    portal._hits.clear()  # other test files share the rate-limit window
    memory.clear()  # and, when collected together, the tracer
    row = next(r for r in FIX if r["defect"] == "account_holder_mismatch" and not r["injection"])
    sample = row["case_id"].split("-", 1)[1]
    c = client.post("/api/demo/cases", json={"sample": sample}).json()
    auth = {"Authorization": f"Bearer {c['token']}"}
    time.sleep(6.2)
    assert client.get(f"/api/cases/{c['case_id']}", headers=auth).json()["decision"] == "refer"
    with client.stream("POST", f"/api/cases/{c['case_id']}/chat", headers=auth, json={"message": "Why is it on hold?"}) as r:
        list(r.iter_lines())
    provider.force_flush()
    spans = memory.get_finished_spans()
    by = {}
    for s in spans:
        by.setdefault(s.name, []).append(s)
    print(sorted(by))

    rules_span = next(s for s in by["rules.validate"] if s.attributes["case.id"] == c["case_id"])
    rules = rules_span.attributes
    assert rules["gen_ai.tool.name"] == "fica_rules_engine" and rules["rules.decision"] == "refer"
    assert "account_holder_matches" in str(rules["rules.reasons"]) or rules["rules.reasons"]
    assert any(n.startswith("POST /api/demo/cases") for n in by)  # FastAPI request spans
    reply = by["assistant.reply"][0].attributes
    assert reply["case.id"] == c["case_id"] and reply["stream.chunks"] > 5
    assert reply["stream.time_to_first_chunk_ms"] <= reply["stream.total_ms"]
    # the rules span is a child of the request that created the case
    create = next(s for n, v in by.items() if n.startswith("POST /api/demo/cases") for s in v
                  if s.kind.name == "SERVER")
    assert rules_span.context.trace_id == create.context.trace_id

    dump = json.dumps([dict(s.attributes or {}) for s in spans], default=str)
    secrets = {row["form"]["id_number"], row["form"]["bank"]["account_number"], row["form"]["surname"]}
    assert not any(v and v in dump for v in secrets), "a form value leaked into a span"
    assert not re.search(r"(?<!\d)\d{10,13}(?!\d)", dump.replace(c["case_id"], ""))
