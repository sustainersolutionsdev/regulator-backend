"""v0.14.0 (task 12): tools/cleanup_locations_v014.py - refusals, plan, backup, idempotent apply (no Google)."""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "tools")))

import cleanup_locations_v014 as cl  # noqa: E402

DELETE = object()  # stands in for firestore.DELETE_FIELD


# --- refusals ----------------------------------------------------------------------

def test_refuses_other_projects():
    with pytest.raises(cl.Refused, match="regulator-dev"):
        cl.check_allowed("regulator-beta", "sustainer-demo", False, None)


@pytest.mark.parametrize("tenant", ["sustainer-demo", "test-tenant-001", "test-tenant-002"])
def test_only_the_three_release_tenants(tenant):
    cl.check_allowed("regulator-dev", tenant, False, None)


def test_refuses_any_other_tenant():
    with pytest.raises(cl.Refused, match="not one of the tenants"):
        cl.check_allowed("regulator-dev", "hp", False, None)


def test_apply_needs_the_tenant_id_typed_again():
    with pytest.raises(cl.Refused, match="--confirm sustainer-demo"):
        cl.check_allowed("regulator-dev", "sustainer-demo", True, None)
    with pytest.raises(cl.Refused):
        cl.check_allowed("regulator-dev", "sustainer-demo", True, "sustainer")
    cl.check_allowed("regulator-dev", "sustainer-demo", True, "sustainer-demo")


# --- plan --------------------------------------------------------------------------

LISTS = {"regions": ["North America"], "states": ["California"], "countries": ["USA"]}
REGS = [
    ("r1", {"title": "California SB 343", "region": "CA", "country": "United States", **LISTS}),
    ("r2", {"title": "EU Battery Regulation", "region": "EU", "regions": ["Europe"], "states": [],
            "countries": ["European Union"]}),  # only one old field
    ("r3", {"title": "Never migrated", "region": "NM", "country": ""}),
    ("r4", {"title": "Clean already", **LISTS}),
    ("r5", {"title": "Removed one", "country": "Japan", "regions": ["Asia"], "states": [], "countries": ["Japan"],
            "hidden": True}),
]


def by_id(rows):
    return {r["id"]: r for r in rows}


def test_plan_deletes_only_where_the_lists_exist():
    rows = by_id(cl.plan(REGS))
    assert set(rows) == {"r1", "r2", "r3", "r5"}  # r4 has nothing to clean
    assert rows["r1"]["action"] == "delete" and rows["r1"]["old"] == {"region": "CA", "country": "United States"}
    assert rows["r2"]["old"] == {"region": "EU"}
    assert rows["r3"]["action"] == "not migrated" and rows["r3"]["lists"] is None
    assert rows["r5"]["action"] == "delete" and rows["r5"]["hidden"]


def test_table_and_report():
    rows = cl.plan(REGS)
    text = cl.table(rows)
    assert "Old region" in text and "Regions (kept)" in text
    line = next(ln for ln in text.splitlines() if ln.startswith("California SB 343"))
    assert "CA" in line and "North America" in line and "delete" in line
    assert "Never migrated" in text and "(no lists)" in text and "Removed one (removed)" in text
    assert cl.report(REGS, rows) == {"regulations": 5, "to_clean": 3, "not_migrated": ["r3"], "already_clean": 1}


def test_backup_then_apply_deletes_only_the_old_fields_and_is_idempotent(tmp_path):
    target = cl.backup(REGS, "sustainer-demo", tmp_path)
    lines = (target / "regulations.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == len(REGS) and json.loads(lines[0])["path"] == "tenants/sustainer-demo/regulations/r1"
    assert "-locations-v014-" in target.name

    store = {rid: dict(d) for rid, d in REGS}
    writes = []

    def write(rid, data, fields):
        writes.append((rid, data, fields))
        for k, v in data.items():
            assert v is DELETE
            store[rid].pop(k, None)

    assert cl.apply_rows(cl.plan(REGS), write, DELETE) == 3
    assert {rid: fields for rid, _, fields in writes} == {"r1": ["country", "region"], "r2": ["region"], "r5": ["country"]}
    assert store["r1"] == {"title": "California SB 343", **LISTS}  # lists and everything else kept
    assert store["r3"]["region"] == "NM"  # not migrated: left alone
    again = cl.plan(list(store.items()))
    assert [r["id"] for r in again] == ["r3"] and cl.apply_rows(again, write, DELETE) == 0
