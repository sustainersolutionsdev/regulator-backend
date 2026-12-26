"""
v0.16.0 (T068, DL-15 (7); brief G1-G4): Generic regulations through the API.
Needs the local server, like the other server tests. Titles use
"T068 Generic Regulation " (registered in tests/cleanup_test_data.py).
"""
import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from dotenv import load_dotenv
load_dotenv()

import time
import uuid

import httpx

from core.get_test_token import get_id_token
from core.tenancy import db

BASE_URL = "http://127.0.0.1:8000"
TIMEOUT = 30.0
TEST_PASSWORD = os.environ["TEST_ACCOUNTS_PASSWORD"].strip()
ADMIN = ("admin@testtenant.com", TEST_PASSWORD)
SME = ("sme@testtenant.com", TEST_PASSWORD)
USER = ("user@testtenant.com", TEST_PASSWORD)  # BU1 only
OTHER_COMPANY = ("admin@tenantb.com", TEST_PASSWORD)
TENANT = "test-tenant-001"


def call(method, path, who, **kw):
    headers = {"Authorization": f"Bearer {get_id_token(*who)}"}
    return httpx.request(method, f"{BASE_URL}{path}", headers=headers, timeout=TIMEOUT, **kw)


def create(units=(), on_dashboard=False):
    resp = call("POST", "/regulations", ADMIN, json={
        "title": f"T068 Generic Regulation {uuid.uuid4().hex[:8]}", "due_date": "2027-06-30", "domain": "Batteries",
        "business_unit_ids": list(units), "add_to_roadmap_dashboard": on_dashboard})
    assert resp.status_code == 200, resp.text
    return resp.json()


def set_status(reg_id, code, who, **body):
    return call("PATCH", f"/regulations/{reg_id}/bu-status/{code}", who, json=body)


def edit_units(reg_id, units, who=SME):
    return call("PATCH", f"/regulations/{reg_id}", who, json={"business_unit_ids": units})


def activity(reg_id, code):
    resp = call("GET", f"/regulations/{reg_id}/activity", USER, params={"bu_code": code})
    assert resp.status_code == 200, resp.text
    return resp.json()


def stored(reg_id):
    return db.collection("tenants").document(TENANT).collection("regulations").document(reg_id).get().to_dict()


def test_add_with_no_unit_is_generic_and_any_user_updates_it():
    reg = create()
    assert reg["businessUnitIds"] == []
    resp = set_status(reg["id"], "GENERIC", USER, status="pending", note="Checking company-wide")
    assert resp.status_code == 200, resp.text
    assert resp.json()["buStatuses"]["GENERIC"]["status"] == "pending"
    assert set_status(reg["id"], "GENERIC", SME, status="compliant").status_code == 200
    assert [e["status"] for e in activity(reg["id"], "GENERIC")] == ["compliant", "pending"]


def test_generic_status_is_refused_on_a_regulation_with_units():
    reg = create(["BU2"])
    for who in (USER, ADMIN):
        resp = set_status(reg["id"], "GENERIC", who, status="pending")
        assert resp.status_code == 400 and "has Business Units" in resp.json()["detail"]
    assert set_status(reg["id"], "BU2", USER, status="pending").status_code == 403  # unchanged
    assert "GENERIC" not in stored(reg["id"]).get("buStatuses", {})


def test_unit_status_is_refused_on_a_generic_regulation():
    reg = create()
    assert set_status(reg["id"], "BU1", USER, status="pending").status_code == 400


def test_another_company_cannot_reach_a_generic_regulation():
    assert set_status(create()["id"], "GENERIC", OTHER_COMPANY, status="pending").status_code == 404


def test_user_adds_a_document_to_a_generic_regulation():
    reg = create()
    resp = call("POST", f"/regulations/{reg['id']}/documents", USER, data={"bu_code": "GENERIC"},
                files={"file": ("test.txt", b"hello", "text/plain")})
    assert resp.status_code == 200, resp.text
    saved = set_status(reg["id"], "GENERIC", USER, document_keys=[resp.json()["key"]])
    assert saved.status_code == 200, saved.text


def test_generic_is_not_a_unit_code():
    resp = call("POST", "/business-units", ADMIN, params={"bu_code": "generic", "label": "x"})
    assert resp.status_code == 409 and "reserved" in resp.json()["detail"]
    reg = create()
    assert edit_units(reg["id"], ["GENERIC"]).status_code == 400
    assert edit_units(reg["id"], None).status_code == 400


def test_ticking_units_moves_the_generic_status_to_the_history():
    reg = create()
    set_status(reg["id"], "GENERIC", USER, status="action_needed", note="No owner yet")
    resp = edit_units(reg["id"], ["BU1", "BU2"])
    assert resp.status_code == 200, resp.text
    assert resp.json()["businessUnitIds"] == ["BU1", "BU2"] and resp.json()["buStatuses"] == {}
    assert stored(reg["id"])["buStatuses"] == {}
    history = activity(reg["id"], "BU1")
    assert [(e["earlier"], e["buCode"], e["previousStatus"], e["status"]) for e in history] == [
        (True, "GENERIC", "action_needed", None), (True, "GENERIC", None, "action_needed")]
    assert history[0]["event"] == "generic_to_units" and history[1]["note"] == "No owner yet"


def test_removing_all_units_starts_generic_as_not_set_and_nothing_comes_back():
    reg = create(["BU1", "BU2"])
    set_status(reg["id"], "BU1", USER, status="compliant", note="Done")
    set_status(reg["id"], "BU2", SME, status="pending")
    assert edit_units(reg["id"], []).status_code == 200
    assert stored(reg["id"])["buStatuses"] == {}
    history = activity(reg["id"], "GENERIC")
    assert {e["buCode"] for e in history} == {"BU1", "BU2"} and all(e["earlier"] for e in history)
    assert len(history) == 4
    assert edit_units(reg["id"], ["BU1"]).status_code == 200
    assert stored(reg["id"])["buStatuses"] == {}


def test_the_switch_is_in_the_audit_log_with_the_old_statuses():
    reg = create()
    set_status(reg["id"], "GENERIC", USER, status="pending")
    edit_units(reg["id"], ["BU1"])
    path = f"tenants/{TENANT}/regulations/{reg['id']}"
    docs = db.collection("tenants").document(TENANT).collection("auditLog").where("targetPath", "==", path).stream()
    entry = next(d.to_dict() for d in docs if d.to_dict()["action"] == "update_regulation")
    assert entry["before"]["buStatuses"]["GENERIC"]["status"] == "pending"
    assert entry["after"]["statusesCleared"] == {"event": "generic_to_units", "codes": ["GENERIC"]}


def test_changing_units_without_a_switch_keeps_statuses():
    reg = create(["BU1"])
    set_status(reg["id"], "BU1", USER, status="compliant")
    assert edit_units(reg["id"], ["BU1", "BU2"]).status_code == 200
    assert stored(reg["id"])["buStatuses"]["BU1"]["status"] == "compliant"


def test_emails_reach_every_user_but_not_the_changer():
    reg = create(on_dashboard=True)
    set_status(reg["id"], "GENERIC", USER, status="pending")
    log = db.collection("tenants").document(TENANT).collection("alertsLog").where("regulationId", "==", reg["id"])
    entries = {}
    for _ in range(40):
        entries = {d.to_dict()["type"]: d.to_dict() for d in log.stream()}
        if len(entries) == 2:
            break
        time.sleep(0.25)
    people = {p["email"]: p["id"] for p in call("GET", "/users", ADMIN).json()}
    user, admin = people["user@testtenant.com"], people["admin@testtenant.com"]
    assert {user, admin} <= set(entries["regulation_added"]["recipientUids"])
    changed = entries["bu_status_changed"]
    assert changed["buCode"] == "GENERIC" and admin in changed["recipientUids"] and user not in changed["recipientUids"]
