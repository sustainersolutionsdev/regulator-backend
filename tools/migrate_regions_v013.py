"""
tools/migrate_regions_v013.py - v0.13.0, tasks 1-2: turn each regulation's
single `region` and `country` texts into the `regions`, `states` and
`countries` lists (decision register v1.9, note on DL-14; November feedback
7, 16b, 19, 21, 25b, 27a).

Mapping (core/locations.py map_legacy_region / map_legacy_country; until
v0.14.0 the server also used it to read a record not converted yet - from
v0.14.0 that conversion, legacy_locations, lives only here):
  region   APJ, Asia -> Asia
           EU, EMEA, Europe, UK -> Europe
           North America -> North America
           Latin America -> South America
           Americas -> North America and South America
           a US state (name or code, e.g. "CA") -> `states`, plus North America
           anything else -> an Other region, kept as typed
  country  each name, code or short form -> its name on the standard list
           ("United States", "US" -> "USA"); anything not on the list is
           kept as typed and listed at the end of the run.
           A state in the region also adds the USA, so the State field shows it.

What it writes, per regulation: `regions`, `states`, `countries`, through
write_with_audit (one audit entry each, NFR-2). The old `region` and
`country` texts are left in place for one release, so redeploying v0.12.1
still works; nothing reads them from v0.13.0 on, and v0.14.0 removes them.
`lastUpdated` is not touched (this is not a person's edit) and no alert
email is sent. A regulation that already has the lists is skipped, so the
tool can be run twice.

Safety (same pattern as tools/reset_demo_tenant.py):
  - dry run by default: prints the before -> after table, changes nothing;
  - refuses any project other than regulator-dev;
  - refuses any tenant other than sustainer-demo, test-tenant-001 and
    test-tenant-002;
  - --apply also needs --confirm <tenant id>, typed again;
  - before changing anything, backs up every regulation of the tenant as
    JSON to --backup-dir (default %USERPROFILE%\\regulator-backups). Keep the
    backup out of git.

Usage (PowerShell, backend venv active, from the regulator-backend folder):
  python tools\\migrate_regions_v013.py --tenant-id sustainer-demo
  python tools\\migrate_regions_v013.py --tenant-id sustainer-demo --apply --confirm sustainer-demo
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

from core.locations import USA, map_legacy_country, map_legacy_region  # noqa: E402


def legacy_locations(reg: dict) -> dict:
    """
    {regions, states, countries, unmatchedCountries} for a record that still
    has `region` / `country` texts. A state found in the region also puts the
    USA in the countries, so the State field shows it.
    (In core/locations.py until v0.14.0, task 12; kept here for this tool.)
    """
    regions, states = map_legacy_region(reg.get("region"))
    countries, unmatched = map_legacy_country(reg.get("country"))
    if states and USA not in countries:
        countries = [*countries, USA]
    return {"regions": regions, "states": states, "countries": countries, "unmatchedCountries": unmatched}

ALLOWED_PROJECT = "regulator-dev"
ALLOWED_TENANTS = ("sustainer-demo", "test-tenant-001", "test-tenant-002")
ACTOR_UID = "tools/migrate_regions_v013"
ACTOR_ROLE = "system"
ACTION = "migrate_regions_v013"
LIST_FIELDS = ("regions", "states", "countries")


class Refused(Exception):
    pass


def check_allowed(project: str, tenant_id: str, apply: bool, confirm: str | None) -> None:
    """Every refusal in one place, so it can be tested without Google."""
    if project != ALLOWED_PROJECT:
        raise Refused(f"this tool is for {ALLOWED_PROJECT}, but GCP_PROJECT is '{project}'.")
    if tenant_id not in ALLOWED_TENANTS:
        raise Refused(f"'{tenant_id}' is not one of the tenants this release migrates ({', '.join(ALLOWED_TENANTS)}).")
    if apply and confirm != tenant_id:
        raise Refused(f"--apply needs --confirm {tenant_id} (the tenant id typed again).")


def is_migrated(data: dict) -> bool:
    return all(isinstance(data.get(k), list) for k in LIST_FIELDS)


def plan(regulations: list[tuple[str, dict]]) -> list[dict]:
    """
    One row per regulation: {id, title, hidden, before: {region, country},
    after: {regions, states, countries}, unmatched, skip}. Pure.
    """
    rows = []
    for reg_id, data in sorted(regulations, key=lambda x: str((x[1] or {}).get("title") or "").lower()):
        data = data or {}
        row = {
            "id": reg_id,
            "title": str(data.get("title") or ""),
            "hidden": bool(data.get("hidden")),
            "before": {"region": str(data.get("region") or ""), "country": str(data.get("country") or "")},
        }
        if is_migrated(data):
            row.update(after={k: list(data.get(k) or []) for k in LIST_FIELDS}, unmatched=[], skip=True)
        else:
            found = legacy_locations(data)
            row.update(after={k: found[k] for k in LIST_FIELDS}, unmatched=found["unmatchedCountries"], skip=False)
        rows.append(row)
    return rows


def _cut(text: str, width: int) -> str:
    return text if len(text) <= width else text[: width - 1] + "…"


def _list(values: list[str]) -> str:
    return ", ".join(values) if values else "-"


def table(rows: list[dict]) -> str:
    """The printed before -> after table, one regulation per line."""
    head = ("Regulation", "Region before", "Regions after", "States after", "Country before", "Countries after")
    widths = (34, 16, 26, 22, 18, 22)
    lines = ["  ".join(h.ljust(w) for h, w in zip(head, widths)).rstrip(), "  ".join("-" * w for w in widths)]
    for r in rows:
        name = r["title"] + (" (removed)" if r["hidden"] else "") + (" [already done]" if r["skip"] else "")
        cells = (name, r["before"]["region"] or "-", _list(r["after"]["regions"]), _list(r["after"]["states"]),
                 r["before"]["country"] or "-", _list(r["after"]["countries"]))
        lines.append("  ".join(_cut(c, w).ljust(w) for c, w in zip(cells, widths)).rstrip())
    return "\n".join(lines)


def report(rows: list[dict]) -> dict:
    todo = [r for r in rows if not r["skip"]]
    unmatched = sorted({u for r in todo for u in r["unmatched"]})
    others = sorted({v for r in todo for v in r["after"]["regions"]
                     if v not in ("North America", "South America", "Europe", "Asia", "Africa")})
    return {"regulations": len(rows), "to_change": len(todo), "already_done": len(rows) - len(todo),
            "countries_not_on_the_list": unmatched, "other_regions": others}


def backup(regulations: list[tuple[str, dict]], tenant_id: str, backup_dir: Path) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = backup_dir / f"{tenant_id}-regions-v013-{stamp}"
    target.mkdir(parents=True, exist_ok=False)
    with open(target / "regulations.jsonl", "w", encoding="utf-8") as fh:
        for reg_id, data in regulations:
            fh.write(json.dumps({"path": f"tenants/{tenant_id}/regulations/{reg_id}", "data": data},
                                default=lambda v: v.isoformat() if hasattr(v, "isoformat") else str(v)) + "\n")
    return target


def apply_rows(rows: list[dict], write: Callable[[str, dict], None]) -> int:
    """Writes the three lists for every row not yet done. Returns how many were written."""
    done = 0
    for r in rows:
        if r["skip"]:
            continue
        write(r["id"], {k: r["after"][k] for k in LIST_FIELDS})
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
    from core.audit import write_with_audit
    from core.clients import db

    if not db.collection("tenants").document(args.tenant_id).get().exists:
        print(f"Refusing: tenant '{args.tenant_id}' does not exist in {GCP_PROJECT}.")
        return 2

    regulations = load(db, args.tenant_id)
    rows = plan(regulations)
    mode = "APPLY" if args.apply else "DRY RUN (nothing changed; add --apply --confirm <tenant id>)"
    print(f"[migrate] {mode} - project {GCP_PROJECT}, tenant '{args.tenant_id}'\n")
    print(table(rows))
    info = report(rows)
    print("\n" + json.dumps(info, indent=2))
    if info["countries_not_on_the_list"]:
        print("[migrate] the countries above are kept as typed; fix them on the Roadmap Edit panel if needed.")
    if not args.apply or not info["to_change"]:
        if args.apply:
            print("[migrate] nothing to change.")
        return 0

    target = backup(regulations, args.tenant_id, Path(args.backup_dir))
    print(f"[migrate] backup written to {target}  (keep it out of git)")

    tenant_ref = db.collection("tenants").document(args.tenant_id)

    def write(reg_id: str, data: dict) -> None:
        write_with_audit(tenant_id=args.tenant_id, doc_ref=tenant_ref.collection("regulations").document(reg_id),
                         data=data, actor_uid=ACTOR_UID, actor_role=ACTOR_ROLE, action=ACTION)

    written = apply_rows(rows, write)
    left = [r for r in plan(load(db, args.tenant_id)) if not r["skip"]]
    print(f"[migrate] {written} regulation(s) changed; {len(left)} left to do.")
    print("[migrate] done." if not left else "[migrate] WARNING: some are not done; run again.")
    return 0 if not left else 1


if __name__ == "__main__":
    sys.exit(main())
