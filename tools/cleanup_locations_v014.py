"""
tools/cleanup_locations_v014.py - v0.14.0, task 12: delete the old single
`region` and `country` texts from regulations that already have the
`regions`, `states` and `countries` lists (planned in v0.13.0; decision
register v1.9, note on DL-14).

From v0.14.0 the server never reads or accepts the old texts
(core/locations.py), so they are dead weight; v0.13.0 kept them only so a
rollback to v0.12.1 would still work. After this tool has run, a rollback
below v0.13.0 is no longer possible.

What it does, per regulation:
  - has the three lists and an old `region` and/or `country` field
      -> deletes those old fields (only those), through write_with_audit
         (one audit entry each, NFR-2, recording which fields were removed);
  - still has an old field but NOT the three lists (never migrated)
      -> left alone and listed: run tools\\migrate_regions_v013.py first;
  - has no old field -> nothing to do.
`lastUpdated` is not touched (this is not a person's edit) and no alert
email is sent. Running it again changes nothing.

Safety (same pattern as tools/migrate_regions_v013.py):
  - dry run by default: prints what would be deleted, changes nothing;
  - refuses any project other than regulator-dev;
  - refuses any tenant other than sustainer-demo, test-tenant-001 and
    test-tenant-002;
  - --apply also needs --confirm <tenant id>, typed again;
  - before changing anything, backs up every regulation of the tenant as
    JSON to --backup-dir (default %USERPROFILE%\\regulator-backups). Keep the
    backup out of git.

Usage (PowerShell, backend venv active, from the regulator-backend folder):
  python tools\\cleanup_locations_v014.py --tenant-id sustainer-demo
  python tools\\cleanup_locations_v014.py --tenant-id sustainer-demo --apply --confirm sustainer-demo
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
ACTOR_UID = "tools/cleanup_locations_v014"
ACTOR_ROLE = "system"
ACTION = "cleanup_locations_v014"
OLD_FIELDS = ("region", "country")
LIST_FIELDS = ("regions", "states", "countries")


class Refused(Exception):
    pass


def check_allowed(project: str, tenant_id: str, apply: bool, confirm: str | None) -> None:
    """Every refusal in one place, so it can be tested without Google."""
    if project != ALLOWED_PROJECT:
        raise Refused(f"this tool is for {ALLOWED_PROJECT}, but GCP_PROJECT is '{project}'.")
    if tenant_id not in ALLOWED_TENANTS:
        raise Refused(f"'{tenant_id}' is not one of the tenants this release cleans ({', '.join(ALLOWED_TENANTS)}).")
    if apply and confirm != tenant_id:
        raise Refused(f"--apply needs --confirm {tenant_id} (the tenant id typed again).")


def has_lists(data: dict) -> bool:
    return all(isinstance(data.get(k), list) for k in LIST_FIELDS)


def plan(regulations: list[tuple[str, dict]]) -> list[dict]:
    """
    One row per regulation that still has an old field: {id, title, hidden,
    old: {field: value}, lists: {regions, states, countries} or None,
    action: "delete" | "not migrated"}. Regulations with no old field are
    left out. Pure.
    """
    rows = []
    for reg_id, data in sorted(regulations, key=lambda x: str((x[1] or {}).get("title") or "").lower()):
        data = data or {}
        old = {k: data[k] for k in OLD_FIELDS if k in data}
        if not old:
            continue
        ready = has_lists(data)
        rows.append({
            "id": reg_id,
            "title": str(data.get("title") or ""),
            "hidden": bool(data.get("hidden")),
            "old": old,
            "lists": {k: list(data[k]) for k in LIST_FIELDS} if ready else None,
            "action": "delete" if ready else "not migrated",
        })
    return rows


def _cut(text: str, width: int) -> str:
    return text if len(text) <= width else text[: width - 1] + "…"


def _list(values) -> str:
    return ", ".join(values) if values else "-"


def table(rows: list[dict]) -> str:
    """The printed table: the old texts to delete, beside the lists that stay."""
    head = ("Regulation", "Old region", "Old country", "Regions (kept)", "Countries (kept)", "Action")
    widths = (34, 16, 18, 24, 22, 14)
    lines = ["  ".join(h.ljust(w) for h, w in zip(head, widths)).rstrip(), "  ".join("-" * w for w in widths)]
    for r in rows:
        name = r["title"] + (" (removed)" if r["hidden"] else "")
        lists = r["lists"] or {}
        cells = (name, str(r["old"].get("region", "-") or "-"), str(r["old"].get("country", "-") or "-"),
                 _list(lists.get("regions")) if r["lists"] else "(no lists)",
                 _list(lists.get("countries")) if r["lists"] else "(no lists)", r["action"])
        lines.append("  ".join(_cut(c, w).ljust(w) for c, w in zip(cells, widths)).rstrip())
    return "\n".join(lines)


def report(regulations: list, rows: list[dict]) -> dict:
    return {
        "regulations": len(regulations),
        "to_clean": sum(1 for r in rows if r["action"] == "delete"),
        "not_migrated": [r["id"] for r in rows if r["action"] == "not migrated"],
        "already_clean": len(regulations) - len(rows),
    }


def backup(regulations: list[tuple[str, dict]], tenant_id: str, backup_dir: Path) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = backup_dir / f"{tenant_id}-locations-v014-{stamp}"
    target.mkdir(parents=True, exist_ok=False)
    with open(target / "regulations.jsonl", "w", encoding="utf-8") as fh:
        for reg_id, data in regulations:
            fh.write(json.dumps({"path": f"tenants/{tenant_id}/regulations/{reg_id}", "data": data},
                                default=lambda v: v.isoformat() if hasattr(v, "isoformat") else str(v)) + "\n")
    return target


def apply_rows(rows: list[dict], write: Callable[[str, dict, list], None], delete_marker) -> int:
    """
    For each row to clean, calls write(id, {field: delete_marker, ...}, [fields]).
    Only the old fields the record has are named; nothing else is written.
    Returns how many were written.
    """
    done = 0
    for r in rows:
        if r["action"] != "delete":
            continue
        fields = sorted(r["old"])
        write(r["id"], {k: delete_marker for k in fields}, fields)
        done += 1
    return done


def load(db, tenant_id: str) -> list[tuple[str, dict]]:
    tenant_ref = db.collection("tenants").document(tenant_id)
    return [(snap.id, snap.to_dict() or {}) for snap in tenant_ref.collection("regulations").stream()]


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
    from google.cloud import firestore

    from core.audit import write_with_audit
    from core.clients import db

    if not db.collection("tenants").document(args.tenant_id).get().exists:
        print(f"Refusing: tenant '{args.tenant_id}' does not exist in {GCP_PROJECT}.")
        return 2

    regulations = load(db, args.tenant_id)
    rows = plan(regulations)
    mode = "APPLY" if args.apply else "DRY RUN (nothing changed; add --apply --confirm <tenant id>)"
    print(f"[cleanup] {mode} - project {GCP_PROJECT}, tenant '{args.tenant_id}'\n")
    print(table(rows) if rows else "No regulation has the old region / country fields.")
    info = report(regulations, rows)
    print("\n" + json.dumps(info, indent=2))
    if info["not_migrated"]:
        print("[cleanup] the regulations marked 'not migrated' have no lists yet and are left alone; "
              "run tools\\migrate_regions_v013.py for this tenant first, then this tool again.")
    if not args.apply or not info["to_clean"]:
        if args.apply:
            print("[cleanup] nothing to change.")
        return 0

    target = backup(regulations, args.tenant_id, Path(args.backup_dir))
    print(f"[cleanup] backup written to {target}  (keep it out of git)")

    tenant_ref = db.collection("tenants").document(args.tenant_id)

    def write(reg_id: str, data: dict, fields: list) -> None:
        write_with_audit(tenant_id=args.tenant_id, doc_ref=tenant_ref.collection("regulations").document(reg_id),
                         data=data, actor_uid=ACTOR_UID, actor_role=ACTOR_ROLE, action=ACTION,
                         audit_after={"removedFields": fields})  # the delete marker can't be stored in the audit entry

    written = apply_rows(rows, write, firestore.DELETE_FIELD)
    left = [r for r in plan(load(db, args.tenant_id)) if r["action"] == "delete"]
    print(f"[cleanup] {written} regulation(s) cleaned; {len(left)} left to do.")
    print("[cleanup] done." if not left else "[cleanup] WARNING: some are not done; run again.")
    return 0 if not left else 1


if __name__ == "__main__":
    sys.exit(main())
