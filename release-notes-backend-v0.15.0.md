## v0.15.0 — All Business Units and SME domains; Edit person; emails by unit and domain; status-change email

Weekly release 3 of 8 (DL-30). Tasks T085, T071, T072. Deploy this before the frontend. Run `tools/migrate_people_v015.py` for each tenant first (see Notes).

### Added
- **"All Business Units" and SME domains** (T085; DL-24 (1)).
  - A person's directory record (`tenants/{t}/users/{uid}`) can now have `allBusinessUnits`, and an SME's record can have `allDomains` or `domains`.
  - Admin and SME always have `allBusinessUnits: true` (DL-2). Their `businessUnitIds` still lists today's units, for older readers.
  - A User has `allBusinessUnits: true` or at least one unit. Admins and Users have no domains.
  - Sign-in claims carry `allBusinessUnits`. Domains are never in the claims, because they don't decide access (R1).
  - **`core/people.py`** is the one place that decides who covers a unit or a domain, and who gets which email. Domain names are compared without regard to case or spacing. An SME record from before v0.15.0, with neither field, counts as "All domains".
  - `require_bu_write_access` lets a User with All update every unit, including units added later. `/me` returns `allBusinessUnits`.
- **`PATCH /users/{uid}`: Edit person** (T071; DL-13 (3), DL-24 (1)(4)).
  - **Who can call it:** Admin and SME. A User gets 403. A removed person, or one from another company, gets 404.
  - **What it takes:** any of `role`, `business_unit_ids`, `all_business_units`, `domains`, `all_domains`. Fields that aren't sent keep their value.
  - **Checks:** units must be the company's; a User needs a unit or All; an SME needs a domain or All (at most 50, each up to 80 characters); domains are dropped for other roles.
  - **R7:** "You can't change your own role. Ask another Admin or SME." and "This is the company's only Admin. Make someone else an Admin first."
  - **Writing:** the directory record and one audit entry (`update_person`, before and after) go together through `write_with_audit`, then the claims are set. If the claims can't be set, the record is put back and the call returns 503.
  - **Timing:** the person's screens follow at their next sign-in or within an hour; their emails follow at once (R6).
- **`POST /users`** takes `all_business_units`, `domains` and `all_domains` (default All domains for an SME).
- **"Status changed" email** (T072; DL-15 (6), DL-24 (2)).
  - **When:** sent after a save that changes a unit's status value. A save with only a note or a document sends nothing (R5).
  - **Who gets it:** that unit's Users (named or All), the SMEs whose domains include the regulation's domain, and every Admin. Never the person who made the change. The personal off-switch is respected. Nothing is sent for a removed regulation or one not on the Dashboard (DL-9).
  - **Subject:** `[Regulator] Status changed: <name> — <Unit>: Pending → Action needed`.
  - **Body** (template v1.1 style): the old and new status, the unit, due date, domain, the note and documents saved with the change, who changed it and when, and the Dashboard link.
  - **Plumbing:** new dispatch event `regulation.status_changed` (Pub/Sub worker and inline mode). Alerts Log type `bu_status_changed`, with `buCode`, `statusBefore` and `statusAfter`.
- **`tools/migrate_people_v015.py`:** gives existing people the new fields.
  - Admin and SME get `allBusinessUnits: true`. SMEs with no domain fields get `allDomains: true`, so no SME loses an email. Users are left as they are.
  - Each changed person's sign-in claims are set to match.
  - Same safety as before: dry run by default, `--apply --confirm <tenant>`, backup first, regulator-dev and the three named tenants only, one audit entry per person, can be run twice.
- **`tools/send_test_alert.py --status`** previews the "Status changed" email (with `--save` or `--to`).

### Changed
- **"New regulation" and "Regulation updated" emails go to the people the regulation concerns** (DL-24 (2)(3); R2–R4).
  - **Admins:** every email.
  - **SMEs:** emails for the regulation's domain, or every email with "All domains".
  - **Users:** emails for any of the regulation's units, or every email with All. A regulation with no unit still reaches every User until T068.
  - People left out are listed in the Alerts Log as `skippedNotInScope`. The personal on/off setting, removed people and one email per address are unchanged.
  - The footer now reads "Sent to the people at <company> whose Business Units or domains include this regulation, with email alerts on…".
- **Daily summaries** (`contacts_by_unit`) count a User with All as covering every unit. The invitation email says "all Business Units" for All.
- `update_user_role` is replaced by `apply_person_scope` (it had no callers).

### Tests
- **New:**
  - `test_people_unit.py`: units, domains, the email matrix, scope checks, R7, write access with All.
  - `test_migrate_people_v015.py`.
  - `test_user_edits.py` (server): Add User with All and SME domains; change units, role and domains; User→SME→User; checks; R7; 403; 404 including another company's person.
  - Status email (`test_alerts_unit.py`, `test_alerts.py`); `regulation.status_changed` in the worker (`test_deploy_dispatch.py`).
- **Updated:** the alert test company's Users now have units, as every real User does.
- **Unit tests:** 341 passed on Dec 19. The server tests run against the local server and emulator as before.

### Notes
- **Order on release day:**
  1. Run the migration dry run for each tenant.
  2. Apply it for each tenant.
  3. Deploy the backend.
  4. Deploy the frontend.
- **Before the migration runs**, the server already treats every Admin and SME as covering all units, and an SME with no domain fields as "All domains". Nothing breaks if the migration runs a little later.
- **Rollback to v0.14.0 is safe:** it ignores the new fields.
