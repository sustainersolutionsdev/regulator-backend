"""
core/user_routes.py - Users / Directory actions beyond Add Users.

POST /users/{uid}/resend-invitation (T061, approved Oct 26): Admin/SME send
a fresh invitation email to someone who missed it or whose 1-hour link
expired. Only for people in the caller's own company who haven't been
removed; anything else gets the same 404 (NFR-1).
"""
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException

from core.deps import RequestContext, get_current_context, require_admin_or_sme
from core.invitations import schedule_invitation

router = APIRouter()


@router.post("/users/{uid}/resend-invitation")
def resend_invitation(
    uid: str,
    background_tasks: BackgroundTasks,
    ctx: RequestContext = Depends(get_current_context),
):
    require_admin_or_sme(ctx)
    snap = ctx.tenant_ref.collection("users").document(uid).get()
    person = (snap.to_dict() or {}) if snap.exists else {}
    if not snap.exists or person.get("hidden") or not person.get("email"):
        raise HTTPException(status_code=404, detail="User not found.")
    schedule_invitation(background_tasks, ctx.tenant_id, uid, ctx.uid, resend=True)
    return {"message": f"Invitation email sent to {person['email']}.", "uid": uid}


# --- v0.15.0 (T071, DL-13 (3), DL-24 (1)(4)): edit a person --------------------------

from typing import Optional  # noqa: E402

from pydantic import BaseModel  # noqa: E402

from core.audit import write_with_audit  # noqa: E402
from core.people import has_all_domains, has_all_units, scope_fields  # noqa: E402


class UpdatePersonRequest(BaseModel):
    """Any of these; what isn't sent keeps its value."""
    role: Optional[str] = None
    business_unit_ids: Optional[list[str]] = None
    all_business_units: Optional[bool] = None
    domains: Optional[list[str]] = None
    all_domains: Optional[bool] = None


SCOPE_KEYS = ("role", "businessUnitIds", "allBusinessUnits", "domains", "allDomains")


def plan_person_update(current: dict, changes: dict, known_units: set, *, uid: str, actor_uid: str,
                       other_admins: int) -> tuple[dict, list[str]]:
    """
    The person's new scope fields, or errors. Pure.
      changes: the request's fields that were sent.
      other_admins: live Admins in the company other than this person.
    Rules (brief R7): nobody changes their own role; the last Admin keeps
    the Admin role.
    """
    role = changes.get("role", current.get("role"))
    errors = []
    if role != current.get("role"):
        if uid == actor_uid:
            errors.append("You can't change your own role. Ask another Admin or SME.")
        if current.get("role") == "admin" and other_admins == 0:
            errors.append("This is the company's only Admin. Make someone else an Admin first.")

    units = changes.get("business_unit_ids", current.get("businessUnitIds") or [])
    all_units = changes.get("all_business_units")
    if all_units is None:
        all_units = has_all_units(current) if "business_unit_ids" not in changes else False
    domains = changes.get("domains", current.get("domains") or [])
    all_domains = changes.get("all_domains")
    if all_domains is None:
        # An SME keeps their domains; someone becoming an SME starts with All.
        all_domains = has_all_domains(current) if current.get("role") == "sme" and "domains" not in changes else not domains

    fields, scope_errors = scope_fields(role, units, all_units, domains, all_domains, known_units)
    return fields, errors + scope_errors


@router.patch("/users/{uid}")
def update_person(uid: str, payload: UpdatePersonRequest, ctx: RequestContext = Depends(get_current_context)):
    """
    Admin/SME change a person's role, Business Units (or All) and, for an
    SME, domains (or All). Audited (one entry). The person's screens follow
    at their next sign-in or within an hour; their emails follow at once
    (brief R6). Another company's person, or a removed one: 404 (NFR-1).
    """
    require_admin_or_sme(ctx)
    ref = ctx.tenant_ref.collection("users").document(uid)
    snap = ref.get()
    current = (snap.to_dict() or {}) if snap.exists else {}
    if not snap.exists or current.get("hidden"):
        raise HTTPException(status_code=404, detail="User not found.")

    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status_code=400, detail="No fields to update.")

    known = {d.id for d in ctx.tenant_ref.collection("businessUnits").stream()}
    other_admins = sum(
        1 for d in ctx.tenant_ref.collection("users").where("role", "==", "admin").stream()
        if d.id != uid and not (d.to_dict() or {}).get("hidden")
    )
    fields, errors = plan_person_update(current, changes, known, uid=uid, actor_uid=ctx.uid,
                                        other_admins=other_admins)
    if errors:
        raise HTTPException(status_code=400, detail=errors)

    before = {k: current.get(k) for k in SCOPE_KEYS}
    if all(before.get(k) == fields.get(k) for k in SCOPE_KEYS):
        return {"id": uid, **current}  # nothing changed

    from core.users import apply_person_scope

    write_with_audit(
        tenant_id=ctx.tenant_id, doc_ref=ref, data=fields, actor_uid=ctx.uid, actor_role=ctx.role,
        action="update_person", audit_after={"before": before, "after": fields},
    )
    try:
        apply_person_scope(ctx.tenant_id, uid, fields)
    except Exception:  # noqa: BLE001 - put the directory back so the two never disagree
        from google.cloud import firestore
        ref.set({k: current[k] if k in current else firestore.DELETE_FIELD for k in SCOPE_KEYS}, merge=True)
        raise HTTPException(status_code=503, detail="Couldn't save the change. Please try again.")
    return {"id": uid, **current, **fields}
