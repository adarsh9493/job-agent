# Application Question Catalog (Phase 1)

The question catalog is the shared, version-controlled definition of common job-application
questions. It is intentionally separate from each user's personal answers.

## Files

- `scripts/services/question_catalog.json` — data-driven catalog loaded and validated by
  `scripts/services/question_catalog_service.py`.
- `scripts/services/question_catalog_service.py` — read-only loader, validator, grouping, and lookup
  service.
- `scripts/services/answer_bank_service.py` — per-user Answer Bank storage with optional
  backward-compatible metadata extensions for catalog-linked answers.

The catalog contains **9 categories and 57 questions** in catalog version `1.0.0`. It contains no
personal answers, defaults, or user-specific data.

## Top-level structure

```json
{
  "schema_version": 1,
  "catalog_version": "1.0.0",
  "updated_at": "2026-12-17",
  "title": "Job Agent Application Question Catalog",
  "description": "Shared question definitions; personal answers live only in the user profile.",
  "categories": [
    {
      "id": "personal_contact",
      "name": "Personal and contact information",
      "description": "Identity and contact details commonly requested at the start of an application.",
      "order": 10
    }
  ],
  "questions": [
    {
      "id": "personal.legal_name",
      "question": "What is your legal name?",
      "category_id": "personal_contact",
      "description": "Your full legal name as it appears on government-issued identification.",
      "answer_type": "text",
      "choices": null,
      "aliases": ["Full legal name", "Legal name", "Name on identification"],
      "required": true,
      "onboarding_suitable": true,
      "sensitivity": "personal_contact",
      "reuse_policy": "reusable_after_approval",
      "explicit_confirmation_required": false,
      "conditional_on": null,
      "profile_source": "identity.legal_name",
      "order": 1
    }
  ]
}
```

### Required category fields

- `id` — stable, whitespace-free category ID.
- `name` — display name.

Optional: `description` and integer `order`. Categories are returned sorted by `order` then ID.

### Required question fields

- `id` — stable canonical question ID (for example `work_authorization.sponsorship_required_now`).
- `question` — canonical question wording.
- `category_id` — must reference a category ID in the same catalog.
- `description` — guidance shown to the user.
- `answer_type` — one of the supported answer types below.
- `aliases` — list of alternative wording/phrasing aliases (may be empty).
- `required` — whether the question is classified as required by an application/questionnaire.
- `onboarding_suitable` — whether the question is suitable for the generic onboarding questionnaire.
  Employer-specific/dynamic questions (for example previous employment with the current employer,
  previous application to this employer, how-did-you-hear source) are marked `false`.
- `sensitivity` — one of the sensitivity classifications below.
- `reuse_policy` — one of the reuse policies below.
- `explicit_confirmation_required` — whether each application use requires explicit user
  confirmation.
- `conditional_on` — `null` or a condition object referencing another question.
- `order` — optional non-negative integer ordering within its category.

Optional question fields:

- `choices` — required for `single_choice` and `multi_choice`; must be absent/null/empty for all
  other answer types. Each choice object has non-empty string `value`, non-empty string `label`,
  and optional boolean `is_decline` (true for an explicit decline / prefer-not-to-answer option).
- `profile_source` — optional read-only reference to authoritative existing profile or preferences
  data instead of storing a conflicting duplicate answer.

Forbidden on every question: any default/preselected/inferred answer field such as `default`,
`default_answer`, `default_value`, `default_choice`, `preselected`, `inferred`, `inferred_default`,
`auto_answer`, or `prefill_value`.

## Supported answer types

`single_choice`, `multi_choice`, `boolean`, `text`, `numeric`, `date`, `range`, `location`.

These cover the initial catalog without unnecessary external dependencies. Future types should be
added only when a clear question requires them.

## Categories implemented

1. `personal_contact` — personal and contact information.
2. `employment_preferences` — employment type, work mode, locations, schedule, travel willingness.
3. `work_authorization` — legal work authorization, separate current/future sponsorship questions,
   and other work-authorization restrictions.
4. `education_professional` — education, certifications, total/relevant experience, leadership.
5. `compensation` — desired/minimum salary, range, hourly rate, flexibility.
6. `availability_relocation` — start date, notice period, relocation, travel availability, shifts.
7. `employment_conflicts` — employer-specific previous/current employment, conflicts, non-compete.
8. `voluntary_demographics` — optional race, ethnicity, gender, disability, veteran status, other
   self-identification.
9. `other_common` — background check, drug screening, references, how-heard, previous application,
   driver's license availability, minimum age, additional information.

Employer-specific questions are catalogued for future application-time use but are not treated as
universal onboarding questions. Broad common questions are still not guaranteed to appear on every
employer's application; later phases may add dynamic/employer-specific question handling.

## Sensitivity and reuse policies

Supported `sensitivity` values:

- `none`
- `personal_contact`
- `preference`
- `professional_background`
- `compensation`
- `work_authorization`
- `legal`
- `voluntary_demographic`

Supported `reuse_policy` values:

- `reusable_after_approval` — a normal non-sensitive answer may become reusable after explicit user
  approval in the Answer Bank.
- `per_application_confirmation` — requires explicit user confirmation for every application where
  the question is asked; never auto-reused.

Enforced combinations:

- `compensation`, `work_authorization`, `legal`, and `voluntary_demographic` questions require
  `explicit_confirmation_required: true` and
  `reuse_policy: "per_application_confirmation"`.
- `per_application_confirmation` requires `explicit_confirmation_required: true`.
- `reusable_after_approval` requires `explicit_confirmation_required: false`.
- `voluntary_demographic` questions must have `required: false`, no `profile_source`, no default
  fields, and explicit decline options when they are choice-based.
- All restricted sensitivities (`compensation`, `work_authorization`, `legal`,
  `voluntary_demographic`) must never declare a `profile_source`; the validator rejects it.
- Existing `privacy.is_sensitive_question` restrictions remain in force in `answer_bank_service`.
  In addition, `question_catalog_service.resolve_answer_policy` resolves canonical question IDs,
  question wording, and aliases against the authoritative catalog; metadata can only add
  restriction, never downgrade legal/immigration/compensation/demographic handling.

## Conditional questions

`conditional_on` is either `null` or an object referencing another valid question ID:

```json
{"question_id": "other.how_heard", "equals": "other"}
```

Supported condition forms:

- `{"question_id": "...", "equals": value}`
- `{"question_id": "...", "not_equals": value}`
- `{"question_id": "...", "in": [value, ...]}`
- `{"question_id": "...", "answered": true|false}`
- `{"question_id": "...", "operator": "equals|not_equals|in|answered", "value": ...}`

The validator rejects unknown referenced IDs, self-references, malformed predicates, and cycles.

Catalog references (question IDs, canonical question text, aliases, and normalized case/punctuation/
whitespace equivalents) must be unique across different questions. `validate_catalog` rejects
cross-question collisions in either insertion order; same-question self-canonicalization already
present in the shipped catalog remains valid. Runtime resolution inspects every candidate reference
and fails closed: an ambiguous reference is never allowed to inherit a weaker non-restricted policy.

## Profile and preferences source-of-truth boundaries

The catalog identifies questions whose answer already belongs in `profile.json` or the existing
preferences service instead of creating conflicting independent copies:

- `personal_contact` questions may reference `identity.legal_name`, `identity.email`,
  `identity.phone`, `identity.location`, `identity.linkedin`, or `identity.portfolio`.
- `preference` questions may reference fields under `preferences.*` maintained by
  `preferences_service` (for example `preferences.work_modes`, `preferences.locations`,
  `preferences.employment_types`, `preferences.relocation`, `preferences.notice_period`,
  `preferences.start_date`).
- `professional_background` questions may reference confirmed profile sections `education`,
  `experience`, `skills`, `projects`, or `certifications`.
- `compensation`, `work_authorization`, `legal`, and `voluntary_demographic` questions must not
  declare profile or preference sources; they require explicit user input/confirmation and
  restricted handling. Salary preferences remain normal `preferences_service` data for other
  features but never auto-populate compensation questionnaire answers.

`profile_source` is a source-of-truth reference only. It is not a prefilled answer or an inferred
default. Structured profile-section lists only back free-text catalog answers; typed numeric,
boolean, or choice answers stay unanswered with a clear unsupported-mapping diagnostic rather than
inferring values. Questionnaire saves/updates require an explicit confirmation signal for
restricted catalog questions and apply the explicit-confirmation policy before using any value.

## How to add or edit questions

1. Edit `scripts/services/question_catalog.json` (do not put personal answers or defaults there).
2. Add or reuse a category in `categories` with a stable `id`, `name`, and unique `order`.
3. Add a question object with every required field, a stable unique `id`, appropriate `answer_type`,
   `sensitivity`, `reuse_policy`, `explicit_confirmation_required`, and choices if applicable.
4. Add alternative wording to `aliases` (unique non-empty strings). Keep distinct legal semantics
   separate; do not alias different sponsorship questions together unless meanings are demonstrably
   equivalent.
5. Use `conditional_on` only for another valid question ID; avoid cycles.
6. If the answer is already authoritative in profile/preferences, add the appropriate
   `profile_source` reference instead of duplicating values.
7. For voluntary demographic questions, keep `required: false`, no profile source/default, explicit
   confirmation enabled, per-application confirmation reuse policy, and an explicit decline choice
   where choices are used.
8. Run `python -m unittest tests.test_question_catalog` and the full validation suite to validate the
   catalog.

The catalog is read-only to users at runtime. Loading/grouping returns defensive copies; nothing in
the catalog service writes to the catalog file or personal answer data.

## Answer Bank schema v1 compatibility and optional metadata

`my_profile/career/answers/answers-bank.json` remains schema version 1:

```json
{
  "version": 1,
  "updated_at": "YYYY-MM-DD",
  "answers": {"<question wording>": "<answer string>"},
  "metadata": {
    "<question wording>": {
      "status": "approved | needs_review | restricted",
      "created_at": "YYYY-MM-DD",
      "updated_at": "YYYY-MM-DD",
      "approved_at": "YYYY-MM-DD",
      "reason": "...",
      "question_id": "personal.preferred_name",
      "original_question": "What should we call you?",
      "category": "personal_contact",
      "answer_type": "text",
      "sensitivity": "personal_contact",
      "reuse_policy": "reusable_after_approval",
      "source": "onboarding | application | manual",
      "scope": "global | application",
      "catalog_version": "1.0.0",
      "confirmed_at": "YYYY-MM-DD",
      "reviewed_at": "YYYY-MM-DD",
      "structured_value": null,
      "explicit_confirmation_required": false
    }
  }
}
```

- All new metadata fields are optional; legacy files without them remain readable and editable.
- Existing schema v1 answers are never assumed approved and are never silently upgraded. A legacy
  answer with no metadata remains `needs_review` (or `restricted` when the question matches existing
  sensitive patterns); a legacy approved non-sensitive answer stays approved; restricted answers
  stay restricted.
- `add_question`, `update_answer`, `approve_answer`, and `revoke_approval` preserve optional
  metadata fields; editing an answer resets approval and clears prior confirmed/reviewed dates.
- Four states are distinguished:
  1. `approved` — explicitly approved reusable answer.
  2. `needs_review` — answer requiring review/approval.
  3. `restricted` — answer requiring explicit per-application confirmation; cannot be approved for
     automatic reuse.
  4. `scope: "application"` — application-specific answer in the data model. The global Answer Bank
     writer rejects storing application-scoped answers automatically; application-specific answers
     remain in per-opportunity workflow state in later phases.
- `source` distinguishes `onboarding`, `application`, and `manual` entry.
- An application-specific answer must not enter the global Answer Bank automatically.

## Deliberately deferred to later phases

- Guided onboarding questionnaire UI and category navigation.
- Changing the seven-step onboarding navigation.
- Application-question extraction/detection.
- Semantic matching, embeddings, or automatic question matching.
- New-question pause/resume workflow and application-specific persistence changes.
- Automatic application form filling or answer reuse in browsers.
- Main Answer Bank management UI redesign.

Phase 1 provides the catalog, validation services, backward-compatible data model/metadata support,
and tests. Phase 2 adds the backend questionnaire service/API contracts in
`scripts/services/QUESTIONNAIRE_SERVICE.md`; frontend and matching workflows remain deferred.
