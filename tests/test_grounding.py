"""The grounding check on real Tesseract output from synthetic pages: true values are found, altered ones are not.
Needs tesseract. Run: python tests/test_grounding.py
"""
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, f"{ROOT}/worker")
from PIL import Image  # noqa: E402

import extract  # noqa: E402

out = tempfile.mkdtemp()
subprocess.run([sys.executable, f"{ROOT}/synth/generate.py", out, "6", "11", "2026-12-10"], check=True, capture_output=True)
fails = 0
for t in json.load(open(f"{out}/truth_all.json")):
    b = t["documents"]["bank_letter"]
    if not b["present"]:
        continue
    words = extract.ocr(Image.open(f"{out}/{t['case_id']}/bank_letter.png"))
    acct = b["account_number"]
    wrong = acct[:-1] + str((int(acct[-1]) + 1) % 10)
    checks = [(extract.grounded("account_number", acct, words)[0], True),
              (extract.grounded("account_number", wrong, words)[0], False),
              (extract.grounded("account_holder", b["account_holder"], words)[0], True),
              (extract.grounded("account_holder", "Nomvula Tshabalala", words)[0], False),
              (extract.grounded("account_number", f"{acct[:4]} {acct[4:7]} {acct[7:]}", words)[0], True),
              (extract.grounded("account_holder", b["account_holder"][:-1], words)[0], False)]  # clipped name
    for got, want in checks:
        fails += got != want
print("grounding:", "ok" if not fails else f"{fails} wrong")
sys.exit(1 if fails else 0)
