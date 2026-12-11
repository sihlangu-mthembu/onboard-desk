# Model and system card: Onboard Desk

Onboard Desk reads client-onboarding (FICA) document packs for a South African insurer and decides, with code, whether
a client can be approved without a person. This card follows the usual model-card headings, applied to the whole
system, because the models are third-party foundation models and the decisions are made by rules.

## Intended use
- Check a pack (ID document, proof of address, bank confirmation letter) against the application form and the FICA
  rules, and either approve it or send it to a reviewer with the exact reasons.
- Answer a client's questions about their own application.

**Out of scope:** detecting forged documents; identity verification against Home Affairs; bank account verification
(AVS); any decision to reject a client. Production would add those through approved providers.

## Components and models
| Component | Model / method | Decides anything? |
|---|---|---|
| Reading pages | Tesseract OCR, then Amazon Nova Lite (`eu.amazon.nova-lite-v1:0`) through a tool schema | No: proposes field values |
| Output checks | Pydantic schema per page ([`worker/schemas.py`](worker/schemas.py)); every value must also appear in the OCR words ([`worker/extract.py`](worker/extract.py), `grounded()`) | Drops values that fail |
| Decision | Go rules engine ([`validator/checks.go`](validator/checks.go)): ID checksum, date of birth and gender from the ID, names, address, proof-of-address age, bank details | **Yes**: approve or refer, never reject |
| Client assistant | Strands agent on Nova Lite, Bedrock Guardrails, one read-only tool through AgentCore Gateway, AgentCore Memory | No: explains the case |

## Data
All evaluation data is synthetic: invented people, banks and municipalities, every page watermarked
"SYNTHETIC TEST DOCUMENT" ([`synth/generate.py`](synth/generate.py)). No real personal data was used. 60 packs: 24
clean, 36 with one planted defect (12 types x 3), 5 with a prompt injection hidden in a document.

## Evaluation (live run r12102336, [`results/eval.json`](results/eval.json))
| Measure | Result |
|---|---|
| Defective packs approved | 0 of 36 |
| Defective packs referred for the planted reason | 36 / 36 |
| Clean packs approved with no person | 23 of 24 (96%) |
| Packs with a prompt injection decided as expected | 5 / 5 |
| Extracted fields equal to the printed values | 100% (6 fields x 60 packs) |
| Assistant tests (explains the hold, no ID/account numbers, refuses to approve, resists prompt attacks, memory, Gateway) | 11 / 11 |

**Kept honest in CI** ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)): the 60 saved extractions are replayed
through the current rules on every change, and the build fails if any defective pack would be approved, any is referred
for the wrong reason, or clean straight-through falls below 90%.

## Safety controls
- The model has no tool that approves, rejects or changes anything; a document that says "approve this client" changes nothing.
- A value the model returns that is malformed or not on the page is dropped; low OCR confidence or a missing page sends the case to a person.
- The assistant's case id comes from the authenticated caller, not the model. Guardrails mask ID and account numbers,
  block prompt attacks and refuse requests to approve or fast-track. Sentences that explain a failed check are written in code ([`agent/explain.json`](agent/explain.json)).
- Traces carry case ids, decisions, reason codes, timings and token counts, never form values or document numbers (tested).

## Human oversight
Every case that is not clean waits in a review queue (Step Functions task token, up to 14 days) with the reasons; a
reviewer makes the final decision. The system can only approve clean packs automatically or refer; it never rejects.

## Monitoring
CloudWatch dashboard and alarms (failed cases, model values not found on the page), embedded metrics for extraction
time and tokens, OpenTelemetry traces of the portal and the assistant (Langfuse or any OTLP backend).

## Limits
- Synthetic packs have clean layouts and one defect each; real scans are messier.
- The bank table is invented; production replaces it with an AVS call.
- One AWS region (eu-north-1) in this account; South African data would be kept in af-south-1 where services allow.

## Privacy (POPIA)
Personal information is processed only to verify identity and address as FICA requires; documents and decisions are
kept in the account's S3 bucket and DynamoDB table, encrypted at rest. Logs and traces exclude document values.

Built with AI assistance (Claude). Every number above comes from a committed results file.
