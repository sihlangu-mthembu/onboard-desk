"""The generator and the rules must agree: feed the Go validator the values actually printed on each synthetic page
(a perfect reader) and every case must get its expected decision, for the planted reason. Needs Go.
Run: python tests/test_rules_on_synthetic.py
"""
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
out = tempfile.mkdtemp()
subprocess.run([sys.executable, f"{ROOT}/synth/generate.py", out, "60", "7", "2026-12-10"], check=True, capture_output=True)
binary = os.path.join(out, "validator")
subprocess.run(["go", "build", "-o", binary, "."], cwd=f"{ROOT}/validator", check=True)
wrong = []
for t in json.load(open(f"{out}/truth_all.json")):
    d = t["documents"]
    form = json.load(open(f"{out}/{t['case_id']}/form.json"))
    poa = d["proof_of_address"]
    case = {"case_id": t["case_id"], "today": "2026-12-10", "form": form, "documents": {
        "id_document": {"present": True, **{k: d["id_document"][k] for k in ("first_names", "surname", "id_number", "date_of_birth")},
                        "min_confidence": 95 if d["id_document"]["readable"] else 0},
        "proof_of_address": {"present": True, "name": poa["name"], "issue_date": poa["issue_date"], "min_confidence": 95,
                             "address": {k: poa[k] for k in ("line1", "suburb", "city", "postal_code")}},
        "bank_letter": {"present": d["bank_letter"]["present"], "min_confidence": 95,
                        **{k: d["bank_letter"][k] for k in ("account_holder", "bank", "branch_code", "account_number")}}}}
    r = json.loads(subprocess.run([binary], input=json.dumps(case), capture_output=True, text=True, check=True).stdout)
    ok = r["decision"] == t["expected_decision"] and (t["expected_failed_check"] is None or t["expected_failed_check"] in r["reasons"])
    if not ok:
        wrong.append((t["case_id"], t["defect"], r["decision"], r["reasons"]))
print(f"{60 - len(wrong)}/60 decided as expected")
for w in wrong:
    print("  ", w)
sys.exit(1 if wrong else 0)
