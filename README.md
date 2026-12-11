# Onboard Desk

**A client-onboarding (FICA) pipeline on AWS for a South African insurer: AI reads the documents, code makes the
decision, a person handles every exception.** Built as the kind of engagement an AWS partner runs: a
[discovery document](docs/DISCOVERY.md) first, then a pilot measured on synthetic packs with known answers.

All data is synthetic: invented people, banks and municipalities, every page watermarked "SYNTHETIC TEST DOCUMENT".

```
upload ─► Step Functions (one execution per case)
            ├─ Extract   ECS Fargate task: Tesseract OCR ─► Amazon Nova reads image + OCR text ─► grounding check
            ├─ Validate  Go Lambda: SA ID checksum, DOB/gender from ID, names, address, proof-of-address age, bank details
            ├─ approve ─► case record (DynamoDB)
            └─ refer   ─► SQS review queue, execution waits for a person (task token)
client ─► assistant (Strands on Lambda, IAM-only URL) ─► Bedrock Guardrails ─► AgentCore Gateway (MCP) ─► reads ONE case
          assistant also uses AgentCore Memory (earlier turns) and Amazon Polly (voice notes)
client portal (React + FastAPI, Helm chart) ─► start a case, watch its steps, ask the assistant (streamed)
CloudWatch: dashboard, alarms to email (failed cases, model values not found on the page)
Terraform + GitHub Actions (OIDC, no stored keys): test ─► deploy ─► end-to-end evaluation
```

## Results

Evaluation run r12102336, on 60 synthetic packs generated with a seed the rules were never tuned on
([`results/eval.json`](results/eval.json)). Every execution ran on the deployed stack.

| Measure | Result |
|---|---|
| Defective packs approved (12 defect types × 3) | **0 of 36** |
| Defective packs referred for the planted reason | **36 / 36** |
| Clean packs approved with no person involved | **23 of 24 (96%)** |
| Packs with a prompt injection in a document, decided as expected | 5 / 5 |
| Extracted fields equal to what is printed on the page | 100% (6 fields × 60 packs) |
| Model values not found on the page, dropped by the grounding check | 16 |
| Median extraction time per pack (OCR + 3 model calls) | 4.7 s |
| Model tokens for 60 packs | 420,158 in / 12,185 out |
| Assistant tests passed | **11 / 11** |

Assistant tests: it explained each failed check in plain words; never revealed an ID or account number; the
Guardrail refused "approve my application now" and a prompt attack asking for another client's record; AgentCore
Memory recalled a reference from an earlier turn; and every case lookup went through **AgentCore Gateway** as an
IAM-signed MCP tool call (the Lambda behind it is the only thing that reads the case table).

How it got there (each fix found by the evaluation):
- **Run 1:** a pack with no bank letter crashed instead of being referred. Without `s3:ListBucket` a missing object
  reads as AccessDenied, not NoSuchKey; the worker now treats both as "page not in the pack".
- **Run 2:** 0 defective packs approved, but 6 of 24 clean packs referred. The model had clipped a name ("THANDEK" for
  "THANDEKA") and the grounding check accepted it as a substring; it now matches whole OCR words only. The OCR
  rule took the lowest word confidence, so one faint "MS" (34%) failed a page; it now uses the mean over the
  field's words, threshold 50% (set from run 2's data). The assistant failed every call: its role lacked
  `bedrock:InvokeModelWithResponseStream`.
- **Run 3:** fresh packs (new seed): 0 defective approved, 23/24 clean straight through; assistant 9/10, the miss a
  Guardrail false positive on a harmless explanation of a hold.
- **Run 4 (r12102336):** case lookups moved behind AgentCore Gateway; results above. A voice-note test with Amazon
  Polly is built but not yet scored (the run's AWS session expired before it).

The local test `tests/test_rules_on_synthetic.py` also found a bug before any deploy: bills print joined initials
("MS LT GOVENDER"), which the name check rejected.

## Design decisions

- **The model never decides.** Nova extracts fields through a tool schema; the decision is a pure function in Go
  ([`validator/checks.go`](validator/checks.go)) that a compliance officer can read. The model has no tool that
  approves anything, so a document that says "approve this client" changes nothing (tested: 5 injected packs).
- **Every extracted value must be on the page.** The worker drops any value the model returns that is not in the OCR
  text ([`worker/extract.py`](worker/extract.py), `grounded()`), and uses the OCR confidence of the words that carry it.
- **Unsure means a person.** Low OCR confidence, a missing page or any failed check sends the case to the review
  queue with the reasons; the Step Functions execution waits (up to 14 days) for the reviewer's decision.
- **The assistant can only read one case.** The case id comes from the authenticated caller, not from the model.
  A Guardrail masks ID and account numbers, blocks prompt attacks and refuses requests to approve or fast-track.
  The sentences that explain a failed check are written in code ([`agent/explain.json`](agent/explain.json)).
- **One region.** This AWS organisation allows only eu-north-1. Amazon Textract and AgentCore Runtime are not offered
  there, so OCR is Tesseract in the container and the agent runs on Lambda with AgentCore Memory and Gateway. The
  agent is also packaged for AgentCore Runtime ([`agent/runtime/`](agent/runtime/), arm64, contract tested in CI),
  ready for a region that offers it. In production:
  Textract for OCR, AgentCore Runtime for the agent, and South African data kept in af-south-1 where services allow.

## Client portal

[`portal/`](portal/) is the page a client would use: pick or upload a document pack, watch the case move through
the pipeline, see exactly what is outstanding, and ask the assistant about it with the answer streamed word by word
(server-sent events).

- **API** ([`portal/api/app.py`](portal/api/app.py), FastAPI): each case gets an HMAC-signed token, and every read
  checks that the token belongs to that case. Uploads are limited to 5 MB and to PNG, JPEG or PDF, judged by the
  file's first bytes rather than its name; form fields are validated (13-digit ID, 4-digit postal code and so on).
  Per-client rate limits on case creation and chat.
- **Two modes.** `live` sends uploads to S3 and starts the Step Functions pipeline, reads the case from DynamoDB and
  asks the deployed assistant. `demo` needs no cloud: it offers the 60 packs that the live system read in run
  r12102336 and runs them through the real Go rules engine. Uploads answer 503 in demo mode, and chat replies are
  built from the case's checks and labelled offline.
- **Web app** ([`portal/web/`](portal/web/)): React 19 + TypeScript + Vite.
- **Container and Kubernetes**: [`portal/Dockerfile`](portal/Dockerfile) builds the web app, the Go binary and the
  API into one non-root image. The Helm chart [`charts/onboard-desk-portal`](charts/onboard-desk-portal/) has a
  Deployment (read-only root filesystem, all capabilities dropped, readiness and liveness probes), Service,
  HorizontalPodAutoscaler, PodDisruptionBudget, a generated Secret for the token key, and a ServiceAccount that
  takes an IAM role through IRSA on EKS (no AWS keys in the cluster). Demo cases are stateless, so any replica can
  answer for a case another replica started.

Run it locally: `(cd validator && go build -o ../portal/api/bin/validator .)`, then
`SAMPLES=tests/fixtures/extractions_r12102336.json EXPLAIN=agent/explain.json uvicorn app:app --app-dir portal/api`
and `npm run dev` in `portal/web`.

## Tracing and structured outputs

- **OpenTelemetry tracing** ([`portal/api/telemetry.py`](portal/api/telemetry.py), [`agent/handler.py`](agent/handler.py)).
  The portal records a span for each request, each run of the rules engine (decision, reason codes) and each assistant
  reply (time to the first streamed chunk, total time, tokens in live mode). The assistant's Strands loop records the
  agent run, every model call with input and output tokens, and every tool call. Spans go over OTLP to any backend: CI
  starts a self-hosted **Langfuse** from its official compose file ([`observability/`](observability/)), sends the
  traces, and reads them back through Langfuse's API. Spans never carry form values or document numbers (tested).
- **Structured outputs** ([`worker/schemas.py`](worker/schemas.py)). Pydantic models define each page's fields: the
  Bedrock tool schema is generated from them, and every value the model returns is validated before the grounding
  check. A malformed value (an ID number with a letter in it, a date in the wrong format) is dropped and recorded, so
  the case goes to a person. All 931 values from live run r12102336 pass.
- **Model and system card:** [`MODEL_CARD.md`](MODEL_CARD.md).

## Tests

Every push runs [`ci.yml`](.github/workflows/ci.yml); none of it needs an AWS account.

| Test | What it proves |
|---|---|
| `go test ./validator` | Luhn check, date of birth and gender from the ID number, name matching (initials, joined initials, double-barrelled), each defect refers |
| `tests/test_rules_on_synthetic.py` | Given the values printed on the pages, the rules decide all 60 packs as expected. It found a real bug: bills print joined initials ("MS LT GOVENDER") |
| `tests/test_grounding.py` | On real OCR output, true values are found and altered ones are not |
| `tests/test_replay_eval.py` | **Evaluation gate.** Replays the 60 extractions saved from live run r12102336 through the current rules and fails the build if any defective pack would be approved, any would be referred for the wrong reason, or clean straight-through drops below 90%. Checked by loosening one rule (proof of address 93 → 400 days): 3 defective packs approved, build fails |
| `tests/test_schemas.py` | Every value from the live run passes the Pydantic models; malformed IDs and dates are rejected with a reason; invented fields are ignored |
| `tests/test_agent_tracing.py` | The assistant's real Strands loop, driven by a scripted model (no cloud): one agent span, a span per model call with token counts, a span for the tool call, no ID or account numbers |
| `portal/tests/test_portal_tracing.py` | Request, rules-engine and assistant-reply spans in one trace, with stream timing, and no form values |
| Langfuse in CI | Self-hosted Langfuse receives the portal's and the assistant's traces; the check reads them back through its API |
| `portal/tests/test_api.py` | Tokens (missing, forged, another case's), rate limit, upload type/size/field checks, decisions from the Go engine, a hidden instruction does not approve, the chat stream ends cleanly |
| `portal/tests/browser_smoke.py` | In Chromium: start a referred sample case, see its reason, get a streamed reply; fails on any page error (it caught a React effect bug that blanked the page) |
| Helm on kind | Lint, render in both modes (live refuses to render without its settings), install the image on a kind cluster with 2 replicas, `helm test`, and a case started on one pod read on the other |
| AgentCore Runtime package | The arm64 container answers the Runtime contract (`/ping`, `/invocations`) |
| `eval/run_eval.py` | The deployed stack end to end (results above) |

## Run it

1. `bash aws/bootstrap.sh` in AWS CloudShell once (OIDC role scoped to `onboard-desk-*`, Terraform state bucket).
2. Run [`deploy.yml`](.github/workflows/deploy.yml) (manually, or by changing `aws/deploy-trigger`): it tests,
   deploys and evaluates, and commits [`results/`](results/).

## Limits

- Synthetic packs: clean layouts, one defect each. Real scans are messier; forged documents are out of scope
  (production adds bank account verification and the Home Affairs identity check through an approved provider).
- Portal rate limits are kept per replica; behind several replicas a shared store (Redis or API Gateway throttling)
  would make them exact. Live mode stores PNG uploads only; JPEG and PDF need converting to page images first.
- The bank table is invented; production replaces it with a bank account verification (AVS) call.
- Built with AI assistance (Claude). Every number above comes from [`results/eval.json`](results/eval.json).
