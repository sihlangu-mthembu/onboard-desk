"""The assistant's real Strands loop, run with a scripted model, must produce OpenTelemetry spans for the agent, each
model call (with token counts) and the tool call, and those spans must carry no ID or account numbers.

Run: python tests/test_agent_tracing.py
With OTEL_EXPORTER_OTLP_TRACES_ENDPOINT (and headers) set, the same spans are also sent to that backend (CI: Langfuse).
"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [f"{ROOT}/agent", f"{ROOT}/tests"]
os.environ.setdefault("AWS_REGION", "eu-north-1")

from opentelemetry import trace  # noqa: E402
from opentelemetry.sdk.resources import Resource  # noqa: E402
from opentelemetry.sdk.trace import TracerProvider  # noqa: E402
from opentelemetry.sdk.trace.export import SimpleSpanProcessor  # noqa: E402
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter  # noqa: E402

memory = InMemorySpanExporter()
provider = TracerProvider(resource=Resource.create({"service.name": "onboard-desk-assistant"}))
provider.add_span_processor(SimpleSpanProcessor(memory))
remote = os.environ.get("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")
if remote:
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    provider.add_span_processor(SimpleSpanProcessor(OTLPSpanExporter()))
trace.set_tracer_provider(provider)

import case_lookup  # noqa: E402
import handler  # noqa: E402
from scripted_model import ScriptedModel  # noqa: E402

# the tool reads one case; here from a fixed record instead of DynamoDB
case_lookup.handler = lambda event, ctx: {"found": True, "text": "Status: with our onboarding team for review.\n"
                                          "- The account holder on your bank letter does not match your name."}

model = ScriptedModel([{"tool": "get_my_application", "input": {}},
                       {"text": "Your application is with our onboarding team: the account holder on your bank letter "
                                "does not match your name. Please send a letter in your own name."}])
out = handler.answer("case-ci-001", "s1", "Why is my application on hold?", model=model)
provider.force_flush()
spans = memory.get_finished_spans()

names = [s.name for s in spans]
attrs = {k: v for s in spans for k, v in (s.attributes or {}).items()}
model_spans = [s for s in spans if s.attributes.get("gen_ai.operation.name") == "chat"]
tool_spans = [s for s in spans if s.attributes.get("gen_ai.tool.name") == "get_my_application"]
agent_spans = [s for s in spans if s.attributes.get("gen_ai.operation.name") == "invoke_agent"]
everything = json.dumps([dict(s.attributes or {}) for s in spans], default=str)

print("spans:", names)
print("reply:", out["reply"])
print("usage:", out["usage"])
checks = {
    "one agent span": len(agent_spans) == 1,
    "a span per model call (2)": len(model_spans) == 2,
    "the tool call has its own span": len(tool_spans) == 1,
    "model spans carry input and output tokens": all(s.attributes.get("gen_ai.usage.input_tokens") == 812 and
                                                     s.attributes.get("gen_ai.usage.output_tokens") == 41 for s in model_spans),
    "agent span carries total tokens": agent_spans and agent_spans[0].attributes.get("gen_ai.usage.total_tokens") == 2 * (812 + 41),
    "session id recorded for grouping": attrs.get("session.id") == "case-ci-001:s1",
    "usage returned to the caller": out["usage"].get("inputTokens") == 2 * 812,
    "no 13-digit ID or 10-digit account number in any span": not re.search(r"(?<!\d)\d{10,13}(?!\d)", everything),
    "tool call went to the direct lookup": out["tool_source"] == ["direct"] and out["tool_calls"] == ["get_my_application"],
}
for k, v in checks.items():
    print(("PASS " if v else "FAIL ") + k)
if remote:
    print("also exported to", remote)
sys.exit(0 if all(checks.values()) else 1)
