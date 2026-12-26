from dotenv import load_dotenv
load_dotenv()
import firebase_admin
from firebase_admin import credentials
import os
from core.deps import get_current_context, require_bu_write_access, require_admin_or_sme, RequestContext
from fastapi import FastAPI, Depends, HTTPException, UploadFile, File, BackgroundTasks
from pydantic import BaseModel
from typing import Optional
from firebase_admin import auth as firebase_auth
from core.users import create_user_and_get_reset_link
from core.tenancy import create_regulation, validate_regulation_payload, list_regulations
from core.storage import upload_document, BUCKET_NAME

from core.config import APP_COMMIT, APP_VERSION, cors_origins, init_firebase

# OPEN-11: the local key file, or the Cloud Run service's own identity.
init_firebase()

from fastapi.middleware.cors import CORSMiddleware
from core.deps import get_current_context, require_bu_write_access, require_admin_or_sme, RequestContext

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins(),  # OPEN-11: CORS_ORIGINS per environment
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    # Browsers ask permission (a CORS "preflight") before each API call from
    # the deployed site; cache the answer for 2 hours (Chrome's maximum)
    # instead of the 10-minute default. Saves ~0.4 s on most page loads (Oct 22).
    max_age=7200,
)


@app.get("/health")  # not /healthz: Cloud Run reserves some paths ending in "z"
def health():
    """
    Wake-up call (Oct 23). regulator-dev keeps no server running while idle,
    so the web app calls this the moment it opens: by the time someone has
    typed their password, the server has usually finished starting. Needs no
    token and reads no data, so it reveals nothing about any company.
    Also reports the release version and commit (T058).
    """
    return {"status": "ok", "version": APP_VERSION, "commit": APP_COMMIT}


@app.get("/me")
def whoami(ctx: RequestContext = Depends(get_current_context)):
    """
    Sanity endpoint â€” proves the middleware correctly decodes the token.
    T066 (Niranjan, Oct 27): also the person's name and email, so the app can
    show who is signed in next to their role.
    """
    snap = ctx.tenant_ref.collection("users").document(ctx.uid).get()
    person = (snap.to_dict() or {}) if snap.exists else {}
    return {
        "uid": ctx.uid,
        "tenant_id": ctx.tenant_id,
        "role": ctx.role,
        "businessUnitIds": ctx.business_unit_ids,
        "allBusinessUnits": ctx.all_business_units,  # v0.15.0 (T085)
        "displayName": person.get("displayName") or "",
        "email": person.get("email") or "",
    }


class AddUserRequest(BaseModel):
    email: str
    display_name: str = ""
    title: Optional[str] = ""
    role: str
    business_unit_ids: list[str] = []
    notes: Optional[str] = ""
    # v0.15.0 (T085, DL-24): "All Business Units" (any role; always on for
    # Admin/SME), and an SME's domains or "All domains" (the default).
    all_business_units: bool = False
    domains: list[str] = []
    all_domains: bool = True


@app.post("/users")
def add_user(
    payload: AddUserRequest,
    background_tasks: BackgroundTasks,
    ctx: RequestContext = Depends(get_current_context),
):
    """
    FR-0.4: Admin/SME add a new user via name, email, title, role, BU
    assignment, notes (title/notes confirmed against Srinivas's Add Users
    doc, 9/16 â€” role and multi-BU confirmed unchanged in the same reply).
    Gated like POST /business-units â€” a tenant-configuration action, not
    a write to an existing BU, so it uses require_admin_or_sme rather
    than require_bu_write_access.
    """
    require_admin_or_sme(ctx)

    if payload.role not in ("admin", "sme", "user"):
        raise HTTPException(status_code=400, detail=f"Invalid role '{payload.role}'.")

    # FR-0.4: User role must carry at least one specific BU (v0.15.0: or All);
    # Admin/SME get auto-scoped to all BUs by create_user() regardless of input.
    if payload.role == "user" and not payload.business_unit_ids and not payload.all_business_units:
        raise HTTPException(
            status_code=400,
            detail="User role requires at least one Business Unit assignment.",
        )
    if payload.role == "user" and payload.business_unit_ids and not payload.all_business_units:
        known = {d.id for d in ctx.tenant_ref.collection("businessUnits").stream()}
        unknown = [b for b in payload.business_unit_ids if b not in known]
        if unknown:
            raise HTTPException(status_code=400, detail=f"Unknown Business Unit: {', '.join(unknown)}.")

    try:
        uid, _ = create_user_and_get_reset_link(
            email=payload.email,
            tenant_id=ctx.tenant_id,
            role=payload.role,
            business_unit_ids=payload.business_unit_ids,
            display_name=payload.display_name,
            title=payload.title,
            notes=payload.notes,
            with_reset_link=False,  # T061: the invitation email carries the link
            all_business_units=payload.all_business_units,
            domains=payload.domains,
            all_domains=payload.all_domains or not payload.domains,
        )
    except firebase_auth.EmailAlreadyExistsError:
        raise HTTPException(
            status_code=409,
            detail=f"A user with email '{payload.email}' already exists.",
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # T061 (OPEN-16 part 1, approved Oct 26): the person gets a welcome email
    # with their own "Set my password" link. The link is made where the email
    # is sent and is never returned to the Admin's browser.
    from core.invitations import schedule_invitation
    schedule_invitation(background_tasks, ctx.tenant_id, uid, ctx.uid)
    return {
        "message": f"User '{payload.email}' created. Invitation email sent.",
        "uid": uid,
        "role": payload.role,
        "invitation": "sent",
    }    

@app.get("/users")
def list_users(ctx: RequestContext = Depends(get_current_context)):
    """
    Lists users in the CALLER's tenant only. ctx.tenant_ref is
    pre-scoped from the verified token â€” there is no parameter
    here a caller could manipulate to reach another tenant.
    """
    docs = ctx.tenant_ref.collection("users").stream()
    return [{"id": d.id, **d.to_dict()} for d in docs]

from core.tenancy import create_business_unit, list_business_units

@app.get("/business-units")
def get_business_units(ctx: RequestContext = Depends(get_current_context)):
    """
    Any authenticated role can view all Business Units in their own
    tenant (FR-0.2: viewing is tenant-wide for every role; only
    editing is BU-scoped).
    """
    return list_business_units(ctx.tenant_id)


@app.post("/business-units")
def post_business_unit(
    bu_code: str,
    label: str,
    ctx: RequestContext = Depends(get_current_context),
):
    """
    Creates a new Business Unit in the caller's tenant. Admin/SME only
    (FR-0.2/FR-0.3) â€” this is a tenant-configuration action, not a
    write to an existing BU, so it uses require_admin_or_sme rather
    than require_bu_write_access.
    """
    require_admin_or_sme(ctx)
    try:
        create_business_unit(ctx.tenant_id, bu_code, label)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return {"message": f"Business Unit '{bu_code}' created.", "code": bu_code, "label": label}    


class DocumentMetadata(BaseModel):
    """Shape returned by POST /regulations/upload-document â€” passed back
    in as-is when creating the regulation record."""
    file_name: str
    gcs_uri: str
    content_type: str
    size_bytes: int
    uploaded_by: str
    uploaded_at: str


class AddRegulationRequest(BaseModel):
    """
    Corrected against Srinivas's actual "Input form to Add Regulation"
    doc â€” NOT the frozen Requirements Document's FR-0.7, which drifted
    from this source and has been superseded for this field list.
    Dropped entirely (no FR-0.7 trace kept): cfr_citation, agency,
    regulatory_focus, compliance_dates, status, lifecycle_stage,
    source_url, tags.
    """
    title: str
    abbreviated_title: Optional[str] = ""
    due_date: str
    domain: str  # singular per the iWant doc's "Domain:" â€” not multi-select
    # v0.13.0 (DL-14 note, v1.9): lists. An "Other" region is its typed name;
    # states are kept only when the countries include the USA (core/locations.py).
    countries: Optional[list[str]] = None
    regions: Optional[list[str]] = None
    states: Optional[list[str]] = None
    # v0.14.0 (task 12): the v0.12 single `country` / `region` texts are no
    # longer accepted (ignored if sent, like any unknown field).
    business_unit_ids: list[str]  # v0.16.0 (T068): [] = a Generic regulation (core/generic.py)
    notes: Optional[str] = ""
    documents: Optional[list[DocumentMetadata]] = []
    # v0.13.0 (task 11; T074, DL-16): Yes unless a caller says No; the form no
    # longer shows the option.
    add_to_roadmap_dashboard: bool = True
    # T034 (M5, FR-5.1): ids of existing regulations the SME confirmed are different.
    confirmed_not_duplicate_of: list[str] = []
    # v0.14.0 (task 4b; DL-27): ids of earlier regulations this one relates to
    # (an amendment or later version), from the duplicate box's "Related"
    # note. Stored as relatedTo, with the confirmed ids above, so the screens
    # can show it directly below the earlier one.
    related_to: list[str] = []


@app.post("/regulations/upload-document")
async def upload_regulation_document(
    file: UploadFile = File(...),
    ctx: RequestContext = Depends(get_current_context),
):
    """
    Step 1 of the two-step add-regulation-with-document flow (same shape
    as any "upload then reference" pattern, reimplemented here on GCS â€”
    not a reuse of the torn-down Azure architecture). Returns metadata
    only; the frontend passes it back in AddRegulationRequest.documents
    on the actual POST /regulations call.

    Gated with require_admin_or_sme â€” matches every other Add Regulation
    action on this screen.
    """
    require_admin_or_sme(ctx)

    file_bytes = await file.read()
    try:
        metadata = upload_document(
            tenant_id=ctx.tenant_id,
            file_bytes=file_bytes,
            filename=file.filename,
            content_type=file.content_type or "application/octet-stream",
            actor_uid=ctx.uid,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return {
        "file_name": metadata["fileName"],
        "gcs_uri": metadata["gcsUri"],
        "content_type": metadata["contentType"],
        "size_bytes": metadata["sizeBytes"],
        "uploaded_by": metadata["uploadedBy"],
        "uploaded_at": metadata["uploadedAt"].isoformat(),
    }


@app.post("/regulations")
def add_regulation(
    payload: AddRegulationRequest,
    background_tasks: BackgroundTasks,
    ctx: RequestContext = Depends(get_current_context),
):
    """
    Corrected regulation-creation endpoint â€” see AddRegulationRequest's
    docstring for what changed and why. id/createdAt/lastUpdated remain
    always server-generated (FR-0.8, unaffected by this correction).

    Gated with require_admin_or_sme rather than require_bu_write_access:
    FR-0.6 only gives the `user` role status-update/upload/download
    rights on the Dashboard, not regulation creation, so this follows
    the same tenant-configuration-action pattern as POST /users and
    POST /business-units rather than a per-BU scope check.
    """
    require_admin_or_sme(ctx)

    payload_dict = payload.model_dump()
    # T034 (FR-5.1): not a regulation field; checked just before the save.
    duplicate_confirmations = payload_dict.pop("confirmed_not_duplicate_of", None) or []
    related_requested = payload_dict.pop("related_to", None) or []  # v0.14.0 (task 4b)
    
        # T009 hardening (NFR-1, NFR-2): document metadata comes from the
    # client, so it is never trusted as-is.
    #  - gcs_uri must sit inside THIS tenant's folder, otherwise a caller
    #    could attach another tenant's file to their own record.
    #  - uploaded_by is always the verified caller, never client-supplied.
    #  - documents: null is normalised to [] (previously a 500).
    tenant_prefix = f"gs://{BUCKET_NAME}/tenants/{ctx.tenant_id}/"
    payload_dict["documents"] = payload_dict.get("documents") or []
    for doc in payload_dict["documents"]:
        uri = doc["gcs_uri"]
        rest = uri[len(tenant_prefix):] if uri.startswith(tenant_prefix) else None
        if not rest or ".." in rest.split("/"):
            raise HTTPException(
                status_code=400,
                detail=f"Document '{doc['file_name']}' does not belong to this tenant.",
            )
        doc["uploaded_by"] = ctx.uid

    # v0.13.0: regions / states / countries lists (old single texts converted).
    from core.locations import from_request
    locations, location_errors = from_request(payload_dict)
    payload_dict.update(locations)

    from core.generic import clean_unit_ids  # v0.16.0 (T068)
    payload_dict["business_unit_ids"], unit_errors = clean_unit_ids(payload_dict["business_unit_ids"])

    errors = validate_regulation_payload(payload_dict) + location_errors + unit_errors
    if errors:
        raise HTTPException(status_code=400, detail=errors)

    # T034 (FR-5.1): a clear match must be confirmed before the save (409 otherwise).
    from core.duplicate_routes import record_duplicate_confirmation, require_duplicate_confirmation
    confirmed_not_duplicate = require_duplicate_confirmation(ctx, payload_dict, duplicate_confirmations)
    from core.duplicate_routes import resolve_related_to
    payload_dict["related_to"] = resolve_related_to(ctx, confirmed_not_duplicate, related_requested)

    record = create_regulation(
        tenant_id=ctx.tenant_id,
        payload=payload_dict,
        actor_uid=ctx.uid,
        actor_role=ctx.role,
    )
    # T025 (FR-3.1, DL-9): email alert, sent after the response;
    # skipped when the regulation is not on the Roadmap/Dashboard.
    record_duplicate_confirmation(ctx, record["id"], confirmed_not_duplicate)
    from core.alerts import schedule_regulation_added_alert
    schedule_regulation_added_alert(background_tasks, ctx.tenant_id, record["id"], ctx.uid)
    return record


@app.get("/regulations")
def get_regulations(ctx: RequestContext = Depends(get_current_context)):
    """
    T011 (FR-1.1, FR-1.4): lists regulations in the CALLER's tenant only,
    for the Roadmap (and later the Dashboard, T017). Viewing is tenant-wide
    for every role, so there is no role gate here; only editing is
    BU-scoped (FR-0.2). ctx.tenant_id comes from the verified token, so
    there is no parameter a caller could change to reach another tenant.
    """
    try:
        return [with_document_flags(r) for r in list_regulations(ctx.tenant_id)]
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


# T014: edit / remove regulation endpoints (core/regulation_routes.py)
from core.regulation_routes import router as regulation_edit_router
app.include_router(regulation_edit_router)

# T020: saved Dashboard view routes (core/preference_routes.py); GET /regulations
# document flags (core/regulation_routes.py).
from core.regulation_routes import with_document_flags
from core.preference_routes import router as preference_router
app.include_router(preference_router)


# T015 (NFR-4): gzip responses over 1 KB; GET /regulations is ~770 KB at 2,000 records
from fastapi.middleware.gzip import GZipMiddleware
app.add_middleware(GZipMiddleware, minimum_size=1000)


# Srinivas, Oct 24 (US), item 7: rename Business Units (core/business_unit_routes.py)
from core.business_unit_routes import router as business_unit_router
app.include_router(business_unit_router)

# T061: resend the invitation email (core/user_routes.py)
from core.user_routes import router as user_router
app.include_router(user_router)

# T028 (M4): AI status and usage (core/ai_routes.py)
from core.ai_routes import router as ai_router
app.include_router(ai_router)

# T029 (M4): AI summary of one regulation (core/summary_routes.py)
from core.summary_routes import router as summary_router
app.include_router(summary_router)

#T031
from core.insight_routes import router as insight_router
app.include_router(insight_router)

# T034 (M5): duplicate check on Add Regulation (core/duplicate_routes.py)
from core.duplicate_routes import router as duplicate_router
app.include_router(duplicate_router)

# T035 (M5): classification help on Add Regulation (core/classify_routes.py)
from core.classify_routes import router as classify_router
app.include_router(classify_router)
