"""
core/people.py - v0.15.0 (T085, DL-24): which Business Units and domains a
person covers, in one place, for the server and the emails.

A person (directory record tenants/{t}/users/{uid}, or the sign-in claims)
covers:
  - Business Units: every one when `allBusinessUnits` is true or the role is
    Admin/SME (DL-2: tenant-wide, which also covers units added later);
    otherwise the codes in `businessUnitIds`.
  - Domains (SMEs only): every one when `allDomains` is true; otherwise the
    names in `domains`, compared without regard to case or spacing. An SME
    record written before v0.15.0 has neither field and counts as "All", so
    nobody loses an email until an Admin narrows their domains.
    Admins cover every domain. Users have no domains.

Domains decide emails only (brief R1): an SME still edits everything
(DL-1, DL-2).

Who gets an email (DL-24 (2); v0.16.0 brief G3, which settles R4):
  - in_alert_scope(person, reg)          "New regulation" / "Regulation updated":
      Admin: always. SME: the regulation's domain is one of theirs.
      User: one of the regulation's units is theirs, or the regulation is
      Generic (no unit): every User.
  - in_status_alert_scope(person, reg, bu)   "Status changed" (T072):
      Admin: always. SME: as above. User: they cover that unit; Generic is
      covered by every User.
"""
from __future__ import annotations

import re

from core.generic import GENERIC, units_of

ROLES = ("admin", "sme", "user")
MAX_DOMAINS = 50
MAX_DOMAIN_LENGTH = 80


def domain_key(name) -> str:
    """How two domain names are compared: case and spacing don't matter."""
    return re.sub(r"\s+", " ", str(name or "")).strip().casefold()


def clean_domains(values) -> list[str]:
    """The domain names as entered, trimmed, each once (by domain_key), in order."""
    out, seen = [], set()
    for v in values or []:
        name = re.sub(r"\s+", " ", str(v or "")).strip()
        key = domain_key(name)
        if key and key not in seen:
            seen.add(key)
            out.append(name)
    return out


def has_all_units(person: dict) -> bool:
    return person.get("role") in ("admin", "sme") or person.get("allBusinessUnits") is True


def covers_unit(person: dict, bu_code: str) -> bool:
    """v0.16.0 (T068): everyone in the company covers Generic."""
    return bu_code == GENERIC or has_all_units(person) or bu_code in (person.get("businessUnitIds") or [])


def has_all_domains(person: dict) -> bool:
    role = person.get("role")
    if role == "admin":
        return True
    if role != "sme":
        return False
    # Written before v0.15.0 (no domain fields yet): "All".
    return person.get("allDomains") is True or ("allDomains" not in person and "domains" not in person)


def covers_domain(person: dict, domain) -> bool:
    if has_all_domains(person):
        return True
    if person.get("role") != "sme":
        return False
    key = domain_key(domain)
    return bool(key) and key in {domain_key(d) for d in person.get("domains") or []}


def in_alert_scope(person: dict, reg: dict) -> bool:
    role = person.get("role")
    if role == "admin":
        return True
    if role == "sme":
        return covers_domain(person, reg.get("domain"))
    return any(covers_unit(person, bu) for bu in units_of(reg))  # Generic: every User (G3)


def in_status_alert_scope(person: dict, reg: dict, bu_code: str) -> bool:
    role = person.get("role")
    if role == "admin":
        return True
    if role == "sme":
        return covers_domain(person, reg.get("domain"))
    return covers_unit(person, bu_code)


def scope_fields(role: str, business_unit_ids, all_business_units: bool, domains, all_domains: bool,
                 known_units: set) -> tuple[dict, list[str]]:
    """
    The directory fields for a person's scope, checked (Add Users and Edit
    person share it). Returns (fields, errors).
      Admin/SME: allBusinessUnits true, and businessUnitIds lists today's
                 units too, for older readers (DL-2).
      SME: allDomains, or 1..MAX_DOMAINS domain names.
      User: allBusinessUnits, or at least one known unit; no domains.
    """
    errors = []
    if role not in ROLES:
        return {}, [f"Invalid role '{role}'."]
    fields = {"role": role}
    if role in ("admin", "sme"):
        fields.update(allBusinessUnits=True, businessUnitIds=sorted(known_units))
    else:
        units = list(dict.fromkeys(str(u).strip() for u in (business_unit_ids or []) if str(u).strip()))
        unknown = [u for u in units if u not in known_units]
        if unknown:
            errors.append(f"Unknown Business Unit: {', '.join(unknown)}.")
        if all_business_units:
            fields.update(allBusinessUnits=True, businessUnitIds=[])
        elif not units:
            errors.append("A User needs at least one Business Unit, or All Business Units.")
        else:
            fields.update(allBusinessUnits=False, businessUnitIds=units)
    if role == "sme":
        names = clean_domains(domains)
        too_long = [n for n in names if len(n) > MAX_DOMAIN_LENGTH]
        if too_long:
            errors.append(f"A domain name can be at most {MAX_DOMAIN_LENGTH} characters.")
        if all_domains:
            fields.update(allDomains=True, domains=[])
        elif not names:
            errors.append("An SME needs at least one domain, or All domains.")
        elif len(names) > MAX_DOMAINS:
            errors.append(f"An SME can have at most {MAX_DOMAINS} domains.")
        else:
            fields.update(allDomains=False, domains=names)
    else:
        fields.update(allDomains=False, domains=[])
    return fields, errors


def claims_for(tenant_id: str, fields: dict) -> dict:
    """The sign-in claims for a person: role and units only (domains never decide access, R1)."""
    return {
        "tenant_id": tenant_id,
        "role": fields["role"],
        "businessUnitIds": list(fields.get("businessUnitIds") or []),
        "allBusinessUnits": bool(fields.get("allBusinessUnits")),
    }


def unit_scope_text(person: dict, bu_labels: dict) -> str:
    """"all Business Units", "Printers", "Printers and Computers", or "no Business Units yet"."""
    if has_all_units(person):
        return "all Business Units"
    names = [bu_labels.get(code) or code for code in (person.get("businessUnitIds") or [])]
    if not names:
        return "no Business Units yet"
    if len(names) == 1:
        return names[0]
    return ", ".join(names[:-1]) + " and " + names[-1]
