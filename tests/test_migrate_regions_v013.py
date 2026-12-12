"""v0.13.0: tools/migrate_regions_v013.py - refusals, mapping table, backup, idempotent apply (no Google)."""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "tools")))

import migrate_regions_v013 as mig  # noqa: E402


# --- refusals ----------------------------------------------------------------------

def test_refuses_other_projects():
    with pytest.raises(mig.Refused, match="regulator-dev"):
        mig.check_allowed("regulator-beta", "sustainer-demo", False, None)


@pytest.mark.parametrize("tenant", ["sustainer-demo", "test-tenant-001", "test-tenant-002"])
def test_only_the_three_release_tenants(tenant):
    mig.check_allowed("regulator-dev", tenant, False, None)


def test_refuses_any_other_tenant():
    with pytest.raises(mig.Refused, match="not one of the tenants"):
        mig.check_allowed("regulator-dev", "hp", False, None)


def test_apply_needs_the_tenant_id_typed_again():
    with pytest.raises(mig.Refused, match="--confirm sustainer-demo"):
        mig.check_allowed("regulator-dev", "sustainer-demo", True, None)
    with pytest.raises(mig.Refused):
        mig.check_allowed("regulator-dev", "sustainer-demo", True, "sustainer")
    mig.check_allowed("regulator-dev", "sustainer-demo", True, "sustainer-demo")


# --- mapping -----------------------------------------------------------------------

REGS = [
    ("r1", {"title": "California SB 343", "region": "CA", "country": "United States"}),
    ("r2", {"title": "EU Battery Regulation", "region": "EU", "country": "European Union"}),
    ("r3", {"title": "New Mexico Clean Fuel", "region": "NM", "country": ""}),
    ("r4", {"title": "Brazil PNRS", "region": "Latin America", "country": "Brasil"}),
    ("r5", {"title": "Pan-American Code", "region": "Americas", "country": "USA, Canada"}),
    ("r6", {"title": "Gulf Standard", "region": "Middle East", "country": "UAE"}),
    ("r7", {"title": "Already done", "region": "CA", "regions": ["North America"], "states": ["California"],
            "countries": ["USA"]}),
    ("r8", {"title": "Removed one", "region": "APJ", "country": "Japan", "hidden": True}),
]


def by_id(rows):
    return {r["id"]: r for r in rows}


def test_plan_follows_the_brief_mapping():
    rows = by_id(mig.plan(REGS))
    assert rows["r1"]["after"] == {"regions": ["North America"], "states": ["California"], "countries": ["USA"]}
    assert rows["r2"]["after"] == {"regions": ["Europe"], "states": [], "countries": ["European Union"]}
    assert rows["r3"]["after"] == {"regions": ["North America"], "states": ["New Mexico"], "countries": ["USA"]}
    assert rows["r4"]["after"]["regions"] == ["South America"] and rows["r4"]["unmatched"] == ["Brasil"]
    assert rows["r5"]["after"] == {"regions": ["North America", "South America"], "states": [],
                                   "countries": ["USA", "Canada"]}
    assert rows["r6"]["after"]["regions"] == ["Middle East"] and rows["r6"]["after"]["countries"] == [
        "United Arab Emirates"]
    assert rows["r7"]["skip"] and not rows["r1"]["skip"]
    assert rows["r8"]["after"]["regions"] == ["Asia"] and rows["r8"]["hidden"]
    for r in rows.values():  # CA and NM never end up as regions
        assert not {"CA", "NM", "California", "New Mexico"} & set(r["after"]["regions"])


def test_table_and_report():
    rows = mig.plan(REGS)
    text = mig.table(rows)
    assert "Region before" in text and "Regions after" in text
    line = next(ln for ln in text.splitlines() if ln.startswith("California SB 343"))
    assert "CA" in line and "North America" in line and "California" in line and "USA" in line
    assert "Already done [already done]" in text and "Removed one (removed)" in text
    info = mig.report(rows)
    assert info == {"regulations": 8, "to_change": 7, "already_done": 1,
                    "countries_not_on_the_list": ["Brasil"], "other_regions": ["Middle East"]}


def test_backup_then_apply_is_idempotent(tmp_path):
    target = mig.backup(REGS, "sustainer-demo", tmp_path)
    lines = (target / "regulations.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == len(REGS)
    assert json.loads(lines[0])["path"] == "tenants/sustainer-demo/regulations/r1"

    store = {rid: dict(d) for rid, d in REGS}
    writes = []

    def write(rid, data):
        writes.append((rid, data))
        store[rid].update(data)

    assert mig.apply_rows(mig.plan(REGS), write) == 7
    assert set(writes[0][1]) == {"regions", "states", "countries"}  # lists only; old texts kept
    assert store["r1"]["region"] == "CA" and store["r1"]["regions"] == ["North America"]
    # running again changes nothing
    again = mig.plan(list(store.items()))
    assert all(r["skip"] for r in again) and mig.apply_rows(again, write) == 0


# --- v0.14.0 (task 12): the whole-record conversion now lives in this tool -----------

def test_a_state_in_the_old_region_adds_the_usa():
    got = mig.legacy_locations({"region": "CA", "country": ""})
    assert got == {"regions": ["North America"], "states": ["California"], "countries": ["USA"], "unmatchedCountries": []}
    got = mig.legacy_locations({"region": "NM", "country": "Mexico"})
    assert got["countries"] == ["Mexico", "USA"]
