"""v0.15.0 (task 1): tools/migrate_people_v015.py - refusals, plan, backup, idempotent apply (no Google)."""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "tools")))

import migrate_people_v015 as mp  # noqa: E402


def test_refuses_other_projects_tenants_and_unconfirmed_apply():
    with pytest.raises(mp.Refused):
        mp.check_allowed("regulator-beta", "sustainer-demo", False, None)
    with pytest.raises(mp.Refused):
        mp.check_allowed("regulator-dev", "hp", False, None)
    with pytest.raises(mp.Refused):
        mp.check_allowed("regulator-dev", "sustainer-demo", True, None)
    mp.check_allowed("regulator-dev", "sustainer-demo", True, "sustainer-demo")


PEOPLE = [
    ("a", {"displayName": "Ana", "role": "admin", "businessUnitIds": ["BU1"]}),
    ("s", {"displayName": "Sid", "role": "sme", "businessUnitIds": ["BU1"]}),
    ("s2", {"displayName": "Sue", "role": "sme", "allBusinessUnits": True, "allDomains": False, "domains": ["Chemicals"]}),
    ("u", {"displayName": "Uma", "role": "user", "businessUnitIds": ["BU1"]}),
    ("g", {"displayName": "Gone", "role": "admin", "hidden": True}),
]


def test_plan_sets_only_what_is_missing():
    rows = mp.plan(PEOPLE)
    assert [(r["id"], r["fields"]) for r in rows] == [
        ("a", {"allBusinessUnits": True}),
        ("s", {"allBusinessUnits": True, "allDomains": True, "domains": []}),
    ]
    assert mp.report(PEOPLE, rows) == {"people": 5, "live": 4, "to_update": 2, "already_done": 2}
    assert "Sid" in mp.table(rows)


def test_apply_then_plan_again_is_empty_and_backup_is_written(tmp_path):
    people = [(uid, dict(d)) for uid, d in PEOPLE]
    store = dict(people)

    def write(uid, fields):
        store[uid].update(fields)

    assert mp.apply_rows(mp.plan(people), write) == 2
    assert mp.plan(list(store.items())) == []
    target = mp.backup(PEOPLE, "sustainer-demo", tmp_path)
    lines = (target / "users.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 5 and json.loads(lines[0])["path"] == "tenants/sustainer-demo/users/a"
