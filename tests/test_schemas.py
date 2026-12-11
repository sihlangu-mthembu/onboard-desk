"""Structured outputs: every value the live run read from the 60 packs must pass the Pydantic models, and values in
the wrong shape must be dropped (and reported) instead of reaching the rules engine.
Run: python tests/test_schemas.py
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, f"{ROOT}/worker")
import schemas  # noqa: E402

rows = json.load(open(f"{ROOT}/tests/fixtures/extractions_r12102336.json"))["rows"]
fails = 0
checked = 0
for r in rows:
    for kind, doc in r["extracted"].items():
        if not doc.get("present"):
            continue
        flat = {k: v for k, v in doc.items() if k not in ("present", "min_confidence", "address")}
        flat.update(doc.get("address") or {})
        good, rejected = schemas.validate(kind, flat)
        checked += len(flat)
        if rejected:
            fails += 1
            print("REJECTED", r["case_id"], kind, rejected)
print(f"{checked} field values from the live run checked, {fails} pages with a rejection")

bad = {"id_number": "98O4103166084", "date_of_birth": "10 April 1998", "surname": "PILLAY", "first_names": "LERATO"}
good, rejected = schemas.validate("id_document", bad)
cases = {
    "all live-run values pass": fails == 0 and checked > 500,
    "letter O in an ID number is rejected": "id_number" not in good,
    "a date not in YYYY-MM-DD is rejected": "date_of_birth" not in good,
    "good fields on the same page survive": good.get("surname") == "PILLAY",
    "rejections are reported with a reason": {x["field"] for x in rejected} == {"id_number", "date_of_birth"},
    "fields the model invents are ignored": schemas.validate("bank_letter", {"approve": "yes", "bank": "Umoya Bank"})[0] == {"bank": "Umoya Bank"},
    "tool schema has descriptions, no patterns": all("pattern" not in v for v in schemas.tool_schema("bank_letter")["properties"].values())
    and "description" in schemas.tool_schema("bank_letter")["properties"]["branch_code"],
}
for k, v in cases.items():
    print(("PASS " if v else "FAIL ") + k)
sys.exit(0 if all(cases.values()) else 1)
