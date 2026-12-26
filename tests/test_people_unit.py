"""v0.15.0 (T085, DL-24): core/people.py - who covers which units and domains,
who gets which email, and the scope checks Add Users / Edit person share. No Google."""
import pytest

from core.people import (
    claims_for,
    clean_domains,
    covers_domain,
    covers_unit,
    domain_key,
    has_all_domains,
    in_alert_scope,
    in_status_alert_scope,
    scope_fields,
    unit_scope_text,
)
from core.user_routes import plan_person_update

UNITS = {"BU1", "BU2", "BU3"}
ADMIN = {"id": "a", "role": "admin"}
SME_BATT = {"id": "s1", "role": "sme", "allDomains": False, "domains": ["Batteries & EVs"]}
SME_ALL = {"id": "s2", "role": "sme", "allDomains": True, "domains": []}
SME_LEGACY = {"id": "s3", "role": "sme"}  # written before v0.15.0
USER_BU1 = {"id": "u1", "role": "user", "businessUnitIds": ["BU1"]}
USER_ALL = {"id": "u2", "role": "user", "allBusinessUnits": True, "businessUnitIds": []}
REG = {"domain": "batteries &  evs", "businessUnitIds": ["BU2"]}
GENERIC = {"domain": "Chemicals", "businessUnitIds": []}


# --- domains -------------------------------------------------------------------------

def test_domain_names_compare_without_case_or_spacing():
    assert domain_key("  Batteries   &  EVs ") == domain_key("batteries & evs")
    assert clean_domains(["Data Centers", " data  centers", "", None, "Chemicals"]) == ["Data Centers", "Chemicals"]


def test_legacy_sme_counts_as_all_domains_and_admin_always_does():
    assert has_all_domains(SME_LEGACY) and has_all_domains(ADMIN)
    assert not has_all_domains(SME_BATT) and not has_all_domains(USER_ALL)


def test_sme_domain_match():
    assert covers_domain(SME_BATT, "BATTERIES & EVs")
    assert not covers_domain(SME_BATT, "Chemicals")
    assert not covers_domain(SME_BATT, "")
    assert not covers_domain(USER_ALL, "Chemicals")


def test_units():
    assert covers_unit(ADMIN, "BU9") and covers_unit(SME_BATT, "BU9") and covers_unit(USER_ALL, "BU9")
    assert covers_unit(USER_BU1, "BU1") and not covers_unit(USER_BU1, "BU2")


# --- who gets which email (brief R1-R5) ---------------------------------------------

@pytest.mark.parametrize("person,expected", [
    (ADMIN, True), (SME_BATT, True), (SME_ALL, True), (SME_LEGACY, True),
    ({"role": "sme", "allDomains": False, "domains": ["Chemicals"]}, False),
    (USER_BU1, False), (USER_ALL, True),
])
def test_new_or_updated_regulation_email(person, expected):
    assert in_alert_scope(person, REG) is expected


# v0.16.0 (T068, brief G3; settles R4): a Generic regulation's emails go to
# every User, the SMEs whose domains match, and the Admins.
USER_NO_UNIT = {"id": "u3", "role": "user", "businessUnitIds": []}
SME_CHEM = {"id": "s4", "role": "sme", "allDomains": False, "domains": ["chemicals"]}


@pytest.mark.parametrize("person,expected", [
    (ADMIN, True), (USER_BU1, True), (USER_ALL, True), (USER_NO_UNIT, True),
    (SME_CHEM, True), (SME_ALL, True), (SME_LEGACY, True), (SME_BATT, False),
])
def test_generic_regulation_emails(person, expected):
    assert in_alert_scope(person, GENERIC) is expected
    assert in_status_alert_scope(person, GENERIC, "GENERIC") is expected


@pytest.mark.parametrize("person,bu,expected", [
    (ADMIN, "BU3", True), (SME_BATT, "BU3", True), (USER_BU1, "BU1", True),
    (USER_BU1, "BU2", False), (USER_ALL, "BU3", True),
    ({"role": "sme", "allDomains": False, "domains": ["Chemicals"]}, "BU2", False),
])
def test_status_changed_email(person, bu, expected):
    assert in_status_alert_scope(person, REG, bu) is expected


# --- scope fields ----------------------------------------------------------------------

def test_admin_and_sme_cover_every_unit_and_list_todays_units():
    fields, errors = scope_fields("admin", [], False, [], True, UNITS)
    assert errors == []
    assert fields == {"role": "admin", "allBusinessUnits": True, "businessUnitIds": ["BU1", "BU2", "BU3"],
                      "allDomains": False, "domains": []}


def test_sme_with_named_domains():
    fields, errors = scope_fields("sme", [], False, ["Chemicals", "chemicals ", "Data Centers"], False, UNITS)
    assert errors == [] and fields["domains"] == ["Chemicals", "Data Centers"] and fields["allDomains"] is False


def test_sme_needs_a_domain_or_all():
    _, errors = scope_fields("sme", [], False, [], False, UNITS)
    assert errors == ["An SME needs at least one domain, or All domains."]
    fields, errors = scope_fields("sme", [], False, ["x"], True, UNITS)
    assert errors == [] and fields["allDomains"] is True and fields["domains"] == []


def test_sme_domain_limits():
    _, errors = scope_fields("sme", [], False, ["x" * 81], False, UNITS)
    assert errors == ["A domain name can be at most 80 characters."]
    _, errors = scope_fields("sme", [], False, [f"d{i}" for i in range(51)], False, UNITS)
    assert errors == ["An SME can have at most 50 domains."]


def test_user_units_or_all():
    fields, errors = scope_fields("user", ["BU2", "BU1", "BU2"], False, ["ignored"], True, UNITS)
    assert errors == [] and fields["businessUnitIds"] == ["BU2", "BU1"] and fields["allBusinessUnits"] is False
    assert fields["domains"] == [] and fields["allDomains"] is False
    fields, errors = scope_fields("user", [], True, [], False, UNITS)
    assert errors == [] and fields["allBusinessUnits"] is True and fields["businessUnitIds"] == []
    _, errors = scope_fields("user", [], False, [], False, UNITS)
    assert errors == ["A User needs at least one Business Unit, or All Business Units."]
    _, errors = scope_fields("user", ["BU9"], False, [], False, UNITS)
    assert errors == ["Unknown Business Unit: BU9."]


def test_invalid_role():
    assert scope_fields("owner", [], False, [], False, UNITS) == ({}, ["Invalid role 'owner'."])


def test_claims_carry_units_never_domains():
    fields, _ = scope_fields("sme", [], False, ["Chemicals"], False, UNITS)
    assert claims_for("t1", fields) == {"tenant_id": "t1", "role": "sme",
                                        "businessUnitIds": ["BU1", "BU2", "BU3"], "allBusinessUnits": True}


def test_unit_scope_text():
    labels = {"BU1": "Printers", "BU2": "Computers"}
    assert unit_scope_text(USER_ALL, labels) == "all Business Units"
    assert unit_scope_text({"role": "user", "businessUnitIds": ["BU1", "BU2", "BU3"]}, labels) == "Printers, Computers and BU3"
    assert unit_scope_text({"role": "user"}, labels) == "no Business Units yet"


# --- Edit person (R7) ------------------------------------------------------------------

def plan(current, changes, uid="p", actor="me", other_admins=1):
    return plan_person_update(current, changes, UNITS, uid=uid, actor_uid=actor, other_admins=other_admins)


def test_nobody_changes_their_own_role():
    _, errors = plan({"role": "sme"}, {"role": "admin"}, uid="me", actor="me")
    assert errors == ["You can't change your own role. Ask another Admin or SME."]


def test_own_domains_can_change():
    fields, errors = plan({"role": "sme"}, {"domains": ["Chemicals"]}, uid="me", actor="me")
    assert errors == [] and fields["domains"] == ["Chemicals"] and fields["allDomains"] is False


def test_last_admin_keeps_the_role():
    _, errors = plan({"role": "admin"}, {"role": "user", "business_unit_ids": ["BU1"]}, other_admins=0)
    assert errors == ["This is the company's only Admin. Make someone else an Admin first."]
    fields, errors = plan({"role": "admin"}, {"role": "user", "business_unit_ids": ["BU1"]}, other_admins=1)
    assert errors == [] and fields["businessUnitIds"] == ["BU1"] and fields["allBusinessUnits"] is False


def test_user_becoming_sme_starts_with_all_domains():
    fields, errors = plan(USER_BU1, {"role": "sme"})
    assert errors == [] and fields["allDomains"] is True and fields["allBusinessUnits"] is True


def test_legacy_sme_keeps_all_domains_when_only_units_unrelated_fields_sent():
    fields, errors = plan(SME_LEGACY, {"role": "sme"})
    assert errors == [] and fields["allDomains"] is True


def test_sme_keeps_named_domains_when_not_sent():
    fields, errors = plan(SME_BATT, {"role": "sme"})
    assert errors == [] and fields["domains"] == ["Batteries & EVs"] and fields["allDomains"] is False


def test_user_units_change_and_all_switch():
    fields, errors = plan(USER_BU1, {"business_unit_ids": ["BU2", "BU3"]})
    assert errors == [] and fields["businessUnitIds"] == ["BU2", "BU3"]
    fields, errors = plan(USER_BU1, {"all_business_units": True})
    assert errors == [] and fields["allBusinessUnits"] is True
    fields, errors = plan(USER_ALL, {"all_business_units": False, "business_unit_ids": []})
    assert errors == ["A User needs at least one Business Unit, or All Business Units."]


# --- write access with All (T085) --------------------------------------------------------

def test_write_access_for_a_user_with_all_units():
    from fastapi import HTTPException

    from core.deps import RequestContext, require_bu_write_access

    require_bu_write_access("BU9", RequestContext("u", "t1", "user", [], all_business_units=True))
    require_bu_write_access("BU9", RequestContext("s", "t1", "sme", []))
    require_bu_write_access("BU1", RequestContext("u", "t1", "user", ["BU1"]))
    require_bu_write_access("GENERIC", RequestContext("u", "t1", "user", ["BU1"]))  # v0.16.0 (T068, G2)
    with pytest.raises(HTTPException) as e:
        require_bu_write_access("BU2", RequestContext("u", "t1", "user", ["BU1"]))
    assert e.value.status_code == 403
