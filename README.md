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
client ─► assistant (Strands on Lambda, IAM-only URL) ─► Bedrock Guardrails ─► reads ONE case ─► AgentCore Memory
CloudWatch: dashboard, alarms to email (failed cases, model values not found on the page)
Terraform + GitHub Actions (OIDC, no stored keys): test ─► deploy ─► end-to-end evaluation
```

## Results

RESULTS_TABLE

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
  there, so OCR is Tesseract in the container and the agent runs on Lambda with AgentCore Memory. In production:
  Textract for OCR, AgentCore Runtime for the agent, and South African data kept in af-south-1 where services allow.

## Tests

| Test | What it proves |
|---|---|
| `go test ./validator` | Luhn check, date of birth and gender from the ID number, name matching (initials, joined initials, double-barrelled), each defect refers |
| `tests/test_rules_on_synthetic.py` | Given the values printed on the pages, the rules decide all 60 packs as expected. It found a real bug: bills print joined initials ("MS LT GOVENDER") |
| `tests/test_grounding.py` | On real OCR output, true values are found and altered ones are not |
| `eval/run_eval.py` | The deployed stack end to end (results above) |

## Run it

1. `bash aws/bootstrap.sh` in AWS CloudShell once (OIDC role scoped to `onboard-desk-*`, Terraform state bucket).
2. Push to `main`: [`deploy.yml`](.github/workflows/deploy.yml) tests, deploys and evaluates, and commits
   [`results/`](results/).

## Limits

- Synthetic packs: clean layouts, one defect each. Real scans are messier; forged documents are out of scope
  (production adds bank account verification and the Home Affairs identity check through an approved provider).
- The bank table is invented; production replaces it with a bank account verification (AVS) call.
- Built with AI assistance (Claude). Every number above comes from [`results/eval.json`](results/eval.json).
