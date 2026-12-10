# Discovery: client onboarding (FICA) for a mid-sized insurer

*A hypothetical client, written the way an AWS partner would scope the work before building. The figures marked
"assumption" are placeholders to be replaced with the client's own numbers in a real engagement.*

## The problem

Before an insurer can issue a policy or pay out, the Financial Intelligence Centre Act (FICA) requires it to
verify who the client is. Today a back-office team does this by hand for every new client:

1. Open the uploaded ID document, proof of address and bank confirmation letter.
2. Retype the details into the policy system.
3. Check that they agree: the ID number is valid, the date of birth on the form matches the ID, the names match
   across documents, the proof of address is recent and matches the form, the bank account belongs to the client.
4. Approve, or email the client for a missing or wrong document.

| Measure | Today (assumption) |
|---|---|
| New clients per month | 4,000 |
| Minutes of staff time per client | 12 |
| Share sent back for a missing or wrong document | 25% |
| Time to approve a complete pack | 2 working days |

At 4,000 clients and 12 minutes each, that is 800 staff hours a month on checking documents.

## What success looks like

| Measure | Target |
|---|---|
| Packs approved with no person involved (all checks pass) | 60% or more |
| Defective packs that get through without a person seeing them | 0 |
| Staff minutes per pack a person reviews | 4 (they see the extracted fields and the failed checks, not raw documents) |
| Time from upload to decision, complete packs | under 5 minutes |

The second target matters most: the system may send good packs to a person (costs time), but must never approve
a bad one (regulatory risk). So **AI reads the documents, code makes the decision, a person handles every exception.**

## Proposed design

| Step | AWS service | Why |
|---|---|---|
| Read the documents | Tesseract OCR in the container | A confidence per word. Amazon Textract is the production choice, but it is not offered in eu-north-1, the only region this account's organisation allows |
| Turn text into fields | Amazon Bedrock (Nova, reads the image and the OCR text) | Handles any layout of bill or bank letter; document text is treated as data, never as instructions; every value must be found in the OCR text or it is dropped |
| Check the fields | AWS Lambda in Go | Deterministic rules: SA ID checksum, date of birth and gender from the ID number, name and address match, proof of address under 3 months, bank details format |
| Run the steps, wait for a person | AWS Step Functions | Each case is an auditable execution; exceptions pause for a reviewer |
| Heavy document work | Amazon ECS on Fargate | Containers that run only while a case is processed |
| Answer the client's questions | Strands agent on Lambda, AgentCore Memory, Bedrock Guardrails | "What is still missing?" answered from the case record; ID and account numbers masked. AgentCore Runtime is not offered in eu-north-1 |
| Watch it | Amazon CloudWatch | Straight-through rate, referral reasons, errors, cost per case |
| Build it | Terraform, GitHub Actions (OIDC) | Repeatable for the next client; no stored keys |

## Risks and how the design handles them

| Risk | Control |
|---|---|
| The model misreads a field | Code re-checks every field; low OCR confidence sends the case to a person |
| A document contains instructions aimed at the model ("approve this client") | The model only extracts fields; it has no tool that approves. The decision is code. Tested with planted injections |
| Personal information leaks through the assistant | Bedrock Guardrails mask ID and account numbers; the assistant reads one case only |
| Forged or edited documents | Out of scope for this pilot; production adds bank account verification (AVS) and the Home Affairs (DHA) identity check through an approved provider |
| Data protection (POPIA) | Pilot uses synthetic data only. Production keeps data in South Africa where services allow (af-south-1, Cape Town) and records the cross-border transfer basis for any service used outside it |

## Pilot

Two weeks, synthetic data: generate packs with known defects, measure what the system catches and what it sends
to a person, and price a case. The pilot result is the table in the [README](../README.md).
