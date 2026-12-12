"""
v0.13.0 (task 5; F3; November feedback 20) - Saved Roadmap view: the Roadmap
reopens with the person's last filters, window and screen, on any computer.
GET/PUT /me/roadmap-view, scoped to the caller; same rules as the Dashboard
view, kept apart from it.
"""
import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from dotenv import load_dotenv
load_dotenv()

import uuid
import httpx
from core.get_test_token import get_id_token

BASE_URL = "http://127.0.0.1:8000"
TIMEOUT = 30.0

TEST_PASSWORD = os.environ["TEST_ACCOUNTS_PASSWORD"].strip()
TENANT_A_ADMIN = ("admin@testtenant.com", TEST_PASSWORD)
TENANT_A_USER = ("user@testtenant.com", TEST_PASSWORD)


def auth_header(email, password):
    return {"Authorization": f"Bearer {get_id_token(email, password)}"}


def put_view(view, headers, path="/me/roadmap-view"):
    return httpx.put(f"{BASE_URL}{path}", json={"view": view}, headers=headers, timeout=TIMEOUT)


def get_view(headers, path="/me/roadmap-view"):
    return httpx.get(f"{BASE_URL}{path}", headers=headers, timeout=TIMEOUT)


def test_roadmap_view_requires_token():
    assert httpx.get(f"{BASE_URL}/me/roadmap-view", timeout=TIMEOUT).status_code == 401
    assert httpx.put(f"{BASE_URL}/me/roadmap-view", json={"view": ""}, timeout=TIMEOUT).status_code == 401


def test_roadmap_view_round_trips():
    admin = auth_header(*TENANT_A_ADMIN)
    marker = uuid.uuid4().hex[:8]
    view = f"?screen=timeline&years=6&from=2025&domain=Batteries&q={marker}"
    assert put_view(view, admin).status_code == 200
    assert get_view(admin).json()["view"] == view.lstrip("?")


def test_each_person_has_their_own_roadmap_view():
    admin, user = auth_header(*TENANT_A_ADMIN), auth_header(*TENANT_A_USER)
    put_view("screen=calendar&month=2026-12", admin)
    put_view("screen=timeline&years=10", user)
    assert get_view(admin).json()["view"] == "screen=calendar&month=2026-12"
    assert get_view(user).json()["view"] == "screen=timeline&years=10"


def test_roadmap_and_dashboard_views_are_separate():
    admin = auth_header(*TENANT_A_ADMIN)
    put_view("view=bu", admin, "/me/dashboard-view")
    put_view("screen=timeline&years=2", admin)
    assert get_view(admin, "/me/dashboard-view").json()["view"] == "view=bu"
    assert get_view(admin).json()["view"] == "screen=timeline&years=2"


def test_too_long_or_multiline_roadmap_view_rejected():
    admin = auth_header(*TENANT_A_ADMIN)
    assert put_view("q=" + "x" * 2000, admin).status_code == 400
    assert put_view("screen=timeline\nq=x", admin).status_code == 400


def test_roadmap_view_keeps_the_sort_v014():
    """v0.14.0 (task 2): the Regulation sort (sort=az|za) is saved with the view, as sent."""
    headers = auth_header(*TENANT_A_ADMIN)
    view = "screen=timeline&years=6&sort=za&domain=Chemicals"
    assert put_view(view, headers).json()["view"] == view
    assert get_view(headers).json()["view"] == view
