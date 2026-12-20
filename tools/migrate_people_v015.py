"""
tools/migrate_people_v015.py - v0.15.0, task 1 (T085, DL-24): give existing
people the new scope fields.

From v0.15.0 a person's directory record (tenants/{t}/users/{uid}) can say
`allBusinessUnits` (every unit, including units added later) and, for an
SME, `domains` or `allDomains` (which decide the SME's emails; brief R1-R3).

What it does, per person:
  - Admin or SME without `allBusinessUnits: true` -> sets it (DL-2: they
    always cover every unit). Their `businessUnitIds` list is left as it is.
  - SME with neither `domains` nor `allDomains` -> `allDomains: true`,
    `domains: []`, so no SME loses an email until an Admin narrows them.
  - Users, and removed (hidden) people -> left alone.
Written through write_with_audit (one audit entry each); then that
person's sign-in claims are set to match (role, units, allBusinessUnits;
core/people.claims_for). A person with no login is reported and skipped
for claims. No email is sent. Running it again changes nothing.

Safety (same pattern as tools/cleanup_locations_v014.py):
  - dry run by default; --apply also needs --confirm <tenant id>;
  - regulator-dev and sustainer-demo / test-tenant-001 / test-tenant-002 only;
  - backs up every person of the tenant as JSON first (keep it out of git).

Usage (PowerShell, backend venv active, from the regulator-backend folder):
  python tools\\migrate_people_v015.py --tenant-id sustainer-demo
  python tools\\migrate_people_v015.py --tenant-id sustainer-demo --apply --confirm sustainer-demo
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from dotenv import load_dotenv  # noqa: E402

load_dotenv()

ALLOWED_PROJECT = "regulator-dev"
ALLOWED_TENANTS = ("sustainer-demo", "test-tenant-001", "test-tenant-002")
ACTOR_UID = "tools/migrate_people_v015"
ACTOR_ROLE = "system"
ACTION = "migrate_people_v015"


class Refused(Exception):
    pass


def check_allowed(project: str, tenant_id: str, apply: bool, confirm: str | None) -> None:
    """Every refusal in one place, so it can be tested without Google."""
    if project != ALLOWED_PROJECT:
        raise Refused(f"this tool is for {ALLOWED_PROJECT}, but GCP_PROJECT is '{project}'.")
    if tenant_id not in ALLOWED_TENANTS:
        raise Refused(f"'{tenant_id}' is not one of the tenants this release updates ({', '.join(ALLOWED_TENANTS)}).")
    if apply and confirm != tenant_id:
        raise Refused(f"--apply needs --confirm {tenant_id} (the tenant id typed again).")


def plan(people: list[tuple[str, dict]]) -> list[dict]:
    """One row per person who needs a change: {id, name, role, fields}. Pure."""
    rows = []
    for uid, data in sorted(people, key=lambda x: str((x[1] or {}).get("displayName") or "").lower()):
        data = data or {}
        if data.get("hidden"):
            continue
        role = data.get("role")
        fields = {}
        if role in ("admin", "sme") and data.get("allBusinessUnits") is not True:
            fields["allBusinessUnits"] = True
        if role == "sme" and "domains" not in data and "allDomains" not in data:
            fields.update(allDomains=True, domains=[])
        if fields:
            rows.append({"id": uid, "name": str(data.get("displayName") or data.get("email") or uid),
                         "role": role, "fields": fields})
    return rows


def table(rows: list[dict]) -> str:
    head = ("Person", "Role", "Will set")
    widths = (34, 6, 50)
    lines = ["  ".join(h.ljust(w) for h, w in zip(head, widths)).rstrip(), "  ".join("-" * w for w in widths)]
    for r in rows:
        what = ", ".join(f"{k}={json.dumps(v)}" for k, v in r["fields"].items())
        cells = (r["name"][:34], r["role"] or "-", what)
        lines.append("  ".join(c.ljust(w) for c, w in zip(cells, widths)).rstrip())
    return "\n".join(lines)


def report(people: list, rows: list[dict]) -> dict:
    live = [p for p in people if not (p[1] or {}).get("hidden")]
    return {"people": len(people), "live": len(live), "to_update": len(rows), "already_done": len(live) - len(rows)}


def backup(people: list[tuple[str, dict]], tenant_id: str, backup_dir: Path) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = backup_dir / f"{tenant_id}-people-v015-{stamp}"
    target.mkdir(parents=True, exist_ok=False)
    with open(target / "users.jsonl", "w", encoding="utf-8") as fh:
        for uid, data in people:
            fh.write(json.dumps({"path": f"tenants/{tenant_id}/users/{uid}", "data": data},
                                default=lambda v: v.isoformat() if hasattr(v, "isoformat") else str(v)) + "\n")
    return target


def apply_rows(rows: list[dict], write: Callable[[str, dict], None]) -> int:
    for r in rows:
        write(r["id"], r["fields"])
    return len(rows)


def load(db, tenant_id: str) -> list[tuple[str, dict]]:
    tenant_ref = db.collection("tenants").document(tenant_id)
    return [(snap.id, snap.to_dict() or {}) for snap in tenant_ref.collection("users").stream()]


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--tenant-id", required=True)
    p.add_argument("--apply", action="store_true", help="actually change the records (default: dry run)")
    p.add_argument("--confirm", help="the tenant id typed again; required with --apply")
    p.add_argument("--backup-dir", default=str(Path.home() / "regulator-backups"))
    args = p.parse_args(argv)

    from core.config import GCP_PROJECT

    try:
        check_allowed(GCP_PROJECT, args.tenant_id, args.apply, args.confirm)
    except Refused as e:
        print(f"Refusing: {e}")
        return 2

    from core.config import init_firebase

    init_firebase()
    from core.audit import write_with_audit
    from core.clients import db

    if not db.collection("tenants").document(args.tenant_id).get().exists:
        print(f"Refusing: tenant '{args.tenant_id}' does not exist in {GCP_PROJECT}.")
        return 2

    people = load(db, args.tenant_id)
    rows = plan(people)
    mode = "APPLY" if args.apply else "DRY RUN (nothing changed; add --apply --confirm <tenant id>)"
    print(f"[people] {mode} - project {GCP_PROJECT}, tenant '{args.tenant_id}'\n")
    print(table(rows) if rows else "Everyone already has the v0.15.0 fields.")
    print("\n" + json.dumps(report(people, rows), indent=2))
    if not args.apply or not rows:
        if args.apply:
            print("[people] nothing to change.")
        return 0

    target = backup(people, args.tenant_id, Path(args.backup_dir))
    print(f"[people] backup written to {target}  (keep it out of git)")
    tenant_ref = db.collection("tenants").document(args.tenant_id)

    from firebase_admin import auth

    from core.people import claims_for

    current = dict(people)
    no_login = []

    def write(uid: str, fields: dict) -> None:
        write_with_audit(tenant_id=args.tenant_id, doc_ref=tenant_ref.collection("users").document(uid),
                         data=fields, actor_uid=ACTOR_UID, actor_role=ACTOR_ROLE, action=ACTION)
        try:
            auth.set_custom_user_claims(uid, claims_for(args.tenant_id, {**current[uid], **fields}))
        except auth.UserNotFoundError:
            no_login.append(uid)

    written = apply_rows(rows, write)
    left = plan(load(db, args.tenant_id))
    print(f"[people] {written} person(s) updated; {len(left)} left to do.")
    if no_login:
        print(f"[people] no login (claims not set): {', '.join(no_login)}")
    print("[people] done." if not left else "[people] WARNING: some are not done; run again.")
    return 0 if not left else 1


if __name__ == "__main__":
    sys.exit(main())
