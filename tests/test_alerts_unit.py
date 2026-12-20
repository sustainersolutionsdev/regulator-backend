"""
T025 - email alert logic (core/alerts.py), without a server, Firestore or
Brevo: the database and the email API are replaced by small fakes, so these
tests never send an email or write a record.

Covers: who is emailed (DL-9 opt-out, removed users), the email content
(template v1.1, escaping, links), the Brevo calls (one per person, retry,
refusals, test domains), and the end-to-end alert with its Alerts Log entry,
including that a failure never raises.
"""
import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from datetime import datetime, timezone

import pytest
import requests

import core.alerts as alerts
from core.alerts import (
    alert_settings,
    deliver,
    format_due_date,
    render_alert,
    select_recipients,
    send_regulation_added_alert,
    visible_document_count,
)

WHEN = datetime(2026, 10, 20, 9, 5, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(alerts.time, "sleep", lambda s: None)


def cfg(mode="send", **over):
    base = {
        "mode": mode,
        "api_key": "test-key",
        "sender_email": "sender@example.com",
        "sender_name": "Regulator Alerts",
        "app_base_url": "http://localhost:5173",
        "blocked_domains": {"testtenant.com", "tenantb.com"},
    }
    base.update(over)
    return base


# --- Fakes -----------------------------------------------------------------------

class FakeResp:
    def __init__(self, status, body=None):
        self.status_code = status
        self._body = body if body is not None else {}

    def json(self):
        return self._body


class FakePost:
    """Records every call; answers from a queue (default 201)."""
    def __init__(self, answers=None):
        self.calls, self.answers = [], list(answers or [])

    def __call__(self, url, json=None, headers=None, timeout=None):
        self.calls.append({"url": url, "json": json, "headers": headers})
        answer = self.answers.pop(0) if self.answers else FakeResp(201, {"messageId": f"<m{len(self.calls)}>"})
        if isinstance(answer, Exception):
            raise answer
        return answer


class Snap:
    def __init__(self, doc_id, data):
        self.id, self._data = doc_id, data
        self.exists = data is not None

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class FakeDoc:
    def __init__(self, store, path):
        self.store, self.path = store, path
        self.id = path.rsplit("/", 1)[-1]

    def get(self):
        return Snap(self.id, self.store.get(self.path))

    def set(self, data, merge=False):
        self.store[self.path] = dict(data)

    def collection(self, name):
        return FakeCol(self.store, f"{self.path}/{name}")


class FakeCol:
    counter = 0

    def __init__(self, store, path):
        self.store, self.path = store, path

    def document(self, doc_id=None):
        if doc_id is None:
            FakeCol.counter += 1
            doc_id = f"auto{FakeCol.counter}"
        return FakeDoc(self.store, f"{self.path}/{doc_id}")

    def stream(self):
        prefix = self.path + "/"
        for path, data in list(self.store.items()):
            rest = path[len(prefix):] if path.startswith(prefix) else None
            if rest and "/" not in rest:
                yield Snap(rest, data)


class FakeDb:
    def __init__(self, store):
        self.store = store

    def collection(self, name):
        return FakeCol(self.store, name)


def tenant_store(reg_overrides=None, prefs=None):
    t = "tenants/t1"
    reg = {
        "title": "Regulation (EU) 2023/1542 on batteries - digital battery passport",
        "abbreviatedTitle": "EU Battery Passport",
        "dueDate": "2027-02-18",
        "domain": "Batteries",
        "country": "European Union",
        "region": "Europe",
        "businessUnitIds": ["BU1", "BU2"],
        "notes": "Applies to EV and industrial batteries over 2 kWh.",
        "documents": [],
        "addToRoadmapDashboard": True,
        "hidden": False,
    }
    reg.update(reg_overrides or {})
    store = {
        t: {"name": "Acme Devices"},
        f"{t}/businessUnits/BU1": {"code": "BU1", "label": "Default"},
        f"{t}/businessUnits/BU2": {"code": "BU2", "label": "Printers"},
        f"{t}/users/u-admin": {"email": "priya@acme.example", "displayName": "Priya Shah", "role": "sme"},
        f"{t}/users/u-user": {"email": "sam@acme.example", "displayName": "Sam Lee", "role": "user",
                              "businessUnitIds": ["BU1"]},
        f"{t}/users/u-gone": {"email": "gone@acme.example", "displayName": "Left", "role": "user", "hidden": True},
        f"{t}/users/u-test": {"email": "user@testtenant.com", "displayName": "Test", "role": "user",
                              "businessUnitIds": ["BU2"]},
        f"{t}/regulations/r1": reg,
        "tenants/t2/users/u-other": {"email": "other@tenantb.example", "displayName": "Other tenant", "role": "admin"},
    }
    for uid, value in (prefs or {}).items():
        store[f"{t}/userPreferences/{uid}"] = value
    return store


def alert_logs(store, tenant="t1"):
    prefix = f"tenants/{tenant}/alertsLog/"
    return [v for k, v in store.items() if k.startswith(prefix)]


# --- Settings ----------------------------------------------------------------------

def test_mode_defaults_to_log_and_rejects_unknown(monkeypatch):
    monkeypatch.delenv("ALERTS_MODE", raising=False)
    assert alert_settings()["mode"] == "log"
    monkeypatch.setenv("ALERTS_MODE", "SEND")
    assert alert_settings()["mode"] == "send"
    monkeypatch.setenv("ALERTS_MODE", "everyone")
    assert alert_settings()["mode"] == "log"


# --- Who is emailed ----------------------------------------------------------------

def test_recipients_skip_removed_opted_out_and_blank_emails():
    users = [
        {"id": "a", "email": "a@x.example", "displayName": "A"},
        {"id": "b", "email": "b@x.example"},
        {"id": "c", "email": "c@x.example", "hidden": True},
        {"id": "d", "email": ""},
        {"id": "e", "email": "A@X.example"},  # same address as a
    ]
    recipients, opted_out, no_email, removed = select_recipients(users, {"b": {"emailAlerts": False}})
    assert [r["uid"] for r in recipients] == ["a"]
    assert opted_out == ["b"] and no_email == ["d"] and removed == ["c"]


def test_alerts_are_on_when_no_preference_saved_or_turned_back_on():
    users = [{"id": "a", "email": "a@x.example"}, {"id": "b", "email": "b@x.example"}]
    recipients, opted_out, _, _ = select_recipients(users, {"b": {"emailAlerts": True, "dashboardView": "view=bu"}})
    assert [r["uid"] for r in recipients] == ["a", "b"] and opted_out == []


# --- Content ------------------------------------------------------------------------

def render(reg=None, **kw):
    base = {"id": "r1", "title": "Full Title", "abbreviatedTitle": "Short", "dueDate": "2027-02-18",
            "businessUnitIds": ["BU1"], "domain": "Batteries"}
    base.update(reg or {})
    return render_alert("added", base, tenant_name="Acme", bu_labels={"BU1": "Default"},
                        actor={"displayName": "Priya Shah", "role": "sme"},
                        app_base_url="http://localhost:5173", when=WHEN, **kw)


def test_subject_and_dates():
    msg = render()
    assert msg["subject"] == "[Regulator] New regulation: Short (due 18 Feb 2027)"
    assert format_due_date("2027-02-18") == "18 Feb 2027"
    assert format_due_date("not a date") == "not a date"
    assert "20 Oct 2026, 09:05 UTC" in msg["html"]


def test_subject_is_one_line_and_falls_back_to_title():
    msg = render({"abbreviatedTitle": "", "title": "Line one\r\nBcc: x@evil.example"})
    assert "\n" not in msg["subject"] and "\r" not in msg["subject"]
    assert msg["subject"].startswith("[Regulator] New regulation: Line one Bcc:")


def test_record_values_are_escaped():
    msg = render({"title": '<script>alert("x")</script>', "notes": "<b>bold</b>"})
    assert "<script>" not in msg["html"] and "&lt;script&gt;" in msg["html"]
    assert "<b>bold</b>" not in msg["html"]


def test_template_sections_links_and_not_set_status():
    msg = render({"businessUnitIds": ["BU1", "BU9"]})
    html = msg["html"]
    for text in ("New regulation added", "Details", "Status by Business Unit",
                 "Set by people on the Dashboard, never by AI.", "Default (BU1)", "BU9",
                 "Added by Priya Shah (SME)", "Turn off email alerts", "with email alerts on"):
        assert text in html, text
    assert html.count("Not set") == 2
    assert 'href="http://localhost:5173/dashboard?reg=r1"' in html
    assert 'href="http://localhost:5173/account/email-alerts"' in html
    assert "AI summary" not in html  # M4, not in Milestone 3 emails (DL-9)
    assert "View in Regulator: http://localhost:5173/dashboard?reg=r1" in msg["text"]
    assert "Turn off email alerts: http://localhost:5173/account/email-alerts" in msg["text"]


def test_set_status_and_explanation_are_shown():
    msg = render({"buStatuses": {"BU1": {"status": "action_needed", "note": "No owner yet"}}})
    assert "Action needed" in msg["html"] and "No owner yet" in msg["html"]
    assert "- Default (BU1): Action needed - No owner yet" in msg["text"]


def test_hidden_documents_are_not_counted():
    reg = {"documents": [{"gcsUri": "gs://b/a"}, {"gcsUri": "gs://b/b"}],
           "hiddenDocuments": {alerts._document_key("gs://b/b"): {}}}
    assert visible_document_count(reg) == 1


# --- v0.14.0 (task 5; November feedback 8): more detail ---------------------------

def test_email_lists_document_names_with_their_unit_not_hidden_ones():
    reg = {"documents": [{"gcsUri": "gs://b/a", "fileName": "Rule text.pdf"},
                         {"gcsUri": "gs://b/b", "fileName": "Gap analysis.xlsx", "buCode": "BU1"},
                         {"gcsUri": "gs://b/c", "fileName": "Old draft.docx"}],
           "hiddenDocuments": {alerts._document_key("gs://b/c"): {}}}
    msg = render(reg)
    assert "Rule text.pdf<br>Gap analysis.xlsx (Default)" in msg["html"]
    assert "Old draft.docx" not in msg["html"] and "attached" not in msg["html"]
    assert "- Documents: Rule text.pdf; Gap analysis.xlsx (Default)" in msg["text"]
    assert "- Documents: None" in render()["text"]


def test_document_names_are_capped_and_escaped():
    docs = [{"gcsUri": f"gs://b/{i}", "fileName": f"<f{i}>.pdf"} for i in range(13)]
    names = alerts.document_names({"documents": docs}, {})
    assert len(names) == alerts.MAX_DOCUMENT_NAMES + 1 and names[-1] == "and 3 more"
    html = render({"documents": docs})["html"]
    assert "&lt;f0&gt;.pdf" in html and "<f0>" not in html


def test_abbreviated_title_row_and_record_id_in_the_small_print():
    msg = render()
    assert "Abbreviated title</td>" in msg["html"] and "- Abbreviated title: Short" in msg["text"]
    assert "- Abbreviated title: None" in render({"abbreviatedTitle": ""})["text"]
    assert "Record ID</td>" not in msg["html"]  # no longer a Details row
    assert "Record ID: <span" in msg["html"] and msg["html"].index("Record ID:") > msg["html"].index("Turn off email alerts")
    assert msg["text"].rstrip().endswith("Record ID: r1")
    assert "- Record ID" not in msg["text"]


def test_updated_email_says_who_changed_it_added_email_does_not_repeat_it():
    updated = render_update([("Due date", "18 Aug 2025", "18 Aug 2027")])
    assert "Changed by</td>" in updated["html"] and "- Changed by: Priya Shah (SME)" in updated["text"]
    assert "Changed by" not in render()["html"]


# --- Sending -----------------------------------------------------------------------

PEOPLE = [{"uid": "a", "email": "a@x.example", "name": "A"}, {"uid": "b", "email": "b@x.example", "name": "B"}]
MSG = {"subject": "S", "html": "<p>H</p>", "text": "T"}


def test_log_mode_sends_nothing():
    post = FakePost()
    out = deliver(cfg("log"), PEOPLE, MSG, post=post)
    assert out["status"] == "logged" and post.calls == []


def test_one_call_per_person_with_only_their_address():
    post = FakePost()
    out = deliver(cfg(), PEOPLE, MSG, post=post)
    assert out["status"] == "sent" and out["sent"] == ["a", "b"]
    assert [c["json"]["to"] for c in post.calls] == [[{"email": "a@x.example", "name": "A"}],
                                                     [{"email": "b@x.example", "name": "B"}]]
    first = post.calls[0]
    assert first["url"] == alerts.BREVO_URL and first["headers"]["api-key"] == "test-key"
    assert first["json"]["sender"] == {"name": "Regulator Alerts", "email": "sender@example.com"}
    assert first["json"]["textContent"] == "T"


def test_test_domains_are_never_emailed():
    post = FakePost()
    out = deliver(cfg(), [{"uid": "t", "email": "user@TestTenant.com", "name": "T"}], MSG, post=post)
    assert post.calls == [] and out["skipped_test_domain"] == ["t"] and out["status"] == "no_recipients"


def test_retry_once_on_server_error_or_dropped_connection():
    post = FakePost([FakeResp(503), requests.exceptions.ConnectionError(), FakeResp(201, {"messageId": "<ok>"})])
    out = deliver(cfg(), PEOPLE, MSG, post=post)
    # a: 503 then dropped -> failed after its one retry; b: sent first time
    assert out["failed"] == [{"uid": "a", "error": "ConnectionError"}]
    assert out["sent"] == ["b"] and out["status"] == "partly_sent" and len(post.calls) == 3


def test_refusal_is_not_retried():
    post = FakePost([FakeResp(401, {"message": "Key not found"}), FakeResp(401, {"message": "Key not found"})])
    out = deliver(cfg(), PEOPLE, MSG, post=post)
    assert out["status"] == "failed" and len(post.calls) == 2  # one per person, no retries
    assert out["failed"][0]["error"] == "HTTP 401: Key not found"
    assert "test-key" not in str(out)


def test_missing_key_fails_without_calling_brevo():
    post = FakePost()
    out = deliver(cfg(api_key=""), PEOPLE, MSG, post=post)
    assert out["status"] == "failed" and post.calls == []


# --- End to end (fake database) ----------------------------------------------------

def run_alert(monkeypatch, store, mode="send", post=None):
    monkeypatch.setenv("ALERTS_MODE", mode)
    monkeypatch.setenv("BREVO_API_KEY", "test-key")
    monkeypatch.setenv("ALERT_SENDER_EMAIL", "sender@example.com")
    post = post or FakePost()
    entry = send_regulation_added_alert("t1", "r1", "u-admin", db=FakeDb(store), post=post)
    return entry, post


def test_added_alert_emails_tenant_users_and_writes_the_log(monkeypatch):
    store = tenant_store(prefs={"u-user": {"emailAlerts": True}})
    entry, post = run_alert(monkeypatch, store)
    sent_to = sorted(c["json"]["to"][0]["email"] for c in post.calls)
    assert sent_to == ["priya@acme.example", "sam@acme.example"]  # not removed, not other tenant, not test domain
    assert entry["status"] == "sent" and entry["sentCount"] == 2
    assert entry["skippedTestDomain"] == ["u-test"]
    assert entry["skippedRemoved"] == ["u-gone"]
    assert "Added by Priya Shah (SME)" in post.calls[0]["json"]["htmlContent"]
    logs = alert_logs(store)
    assert len(logs) == 1 and logs[0]["regulationId"] == "r1" and logs[0]["type"] == "regulation_added"
    assert "priya@acme.example" not in str(logs[0])  # user IDs only, never addresses


def test_opted_out_user_is_not_emailed(monkeypatch):
    store = tenant_store(prefs={"u-user": {"emailAlerts": False}})
    entry, post = run_alert(monkeypatch, store)
    assert [c["json"]["to"][0]["email"] for c in post.calls] == ["priya@acme.example"]
    assert entry["skippedOptedOut"] == ["u-user"]


@pytest.mark.parametrize("overrides", [{"addToRoadmapDashboard": False}, {"hidden": True}])
def test_no_alert_when_not_on_dashboard_or_removed(monkeypatch, overrides):
    store = tenant_store(overrides)
    entry, post = run_alert(monkeypatch, store)
    assert entry is None and post.calls == [] and alert_logs(store) == []


def test_off_mode_does_nothing(monkeypatch):
    store = tenant_store()
    entry, post = run_alert(monkeypatch, store, mode="off")
    assert entry is None and post.calls == [] and alert_logs(store) == []


def test_log_mode_writes_the_log_but_sends_nothing(monkeypatch):
    store = tenant_store()
    entry, post = run_alert(monkeypatch, store, mode="log")
    assert post.calls == [] and entry["status"] == "logged" and entry["recipientCount"] == 3


def test_unexpected_error_is_recorded_not_raised(monkeypatch):
    store = tenant_store()

    def boom(*a, **k):
        raise RuntimeError("template bug")

    monkeypatch.setattr(alerts, "render_alert", boom)
    entry, post = run_alert(monkeypatch, store)
    assert entry is None and post.calls == []
    logs = alert_logs(store)
    assert len(logs) == 1 and logs[0]["status"] == "failed" and logs[0]["error"] == "RuntimeError"


# ==================================================================================
# T026 - updated-regulation alert (FR-3.2, DL-9) and lifting a Brevo block
# ==================================================================================

from core.alerts import (  # noqa: E402
    format_change_value,
    plan_update_alert,
    resubscribe_at_provider,
    send_regulation_updated_alert,
)

ON = {"addToRoadmapDashboard": True, "title": "Old title", "dueDate": "2025-08-18",
      "businessUnitIds": ["BU1", "BU2"], "notes": "", "hidden": False}


# --- Which edits email -------------------------------------------------------------

def test_main_detail_change_is_an_update():
    kind, changes = plan_update_alert(ON, {"title": "New title", "dueDate": "2027-08-18", "lastUpdated": "x"})
    assert kind == "updated"
    assert changes == [["title", "Old title", "New title"], ["dueDate", "2025-08-18", "2027-08-18"]]


def test_same_values_resent_are_not_a_change():
    kind, _ = plan_update_alert(ON, {"title": " Old title ", "businessUnitIds": ["BU2", "BU1"], "notes": None})
    assert kind is None


def test_only_the_roadmap_flag_resent_is_not_a_change():
    assert plan_update_alert(ON, {"addToRoadmapDashboard": True, "lastUpdated": "x"}) == (None, [])


def test_switching_onto_the_dashboard_is_a_new_regulation():
    before = {**ON, "addToRoadmapDashboard": False}
    assert plan_update_alert(before, {"addToRoadmapDashboard": True, "title": "Also renamed"}) == ("added", [])


@pytest.mark.parametrize("before,update", [
    (ON, {"addToRoadmapDashboard": False, "title": "Taken off"}),            # Yes -> No
    ({**ON, "addToRoadmapDashboard": False}, {"title": "Still off"}),          # stays off
    ({**ON, "hidden": True}, {"title": "Removed"}),                            # removed
])
def test_no_email_when_not_on_the_dashboard_after_the_edit(before, update):
    assert plan_update_alert(before, update) == (None, [])


def test_change_values_are_shown_readably():
    labels = {"BU1": "Default"}
    assert format_change_value("dueDate", "2027-08-18", labels) == "18 Aug 2027"
    assert format_change_value("businessUnitIds", ["BU1", "BU9"], labels) == "Default (BU1), BU9"
    assert format_change_value("notes", "", labels) == "Not specified"
    long = format_change_value("notes", "x" * 400, labels)
    assert len(long) == 300 and long.endswith("…")


# --- Content -----------------------------------------------------------------------

def render_update(changes):
    reg = {"id": "r1", "title": "Full Title", "abbreviatedTitle": "EU Battery Due Diligence",
           "dueDate": "2027-08-18", "businessUnitIds": ["BU1"]}
    return render_alert("updated", reg, tenant_name="Acme", bu_labels={"BU1": "Default"},
                        actor={"displayName": "Priya Shah", "role": "sme"},
                        app_base_url="http://localhost:5173", when=WHEN, changes=changes)


def test_update_subject_names_what_changed():
    one = render_update([("Due date", "18 Aug 2025", "18 Aug 2027")])
    assert one["subject"] == "[Regulator] Updated: EU Battery Due Diligence — due date changed"
    two = render_update([("Due date", "a", "b"), ("Notes", "c", "d")])
    assert two["subject"] == "[Regulator] Updated: EU Battery Due Diligence — 2 details changed"


def test_update_email_has_the_what_changed_table():
    msg = render_update([("Due date", "18 Aug 2025", "18 Aug 2027")])
    html = msg["html"]
    for text in ("Regulation updated", "What changed", "Before", "Now", "18 Aug 2025", "Updated by Priya Shah (SME)",
                 "when a regulation is updated"):
        assert text in html, text
    assert "- Due date: 18 Aug 2025 -> 18 Aug 2027" in msg["text"]


# --- End to end (fake database) ----------------------------------------------------

def test_updated_alert_writes_its_log_with_changed_fields(monkeypatch):
    store = tenant_store({"dueDate": "2027-08-18"})
    monkeypatch.setenv("ALERTS_MODE", "send")
    monkeypatch.setenv("BREVO_API_KEY", "test-key")
    monkeypatch.setenv("ALERT_SENDER_EMAIL", "sender@example.com")
    post = FakePost()
    entry = send_regulation_updated_alert(
        "t1", "r1", "u-admin", [["dueDate", "2025-08-18", "2027-08-18"], ["businessUnitIds", ["BU1"], ["BU1", "BU2"]]],
        db=FakeDb(store), post=post,
    )
    assert entry["type"] == "regulation_updated" and entry["changedFields"] == ["dueDate", "businessUnitIds"]
    assert entry["subject"].endswith("— 2 details changed")
    body = post.calls[0]["json"]["htmlContent"]
    assert "18 Aug 2025" in body and "Default (BU1), Printers (BU2)" in body
    assert [log["type"] for log in alert_logs(store)] == ["regulation_updated"]


def test_updated_alert_skips_a_regulation_taken_off_since(monkeypatch):
    store = tenant_store({"addToRoadmapDashboard": False})
    monkeypatch.setenv("ALERTS_MODE", "send")
    post = FakePost()
    assert send_regulation_updated_alert("t1", "r1", "u-admin", [["title", "a", "b"]], db=FakeDb(store), post=post) is None
    assert post.calls == [] and alert_logs(store) == []


class FakeBackground:
    def __init__(self):
        self.tasks = []

    def add_task(self, fn, *args):
        self.tasks.append((fn.__name__, args))


def test_schedule_picks_the_right_email():
    bg = FakeBackground()
    assert alerts.schedule_regulation_updated_alert(bg, "t1", "r1", "u", ON, {"title": "New"}) == "updated"
    assert alerts.schedule_regulation_updated_alert(bg, "t1", "r1", "u", {**ON, "addToRoadmapDashboard": False},
                                                    {"addToRoadmapDashboard": True}) == "added"
    assert alerts.schedule_regulation_updated_alert(bg, "t1", "r1", "u", ON, {"title": "Old title"}) is None
    assert [name for name, _ in bg.tasks] == ["send_regulation_updated_alert", "send_regulation_added_alert"]


# --- Lifting a Brevo block when alerts are turned back on ---------------------------

class FakeDelete:
    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def __call__(self, url, headers=None, timeout=None):
        self.calls.append(url)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.mark.parametrize("answer,expected", [
    (FakeResp(204), "unblocked"),
    (FakeResp(404, {"code": "document_not_found"}), "not_blocked"),
    (FakeResp(401, {"message": "Key not found"}), "failed"),
    (requests.exceptions.ConnectionError(), "failed"),
])
def test_resubscribe_in_send_mode(monkeypatch, answer, expected):
    monkeypatch.setenv("ALERTS_MODE", "send")
    monkeypatch.setenv("BREVO_API_KEY", "test-key")
    delete = FakeDelete(answer)
    assert resubscribe_at_provider("sam+x@acme.example", delete=delete) == expected
    assert delete.calls == ["https://api.brevo.com/v3/smtp/blockedContacts/sam%2Bx%40acme.example"]


def test_resubscribe_does_nothing_outside_send_mode(monkeypatch):
    monkeypatch.setenv("ALERTS_MODE", "log")
    delete = FakeDelete(FakeResp(204))
    assert resubscribe_at_provider("sam@acme.example", delete=delete) == "skipped" and delete.calls == []


# --- T027 QC -------------------------------------------------------------------------

def test_brevo_error_text_never_carries_an_address():
    post = FakePost([FakeResp(400, {"message": "email 'sam.lee+x@acme.example' is not valid"})])
    out = deliver(cfg(), PEOPLE[:1], MSG, post=post)
    assert out["failed"][0]["error"] == "HTTP 400: email '[address]' is not valid"
    assert "acme.example" not in str(out)


# ==================================================================================
# v0.13.0 - countries, regions and states are lists (task 1-2)
# ==================================================================================

from core.alerts import list_change_note  # noqa: E402


def test_email_shows_the_lists_and_state_only_with_the_usa():
    msg = render({"countries": ["USA", "Canada"], "regions": ["North America", "Europe"],
                  "states": ["California", "New Mexico"]})
    assert "- Country: USA, Canada" in msg["text"]
    assert "- Region: North America, Europe" in msg["text"]
    assert "- State: California, New Mexico" in msg["text"]
    assert "California, New Mexico" in msg["html"]
    msg = render({"countries": ["France"], "regions": ["Europe"], "states": []})
    assert "- State:" not in msg["text"]


def test_email_never_reads_the_old_region_text_v014():
    """v0.14.0 (task 12): only the lists are read; an old `region` text is never shown."""
    msg = render({"region": "CA", "country": "USA", "regions": [], "states": [], "countries": []})
    assert "- Region: CA" not in msg["text"] and "California" not in msg["text"]
    assert "- Region: Not specified" in msg["text"]


def test_list_change_is_an_update_and_reordering_is_not():
    before = {**ON, "regions": ["Europe", "Asia"], "states": [], "countries": ["France"]}
    assert plan_update_alert(before, {"regions": ["Asia", "Europe"], "states": [], "countries": ["France"]}) == (None, [])
    kind, changes = plan_update_alert(before, {"regions": ["Europe", "Africa"], "states": [], "countries": ["France"]})
    assert kind == "updated" and changes == [["regions", ["Europe", "Asia"], ["Europe", "Africa"]]]


def test_old_texts_left_on_a_record_change_nothing_v014():
    """v0.14.0 (task 12): an old `region` / `country` text is never compared."""
    lists = {"regions": ["North America"], "states": ["California"], "countries": ["USA"]}
    before = {**ON, **lists, "region": "EU", "country": "France"}
    assert plan_update_alert(before, dict(lists)) == (None, [])
    kind, changes = plan_update_alert(before, {**lists, "states": ["California", "Nevada"]})
    assert changes == [["states", ["California"], ["California", "Nevada"]]]


def test_list_changes_read_readably():
    assert format_change_value("regions", ["North America", "Europe"], {}) == "North America, Europe"
    assert format_change_value("states", [], {}) == "Not specified"
    assert list_change_note("regions", ["Europe", "Africa"], ["Europe", "Asia"]) == " (added Asia; removed Africa)"
    assert list_change_note("states", ["California"], ["California", "Nevada"]) == " (added Nevada)"
    assert list_change_note("regions", [], ["Asia"]) == ""  # "Not specified -> Asia" says it already
    assert list_change_note("title", "a", "b") == ""


def test_updated_email_shows_the_list_change(monkeypatch):
    store = tenant_store({"regions": ["Europe"], "states": [], "countries": ["European Union"]})
    sent = []
    monkeypatch.setenv("ALERTS_MODE", "log")
    monkeypatch.setattr(alerts, "deliver", lambda c, r, m, post=None: sent.append(m) or
                        {"status": "logged", "sent": [], "failed": [], "message_ids": [], "skipped_test_domain": []})
    send_regulation_updated_alert("t1", "r1", "u-admin", [["regions", ["Africa"], ["Europe"]]], db=FakeDb(store))
    assert sent and "- Region: Africa -> Europe (added Europe; removed Africa)" in sent[0]["text"]


# --- v0.15.0: emails follow units and domains (T085, DL-24 (2)) -------------------------

from core.alerts import (  # noqa: E402
    render_status_alert,
    schedule_bu_status_alert,
    select_recipients_in_scope,
    send_bu_status_alert,
)
from core.people import in_alert_scope  # noqa: E402


def scoped_store():
    store = tenant_store()
    t = "tenants/t1"
    store[f"{t}/users/u-chem"] = {"email": "chem@acme.example", "displayName": "Chem SME", "role": "sme",
                                  "allDomains": False, "domains": ["Chemicals"]}
    store[f"{t}/users/u-batt"] = {"email": "batt@acme.example", "displayName": "Batt SME", "role": "sme",
                                  "allDomains": False, "domains": ["batteries"]}
    store[f"{t}/users/u-bu3"] = {"email": "bu3@acme.example", "displayName": "Other unit", "role": "user",
                                 "businessUnitIds": ["BU3"]}
    store[f"{t}/users/u-allbu"] = {"email": "all@acme.example", "displayName": "All units", "role": "user",
                                   "allBusinessUnits": True, "businessUnitIds": []}
    store[f"{t}/users/u-boss"] = {"email": "boss@acme.example", "displayName": "Boss", "role": "admin"}
    return store


def test_scoped_selection_reports_who_was_left_out():
    users = [{"id": "a", "email": "a@x.example", "role": "admin"},
             {"id": "b", "email": "b@x.example", "role": "user", "businessUnitIds": ["BU9"]},
             {"id": "c", "email": "c@x.example", "role": "user", "businessUnitIds": ["BU1"]},
             {"id": "d", "email": "d@x.example", "role": "user", "hidden": True}]
    reg = {"domain": "Batteries", "businessUnitIds": ["BU1"]}
    rec, _, _, removed, out = select_recipients_in_scope(users, {}, lambda u: in_alert_scope(u, reg), exclude_uid="a")
    assert [r["uid"] for r in rec] == ["c"] and out == ["b"] and removed == ["d"]


def test_added_alert_follows_units_and_domains(monkeypatch):
    store = scoped_store()
    entry, post = run_alert(monkeypatch, store)
    sent = sorted(c["json"]["to"][0]["email"] for c in post.calls)
    # Admin, SME with "batteries", legacy SME (All), Users with BU1 or All; not Chemicals SME, not BU3.
    assert sent == ["all@acme.example", "batt@acme.example", "boss@acme.example",
                    "priya@acme.example", "sam@acme.example"]
    assert sorted(entry["skippedNotInScope"]) == ["u-bu3", "u-chem"]
    assert "whose Business Units or domains include this regulation" in post.calls[0]["json"]["htmlContent"]


def status_message(**over):
    args = dict(bu_code="BU2", before="pending", after="action_needed", note="Supplier data <late>",
                document_names_added=["Audit.pdf"], tenant_name="Acme Devices",
                bu_labels={"BU1": "Default", "BU2": "Printers"},
                actor={"displayName": "Priya Shah", "role": "sme"}, app_base_url="http://localhost:5173", when=WHEN)
    args.update(over)
    reg = {"id": "r1", "title": "Regulation (EU) 2023/1542 on batteries", "abbreviatedTitle": "EU Battery Passport",
           "dueDate": "2027-02-18", "domain": "Batteries"}
    return render_status_alert(reg, **args)


def test_status_email_subject_and_content():
    msg = status_message()
    assert msg["subject"] == "[Regulator] Status changed: EU Battery Passport — Printers: Pending → Action needed"
    assert "Printers (BU2)" in msg["html"] and "Supplier data &lt;late&gt;" in msg["html"]
    assert "Audit.pdf" in msg["html"] and "never by AI" in msg["html"]
    assert "Changed by Priya Shah (SME)" in msg["text"]
    assert "Printers (BU2): Pending -> Action needed" in msg["text"]
    assert "You are never sent your own changes." in msg["text"]


def test_status_email_from_not_set():
    msg = status_message(before=None, after="compliant", note="", document_names_added=[])
    assert "Not set → Compliant" in msg["subject"] and "Note" not in msg["text"]


def run_status(monkeypatch, store, before="pending", after="action_needed", mode="send", activity=None):
    monkeypatch.setenv("ALERTS_MODE", mode)
    monkeypatch.setenv("BREVO_API_KEY", "test-key")
    monkeypatch.setenv("ALERT_SENDER_EMAIL", "sender@example.com")
    if activity is not None:
        store["tenants/t1/regulations/r1/activity/act1"] = activity
    post = FakePost()
    entry = send_bu_status_alert("t1", "r1", "u-admin", "BU2", before, after, "act1" if activity else None,
                                 db=FakeDb(store), post=post)
    return entry, post


def test_status_alert_goes_to_that_units_people_never_the_changer(monkeypatch):
    store = scoped_store()
    entry, post = run_status(monkeypatch, store, activity={"note": "Late supplier data",
                                                           "documents": [{"fileName": "Audit.pdf"}]})
    sent = sorted(c["json"]["to"][0]["email"] for c in post.calls)
    # u-admin (Priya) made the change; Sam is BU1 only; u-test is BU2 but a test domain.
    assert sent == ["all@acme.example", "batt@acme.example", "boss@acme.example"]
    assert "u-user" in entry["skippedNotInScope"] and "u-admin" not in entry["recipientUids"]
    assert entry["type"] == "bu_status_changed" and entry["buCode"] == "BU2"
    assert entry["statusBefore"] == "pending" and entry["statusAfter"] == "action_needed"
    assert "Late supplier data" in post.calls[0]["json"]["htmlContent"]
    assert alert_logs(store)[0]["type"] == "bu_status_changed"


def test_no_status_alert_without_a_change_or_off_the_dashboard(monkeypatch):
    entry, post = run_status(monkeypatch, scoped_store(), before="action_needed", after="action_needed")
    assert entry is None and post.calls == []
    store = scoped_store()
    store["tenants/t1/regulations/r1"]["addToRoadmapDashboard"] = False
    entry, post = run_status(monkeypatch, store)
    assert entry is None and post.calls == [] and alert_logs(store) == []


def test_status_alert_schedule_only_on_a_change(monkeypatch):
    monkeypatch.setenv("ALERTS_DISPATCH", "inline")

    class Tasks:
        def __init__(self):
            self.added = []

        def add_task(self, fn, *args):
            self.added.append((fn, args))

    tasks = Tasks()
    assert schedule_bu_status_alert(tasks, "t1", "r1", "u1", "BU1", "pending", "pending", None) is False
    assert schedule_bu_status_alert(tasks, "t1", "r1", "u1", "BU1", None, "compliant", "act9") is True
    assert tasks.added == [(send_bu_status_alert, ("t1", "r1", "u1", "BU1", None, "compliant", "act9"))]
