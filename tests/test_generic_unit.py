"""
v0.16.0 (T068, DL-15 (7); brief G1-G5): Generic regulations, and the view
summary's Status filter (T086, DL-22; brief V1, V2). Pure functions: no
server, Firestore or Gemini.
"""
from datetime import datetime, timezone

from core import alerts, chart_notes, insights, summaries
from core.activity import build_activity
from core.duplicates import decide
from core.generic import (
    GENERIC,
    GENERIC_LONG_NAME,
    TO_GENERIC,
    TO_UNITS,
    clean_unit_ids,
    plan_switch,
    shown_unit,
    switch_entries,
    units_of,
)
from core.regulation_routes import document_key, with_document_flags

NAMES = {"BU1": "Printers", "BU2": "Computers"}
T0, T1 = datetime(2026, 11, 1, tzinfo=timezone.utc), datetime(2026, 12, 23, tzinfo=timezone.utc)


def reg(rid="g", units=(), statuses=None, **kw):
    return {"id": rid, "title": f"Regulation {rid}", "abbreviatedTitle": "", "dueDate": kw.pop("due", "2027-01-01"),
            "domain": "Chemicals", "countries": [], "regions": [], "states": [], "businessUnitIds": list(units),
            "buStatuses": statuses or {}, "addToRoadmapDashboard": True, "documents": [], "notes": "", **kw}


# --- G1: one unit called Generic ---------------------------------------------------

def test_units_of_and_names():
    assert units_of(reg()) == [GENERIC] and units_of({}) == [GENERIC]
    assert units_of(reg(units=["BU1"])) == ["BU1"]
    assert shown_unit(GENERIC, {}) == "Generic" and shown_unit("BU1", NAMES) == "Printers (BU1)"


def test_clean_unit_ids():
    assert clean_unit_ids([" BU1 ", "BU1", "", "BU2"]) == (["BU1", "BU2"], [])
    assert clean_unit_ids([]) == ([], [])
    assert clean_unit_ids(["generic"])[1]  # never stored as a unit


# --- G4: switching -----------------------------------------------------------------

def test_plan_switch_only_between_generic_and_units():
    assert plan_switch(reg(), []) is None
    assert plan_switch(reg(units=["BU1"]), ["BU2"]) is None
    assert plan_switch(reg(statuses={GENERIC: {"status": "pending"}}), ["BU1"]) == {"event": TO_UNITS, "codes": [GENERIC]}
    # a leftover Generic entry goes too, so it can't come back
    both = reg(units=["BU1"], statuses={"BU1": {"status": "pending"}, GENERIC: {"status": "compliant"}})
    assert plan_switch(both, []) == {"event": TO_GENERIC, "codes": ["BU1", GENERIC]}


def test_switch_entries_close_each_status_and_record_old_ones():
    cur = reg(units=["BU1", "BU2"], statuses={
        "BU1": {"status": "action_needed", "note": "Old", "updatedBy": "u1", "updatedAt": T0},  # before v0.7.0: no entry
        "BU2": {"status": None}})
    out = switch_entries(cur, [], plan_switch(cur, []), actor_uid="a", actor_role="admin", now=T1)
    assert [(e["buCode"], e["previousStatus"], e["status"], e["actorUid"], e["at"], e.get("event")) for e in out] == [
        ("BU1", None, "action_needed", "u1", T0, None), ("BU1", "action_needed", None, "a", T1, TO_GENERIC)]
    assert out[0]["note"] == "Old"
    stored = [{"id": "e", "buCode": "BU1", "statusChanged": True, "status": "action_needed", "note": "Old"}]
    assert len(switch_entries(cur, stored, plan_switch(cur, []), actor_uid="a", actor_role="admin", now=T1)) == 1


def test_history_keeps_what_was_there_before_a_switch():
    entries = [
        {"id": "1", "buCode": GENERIC, "actorUid": "u", "at": T0, "statusChanged": True, "status": "pending",
         "previousStatus": None, "note": "Whole company", "documents": []},
        {"id": "2", "buCode": "BU2", "actorUid": "u", "at": T1, "statusChanged": True, "status": "compliant",
         "previousStatus": None, "note": "", "documents": []},
    ]
    shown = lambda r, bu: [(e["id"], e["earlier"]) for e in build_activity(r, entries, {}, "u", bu)]  # noqa: E731
    assert shown(reg(units=["BU1"]), "BU1") == [("1", True)]                    # Generic's, never another unit's
    assert shown(reg(units=["BU1", "BU2"]), "BU2") == [("2", False), ("1", True)]
    assert shown(reg(), GENERIC) == [("2", True), ("1", False)]                 # Generic shows every former unit's
    assert shown(reg(units=["BU1"]), "BU9") == []


def test_history_keeps_documents_of_former_units():
    r = with_document_flags(reg(documents=[{"gcsUri": "gs://x/a", "fileName": "a.pdf", "buCode": "BU1", "uploadedAt": T0}]))
    out = build_activity(r, [], {}, "u", GENERIC)
    assert [(e["documents"][0]["key"], e["earlier"]) for e in out] == [(document_key("gs://x/a"), True)]


# --- G5: Insights and AI -------------------------------------------------------------

REGS = [reg("g", statuses={GENERIC: {"status": "action_needed", "note": "No owner"}}),
        reg("p", ["BU1", "BU2"], {"BU1": {"status": "pending"}, "BU2": {"status": "compliant"}}),
        reg("n", ["BU2"], {"BU2": {"status": "bogus"}})]


def ids(**f):
    return [r["id"] for r in insights.filter_regulations(REGS, insights.clean_filters(f))]


def test_insights_count_and_name_generic_as_one_unit():
    f = insights.clean_filters({})
    entries = insights.build_entries(REGS, f, "all", NAMES)
    assert insights.counts(entries) == {"statuses": 4, "regulations": 3}
    assert (entries[0]["unitCode"], entries[0]["unit"]) == (GENERIC, GENERIC_LONG_NAME)
    data = chart_notes.chart_data(REGS, f, NAMES)
    assert data["totals"] == {"regulations": 3, "regulationStatuses": 4}
    assert {"label": GENERIC_LONG_NAME, "count": 1} in data["bu"]
    assert ids(bu=[GENERIC]) == ["g"] and ids(bu=["BU1", GENERIC]) == ["g", "p"]
    assert "Business Unit: Generic (all Business Units)" in insights.view_label(insights.clean_filters({"bu": [GENERIC]}), NAMES)


def test_regulation_summary_has_one_generic_unit_and_no_names():
    r = with_document_flags(reg(statuses={GENERIC: {"status": "pending", "note": "x"}},
                                documents=[{"gcsUri": "gs://x/a", "fileName": "a.pdf", "buCode": "BU1"}]))
    facts = summaries.build_facts(r, [], NAMES, {})
    assert [(u["code"], u["name"], u["statusLabel"]) for u in facts["units"]] == [(GENERIC, GENERIC_LONG_NAME, "amber (Pending)")]
    assert facts["documents"][0]["scope"] == "Printers"  # a former unit's document, by name
    users = {"a": {"role": "user", "allBusinessUnits": True, "displayName": "Ana", "email": "ana@x.com"}}
    contacts = summaries.contacts_by_unit(users, [GENERIC, "BU1"])
    assert contacts[GENERIC] == [] and contacts["BU1"][0]["name"] == "Ana"
    out = summaries.present("g", {"summary": {"short": "", "regulation": "", "documentsAndNotes": "", "actionsNeeded": [],
                                              "units": [{"code": GENERIC}, {"code": "BU1"}]}}, contacts, True)
    assert [u["contactNote"] for u in out["units"]] == ["everyone in the company", ""]


def test_prompt_versions_unchanged():
    """The prompt texts didn't change, so saved summaries stay valid."""
    assert (summaries.PROMPT_VERSION, insights.PROMPT_VERSION, chart_notes.PROMPT_VERSION) == ("t029-3", "t031-2", "t076-3")


# --- V1, V2: the view summary's filters -------------------------------------------------

def test_status_filter_matches_as_on_the_dashboard():
    assert ids(status=["action_needed"]) == ["g"]
    assert ids(status=["pending", "action_needed"]) == ["g", "p"]
    assert ids(status=[insights.NOT_SET]) == ["n"]                  # anything that isn't a status is "Not set"
    assert ids(status=["pending"], bu=["BU2"]) == []                # only the filtered unit's status counts
    assert ids(status=["compliant"], bu=["BU2"]) == ["p"]
    assert ids(status=["nonsense"]) == []


def test_status_filter_has_its_own_saved_summary_and_label():
    plain, red = insights.clean_filters({}), insights.clean_filters({"status": ["action_needed", insights.NOT_SET]})
    assert insights.filters_key(plain, "all") != insights.filters_key(red, "all")
    label = insights.view_label(red)
    assert "red (Action needed)" in label and "Not set" in label


def test_roadmap_window_arrives_as_due_dates():
    regs = [reg("in", due="2031-12-31"), reg("out", due="2032-01-01"), reg("none", due="")]
    f = insights.clean_filters({"dueFrom": "2026-01-01", "dueTo": "2031-12-31"})
    assert [r["id"] for r in insights.filter_regulations(regs, f)] == ["in"]


def test_budget_unchanged():
    assert (insights.MAX_WORDS, insights.MAX_RED, insights.WORDS["action_needed"]) == (900, 40, 80)
    f = insights.clean_filters({})
    regs = [reg(f"r{i:02}", ["BU1"], {"BU1": {"status": "action_needed"}}) for i in range(43)]
    kept, more = insights.plan_budget(insights.build_entries(regs, f, "all", NAMES))
    assert len(kept) == 40 and [e["regulationId"] for e in more] == ["r40", "r41", "r42"]


# --- Emails, duplicate box ---------------------------------------------------------------

def render(kind, r, changes=None):
    return alerts.render_alert(kind, r, tenant_name="Acme", bu_labels=NAMES, actor={"displayName": "Ana", "role": "sme"},
                               app_base_url="https://x", when=T1, changes=changes)


def test_new_regulation_email_says_generic():
    msg = render("added", reg(statuses={GENERIC: {"status": "pending"}}))
    assert "- Business units: Generic (no Business Unit)" in msg["text"] and "- Generic: Pending" in msg["text"]
    assert "Sent to every User at Acme" in msg["text"] and "Sent to every User at Acme" in msg["html"]
    assert "GENERIC" not in msg["html"] and "Status by Business Unit" not in msg["html"]
    tagged = render("added", reg(units=["BU1"]))
    assert "Status by Business Unit" in tagged["html"] and "whose Business Units or domains include" in tagged["text"]


def test_updated_email_shows_the_switch():
    assert alerts.format_change_value("businessUnitIds", [], NAMES) == "Generic (no Business Unit)"
    assert alerts.format_change_value("businessUnitIds", ["BU1"], NAMES) == "Printers (BU1)"


def test_status_changed_email_says_generic():
    msg = alerts.render_status_alert(reg(), bu_code=GENERIC, before=None, after="pending", note="", document_names_added=[],
                                     tenant_name="Acme", bu_labels=NAMES, actor={}, app_base_url="https://x", when=T1)
    assert "Generic: Not set → Pending" in msg["subject"]
    assert "Sent to every User at Acme" in msg["text"] and "never sent your own changes" in msg["text"]
    assert "GENERIC" not in msg["html"] + msg["text"]


def test_duplicate_box_never_asks_to_add_a_unit_for_a_generic_one():
    cand = [{"reg": reg("p", ["BU1"]), "why": "title", "score": 1.0}]
    assert decide({"businessUnitIds": []}, cand, None)["otherBusinessUnit"] is False
    assert decide({"businessUnitIds": ["BU2"]}, cand, None)["otherBusinessUnit"] is True
