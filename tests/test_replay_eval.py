"""Evaluation gate without AWS: replay saved model outputs through the CURRENT rules on every push.

The deployed run r12102336 saved what OCR + Nova extracted from 60 synthetic packs (after the grounding check),
stored with each pack's application form. This test runs today's Go validator on each saved extraction, and fails the build if a change to the rules would:
  - approve any defective pack (the release blocker),
  - refer a defective pack for the wrong reason,
  - push straight-through processing of clean packs below 90%.
A change to prompts or models still needs the live evaluation (eval/run_eval.py); this gate covers the code path.
Run: python tests/test_replay_eval.py
"""
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = json.load(open(f"{ROOT}/tests/fixtures/extractions_r12102336.json"))
MIN_STRAIGHT_THROUGH = 0.90

out = tempfile.mkdtemp()
binary = os.path.join(out, "validator")
subprocess.run(["go", "build", "-o", binary, "."], cwd=f"{ROOT}/validator", check=True)

bad_approved, wrong_reason, clean, clean_ok, changed = [], [], 0, 0, []
for r in FIX["rows"]:
    local = r["case_id"].split("-", 1)[1]  # "r12102336-case-007" -> "case-007"
    case = {"case_id": r["case_id"], "today": FIX["today"], "form": r["form"], "documents": r["extracted"]}
    res = json.loads(subprocess.run([binary], input=json.dumps(case), capture_output=True, text=True, check=True).stdout)
    if res["decision"] != r["decision"]:
        changed.append((local, r["decision"], res["decision"]))
    if r["expected"] == "refer":
        if res["decision"] == "approve":
            bad_approved.append((local, r["defect"]))
        elif r["expected_check"] not in res["reasons"]:
            wrong_reason.append((local, r["defect"], res["reasons"]))
    else:
        clean += 1
        clean_ok += res["decision"] == "approve"

stp = clean_ok / clean if clean else 0
print(f"replayed {len(FIX['rows'])} saved extractions from run {FIX['run']}")
print(f"defective approved: {len(bad_approved)}  wrong reason: {len(wrong_reason)}  straight-through on clean: {stp:.0%}")
print(f"decisions that differ from the deployed run: {len(changed)}")
for c in changed:
    print("   ", c)
fail = bad_approved or wrong_reason or stp < MIN_STRAIGHT_THROUGH
for x in bad_approved:
    print("BLOCKER: defective pack approved", x)
for x in wrong_reason:
    print("referred for the wrong reason", x)
sys.exit(1 if fail else 0)
