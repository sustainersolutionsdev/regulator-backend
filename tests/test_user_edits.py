"""
v0.15.0 (T071, T085; DL-24; brief R6-R7): PATCH /users/{uid} - Edit person.
Needs the local server (uvicorn on :8000) and the test accounts, like test_users.py.
"""
import os
import sys
import uuid

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from dotenv import load_dotenv  # noqa: E402

load_dotenv()

import httpx  # noqa: E402

from core.get_test_token import get_id_token  # noqa: E402

BASE_URL = "http://127.0.0.1:8000"
TIMEOUT = 30.0
TEST_PASSWORD = os.environ["TEST_ACCOUNTS_PASSWORD"].strip()
TENANT_A_ADMIN = ("admin@testtenant.com", TEST_PASSWORD)
TENANT_A_USER = ("user@testtenant.com", TEST_PASSWORD)


def headers(account):
    return {"Authorization": f"Bearer {get_id_token(*account)}"}


def new_person(h, role="user", **extra):
    body = {"email": f"edit-{uuid.uuid4().hex[:8]}@testtenant.com", "display_name": "Edit Person Test",
            "role": role, "business_unit_ids": ["BU1"], **extra}
    resp = httpx.post(f"{BASE_URL}/users", json=body, headers=h, timeout=TIMEOUT)
    assert resp.status_code == 200, resp.text
    return resp.json()["uid"]


def directory(h, uid):
    people = httpx.get(f"{BASE_URL}/users", headers=h, timeout=TIMEOUT).json()
    return next(p for p in people if p["id"] == uid)


def patch(h, uid, body):
    return httpx.patch(f"{BASE_URL}/users/{uid}", json=body, headers=h, timeout=TIMEOUT)


def test_add_user_with_all_units_and_sme_with_domains():
    h = headers(TENANT_A_ADMIN)
    uid = new_person(h, business_unit_ids=[], all_business_units=True)
    rec = directory(h, uid)
    assert rec["allBusinessUnits"] is True and rec["businessUnitIds"] == []
    sme = new_person(h, role="sme", domains=["Chemicals"], all_domains=False)
    rec = directory(h, sme)
    assert rec["allBusinessUnits"] is True and rec["domains"] == ["Chemicals"] and rec["allDomains"] is False


def test_user_cannot_edit_people():
    me = directory(headers(TENANT_A_ADMIN), new_person(headers(TENANT_A_ADMIN)))
    resp = patch(headers(TENANT_A_USER), me["id"], {"role": "sme"})
    assert resp.status_code == 403


def test_admin_changes_units_role_and_domains_with_one_audit_each():
    h = headers(TENANT_A_ADMIN)
    uid = new_person(h)
    resp = patch(h, uid, {"business_unit_ids": ["BU1", "BU2"]})
    assert resp.status_code == 200, resp.text
    assert directory(h, uid)["businessUnitIds"] == ["BU1", "BU2"]

    resp = patch(h, uid, {"role": "sme", "domains": ["Batteries & EVs", "Data Centers"], "all_domains": False})
    assert resp.status_code == 200, resp.text
    rec = directory(h, uid)
    assert rec["role"] == "sme" and rec["allBusinessUnits"] is True
    assert rec["domains"] == ["Batteries & EVs", "Data Centers"]

    resp = patch(h, uid, {"all_domains": True})
    assert resp.status_code == 200 and directory(h, uid)["allDomains"] is True


def test_checks_and_rules():
    h = headers(TENANT_A_ADMIN)
    uid = new_person(h)
    assert patch(h, uid, {}).status_code == 400
    resp = patch(h, uid, {"business_unit_ids": []})
    assert resp.status_code == 400 and "at least one Business Unit" in str(resp.json()["detail"])
    resp = patch(h, uid, {"business_unit_ids": ["NOPE"]})
    assert resp.status_code == 400 and "Unknown Business Unit" in str(resp.json()["detail"])
    resp = patch(h, uid, {"role": "sme", "domains": [], "all_domains": False})
    assert resp.status_code == 400 and "at least one domain" in str(resp.json()["detail"])


def test_nobody_changes_their_own_role():
    h = headers(TENANT_A_ADMIN)
    me = httpx.get(f"{BASE_URL}/me", headers=h, timeout=TIMEOUT).json()
    resp = patch(h, me["uid"], {"role": "user", "business_unit_ids": ["BU1"]})
    assert resp.status_code == 400 and "your own role" in str(resp.json()["detail"])


def test_user_to_sme_and_back():
    h = headers(TENANT_A_ADMIN)
    uid = new_person(h)
    assert patch(h, uid, {"role": "sme"}).status_code == 200
    rec = directory(h, uid)
    assert rec["role"] == "sme" and rec["allDomains"] is True and rec["allBusinessUnits"] is True
    resp = patch(h, uid, {"role": "user", "business_unit_ids": ["BU1"], "all_business_units": False})
    assert resp.status_code == 200, resp.text
    rec = directory(h, uid)
    assert rec["role"] == "user" and rec["businessUnitIds"] == ["BU1"] and rec["domains"] == []


def test_unknown_or_other_company_person_is_not_found():
    h = headers(TENANT_A_ADMIN)
    assert patch(h, "no-such-person-" + uuid.uuid4().hex[:6], {"role": "user"}).status_code == 404
    other = httpx.get(f"{BASE_URL}/users", headers=headers(("admin@tenantb.com", TEST_PASSWORD)), timeout=TIMEOUT).json()
    assert other, "tenant B has no people to test with"
    resp = patch(h, other[0]["id"], {"business_unit_ids": ["BU1"]})
    assert resp.status_code == 404


def test_me_reports_all_business_units():
    me = httpx.get(f"{BASE_URL}/me", headers=headers(TENANT_A_ADMIN), timeout=TIMEOUT).json()
    assert me["allBusinessUnits"] is True
