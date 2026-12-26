## v0.16.0 — Generic regulations; the AI summary of what's in view

Weekly release 4 of 8 (DL-30). Tasks T068, T086. Deploy this before the frontend. No data migration.

### Added
- **Generic regulations** (T068; DL-15 (7)). `core/generic.py` holds the rules.
  - `POST /regulations` and `PATCH /regulations/{id}` accept `business_unit_ids: []`. The regulation is then Generic. The field must still be sent on Add (422 if missing), and `null` is refused on Edit, so nothing becomes Generic by accident.
  - Its one status is `buStatuses["GENERIC"]`, set through `PATCH /regulations/{id}/bu-status/GENERIC`. Any User of the company can set it. On a regulation with units it answers 400. Documents work the same way (`bu_code=GENERIC`).
  - `GENERIC` can't be the code of a real Business Unit, or be sent in `business_unit_ids`.
- **Changing between Generic and units.** The statuses that no longer apply leave the record in the same transaction as the edit.
  - Each one gets a closing entry in the activity history (`event`: `generic_to_units` or `units_to_generic`).
  - `GET /regulations/{id}/activity` then also returns the earlier entries, marked `earlier`.
  - The audit entry keeps the old statuses in `before` and lists what was cleared (`statusesCleared`).
  - Switching back never brings an old status back.
- **Status filter on `POST /insights/summary`** (T086; DL-22), matched as on the Dashboard. The Roadmap sends its window as `dueFrom` / `dueTo`.

### Changed
- **Emails for a Generic regulation** (settles reading R4): every User, the SMEs whose domains match, and the Admins. "Status changed" goes to the same people, never the person who changed it. The email says "Generic" and who it was sent to.
- **Insights, chart notes and AI summaries** count and name Generic as one unit, "Generic (all Business Units)", with `contactNote: "everyone in the company"` in place of names.
- **Duplicate check:** a new Generic regulation is no longer told to "add that unit" to an existing one.
- "No Business Unit statuses are…" now reads "No regulation statuses are…".

### Unchanged
- **AI prompts and their versions**, and the summary limits (every red entry up to 40, about 900 words, the rest named). Saved summaries stay valid.
- **The per-status summary groups** are still accepted, until v0.17.0.

### Tests
- **New:** `test_generic_unit.py`, `test_generic_regulations.py` (server).
- **Updated:** an empty unit list is now valid, so the two tests that expected a 400 check the missing and null cases instead; the email matrix has Generic rows.
- **581 passed** (546 in v0.15.0), against an in-memory stand-in for Firestore, Firebase sign-in and Storage. The full run against the local server is part of the release steps.

### Notes
- **Rollback to v0.15.0 is safe for the data.** While rolled back, a Generic regulation shows no unit and its status can't be updated.
