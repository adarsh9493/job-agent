# Guided Questionnaire Backend Services (Phase 2)

Phase 2 adds the backend service and thin local HTTP API for the guided Application Profile
Questionnaire. It builds on the Phase 1 catalog and Answer Bank metadata model and deliberately does
not redesign the frontend or implement semantic question matching.

## Files

- `scripts/services/questionnaire_service.py` — questionnaire retrieval, answer validation,
  source-of-truth integration, skip/progress persistence, review/approval helpers, and stale-catalog
  detection.
- `scripts/services/ui_api_service.py` — thin `/api/questionnaire...` endpoints over the service.
- `scripts/runtime/profile_paths.py` — `questionnaire_progress_path(root)` resolves
  `<profile>/career/answers/questionnaire-progress.json`.
- `scripts/services/answer_bank_service.py` — `attach_answer_metadata(...)` merges catalog metadata
  into existing answers without changing answer values when appropriate.

The shared catalog remains read-only at `scripts/services/question_catalog.json`; personal answers
remain in the Answer Bank schema v1 at `career/answers/answers-bank.json`.

## Service API

### Catalog/question retrieval

- `list_categories(catalog=None)` / `get_categories(...)` — all categories in deterministic
  `order` order with question/onboarding counts.
- `grouped_questions(root=None, onboarding_only=False, apply_conditions=True, include_empty=True,
  catalog=None)` — categories with their questions and current questionnaire state. Defaults apply
  conditional visibility; pass `apply_conditions=False` for raw catalog listing.
- `category_questions(category_id, root=None, onboarding_only=False, apply_conditions=True,
  catalog=None)` — questions for one category in deterministic order; raises `QuestionnaireError`
  for unknown category.
- `onboarding_questions(root=None, catalog=None, apply_conditions=True)` — onboarding-suitable
  questions grouped by category; excludes employer-specific questions and unsatisfied conditionals.
- `get_question(question_id, root=None, catalog=None, include_state=True)` — catalog question plus
  current state (or raw definition with `include_state=False`), or `None`.
- `get_catalog_question(question_id, catalog=None)` — raw read-only catalog definition.
- `get_question_state(question_id, root=None, catalog=None)` — state for one question or `None`.
- `get_answer(question_id, ...)` / `review_answer(question_id, ...)` — state merged with definition.
- `question_is_available(question_id, root=None, catalog=None)` / `condition_satisfied(question,
  ctx)` — evaluate conditional prerequisites against authoritative/saved values.

Every merged question exposes catalog fields plus state fields:
`status`/`state` (`not_answered`, `answered_needs_review`, `answered_approved`,
`answered_from_profile`, `skipped`, `requires_confirmation`), `answered`, `skipped`,
`requires_review`, `requires_confirmation`, `approved`, `origin` (`answer_bank`/`profile`/
`preferences`), `source`, `answer`, `value`/`structured_value`, `display_value`,
`from_source_of_truth`, `authoritative_source`, `available`, `catalog_aligned`, `stale_reasons`,
and duplicate-entry diagnostics.

### Answer validation and persistence

- `validate_answer_value(question_or_question_id, value)` — validates/normalizes a value against the
  catalog answer type and choices; returns `{"valid", "errors", "answer", "value"}` where `answer`
  is the display string and `value` is the structured JSON value.
  - `boolean`: bool or yes/no/true/false strings -> display Yes/No, structured bool.
  - `text`/`location`: non-empty string (max 5000 characters).
  - `numeric`: finite integer/float or numeric string.
  - `date`: ISO `YYYY-MM-DD`.
  - `range`: `{"min": n, "max": n}`, `[n, n]`, or `"n - n"`; min <= max.
  - `single_choice`: choice value or label; returns canonical value + display label.
  - `multi_choice`: list/tuple or comma-separated choice values; canonical ordered list + labels.
- `save_answer(question_id, value, root=None, catalog=None, source="onboarding",
  scope="global", confirm=None/confirmed=None/explicit_confirmation=None)` — creates or updates a
  catalog answer. New/edited answers are `needs_review` (or `restricted` when sensitivity/policy
  requires); saves `source="onboarding"`, `question_id`, catalog version, category/type/sensitivity/
  reuse policy, explicit-confirmation policy, and structured value. Existing aliases/canonical
  entries are linked instead of duplicated. Saving the same value preserves approval status where
  metadata is already aligned. Restricted/catalog-policy-confirmation answers require an explicit
  boolean confirmation signal on every save/update (API: `confirm`, `confirmed`, or
  `explicit_confirmation`); missing/invalid/conflicting confirmation is rejected with
  `explicit_confirmation_required` or `invalid_confirmation` without writing. Restricted answers
  remain `restricted` and never become reusable regardless of confirmation; ordinary non-sensitive
  answers do not require confirmation.
- `update_answer(question_id, value, ...)` — requires an existing answer and the same explicit
  confirmation rules as `save_answer` for restricted questions; edits through the Answer Bank reset
  approval unless the value is unchanged; profile/preferences-backed edits update their
  authoritative field.
- `clear_answer(question_id, root=None, catalog=None, profile_update=True)` — explicitly clears an
  Answer Bank answer (deleting the entry/metadata) and skipped state, or clears a simple writable
  profile/preferences field; does not clear structured profile sections. Clearing a compensation
  answer only deletes the Answer Bank entry and never mutates salary preferences.
- `skip_question(question_id, root=None, catalog=None)` — persists skipped state without creating an
  Answer Bank answer; refuses to skip an already answered question or overwrite malformed progress.
- `unskip_question(...)` / `reopen_question(...)` — returns a skipped question to `not_answered`.
- Scope/source enforcement: `scope="application"` and non-onboarding sources are rejected by the
  questionnaire writer and never enter the global Answer Bank.

### Source-of-truth integration

Catalog questions with `profile_source` are exposed as `answered_from_profile` with clear
`origin`/`source`/`authoritative_source` and `from_source_of_truth: true`; no Answer Bank duplicate
is created automatically.

- `identity.*` and simple `preferences.*` fields: reads from `profile_service`/`preferences_service`;
  explicit saves/clears update the authoritative profile/preferences via those services while
  preserving unrelated profile data.
- Structured profile sections (`education`, `experience`, `skills`, `projects`,
  `certifications`): read-through from confirmed profile only when the catalog answer type is
  free-text. Structured list data is never presented as a numeric, boolean, choice, date, range, or
  location answer; such unsupported mappings stay unanswered with `source_mapping_supported=false`,
  an explanatory `source_mapping_error`, and snapshot warnings instead of inferring values. Direct
  questionnaire writes/clears return `source_of_truth_requires_profile_edit` instead of overwriting
  or creating conflicting copies.
- Legal/immigration/work-authorization, compensation, and voluntary demographic questions never use
  profile sources; existing profile/preferences data does not auto-populate them. Compensation
  answers are never derived from `preferences.salary_floor` or `preferences.salary_expectations`,
  and saving/clearing a compensation questionnaire answer never mutates those preferences. Missing/
  ambiguous values stay unanswered for the user rather than being inferred.
- Invalid/missing `profile.json` disables profile/preferences source lookups and returns a safe
  error on authoritative writes without overwriting the malformed file.

### Progress management and persistence

Progress is calculated from actual Answer Bank/source state rather than a fixed formula.

States:
- `not_answered` — no answer/source value and not skipped.
- `answered_needs_review` — Answer Bank answer with `needs_review` status.
- `answered_approved` — explicitly approved reusable Answer Bank answer (non-sensitive only).
- `answered_from_profile` — existing authoritative profile/preferences value (not restricted
  questions, and not unsupported structured mappings).
- `skipped` — persisted skip state; never counted as answered.
- `requires_confirmation` — restricted/legal/immigration/compensation/demographic answer requiring
  explicit per-application confirmation.
- `conditional_unavailable` — a saved answer whose conditional prerequisite is currently false; the
  stored answer is preserved for review, never counted as answered/ready, marked stale and
  non-reusable. Conditional approvals are bound to a stored `approval_dependency` (parent question
  ID, condition satisfaction, parent value fingerprint, catalog version); changing the parent value
  or dependency revokes approval. Reactivation requires explicit re-approval/re-confirmation.
  Parent mutations and conditional invalidation are coordinated transactionally: profile/
  preferences writes invalidate before releasing the `profile.json` lock and roll back the parent
  change if invalidation fails; Answer Bank parent mutations reconcile stale conditional approvals
  inside the Answer Bank lock. Application reuse, list/summary/matching, review, stale detection,
  and progress all revalidate the current condition and dependency. Direct out-of-band filesystem
  edits are outside the service lock guarantee: a currently mismatched dependency is rejected
  fail-closed, but a transient external false→true edit that restores the exact previously approved
  value without any service observing the false state cannot be detected without a durable change
  journal/watcher and remains a documented limitation. Lock order is `profile.json` → Answer Bank
  JSON; Answer Bank-only writes and progress writes never acquire the profile lock.

`progress(root=None, onboarding_only=True, apply_conditions=True, catalog=None)` /
`get_progress(...)` returns:
- `catalog_version`, `schema_version`, `total`, `answered`, `ready_count`,
- per-state counts (`not_answered`, `skipped`, `answered_needs_review`, `answered_approved`,
  `answered_from_profile`, `requires_confirmation`, `conditional_unavailable`, plus `counts` map),
- per-category counts, per-question state list, informational `complete` flag (never a Job Agent
  usage gate), `stale_answers`, and `warnings`.

Persistence:
- `career/answers/questionnaire-progress.json` schema:
  ```json
  {
    "schema_version": 1,
    "catalog_version": "1.0.0",
    "updated_at": "YYYY-MM-DD",
    "skipped": {
      "question_id": {"skipped_at": "YYYY-MM-DD", "catalog_version": "1.0.0"}
    }
  }
  ```
- Writes are atomic (`storage.write_json` with a bounded cross-thread/cross-process sidecar lock);
  reads never rewrite malformed files.
- Partial completion, reload/restart restoration, revisiting skipped questions, editing prior
  answers, and catalog-change recalculation use actual persisted Answer Bank/profile/preferences and
  progress files.
- Malformed profile/Answer Bank/progress files are reported in `warnings`; mutations fail safely or
  leave malformed files untouched.

### Review, approval, and alignment

- `review_answers(root=None, category_id=None, include_skipped=True, include_profile=False,
  catalog=None)` / `answers_by_category(...)` — saved Answer Bank answers grouped by category;
  `include_profile=True` adds profile/preferences-backed state. Returns categories, flat `answers`,
  `count`, warnings. Profile values are not counted as saved Answer Bank answers by default.
  Conditionally unavailable answers are shown with `status="conditional_unavailable"` and clear
  `available=false`/`conditional_invalid=true`/`stale_reasons` rather than as approved.
- `approve_answer(question_id, root=None, catalog=None)` — approves a catalog-linked Answer Bank
  answer only when authoritative catalog/privacy policy permits and any prerequisite condition is
  currently satisfied; rejects restricted/sensitive and profile-source entries. Every Answer Bank
  approval revalidates authoritative catalog policy (aliases/canonical text/question ID) and
  conditional availability immediately before writing.
- `revoke_approval(question_id, root=None, catalog=None)` — revokes Answer Bank approval.
- `answers_requiring_confirmation(root=None, catalog=None)` — answered restricted/sensitive entries
  requiring explicit per-application confirmation.
- `stale_answers(root=None, catalog=None)` / `find_stale_answers(...)` — identifies Answer Bank
  entries whose `question_id` is no longer in the catalog or whose catalog version/category/type/
  sensitivity/reuse/explicit-confirmation/value no longer matches the current definition,
  including conditional answers whose prerequisite is not satisfied.

- Metadata updates are monotonic: caller metadata cannot weaken an existing sensitivity
  classification (for example legal → none), reuse policy, or explicit-confirmation requirement.
  Authoritative catalog policy always overrides caller metadata for matched catalog questions.
  Caller-supplied `approval_dependency` is reserved and ignored; only `approve_answer` records a
  fresh dependency bound to the current parent condition/value.

Existing manual Answer Bank CRUD through `answer_bank_service`/`answers.py`/`/api/answers` remains
unchanged and functional, but every entry point (add/update/approve/answer_for_application/aliases/
canonical question IDs) resolves authoritative catalog policy through
`question_catalog_service.resolve_answer_policy`. `/api/answers` rejects unsupported fields and
application-scoped requests (`application_specific_not_global`) rather than silently storing them
globally.

### Confirmation trust boundary

Restricted questionnaire saves/updates require a per-call boolean confirmation flag (`confirm`,
`confirmed`, `explicit_confirmation`, or `confirmation`) validated at the service boundary; missing,
false, non-boolean, or conflicting flags are rejected and confirmation resets on edits. The local
backend trusts its caller for this assertion: it cannot cryptographically prove a human performed
the action because the loopback API has no authenticated user/session/token binding. Phase 3 UI
must render an explicit confirmation interaction tied to the displayed question and selected value
and must not auto-send `true`; stronger session/token binding is required if local-process spoofing
is in scope. Legacy manual Answer Bank add/update may store restricted answers without this flag as
a compatibility exception, but they remain permanently `restricted` and cannot be approved or
reused automatically.

### Concurrency and write safety

Answer Bank JSON, `profile.json` (including preferences), and questionnaire progress use atomic
replacement under cross-thread/cross-process sidecar locks (`storage.file_lock`, bounded timeout
with `storage.LockTimeoutError`). Read-modify-write operations are performed inside the lock so
concurrent updates to different questions/profile fields are preserved; malformed files remain
untouched on error. Lock order is consistently `profile.json` → Answer Bank JSON for the paths that
need both; Answer Bank-only mutations and conditional application reads never acquire the profile
lock, preventing lock-order inversion/deadlocks. Requirement: normal service/API paths guarantee
conditional invalidation under concurrent parent changes; direct local filesystem edits are outside
that guarantee as described above.

## Local HTTP API contracts (Phase 3 consumers)

All endpoints use the existing loopback server and `ui_api_service.dispatch` protections: JSON
objects only, `_reject_path_fields` on payloads (filesystem path/root keys rejected), response
redaction/sanitization, loopback/CSP/origin/upload protections unchanged.

### GET endpoints

| Endpoint | Result |
|---|---|
| `GET /api/questionnaire` | `questionnaire_snapshot`: catalog metadata, onboarding categories/questions with state, progress, stale answers, warnings, profile status. Query `onboarding_only=true|false` (default true), `apply_conditions=true|false` (default true). |
| `GET /api/questionnaire/categories` | `{ok, categories:[{id,name,description,order,question_count,onboarding_question_count}]}`. |
| `GET /api/questionnaire/categories/<category_id>` | `{ok, category, questions, count}`. Query `onboarding_only` default false, `apply_conditions` default true. 404 for unknown category. |
| `GET /api/questionnaire/questions/<question_id>` | `{ok, question}` with definition + state. Query `include_state=false` for definition only. 404 for unknown question. |
| `GET /api/questionnaire/progress` | `{ok, ...progress}` counts/state list/stale/warnings. Query `onboarding_only` default true, `apply_conditions` default true. |
| `GET /api/questionnaire/review` (alias `GET /api/questionnaire/answers`) | `{ok, catalog_version, categories, answers, count, warnings}`. Query `category`, `include_skipped` default true, `include_profile` default false. |
| `GET /api/questionnaire/confirmation-required` (alias `/answers/confirmation-required`) | `{ok, answers, count, warnings}` for restricted/sensitive answers needing explicit confirmation. |
| `GET /api/questionnaire/stale` | `{ok, answers, count, warnings}` for answers not aligned with current catalog. |

### Mutation endpoints

Payloads are JSON objects with `question_id` and (for writes) `value`. Invalid path fields return
HTTP 400 `paths_not_allowed`; unknown question/category returns 404; validation/confirmation policy
errors return 400 with a stable `code` and sanitized `details`.

| Method + endpoint | Payload | Result |
|---|---|---|
| `POST /api/questionnaire/answers` | `{question_id, value, source?="onboarding", scope?="global", confirm?/confirmed?/explicit_confirmation?}` | `save_answer` result: ok, answer/value, status, state, entry, metadata/update flags. Restricted questions require boolean confirmation (`explicit_confirmation_required`/`invalid_confirmation` 400 otherwise). |
| `PUT /api/questionnaire/answers` | `{question_id, value, source?, scope?, confirm?/confirmed?/explicit_confirmation?}` | `update_answer` result (requires existing answer; resets approval on change; same confirmation rules). |
| `DELETE /api/questionnaire/answers` | `{question_id}` | `clear_answer` result with cleared flag and state. |
| `POST /api/questionnaire/skip` | `{question_id}` | `skip_question` result with skipped state. |
| `POST /api/questionnaire/unskip` | `{question_id}` | `unskip_question` result with `not_answered` state. |
| `POST /api/questionnaire/answers/approve` | `{question_id}` | approve permitted reusable answer; restricted/sensitive/profile-source fails 400. |
| `POST /api/questionnaire/answers/revoke` | `{question_id}` | revoke approval; returns `needs_review`/`restricted` state. |

Unchanged existing endpoints: `/api/answers` (optional query `unlinked=true` returns only legacy
entries that do not match any catalog question, with a summary scoped to that subset),
`/api/answers/approve`, `/api/answers/revoke`, `/api/profile`, `/api/preferences`,
`/api/resume/...`, `/api/onboarding/init`.

## Out of scope for Phase 2

- Frontend questionnaire UI and onboarding navigation changes
- Application-question detection/matching, semantic/AI matching
- New-question pause/resume workflow and application-specific persistence (application scope remains
  rejected by the global Answer Bank writer)
- Automatic form filling or submission
- External AI services or paid dependencies
