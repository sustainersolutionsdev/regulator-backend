"""
core/generic.py - v0.16.0 (T068, DL-15 (7)): Generic regulations, in one place.

A regulation saved with no Business Unit is Generic: it concerns the whole
company. It behaves as if it had exactly one unit, whose code is GENERIC:
  - its status and explanation are kept in buStatuses["GENERIC"], its
    documents and activity carry buCode "GENERIC";
  - any User of the company may update that status (brief G2;
    core/deps.require_bu_write_access); Admin and SME can, as always;
  - screens and emails call it "Generic"; Insights and the AI count and name
    it as one unit, "Generic (all Business Units)" (brief G5), and say
    "everyone in the company" where a unit would list its contacts.

GENERIC is never stored in businessUnitIds and can't be the code of a real
Business Unit (POST /business-units refuses it).

Changing between Generic and units (brief G4): plan_switch() says which
statuses leave the current view, and switch_entries() the activity entries
that keep them in the history. build_activity() (core/activity.py) then shows
that history in the pop-ups that remain.

Pure: no Firestore, so tests need nothing.
"""
from __future__ import annotations

from typing import Optional

GENERIC = "GENERIC"
GENERIC_NAME = "Generic"
GENERIC_LONG_NAME = "Generic (all Business Units)"
EVERYONE = "everyone in the company"
# How an email shows "Business units" for a regulation that has none.
GENERIC_UNITS_TEXT = "Generic (no Business Unit)"

RESERVED_ERROR = "'GENERIC' is not a Business Unit. For a Generic regulation, leave the Business Units empty."


def is_generic(reg: dict) -> bool:
    return not (reg.get("businessUnitIds") or [])


def units_of(reg: dict) -> list[str]:
    """The regulation's unit codes; [GENERIC] when it has none."""
    return list(reg.get("businessUnitIds") or []) or [GENERIC]


def is_reserved_code(code) -> bool:
    return str(code or "").strip().upper() == GENERIC


def clean_unit_ids(values) -> tuple[list[str], list[str]]:
    """The codes sent, trimmed, each once, blanks dropped, plus any error."""
    codes = [str(v).strip() for v in values or []]
    codes = list(dict.fromkeys(c for c in codes if c))
    return codes, ([RESERVED_ERROR] if any(is_reserved_code(c) for c in codes) else [])


def with_generic(unit_names: dict, name: str = GENERIC_LONG_NAME) -> dict:
    """Unit code -> name, with Generic's name added."""
    return {**unit_names, GENERIC: name}


def shown_unit(code: str, labels: dict) -> str:
    """"Printers (BU1)", the bare code when it has no name, or "Generic"."""
    if code == GENERIC:
        return GENERIC_NAME
    return f"{labels[code]} ({code})" if labels.get(code) else str(code)


# --- Changing between Generic and units (G4) -------------------------------------

TO_UNITS = "generic_to_units"
TO_GENERIC = "units_to_generic"


def plan_switch(current: dict, new_units: list[str]) -> Optional[dict]:
    """
    What a change of Business Units does to the current statuses, or None when
    the regulation stays Generic or stays with units.
      TO_UNITS     the Generic status leaves the current view;
      TO_GENERIC   every unit's status leaves it, so Generic starts "Not set".
    `codes` lists everything to clear, including any leftover entry, so an
    old status can never come back by switching again.
    """
    if is_generic(current) == (not new_units):
        return None
    return {"event": TO_UNITS if new_units else TO_GENERIC, "codes": sorted((current.get("buStatuses") or {}).keys())}


def switch_entries(current: dict, entries: list[dict], switch: dict, *, actor_uid: str, actor_role: str, now) -> list[dict]:
    """
    The activity entries written with a switch, so nothing is lost when the
    current statuses are cleared. For each status or explanation cleared:
      - one closing entry: "<status> -> Not set", by the person who made the
        change, marked with the event;
      - first, if the history never recorded it (set before v0.7.0), the
        status itself, by whoever set it and when.
    """
    recorded = {e.get("buCode") for e in entries if not e.get("removed") and (e.get("statusChanged") or e.get("note"))}
    base = {"documents": [], "removed": False}
    out = []
    for code in switch["codes"]:
        cur = (current.get("buStatuses") or {}).get(code) or {}
        status, note = cur.get("status"), (cur.get("note") or "").strip()
        if status is None and not note:
            continue
        if code not in recorded:
            out.append({**base, "buCode": code, "actorUid": cur.get("updatedBy") or "", "actorRole": "",
                        "at": cur.get("updatedAt") or now, "statusChanged": status is not None,
                        "status": status, "previousStatus": None, "note": note})
        out.append({**base, "buCode": code, "actorUid": actor_uid, "actorRole": actor_role, "at": now,
                    "statusChanged": status is not None, "status": None, "previousStatus": status, "note": "",
                    "event": switch["event"]})
    return out
