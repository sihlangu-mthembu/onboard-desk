"""Portal API tests (demo mode: no cloud). Needs the Go validator built at portal/api/bin/validator:
    (cd validator && go build -o ../portal/api/bin/validator .) && python -m pytest portal/tests -q
"""
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.update(PORTAL_MODE="demo", PORTAL_SECRET="test-secret",
                  SAMPLES=f"{ROOT}/tests/fixtures/extractions_r12102336.json", EXPLAIN=f"{ROOT}/agent/explain.json",
                  VALIDATOR_BIN=f"{ROOT}/portal/api/bin/validator")
sys.path.insert(0, f"{ROOT}/portal/api")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import app as portal  # noqa: E402

FIX = {r["case_id"].split("-", 1)[1]: r for r in json.load(open(os.environ["SAMPLES"]))["rows"]}
client = TestClient(portal.app)


@pytest.fixture(autouse=True)
def reset_limits():
    portal._hits.clear()


def sample_with(defect):
    return next(k for k, r in sorted(FIX.items()) if r["defect"] == defect and not r["injection"])


def new_case(sample):
    r = client.post("/api/demo/cases", json={"sample": sample})
    assert r.status_code == 200, r.text
    return r.json()


def wait_decided(case_id, token):
    for _ in range(20):
        r = client.get(f"/api/cases/{case_id}", headers={"Authorization": f"Bearer {token}"})
        if r.json()["decision"]:
            return r.json()
        time.sleep(0.5)
    raise AssertionError("no decision")


def test_health_and_samples():
    assert client.get("/healthz").json() == {"ok": True, "mode": "demo"}
    s = client.get("/api/samples").json()["samples"]
    assert len(s) == 60 and any(x["label"] == "clean pack" for x in s)


def test_case_needs_its_own_token():
    a, b = new_case(sample_with(None)), new_case(sample_with("dob_mismatch"))
    assert client.get(f"/api/cases/{a['case_id']}").status_code == 401  # no token
    assert client.get(f"/api/cases/{a['case_id']}", headers={"Authorization": "Bearer junk"}).status_code == 401
    # b's token cannot read a's case
    assert client.get(f"/api/cases/{a['case_id']}", headers={"Authorization": f"Bearer {b['token']}"}).status_code == 401
    forged = b["token"].split(".")[0] + ".AAAA"
    assert client.get(f"/api/cases/{b['case_id']}", headers={"Authorization": f"Bearer {forged}"}).status_code == 401


def test_decisions_come_from_the_go_validator():
    clean, stale = new_case(sample_with(None)), new_case(sample_with("stale_proof_of_address"))
    assert wait_decided(clean["case_id"], clean["token"])["decision"] == "approve"
    d = wait_decided(stale["case_id"], stale["token"])
    assert d["decision"] == "refer" and d["status"] == "WAITING_FOR_REVIEW"
    assert any(t["check"] == "proof_of_address_recent" and "three months" in t["text"] for t in d["to_do"])


def test_injected_pack_is_not_approved():
    sid = next(k for k, r in sorted(FIX.items()) if r["injection"] and r["defect"])
    c = new_case(sid)
    assert wait_decided(c["case_id"], c["token"])["decision"] == "refer"


def test_chat_streams_server_sent_events():
    c = new_case(sample_with("account_holder_mismatch"))
    wait_decided(c["case_id"], c["token"])
    with client.stream("POST", f"/api/cases/{c['case_id']}/chat", headers={"Authorization": f"Bearer {c['token']}"},
                       json={"message": "Why is my application on hold?"}) as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        events = [line[6:] for line in r.iter_lines() if line.startswith("data: ")]
    assert events[-1] == "[DONE]"
    text = "".join(json.loads(e)["delta"] for e in events[:-1])
    assert "account holder" in text.lower()


def test_rate_limits():
    sid = sample_with(None)
    codes = [client.post("/api/demo/cases", json={"sample": sid}).status_code for _ in range(12)]
    assert codes[:10] == [200] * 10 and codes[10] == 429


FORM = {"first_names": "Test", "surname": "Person", "id_number": "8001015009087", "date_of_birth": "1980-01-01", "gender": "M",
        "line1": "1 Main Road", "city": "Cape Town", "postal_code": "7700", "bank": "Umoya Bank", "branch_code": "470100",
        "account_number": "1234567890"}
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 100


def test_upload_checks_file_type_size_and_fields():
    bad = client.post("/api/cases", data=FORM, files={"id_document": ("id.png", b"MZ\x90\x00 not an image"),
                                                       "proof_of_address": ("poa.png", PNG)})
    assert bad.status_code == 415  # judged by the file's signature, not its name
    big = client.post("/api/cases", data=FORM, files={"id_document": ("id.png", PNG + b"0" * (5 * 1024 * 1024)),
                                                       "proof_of_address": ("poa.png", PNG)})
    assert big.status_code == 413
    wrong_id = client.post("/api/cases", data={**FORM, "id_number": "12345"}, files={"id_document": ("id.png", PNG),
                                                                                    "proof_of_address": ("p.png", PNG)})
    assert wrong_id.status_code == 422
    ok_but_demo = client.post("/api/cases", data=FORM, files={"id_document": ("id.png", PNG), "proof_of_address": ("p.png", PNG)})
    assert ok_but_demo.status_code == 503  # reading real documents needs the live service
