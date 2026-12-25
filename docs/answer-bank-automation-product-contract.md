# Job Agent — Phase 0: Product Requirements Freeze and Architecture Contract

- **Status:** Phase 0 architecture contract, amended by Phase 0.1 (UQ-2 resolved; documentation only; no implementation)
- **Phase 0.1 amendment (2026-12-23):** Approved profile-backed fact explicit approval policy incorporated; UQ-2 moved from unresolved to approved (see Sections 2.1, 3, 5, 6, 9, 10, 11, 12, 13).
- **Date:** 2026-12-23
- **Repository:** `F:\Agentic WorkFlows\job-agent`
- **Required branch:** `development/job-agent-overhaul`
- **Baseline HEAD:** `f4048fde7cb1f506b796b268a458158899f2e090`
- **Existing PR:** https://github.com/adarsh9493/job-agent/pull/3
- **Document path:** `docs/answer-bank-automation-product-contract.md`

## Status legend and precedence

Every substantive statement in this document carries one of these labels:

- **[APPROVED]** — A frozen product requirement or constraint supplied for Phase 0. These rules are binding and must not be weakened or silently changed.
- **[CURRENT — VERIFIED]** — Behavior observed in the current repository code/tests (read-only inspection; disposable synthetic profile roots only where verification was run).
- **[CURRENT — PARTIAL]** — Some existing mechanism exists, but it does not meet the target contract.
- **[HISTORICAL — PRE-PHASE 1 BASELINE]** — Observation recorded before Phase 1 implementation, retained for traceability; superseded by the current Phase 1/1.2 implementation notes where applicable.
- **[DOCUMENTED — NOT IMPLEMENTED]** — Described in agent instructions/references or docs, but not enforced by application code.
- **[PROPOSED]** — A technical architecture proposal for a later phase. Not an approved implementation decision and not existing functionality.
- **[UNRESOLVED]** — A product or technical question that must be decided before the dependent phase can be accepted.

**Precedence:** [APPROVED] product rules override existing implementation and current documentation. Where an approved rule conflicts with current architecture or instructions, the conflict is recorded in this document and addressed in a later phase; it is not silently resolved and the approved rule is not weakened.

---

## 1. Product vision and scope

### 1.1 Vision [APPROVED]

The Job Agent shall provide one unified Answer Bank experience and logical source of truth for application answers, while supporting a safe, deterministic application workflow:

1. Answers are stored/available through one logical Answer Bank across personal, profile-backed, global, and application-specific scope.
2. Every answer eligible for automatic reuse, including every profile-backed fact used for automatic application filling or reuse, has explicit user approval bound to the exact answer/fact content/version/fingerprint and its source (for profile-backed facts), question identity/meaning, scope, and permitted reuse.
3. Employer questions are understood only when they are exact matches or verified semantic equivalents; uncertainty causes the agent to ask the user.
4. Every populated application field has traceable provenance from employer question to actual submitted form value.
5. One deterministic, fail-closed **Layer 1** verification layer validates the actual form state immediately before automatic submission.
6. The user has explicitly selected **standing submission authorization**: the Job Agent may submit eligible job applications automatically after Layer 1 passes, without per-application approval, subject to mandatory safety pauses.
7. The existing 12-column Excel application tracker remains functional with its schema unchanged.
8. Delivery is incremental and preserves working functionality; no full rewrite is authorized unless repository evidence later proves incremental implementation not viable.

### 1.2 Unified Answer Bank coverage [APPROVED]

The unified Answer Bank must cover at least:

- Personal and contact information
- Education
- Employment and professional experience
- Skills and certifications
- Compensation expectations
- Availability and notice period
- Relocation and travel preferences
- Work authorization
- Current and future sponsorship requirements
- Employment conflicts and related declarations
- Voluntary demographic questions
- Other common employer application questions

Logical unification may operate initially over existing storage locations. A risky physical data migration is not required merely to provide one logical source of truth.

### 1.3 In scope for the overall program (later phases, not Phase 0 implementation)

- Unified logical Answer Bank service/interface and answer approval lifecycle.
- Safe question classification/matching and retrieval.
- Application form filling with field-level provenance and readback.
- Deterministic Layer 1 pre-submission verification gate.
- Standing submission authorization, safety pauses, automatic submission after Layer 1, and audit history.
- Integration of application/submission records with the existing 12-column tracker without changing its schema.
- Necessary UI/CLI/API consolidation and legacy cleanup only where required by the above.

### 1.4 Out of scope for Phase 0

- Any code, test, configuration, dependency, or existing documentation change.
- Any physical migration of existing Answer Bank, workflow, or tracker files.
- Starting Phase 1.
- Changing user profile data or private files.

---

## 2. Approved product rules

These are frozen product decisions. They are reproduced without weakening.

### 2.1 Unified Answer Bank and approval policy

- **[APPROVED] P1 — One logical Answer Bank:** The product must provide one unified Answer Bank experience and logical source of truth for application answers across the coverage areas in Section 1.2.
- **[APPROVED] P2 — Logical unification may wrap existing storage:** The unified service/interface may initially operate over existing storage locations. A physical migration must not be required merely for logical unification.
- **[APPROVED] P3 — Explicit approval before reuse:** Every answer eligible for automatic reuse, including every profile-backed fact used for automatic application filling or reuse, must have explicit user approval.
- **[APPROVED] P4 — No mandatory complete catalog:** The user does not need to answer or approve every possible catalog question. Missing or unanswered entries remain unanswered.
- **[APPROVED] P5 — No reuse without approval:** An answer without approval cannot be automatically reused.
- **[APPROVED] P6 — Sensitive answers can be approved:** Sensitive answers, including immigration, sponsorship, and compensation answers, may be reused when the user explicitly approves that exact answer. No blanket rule may make sensitive answers permanently non-reusable.
- **[APPROVED] P7 — Approval bound to exact content/version/fingerprint:** Approval must be tied to the exact answer content/version or fingerprint.
- **[APPROVED] P8 — Edit invalidates approval:** Editing an answer invalidates its previous approval.
- **[APPROVED] P9 — Revocation is immediate:** Revoking approval immediately prevents future automatic reuse.
- **[APPROVED] P10 — Approval scope and meaning:** Approval must account for question identity/meaning, answer scope, and permitted reuse.
- **[APPROVED] P11 — Application-specific answers stay scoped:** Application-specific answers remain application-scoped unless the user explicitly chooses to add and approve them for global reuse.
- **[APPROVED] P12 — Profile-backed facts and explicit reuse approval:** Profile-backed facts may remain in their existing profile storage and do not need to be physically migrated into the Answer Bank. However:
  1. Every profile-backed fact used for automatic application filling or reuse must have explicit user approval.
  2. Approval must be bound to the exact fact value and its source.
  3. Editing the fact invalidates its previous approval.
  4. Changing its source invalidates its previous approval.
  5. Merely finding a fact in `my_profile/` does not authorize automatic reuse.
  6. Approval must be manageable through the unified Answer Bank experience.
  7. The approval mechanism must preserve profile provenance and must not silently convert profile facts into ordinary global Answer Bank entries.
  This policy applies consistently to ordinary and sensitive profile-backed facts. Profile-backed facts must retain source/provenance information.
- **[APPROVED] P13 — Legacy/unlinked answers preserved:** Existing legacy or unlinked answers must remain visible and manageable. They must not be silently deleted or migrated.

### 2.2 Question understanding and matching

- **[APPROVED] P14 — Four classifications:** Every employer question must be classified as one of:
  1. Exact match
  2. Verified semantic equivalent
  3. Ambiguous
  4. New or unmatched
- **[APPROVED] P15 — Reuse only for exact or verified semantic equivalent:** Automatic reuse is allowed only for exact matches and verified semantic equivalents with valid approval.
- **[APPROVED] P16 — Material meaning distinctions:** Matching must distinguish materially different meanings, including:
  - positive versus negative wording
  - sponsorship required now versus in the future
  - current work authorization versus future sponsorship
  - relocation versus travel
  - different countries or legal jurisdictions
  - different license or certification types
  - single-choice versus multiple-choice answers
  - questions with different conditions, scope, or declarations
- **[APPROVED] P17 — Similarity is insufficient:** Keyword overlap or embedding similarity alone is insufficient to authorize reuse.
- **[APPROVED] P18 — Ask when uncertain:** When meaning is uncertain, ask the user.
- **[APPROVED] P19 — Never invent:** Never invent immigration, legal, employment, or personal information.

### 2.3 Application filling and field provenance

- **[APPROVED] P20 — Traceability for every populated field:** The target workflow must support traceability for every populated application field, accounting for:
  1. Original employer question and relevant context
  2. Selected answer/value
  3. Exact approved Answer Bank entry/version or verified profile source with explicit approval bound to its exact fact value and source (for profile-backed facts)
  4. Approval state and answer fingerprint, where applicable
  5. Employer and application identity
  6. Actual value entered into the employer form
- **[APPROVED] P21 — Supported field types and flows:** The design must account for text inputs, dropdowns, radio buttons, checkboxes, multi-select fields, numeric fields, dates, conditional fields, and multi-page forms.
- **[APPROVED] P22 — Readback and comparison:** The system must read back actual form values and compare them with intended values.
- **[APPROVED] P23 — No unverified or unsupported claims:** Unverified or unsupported claims must never be submitted.

### 2.4 Layer 1 verification

- **[APPROVED] P24 — One deterministic fail-closed layer:** There must be one verification layer before automatic submission: **Layer 1 Agent Verification**. It must be a real, deterministic, fail-closed gate. An LLM claiming an application is correct is not sufficient.
- **[APPROVED] P25 — Layer 1 must verify at least:** employer question-to-answer mapping; answer source and provenance; exact approved answer version and fingerprint; valid reuse authorization; sensitive-answer authorization; actual form values read back from the browser; required and conditional field completeness; cross-field consistency and contradictions; absence of unsupported or fabricated claims; employer-specific declarations; unresolved or ambiguous questions; current form state against the verified form snapshot.
- **[APPROVED] P26 — Invalidation:** The verification result must become invalid if a relevant question, answer, approval, field value, or form state changes after verification.
- **[APPROVED] P27 — Fail closed:** If any mandatory check fails or remains unresolved, submission must be blocked.
- **[APPROVED] P28 — No second general-purpose human review layer:** Do not introduce a second general-purpose human review layer.

### 2.5 Standing submission authorization and safety pauses

- **[APPROVED] P29 — Standing authorization policy:** The user has explicitly selected this policy: **The Job Agent may submit eligible job applications automatically after Layer 1 passes, without per-application approval.** This is standing authorization for routine eligible job applications.
- **[APPROVED] P30 — Separate permissions:** Answer reuse authorization and submission authorization are separate permissions.
- **[APPROVED] P31 — Automatic submission conditions:** Automatic submission is permitted only when:
  - standing submission authorization is enabled
  - every populated field has a valid, traceable source
  - every reused Answer Bank answer has valid approval
  - every profile-backed fact used for automatic application filling or reuse has explicit approval bound to its exact value and source (P12)
  - question matching is reliable
  - required and conditional fields are complete
  - Layer 1 passes against the actual current form
  - the form has not changed since verification
  - no mandatory safety pause applies
- **[APPROVED] P32 — Mandatory safety pauses:** The following require stopping automatic submission:
  - CAPTCHA or bot verification: the user must complete it
  - MFA or login challenge: the user must authenticate
  - new legal declaration or employer certification: the user must review and explicitly confirm
  - materially changed immigration or work authorization question: ask the user
  - missing or unapproved sensitive answer: ask the user
  - application fee, payment, or financial commitment: stop
  - contractual agreement or binding terms: stop for review
  - ambiguous question or uncertain answer mapping: ask the user
  - employer form changes after verification: invalidate verification and rerun Layer 1
- **[APPROVED] P33 — Standing authorization limits:** Standing authorization does not authorize invented answers, security bypasses, acceptance of binding terms, or payments.
- **[APPROVED] P34 — User controls:** The user must be able to:
  - pause automatic submission
  - revoke standing submission authorization
  - revoke individual answer approvals
  - edit Answer Bank answers
  - review submission and failure history
- **[APPROVED] P35 — Submission audit records:** Submission audit records should include employer, job, date, status, verification outcome, answer versions/provenance, and result. Do not log passwords, MFA codes, or unnecessary sensitive data.
- **[APPROVED] P36 — Target not existing:** Standing authorization, automatic submission, Layer 1, and the associated audit history are target requirements. They must not be represented as existing functionality.

### 2.6 Tracker and incremental strategy

- **[APPROVED] P37 — Tracker compatibility:** The existing Excel application tracker must remain functional. Its existing 12-column schema must remain unchanged. Application records and submission outcomes must integrate without breaking the tracker or requiring an incompatible schema change.
- **[APPROVED] P38 — Phase sequence:** Implementation follows this target sequence:
  - Phase 0: Product requirements freeze and architecture contract
  - Phase 1: Unified Answer Bank and exact-answer approval lifecycle
  - Phase 2: Safe question matching and answer retrieval
  - Phase 3: Application filling and field-level provenance
  - Phase 4: Single Layer 1 deterministic verification gate
  - Phase 5: Standing authorization and safe automatic submission
  - Phase 6: UI consolidation and legacy cleanup, only where necessary
- **[APPROVED] P39 — Incremental and scoped:** Implementation must be incremental and preserve working functionality. Do not expand scope with cosmetic or low-priority improvements. Do not propose a full rewrite unless repository evidence demonstrates incremental implementation is not viable.
- **[APPROVED] P40 — Safety constraints:** No paid services, new dependencies, or external AI providers. Do not inspect/read/expose private profile contents, credentials, tokens, or private application contents. `my_profile/` is private user data and must remain Git-ignored. Never use `git add -f` for profile data. Do not inspect, extract, delete, restore, or modify `data/backups/pre-refactor-2026-10-31.zip`. Do not modify `main` or merge PR #3.

---

## 3. Answer Bank data and approval lifecycle requirements

### 3.1 Approved requirements

The approved requirements are P1–P13 (§2.1). Key binding properties:

- Logical unification covers the whole catalog of application-answer categories, even where storage remains physically split.
- Reuse eligibility requires explicit user approval tied to exact answer content/version/fingerprint, question identity/meaning, scope, and permitted reuse.
- Sensitive answers are approvable. Blanket permanent restriction of sensitive answers is disallowed.
- Any edit invalidates previous approval; revocation immediately prevents future automatic reuse.
- Application scope and global scope are distinct. Application-specific answers must not silently become global entries.
- Profile-backed facts may remain in their existing profile storage without physical migration into the Answer Bank. Every profile-backed fact used for automatic application filling or reuse requires explicit user approval bound to its exact fact value and source; editing the fact or changing its source invalidates previous approval; merely finding a fact in `my_profile/` does not authorize reuse; approval is manageable through the unified Answer Bank experience; profile provenance is preserved and profile facts are never silently converted into ordinary global Answer Bank entries. This applies consistently to ordinary and sensitive profile-backed facts.
- Legacy/unlinked answers remain visible and manageable; no silent deletion or migration.

### 3.2 Current implementation baseline

- **[CURRENT — VERIFIED]** `scripts/services/answer_bank_service.py` stores one profile-local Answer Bank file (`profile_paths.answers_path(root)`, default `<profile>/career/answers/answers-bank.json`) in schema v1:

  ```json
  {
    "version": 1,
    "updated_at": "YYYY-MM-DD",
    "answers": { "<question>": "<answer>" },
    "metadata": { "<question>": { ... } }
  }
  ```

- **[CURRENT — VERIFIED]** Existing metadata supports `status` (`approved`, `needs_review`, `restricted`), `question_id`, `original_question`, `category`, `answer_type`, `sensitivity`, `reuse_policy`, `source`, `scope`, `catalog_version`, timestamps, `structured_value`, `explicit_confirmation_required`, `approval_dependency`, and `reason`.
- **[CURRENT — VERIFIED]** `scripts/services/questionnaire_service.py` handles catalog-question answers. Catalog questions with `profile_source` read/write authoritative `profile.json` or `preferences` data and are never converted into ordinary global reusable Answer Bank entries. Phase 1 adds separate explicit profile-backed fact approval (`unified_answer_service.approve_profile_fact`) bound to the exact fact value and source, invalidated by fact edits or source changes; `questionnaire_service.approve_answer` delegates profile-backed questions to that approval path. They remain profile-backed values, not global reusable Answer Bank answers.
- **[CURRENT — VERIFIED]** `scripts/services/workflow_service.py` stores per-application question records inside each opportunity in `workflow.json`. They are separate from the global Answer Bank and use an `applied_to_application` marker to distinguish real saved application answers from read-only Answer Bank suggestions.
- **[CURRENT — VERIFIED]** `scripts/services/ui_api_service.py` and `scripts/ui/app.js` expose three conceptual surfaces: onboarding canonical questionnaire, standalone Answer Bank manager (including legacy/unlinked answers), and per-opportunity application-questions workspace UI.
- **[CURRENT — VERIFIED]** Legacy/unlinked entries are retained in the same v1 Answer Bank file and shown in the legacy/unlinked manager view. Catalog-linked entries are excluded from that view. No automatic migration/deletion occurs.
- **[CURRENT — VERIFIED]** The global Answer Bank writer rejects `scope="application"` (`application_specific_not_global`). Application-scoped answers must remain in workflow state (or a future logical facade) unless explicitly saved globally.

### 3.3 Approval lifecycle baseline and gaps

- **[CURRENT — VERIFIED]** `answer_bank_service.add_question` and `update_answer` reset status to `needs_review` (or `restricted` when authoritative restriction policy applies) and drop prior approval timestamps/dependencies.
- **[CURRENT — VERIFIED]** `answer_bank_service.approve_answer` sets approved status, timestamp, conditional dependency when eligible, and a content-bound approval fingerprint. Sensitive/legal/immigration/compensation/voluntary-demographic/per-application-confirmation questions remain restricted when unapproved, edited, or revoked, and may be explicitly approved for exact content-bound reuse under the approved policy while preserving their sensitivity/reuse-policy metadata. `question_catalog_service` classifies these sensitivities and policies; classification no longer makes an answer permanently non-approvable.
- **[CURRENT — VERIFIED]** `answer_bank_service.revoke_approval` immediately changes status back to `needs_review` or `restricted` and removes approval metadata.
- **[CURRENT — VERIFIED]** Approval records are content-bound via deterministic SHA-256 fingerprints in `scripts/services/answer_approval_service.py`, covering answer value/structured value/type, question text/identity/conditional context, source identity, scope/application key, policy restriction reason, and catalog/policy version. Read-time validation (`validate_approval`) runs at retrieval/use points and rejects absent, stale, mismatched, changed, or revoked approvals. Remaining Phase 2 gaps are verified semantic-equivalence/context classification beyond catalog identity; minimal actor/audit detail is not yet stored. SHA-256 fingerprints provide content-integrity checking, not cryptographic signatures: without a secret key/HMAC or external trust anchor, they do not protect against an attacker able to modify both the stored data and the stored approval/fingerprint records.
- **[CURRENT — VERIFIED]** Directly editing the stored answer text of an approved entry (outside service methods) is detected at read time: `list_answers`/retrieval no longer treat the entry as approved (`approval_valid=false`, `approval_code="content_changed"`), and `retrieve_approved_answers`/`answer_for_application` return no authorized answer until explicit re-approval. Directly rewriting both stored data and stored fingerprint/approval records remains a documented keyless-integrity limitation, not tamper-proof signing.
- **[CURRENT — VERIFIED]** `attach_answer_metadata` merges optional catalog metadata without changing the answer value and preserves approval unless merged metadata requires restriction.
- **[CURRENT — VERIFIED]** Conditional approval dependencies are stored and independently revalidated on reads (`conditional_approval_status`, `_entry_reusable`) and reconciled on Answer Bank writes (`_reconcile_conditional_approvals_locked`); profile/preferences updates call conditional invalidation.
- **[CURRENT — VERIFIED]** Per-application workflow answers have separate statuses and invalidation: answer savers call `_upsert_question` which resets `questions_reviewed`; per-application confirmations/approvals record `jd_fingerprint` and content-bound approval; JD changes call `_invalidate_after_jd_change`. Sensitive per-application answers can be explicitly confirmed or approved for that application only with `auto_reusable=false`; they never silently become global reusable answers. Per-application approval requires an explicit saved application answer (read-only Answer Bank suggestions are not application answers) and otherwise fails closed with `answer_required`.
- **[CURRENT — VERIFIED]** Profile-backed values retain `profile_source` provenance and are approved via the separate Phase 1 explicit path (`unified_answer_service.approve_profile_fact`), bound to the exact fact value and source identity. Approval is invalidated by fact edits or source changes; the fact remains in profile/preferences storage and is never converted into an ordinary global Answer Bank entry. Presence of the fact in profile storage alone never authorizes reuse.
- **[CURRENT — VERIFIED]** `workflow_service.approve_question_answer` approves only the per-application record and never changes the global Answer Bank. It requires a genuine saved application answer and rejects read-only suggestions with `answer_required`. The global Answer Bank has separate explicit approval surfaces.

### 3.4 Conflicts with approved requirements

1. **[HISTORICAL — PRE-PHASE 1 BASELINE; RESOLVED IN PHASE 1]** P6 previously conflicted with code/policy/tests that enforced permanent non-approvability of sensitive/per-application-confirmation questions. Phase 1 implements explicit content-bound approval for exact sensitive answers while retaining restricted metadata, confirmation requirements, necessary context/safety pauses, and legal protections.
2. **Legacy approved entries lack content binding.** Existing legacy approved entries have no content fingerprint. P7/P8 are not assumed satisfied by old metadata; legacy entries fail closed as unapproved (`legacy_approval_unbound`) until explicitly re-approved, with no automatic backfill.
3. **[HISTORICAL — PRE-PHASE 1 BASELINE; RESOLVED IN PHASE 1]** Profile-backed facts require separate explicit approval (product policy approved in Phase 0.1). UQ-2 is resolved: profile-backed facts may remain in existing profile storage, but every profile-backed fact used for automatic application filling or reuse must have explicit user approval bound to its exact fact value and source; editing the fact or changing its source invalidates previous approval; merely finding a fact in `my_profile/` does not authorize reuse; approval must be manageable through the unified Answer Bank experience; profile provenance is preserved and profile facts must not be silently converted into ordinary global Answer Bank entries. This applies consistently to ordinary and sensitive profile-backed facts. Phase 1 implements this separate approval path (`unified_answer_service`/`answer_approval_service`) with exact value/source binding, edit/source-change invalidation, unified Answer Bank visibility/management, and no conversion into ordinary global entries.
4. **[HISTORICAL — PRE-PHASE 1 BASELINE; PARTIALLY RESOLVED IN PHASE 1]** Multiple approval surfaces exist (`scripts/runtime/answers.py`, `questionnaire_service.approve_answer`/`revoke_approval`, `workflow_service.approve_question_answer`, plus UI/API routes). Phase 1 adds the one logical content-bound approval model (`unified_answer_service`/`answer_approval_service`) used across global, profile-backed, and application-scoped approvals; legacy surfaces remain compatibility adapters, with final UI/CLI consolidation deferred to Phase 6.

### 3.5 Proposed technical model — not yet approved implementation

**[PROPOSED]** Introduce one logical `AnswerRecord`/repository layer (working names only) over existing storage locations:

- Identity and meaning: stable `answer_id`, `question_id` (canonical identity when known), `question_meaning_version` / meaning fingerprint, original employer/raw question text, answer type, category/sensitivity policy snapshot, and any context qualifiers that affect meaning (jurisdiction/country, now vs future, pay currency/period, license/certification type, effective date, employer/application-specific conditions).
- Value: canonical structured value + display value; single-choice value/label; multi-choice ordered set; range/date/number/location types; exact display value for text.
- Scope: `global` or `application` (associated with the specific application/opportunity identity, not merely the string "application"); profile-source-backed reference as a separate source kind with source path/provenance.
- Source/provenance: `profile`, `preferences`, `answer_bank_global`, `answer_bank_application`, `user_entered`, `legacy_unlinked`; source ref/path and capturing timestamp. Profile-backed facts remain in existing profile storage; the unified Answer Bank experience exposes them and their explicit approval state without physically migrating or converting them into ordinary global Answer Bank entries.
- Lifecycle: legacy/unlinked status, needs-review, approved-for-reuse, revoked/invalidated, missing/unanswered. Existing v1 statuses remain readable and map to compatibility views.

**[PROPOSED]** Separate answer-approval record from the answer value where possible (or store an integrity-protected approval metadata record with stable serialization):

- `approval_id`, approved answer id + canonical answer fingerprint, question meaning fingerprint/version, scope, reuse permission/context key, catalog/policy version, approved_at/by event, revalidation status, revocation/invalidation event.
- For profile-backed facts: approval is an explicit separate record bound to a deterministic fingerprint of the exact fact value and its source identity/path (e.g., profile/preferences source mapping); it does not copy the fact into the ordinary global Answer Bank and is not implied by the fact's presence in `my_profile/`. Editing the fact or changing its source identity invalidates approval immediately; ordinary and sensitive profile-backed facts follow the same approval rule, while their other safety/context controls remain. Approval is manageable through the unified Answer Bank experience. Exact schema, storage location, source-change detection, and canonical value hashing remain technical details under UQ-17/UQ-10.
- A deterministic validity check recomputes the content/question/scope/policy/source fingerprint and rejects absent, mismatched, stale, or revoked approvals at every retrieval/use point. Read-time validation is mandatory; write-path resets alone are not sufficient.
- Implementation note (Phase 1): deterministic SHA-256 fingerprints provide content-integrity checking against accidental edits, stale metadata, and mismatched bindings. They are not cryptographic signatures: without a secret key/HMAC or external trust anchor, they do not protect against an attacker able to modify both the stored data and the stored approval/fingerprint records.
- Any answer edit, profile fact edit, source-value or source-identity change, question-meaning change, catalog/policy meaning change, scope/context change, or explicit revocation invalidates approval immediately.
- Existing v1 entries are read-compatible. No automatic backfill of approval hashes; explicit user approval is required under the new lifecycle.
- Logical repository reads profile/preferences, global Answer Bank, legacy/unlinked entries, and per-application workflow records; writes initially stay in their current physical locations unless a future explicit migration is approved.
- A unified approval/reuse API and UI will replace disjoint semantics later; existing CLI/API paths become compatibility adapters.

---

## 4. Question matching rules

### 4.1 Approved requirements

The binding requirements are P14–P19 (§2.2): four classifications; automatic reuse only for exact and verified semantic equivalents with valid approval; mandatory distinction of negation, time/sponsorship, work authorization, location/jurisdiction, relocation/travel, license/certification type, single vs multi choice, conditions/scope/declarations; similarity alone never authorizes; uncertain meaning asks the user; never invent.

### 4.2 Current implementation baseline

- **[CURRENT — VERIFIED]** `scripts/services/question_catalog_service.py` + `question_catalog.json` (schema v1, catalog version `1.0.0`, 9 categories, 57 questions) define canonical question IDs, wording, aliases, answer types, choices, sensitivity, reuse policy, `explicit_confirmation_required`, conditional prerequisites, and optional `profile_source`.
- **[CURRENT — VERIFIED]** Catalog matching (`match_question_references`, `match_question_reference`) is deterministic exact ID / exact canonical text / exact alias and normalized case/whitespace/alphanumeric-equivalent ID/text/alias. Multiple distinct catalog matches are treated as ambiguous; `resolve_answer_policy` fails closed to restricted handling when ambiguous or when any candidate is restricted.
- **[CURRENT — VERIFIED]** Answer Bank similarity (`answer_bank_service.score`, `find_similar`) is lexical: normalized alphanumeric exact match (`1.0`), normalized substring containment (`max(token_overlap, 0.95)`), or unique asked-token overlap after stopword filtering. It has no negation, tense/time, jurisdiction, unit, choice-cardinality, or conditions model.
- **[CURRENT — VERIFIED]** `workflow_service.review_question` delegates retrieval/authorization to `unified_answer_service`: only exact trusted question matches with valid content-bound approval are automatically reusable; lexical/unapproved/restricted candidates are read-only suggestions that require explicit confirmation. `min_relevance` is informational and no longer authorizes reuse by similarity. It has separate sensitive-path handling based on `question_requires_restriction`.
- **[CURRENT — VERIFIED]** `answer_bank_service.retrieve_approved_answers` / `answer_for_application` require an exact trusted question match plus valid content-bound approval; lexical score is informational only and never sufficient authorization. The pre-Phase-1 lexical behavior (any approved entry with lexical score > 0 returned as `approved=true`, `requires_confirmation=false`) was fixed in Phase 1.2: approved "Are you willing to relocate? = Yes" is not returned for "Are you willing to travel for work?", and approved "Do you have a valid driver license? = Yes" is not returned for "Do you have a forklift license?". `answer_for_application` is not called by production runtime code; these functions are the documented future lookup surface and cannot be exposed to automatic fill without Phase 2 verified-equivalent/context handling.
- **[CURRENT — VERIFIED]** Scoring examples (pure score function, no profile data): `Do you require sponsorship now?` vs `Do you require sponsorship now or in the future?` = `1.0`; `Do you require sponsorship?` vs `Do you not require sponsorship?` = `1.0`; `Do you now require employer visa sponsorship?` vs `Will you require employer visa sponsorship in the future?` = `0.8`; `Are you legally authorized to work in the United States?` vs `...Canada?` = `0.6`; desired salary vs previous salary = `0.5`.
- **[CURRENT — VERIFIED]** Typed answer validation exists in `questionnaire_service.validate_answer_value` for `boolean`, `text`/`location`, `numeric`, `date`, `range`, `single_choice`, `multi_choice`. Catalog validation enforces decline choices for voluntary demographics and prevents default-answer fields. The legacy/custom Answer Bank stores free-text question/answer strings and does not carry a field schema.

### 4.3 Proposed matching architecture — not yet approved implementation

**[PROPOSED]** Introduce one deterministic question-resolution pipeline used by review, retrieval, and form fill:

1. **Normalization and exact identity:** canonical question ID, exact canonical text, exact catalog alias, normalized exact text where appropriate, scoped by meaning/context.
2. **Verified semantic equivalent:** only well-defined transformations/equivalence classes that preserve exact meaning and context; never a raw similarity score. Candidate mechanisms: curated alias/equivalence rules with context guards and required corroboration; a verified catalog mapping; or any future mechanism that is itself deterministic/testable and passes the negative test corpus. No external AI provider/new dependency is permitted. This is marked unresolved (UQ-1) for the exact verification method.
3. **Ambiguous:** multiple plausible candidates, or any guard cannot be evaluated (negation/time/jurisdiction/scope/type), or context differs; must ask the user.
4. **New/unmatched:** no reliable candidate; must ask the user or collect a new answer.

**[PROPOSED]** Mandatory semantic/context guards before any classified match is reusable:

- polarity/negation and yes/no equivalence;
- now vs future; current work authorization vs future sponsorship;
- country/jurisdiction and legal regime;
- pay currency/period/range vs single value; numeric units;
- relocation vs travel vs onsite/remote; availability/start date;
- degree level/field; license/certification type and jurisdiction;
- single-choice vs multi-choice and choice cardinality/ordered semantics;
- condition/declaration/employer-specific scope; dates/effective periods.

**[PROPOSED]** Retrieval contract: every retrieval returns an explicit classification (`exact`, `verified_semantic_equivalent`, `ambiguous`, `new_unmatched`) plus matched canonical ID/meaning version, reason/context guards, and reuse-allowed flag. Automatic reuse requires classification in the first two plus valid approval. For profile-backed facts used for automatic application filling or reuse, retrieval also requires valid explicit approval bound to the exact fact value and its source; presence in `my_profile/` or any profile storage is never authorization. No code path may treat score alone as authorization. Unknown/ambiguous/context-changed questions route to a user pause (or remain unanswered), never an invented default.

**[PROPOSED]** Reconcile catalog aliases/seed data and form wording with the negative test matrix. For sensitive/legal questions, even a semantic-equivalent match must account for context and must pause if materially changed from the approved question meaning (P32).

---

## 5. Field provenance requirements

### 5.1 Approved requirements

The approved requirements are P20–P23 (§2.3): traceability for every populated field including original employer question/context, selected value, exact approved Answer Bank entry/version or verified profile source, approval state/fingerprint where applicable, employer/application identity, actual entered value; support text/dropdown/radio/checkbox/multi-select/numeric/date/conditional/multi-page; readback and compare; never submit unverified/unsupported claims. Profile-backed facts used for automatic application filling or reuse must have explicit approval bound to the exact fact value and its source (P12); merely finding a fact in profile storage is not approval, and fact edits or source changes invalidate prior approval.

### 5.2 Current implementation baseline

- **[DOCUMENTED — NOT IMPLEMENTED]** `agent/skills/application-fill/SKILL.md` and `reference/{portals,workday,captcha,documents,review-checklist}.md` document an LLM-executed visible-browser workflow using the harness's Playwright MCP tools (`agent/TOOLS.md`): review/assistant fill guidance, portal quirks (Greenhouse, Ashby, embedded Greenhouse, Workday), selection of exact observed option texts, avoiding Enter, readback of attachment filenames, CAPTCHA pauses, and two-pass review.
- **[CURRENT — VERIFIED]** No production form-fill/extraction/population implementation exists in `scripts/` or `scripts/services/`. The only Playwright usage in repository code is `scripts/tailoring/render_pdf.py` for PDF rendering. `answer_for_application` is not called by production runtime code.
- **[CURRENT — PARTIAL]** `workflow_service.review_question` shows read-only Answer Bank suggestions and requires explicit application-only confirmation; `save_question_answer`/`edit_question_answer` store per-application answers; `confirm_question_for_job` records `source.type="per_use_confirmation"` and JD fingerprint. These are coarse answer-level records, not field-level provenance.
- **[CURRENT — PARTIAL]** `answer_bank_service` stores source (`onboarding`/`application`/`manual`), scope, optional structured value, and metadata; `questionnaire_service` validates typed values and exposes source-of-truth origin. None of this records the employer form field, raw label, observed options, readback value, or per-field mapping.
- **[CURRENT — VERIFIED]** `scripts/runtime/presubmit.py` verifies PDFs and a folder-level `review.json` (aggregate pass flags, empty legal/required lists, attachment filenames, cover-field status). It does not verify any actual form field value or per-field provenance.
- **[CURRENT — VERIFIED]** No persisted form snapshot, browser readback capture, or field-level provenance ledger exists in production code.

### 5.3 Proposed provenance contract — not yet approved implementation

**[PROPOSED]** For every form field considered during fill (at minimum every populated/required field; also record unresolved blockers), persist a field provenance record containing:

- Employer/application identity: company, job ID/URL/title (or workflow key), application/run identity, employer question text, section/page/step, field locator/stable reference, field widget type, required/optional flag, conditional context/visibility basis.
- Observed field metadata: raw label/description, answer type expected, observed option texts/values (for selects, radios, checkboxes, multi-selects), and constraints/min/max/date format.
- Mapping: canonical question ID/meaning version, classification (`exact`, `verified_semantic_equivalent`, `ambiguous`, `new_unmatched`), match rationale/guard results/confidence if applicable; never treat a raw score alone as verified.
- Answer source/value: selected typed value and display value, source kind (`profile`, `preferences`, global Answer Bank, application Answer Bank, user-entered), source location/reference, answer record ID, answer version/fingerprint, approval ID and approval validity, permitted reuse scope. For profile-backed facts: source path/provenance, exact fact value, explicit source/value-bound approval ID and validity (or a missing/unapproved blocker), approval management through the unified Answer Bank experience, and source/value fingerprint evidence used to detect fact edits or source changes. The fact remains in profile storage and is not converted into an ordinary global Answer Bank entry.
- Actual entered/read-back value: exact DOM/form value or selected option text(s), readback timestamp/result, comparison against intended typed/display value, validation result.
- Outcome: populated/verified, missing answer, mapping ambiguous/unmatched, readback mismatch, conditional/visibility conflict, or safety pause reason.

**[PROPOSED]** Persist a deterministic **form snapshot** per verification point containing normalized application identity, page/step structure, field identities, labels, widget types, option sets, intended and actual values, required/conditional state, attachment names/hashes or verified identifiers, and policy/catalog/answer/approval versions plus profile-backed source identities, fact values, and approval validity state. Compute a stable snapshot fingerprint. Any post-snapshot form change, answer/approval change, profile fact value edit, profile source change, attachment change, or context change invalidates the snapshot and Layer 1 result (P26/P32). Keep raw secrets/passwords/MFA codes and unnecessary sensitive data out of provenance/logs; do not store SSN/government ID/bank/card data (see §13).

**[PROPOSED]** Widget coverage and verification expectations:

- text/textarea: exact entered string readback; reject unsupported claims by comparing only verified/approved source values;
- dropdown/combobox: exact observed option text/value selection; verify selected display text;
- radio/boolean/toggle: verify selected state/visible option, not only DOM presence;
- checkbox/multi-select: exact ordered/set semantics and cardinality; verify all selected options;
- numeric/date/range/location: canonical typed value and displayed/committed value, including month/year spinbuttons or date-picker re-renders;
- conditional fields: record condition evaluation and field visibility; verify newly revealed required fields;
- multi-page: persist page/step identity and field provenance per page; validate completeness across all pages; detect re-render/step resets.

---

## 6. Layer 1 verification contract

### 6.1 Approved requirements

The binding requirements are P24–P28 (§2.4) and the automatic-submission conditions/safety pauses in §2.5. Layer 1 is a real deterministic fail-closed gate; an LLM's correctness claim is not proof. Any mandatory check failure/unresolved item blocks submission. Any relevant question, answer, approval, profile-backed fact value/source, field value, or form-state change invalidates the result. Profile-backed facts used for automatic application filling or reuse must have explicit approval bound to the exact fact value and source (P12); merely finding a fact in profile storage is not authorization. No second general-purpose human review layer is to be introduced.

### 6.2 Current implementation baseline

- **[CURRENT — VERIFIED]** `scripts/runtime/guard.py` implements preflight checks: running session mode, run lock, approved-company membership, manager/director title exclusion, duplicate applied check, pending legal blocker check, and optional folder existence.
- **[CURRENT — VERIFIED]** `scripts/runtime/presubmit.py` runs guard, validates an optional match score, reads `<job-folder>/review.json`, validates pass flags/empty lists/attachments/cover-field policy, verifies resume/cover PDF content via `verify_pdf`, logs a `presubmit` event, and returns `submit: true` only on all pass.
- **[CURRENT — VERIFIED]** `workflow_service._submission_blockers` checks match analysis completeness, resume prepared/reviewed, questions reviewed, unresolved question records, legal confirmations for needs-confirmation constraints, and duplicate application detection. `submission_review` returns blockers/readiness and flags `requires_human_approval=true`, `automatic_submission=false`, `presubmit_required=true`.
- **[CURRENT — VERIFIED]** `workflow_service.approve_submission` requires an explicit `approve=true`, rejects blockers, records boolean `submission.approved` plus timestamp/note. `workflow_service.record_submission` requires explicit `confirm=true` and `submission.approved`, then records submission/transitions stage and syncs tracker.
- **[CURRENT — PARTIAL/FAIL-OPEN GAP]** `record_submission` is not a fail-closed Layer 1 gate: it checks `submission.approved` but does not re-run `_submission_blockers`/fresh verification. In a disposable synthetic-profile check, after submission approval an application answer edit reset the question to `needs_review` and `submission_review` reported `ready_for_submission=false` and `submit_allowed=false`; yet `record_submission(confirm=True)` still succeeded and transitioned the workflow to "Submitted by user". JD changes do invoke `_invalidate_after_jd_change` and clear submission approval, which is useful existing behavior to preserve.
- **[CURRENT — VERIFIED]** `workflow_service` has robust state locking/serialization, strict workflow data validators, corrupt-file backup preservation, and post-submission mutation protection. These are foundations to preserve.
- **[CURRENT — PARTIAL]** Existing verification is fragmented across `guard.py`, `presubmit.py`, workflow submission blockers, folder-level `review.json`, UI confirmation dialogs, and agent instructions. No single deterministic gate validates actual form fields/provenance/approvals/form snapshot.

### 6.3 Proposed Layer 1 contract — not yet approved implementation

**[PROPOSED]** Implement one deterministic service (working name `submission_gate_service` / Layer 1 gate) that is the only authority permitting a submission click or submission record. It must run immediately before the submit action and at record time, and be re-entrant/idempotent.

**Inputs (fail-closed if missing/unreadable/stale):**

- employer/application identity: company, job ID/URL/title, workflow key, application run ID, workflow/JD fingerprint;
- current policy/catalog version, question meaning/version data, Answer Bank/approval snapshot, profile/preferences source snapshot including profile-backed fact values, source identities, and source/value-bound approval validity;
- standing submission authorization state (Phase 5), pause/revoke state;
- field provenance ledger and deterministic form snapshot for the current live browser form;
- uploaded document/attachment verification results and visible attachment names;
- safety-pause state (CAPTCHA, MFA/login, new legal declaration/certification, materially changed immigration/work authorization question, missing/unapproved sensitive answer, fee/payment/financial commitment, contractual/binding terms, ambiguous mapping);
- existing preflight inputs (running session, lock, approved company, title/duplicate/legal-blocker checks, job folder, tracker state).

**Mandatory verification stages (all must pass; any check error => fail closed):**

1. **Preflight/identity/duplicate/legal:** existing guard rules and legal-blocker/duplicate/company/title/freshness/eligibility checks remain enforced. Verify application identity matches the workflow opportunity and form.
2. **Form integrity/current state:** live form snapshot matches the verified snapshot fingerprint; no relevant field/option/step/visibility change since capture; loaded page/form is the expected employer application.
3. **Mapping/classification:** every filled field has canonical question identity and classification exact or verified semantic equivalent; ambiguous/new/unmatched questions block or trigger pause. No unsupported/fabricated mapping.
4. **Source/provenance:** every populated field has a valid traceable source: verified profile source with valid explicit source/value-bound approval for profile-backed facts used for automatic application filling or reuse, approved global Answer Bank answer, approved/relevant application-scoped answer, or explicitly user-provided application answer. Every reused Answer Bank answer has valid content-bound approval for its scope/meaning/context. Merely finding a fact in `my_profile/` or another profile source is not authorization.
5. **Sensitive authorization and pauses:** sensitive answers, including sensitive profile-backed facts, have valid explicit approval bound to the exact value and source where applicable; materially changed immigration/work-authorization questions trigger pause; missing/unapproved sensitive answer (including profile-backed) pauses; standing authorization/answer approval are separate and both valid where required.
6. **Field completeness/readback/actual values:** all required and visible conditional fields complete; actual read-back values match intended typed/display values and exact option texts; correct cardinality for multi-select/checkbox; date/numeric/range/location semantics valid.
7. **Cross-field consistency/contradictions/no fabricated claims:** verify consistency between related fields/answers (e.g., range vs minimum, location/relocation/availability, work authorization/sponsorship distinctions, education/experience claims) and absence of unsupported or fabricated claims. Any unsupported content or contradiction blocks/pauses.
8. **Declarations/terms/payments/legal attestations:** employer-specific declarations must map to an approved answer or user confirmation; new legal declaration/certification, contractual/binding terms, fee/payment/financial commitment trigger mandatory safety pause. This must not be treated as implicit approval.
9. **Attachments/documents (where applicable):** verified resume/cover PDF(s), expected filenames/content checks, visible uploaded attachment names, cover-field handling; retain existing `presubmit.py` protections and do not regress PDF verification.
10. **Integrity token/result binding:** on all-pass, emit a deterministic verification result bound to a fingerprint of: application identity, workflow/JD fingerprint, form snapshot hash, per-field mappings/values, answer IDs/versions/approvals, profile-backed fact source identities/value fingerprints/approvals, policy/catalog version, attachment identifiers, and standing authorization/pause state. Any subsequent change invalidates the result; submission requires an unexpired/single-use valid result checked again at click/record time. Do not rely on an LLM self-declaration.

**Output:** structured machine-readable result (`PASS` or `BLOCKED`; blockers with field/question/check/reason codes; snapshot fingerprint; timestamps; policy/approval references) persisted in the submission audit record. No submission or tracker "Applied" row is created on `BLOCKED`, except existing workflow/tracker semantics for manual-needed outcomes as unresolved (UQ-11).

**[PROPOSED]** Relationship to existing mechanisms:

- Retain and integrate `guard.py`, PDF/attachment verification, workflow locking/invalidation, and strict blockers.
- Supersede the generic two-pass human review gate as a prerequisite. Existing `review.json` evidence can remain as diagnostic/compatibility input only if it does not weaken Layer 1; the target must not introduce/require a second general-purpose human review layer (P28). Actual stored `review.json`/skill instructions and UI text changes are Phase 4/5/6 scope; the approved rule wins over current docs.
- Any future automated fill must invoke Layer 1 on live form/provenance state; no bypass path (including direct CLI/API record calls) may bypass it.

---

## 7. Standing submission authorization and safety pauses

### 7.1 Approved policy and rules

The binding requirements are P29–P36 (§2.5). Key contract points:

- Standing authorization is enabled/disabled, revoked, and paused by the user. Default state is disabled; it is distinct from any answer approval.
- Automatic submission occurs only when all P31 conditions hold and no P32 safety pause applies.
- Profile-backed facts used for automatic application filling or reuse require explicit approval bound to the exact fact value and source (P12); merely finding them in `my_profile/` is not authorization. Editing the fact or changing its source invalidates approval and blocks automatic use until re-approved.
- Mandatory safety pauses always stop automatic submission: CAPTCHA/bot verification (user completes), MFA/login challenge (user authenticates), new legal declaration/employer certification (user reviews and explicitly confirms), materially changed immigration/work authorization question (ask user), missing/unapproved sensitive answer (ask user), application fee/payment/financial commitment (stop), contractual agreement/binding terms (stop for review), ambiguous question/uncertain answer mapping (ask user), employer form changes after verification (invalidate and rerun Layer 1).
- Standing authorization never authorizes invented answers, security bypasses, acceptance of binding terms, or payments.
- User controls: pause automatic submission, revoke standing authorization, revoke individual answer approvals, edit answers, review submission and failure history.
- Submission audit records include employer, job, date, status, verification outcome, answer versions/provenance, result; never log passwords, MFA codes, or unnecessary sensitive data.
- These requirements are target only; current functionality must not be represented as having them.

### 7.2 Current implementation baseline (conflicts)

- **[CURRENT — VERIFIED]** `workflow_service.approve_submission` / `record_submission` implement per-application boolean approval and manual recording; `submission_review` reports `automatic_submission=false`. No standing authorization state, auto-submit automation, pause/revoke control for auto-submission, or submission/failure audit history exists.
- **[CURRENT — VERIFIED]** Current UI (`scripts/ui/app.js`) states automatic submission is never performed and expects manual browser submission. `scripts/services/workflow_service.py` returns `automatic_submission: False`; tests assert this.
- **[CURRENT — VERIFIED]** `AGENTS.md` rule 9 says the agent submits on its own only after two clean review passes and explicit user approval for that application; application-fill skill/reference and UI say manual submission and "agent never submits by itself". Current instructions are inconsistent and also conflict with approved P29/P31/P28 (standing authorization without per-application approval, single Layer 1 not a second review layer). This conflict is recorded; later phases must deliberately update governing docs/instructions/UI/tests under the approved policy, not silently relax safeguards.
- **[CURRENT — VERIFIED]** No payments/terms/CAPTCHA/MFA automation exists in code; `agent/skills/application-fill/reference/captcha.md` documents visible-CAPTCHA pause and no bypass. This safety rule must be preserved.

### 7.3 Proposed authorization architecture — not yet approved implementation

**[PROPOSED]** Separate two authorization domains:

1. **Answer reuse authorization** (Phase 1): approval records keyed to answer content/question meaning/scope/context and, for profile-backed facts, exact fact value and source (with approval managed through the unified Answer Bank experience, not by converting facts into ordinary global bank entries), with edit/source-change/revoke invalidation and read-time verification.
2. **Standing submission authorization** (Phase 5): user-controlled record (enabled, paused, revoked, revision/timestamps, actor/event, optional user-configured bounds if approved) for routine eligible applications. It never implies answer approval and vice versa.

**[PROPOSED]** Automatic submission orchestrator state machine (Phase 5):

`prepare/fill -> verify Layer 1 -> check standing auth + safety pauses -> mark verified/submittable -> click Submit once -> detect confirmation -> record audit/tracker/archive`; any failure/stall/ambiguous outcome moves to a safe paused/manual state without duplicate submit.

- Re-run Layer 1 immediately before click and before recording; reject if form snapshot/answers/approvals/policy/standing state changed.
- Submit click must be idempotent/single-use for the application snapshot; no blind retry if confirmation is uncertain. Detect confirmation by portal confirmation semantics (deterministic per-portal adapter where supported) and record uncertainty.
- Mandatory safety pause triggers must be evaluated deterministically from actual form/portal state (e.g., visible CAPTCHA, MFA challenge, new legal certification/declaration, fee/payment text, contractual terms). When detection is uncertain, fail closed/pause (do not assume safe).
- On pause, preserve filled state where safe and allow user action; after user resolves pause, re-capture snapshot and rerun Layer 1.
- Persist submission and failure history with audit fields and redaction; support user pause/revoke/individual answer revoke; do not log passwords/MFA codes/unnecessary sensitive data.
- Tracker integration: only confirmed submissions create/update tracker application rows via existing `tracker_service`/`runtime/tracker.py`; blocked attempts do not become false "Applied" rows. Exact failure-history/tracker-status policy is UQ-11.

---

## 8. Existing architecture assessment

### 8.1 Inspection basis

Read-only inspection of repository source, tests, and agent/developer docs. Private `my_profile/` content, credentials, tokens, private application contents, and `data/backups/pre-refactor-2026-10-31.zip` were not inspected. Disposable temporary profile directories were used only for synthetic behavior verification.

### 8.2 Subsystem assessment

| Subsystem | Key files / references | Status and evidence |
|---|---|---|
| Profile paths / storage locking | `scripts/runtime/profile_paths.py`, `scripts/services/storage.py` | **[CURRENT — VERIFIED]** Per-profile paths (Answer Bank, workflow, tracker, questionnaire progress) with file locks and atomic JSON writes; `my_profile/` Git-ignored. |
| Privacy/redaction | `scripts/services/privacy.py`, `scripts/runtime/cli_privacy.py` | **[CURRENT — VERIFIED]** Output/file privacy redaction and safe path handling; tests in `tests/test_privacy.py`, `test_phase9_7_privacy_remediation.py`, `test_phase9_8_privacy_remediation.py`, `test_profile_safety...` etc. |
| Answer Bank storage | `scripts/services/answer_bank_service.py` | **[CURRENT — VERIFIED]** v1 schema + optional metadata; add/update/delete/approve/revoke/list/find/retrieve/conditional validity; global-only writer rejects `scope=application`; content-bound SHA-256 approval records with read-time validation; legacy/unlinked entries remain visible and unapproved until explicit review. **[CURRENT — PARTIAL]** verified semantic/context matching remains Phase 2; keyless SHA-256 is integrity checking only, not tamper-proofing against an attacker able to rewrite both data and fingerprints. |
| Question catalog | `scripts/services/question_catalog_service.py`, `question_catalog.json`, `QUESTION_CATALOG.md` | **[CURRENT — VERIFIED]** versioned read-only catalog (9 categories, 57 questions, catalog `1.0.0`, schema `1`), validation, typed choices, aliases, sensitivity/reuse policies, conditions, ambiguity fail-closed. **[CURRENT — PARTIAL]** sensitivity/policies classify restricted handling but do not make answers permanently non-approvable (sensitive exact approval is supported); only exact/alias/normalized matching; no verified semantic/equivalent-context classification (Phase 2). |
| Questionnaire service | `scripts/services/questionnaire_service.py`, `QUESTIONNAIRE_SERVICE.md` | **[CURRENT — VERIFIED]** typed validation (`validate_answer_value`), profile/preferences authoritative writes, save/update/clear/skip/approve/revoke, progress/stale/review, conditional invalidation. **[CURRENT — PARTIAL]** approval delegates to the unified content-bound lifecycle (including separate profile-backed fact approvals bound to exact value/source); remaining gaps are Phase 2 semantic matching and later UI/standing-auth scope. |
| Per-application questions | `scripts/services/workflow_service.py` (`review_question`, `save_question_answer`, `confirm_question_for_job`, `approve_question_answer`, `edit_question_answer`), `scripts/runtime/workflow.py` | **[CURRENT — VERIFIED]** answers stored in `workflow.json` opportunity records; application-answer marker separates read-only suggestions; per-application approval requires genuine saved application answer content (suggestions fail closed with `answer_required`); content-bound approval and JD fingerprint invalidation. **[CURRENT — PARTIAL]** no unified storage model; approval is per-opportunity only; no field provenance. |
| UI/API | `scripts/services/ui_api_service.py`, `scripts/ui/app.js`, `scripts/runtime/ui_server.py` | **[CURRENT — VERIFIED]** local API + UI for onboarding questionnaire, main Answer Bank manager, legacy/unlinked answers, workflow question cards, submission review/approval/record; sensitive exact approval is enabled; duplicate legacy approval surfaces delegate to the content-bound unified service. **[CURRENT — PARTIAL]** legacy UI/CLI consolidation remains Phase 6; submission UI strictly manual and human-review oriented; no standing auth/failure history/field provenance UI. |
| Runtime/CLI adapters | `scripts/runtime/answers.py`, `onboarding.py`, `workflow.py`, `guard.py`, `presubmit.py`, `tracker.py`, `archive.py`, `mail.py`, etc. | **[CURRENT — VERIFIED]** CLI surfaces and guard/presubmit/tracker/archive behavior; answer/approval paths use content-bound approval records; `workflow.py approve-answer` is per-application only and requires saved application answer content. **[CURRENT — PARTIAL]** compatibility adapters remain disjoint at the command/UI level (Phase 6 cleanup); `presubmit.py` file/review-only. |
| Application filling | `agent/skills/application-fill/SKILL.md`, `agent/skills/application-fill/reference/*.md`, `agent/TOOLS.md` | **[DOCUMENTED — NOT IMPLEMENTED]** LLM/agent-executed visible browser fill/checklist/portal guidance via Playwright MCP tools; no production form extraction/population/readback/provenance code. Only Playwright code usage is `scripts/tailoring/render_pdf.py` PDF rendering. |
| Layer 1 / standing authorization | None as target implementation; existing `guard.py`, `presubmit.py`, `workflow_service` submission approval/record, `app.js` submission UI | **[CURRENT — PARTIAL]** fragmented preflight/PDF/workflow blockers and per-application boolean approval; no deterministic live-form Layer 1, no snapshot-bound approval, no auto-submit/standing auth/audit history. |
| Excel tracker | `scripts/runtime/tracker.py`, `scripts/services/tracker_service.py`, `workflow_service._sync_tracker_for_submission` | **[CURRENT — VERIFIED]** fixed 12-column schema and existing statuses; `tracker_service` delegates to runtime tracker; submission recording syncs tracker idempotently and handles missing tracker with recovery message. Must remain schema-compatible. |
| Tests | `tests/` | **[CURRENT — VERIFIED]** extensive unit/integration/UI/browser/privacy/recovery/guard tests (e.g., `test_question_catalog.py`, `test_questionnaire_service.py`, `test_phase3b_answer_bank.py`, `test_workflow_integration.py`, `test_guard_presubmit.py`, `test_phase3a_questionnaire_ui.py`, `test_corrupt_workflow_recovery.py`, `test_ui_workflow.py`, `test_phase10_acceptance.py`), plus Phase 1/1.2 content-bound approval and exact-match regression suites. Existing tests encode current manual/no-automatic-submission policies (later-phase scope) and updated sensitive exact-approval behavior. |

### 8.3 Current answer storage and provenance summary

- **[CURRENT — VERIFIED]** Three logical answer locations exist today:
  1. **Profile/preferences authoritative values** in `profile.json` / preferences (mapped by catalog `profile_source`; served via `questionnaire_service`). Provenance is source-of-truth field mapping; Phase 1 adds separate explicit approval (`unified_answer_service.approve_profile_fact`) bound to the exact fact value and source identity, invalidated by fact edits or source changes. Approved facts remain in profile storage and are never converted into ordinary global Answer Bank entries; profile presence alone never authorizes reuse.
  2. **Global Answer Bank** in `career/answers/answers-bank.json` (catalog-linked metadata and legacy/unlinked entries). Source metadata is optional and defaults to `manual`/`onboarding`; scope defaults global; approval state is metadata-based.
  3. **Application-scoped answers** in `runtime/workflow.json` opportunity records (`questions[]`), with `proposed_answer`/`answer`, `source` object, `applied_to_application`, `confirmed_for_job`, `jd_fingerprint`, `sensitive`, `requires_user_confirmation`, `auto_reusable`, and status. They never write to the global Answer Bank.
- **[CURRENT — VERIFIED]** Existing provenance does not reach the per-field/employer-question/actual-DOM-value level required by P20–P22.

### 8.4 Current approval/reuse summary

- **[CURRENT — VERIFIED]** Global approved entries require `status=approved` with a valid content-bound approval record; sensitive/per-application-confirmation questions can be explicitly approved for exact reuse while preserving restricted metadata and confirmation policy; conditional approvals carry dependency metadata; edits and revocations invalidate approval; direct out-of-band edits are detected at read time.
- **[CURRENT — VERIFIED]** Per-application answers can be confirmed or approved for one application only; sensitive per-application confirmations/approvals remain application-scoped with `auto_reusable=false`; approval requires explicit saved application answer content (read-only suggestions are rejected); JD changes invalidate stored confirmations/approvals.
- **[CURRENT — VERIFIED]** Approval is bound to exact answer content, question text/identity/conditional context, source identity, scope/application key, and policy/catalog version via deterministic SHA-256 fingerprints validated at every read/use point. SHA-256 is a content-integrity check, not a signature or HMAC: an attacker able to modify both the stored data and the stored approval/fingerprint records can forge a matching record. Legacy/unlinked entries require explicit review and are not auto-approved.
- **[CURRENT — VERIFIED/FAIL-OPEN]** Submission approval/record is not snapshot/form-bound; record does not revalidate blockers (synthetic check above). Submission/standing-authorization gating remains later-phase scope.

### 8.5 Current matching/reuse summary

- **[CURRENT — VERIFIED]** Catalog exact/alias/normalized matching and ambiguity fail-closed only within catalog references; Answer Bank retrieval authorizes only exact trusted question matches with valid content-bound approval (workflow, unified, and legacy retrieval APIs share this boundary). Lexical similarity scores/candidates are informational and never authorize. Exact-text normalization preserves meaningful punctuation/symbols (e.g., `C++` vs `C`, `C#` vs `C`, `2+ years` vs `2 years`) while tolerating capitalization and whitespace differences; no verified semantic-equivalence/context layer exists yet (Phase 2: negation/time/jurisdiction/relocation/cardinality models remain future work).
- **[CURRENT — VERIFIED]** Existing `review_question` and workflow suggestion logic deliberately avoid overwriting existing application answers and require explicit confirmation for restricted/ambiguous/low-relevance/sensitive cases. Keep this fail-closed spirit.

### 8.6 Current browser/application-fill boundaries

- **[DOCUMENTED — NOT IMPLEMENTED]** The agent uses Playwright MCP browser tools one visible page at a time; portal-specific guidance exists for Greenhouse/Ashby/embedded Greenhouse/Workday, CAPTCHA pause, document checks, two-pass review. It is instructions for the LLM agent, not enforced code. No form extraction, field identification, widget population, dynamic/multi-page handling, readback, error recovery, or field persistence is implemented in application code.
- **[CURRENT — VERIFIED]** Existing safety rules: one visible browser page; close when supported; never bypass CAPTCHA; don't press Enter in fields; verify attachment filenames; document PDF pre-upload verification; legal/eligibility fail-closed; no SSN/government ID/bank/card storage. These must be preserved.

### 8.7 Current submission workflow and authorization

- **[CURRENT — VERIFIED]** Sequence fragments: agent preflight `guard.py`; prepare/tailor/approve resume; question review/confirm; `submission_review` blockers; `approve_submission` explicit boolean; `presubmit.py` folder/PDF/review.json check; manual browser submit; `record_submission` confirmation + tracker sync; archive script; follow-up/protected-state locks.
- **[CURRENT — VERIFIED]** `workflow_service._invalidate_after_jd_change` clears resume review/preparation, questions_reviewed/question confirmations, legal confirmations, and submission approval on JD change; post-submission changes are recorded without altering submitted snapshot; protected submitted/follow-up entries reject mutations.
- **[CURRENT — PARTIAL]** No unified fail-closed Layer 1; no standing submission authorization; no automatic submission; no confirmation-detection/audit history; existing AGENTS/skill/UI policy conflict noted in §7.2.

### 8.8 Existing Excel tracker compatibility assessment

- **[CURRENT — VERIFIED]** `scripts/runtime/tracker.py` `COLUMNS` is exactly 12 columns: `Date Applied`, `Company`, `Job Title`, `Job ID`, `Job URL`, `Location`, `Posted Date`, `Fit Score`, `Portal/ATS`, `Status`, `Notes`, `Match %`. Sheet structure includes `Applications` (header must match these 12 columns) and `Legend`; supported statuses include `Applied`, `Interview`, `Offer`, `Rejected`, `Failed`, `Skipped`, `Manual Application Submission Needed`.
- **[CURRENT — VERIFIED]** `tracker_service.py` validates workbook existence/schema and delegates initialize/has_applied/add/update/applications/summary to `runtime/tracker.py`; `workflow_service._sync_tracker_for_submission` inserts an `Applied` row after confirmed submission, uses existing duplicate identity checks, and preserves workflow state when tracker is missing/unavailable.
- **[CURRENT — VERIFIED]** Existing tracker gives application-level summary status, not field-level submission provenance. The target must keep its 12 columns/schema/sheets unchanged.

### 8.9 Existing tests and docs coverage summary

- **[CURRENT — VERIFIED]** Tests cover catalog validation/ambiguity, metadata round-trip, questionnaire typed validation/restrictions/conditions/concurrency, Answer Bank UI/legacy/responsive behavior, workflow integrations/approval/JD invalidation/locking/corrupt recovery, guard/presubmit, privacy/redaction, tracker and UI workflow, matching tests.
- **[DOCUMENTED — NOT IMPLEMENTED]** Application-fill instructions describe browser workflow and two-pass review; these are not code-enforced and will need reconciliation with Layer 1/standing authorization in later phases.
- **[CURRENT — VERIFIED]** The current test suite encodes current Phase 1/1.2 policies (explicit content-bound approval including sensitive exact answers, manual submission, no automatic submission). Automatic submission/standing authorization remain later-phase scope.

### 8.10 Concrete verified gaps/issues

**Phase 1/1.2 status note:** G-01 through G-05 (the Phase 1 items) were resolved by the Phase 1/1.2 implementation: sensitive answers accept explicit exact content-bound approval; approval is fingerprinted and read-time validated; legacy approvals fail closed; profile-backed facts have explicit value/source-bound approval with edit/source-change invalidation; global/profile/application approval paths share the content-bound unified approval service. G-07's lexical-authorization defect was also closed in Phase 1.2: `retrieve_approved_answers`/`answer_for_application` now require exact trusted matches with valid content-bound approval and never authorize on similarity score alone. The table below is retained as the historical pre-Phase-1 gap register; Phase 2 semantic-equivalence/context matching (G-06) and later-phase items remain open as listed.

| ID | Gap/issue | Evidence | Target phase |
|---|---|---|---|
| G-01 | Sensitive answers permanently non-approvable | Catalog validation + `approve_answer`/`approve_question_answer` + UI/tests enforce restricted policy | Phase 1 |
| G-02 | Approval not tied to exact answer content/version/fingerprint | Direct edit of approved answer preserves approved status; no hash/revision | Phase 1 |
| G-03 | No question meaning/context/scope-bound approval; legacy approvals unbound | Metadata only; no meaning/context fingerprint or approval ID/actor | Phase 1/2 |
| G-04 | No explicit source/value-bound approval mechanism for profile-backed facts; current bank rejects them as source-of-truth values | Phase 0.1 approved policy requires explicit approval for every profile-backed fact used for automatic filling/reuse, bound to exact value+source, edit/source-change invalidation, unified Answer Bank management, no conversion to ordinary global entries | Phase 1 (UQ-17 technical details) |
| G-05 | Fragmented answer/approval logic and CLI semantics | Global bank, questionnaire, workflow/per-app paths separate; misleading `approve-answer` relationship | Phase 1/6 |
| G-06 | Lexical similarity ignores negation, tense, geography, units, cardinality | Scores above; no semantic classification | Phase 2 |
| G-07 | `retrieve_approved_answers`/`answer_for_application` have no relevance threshold | Approved relocation returned for travel at 0.33; license returned for forklift at 0.50 | Phase 2 |
| G-08 | No production browser form fill/extraction/population/readback | Only agent docs and PDF rendering code | Phase 3 |
| G-09 | No field-level provenance or form snapshot | `review.json` is aggregate folder evidence only | Phase 3 |
| G-10 | No single deterministic Layer 1 gate; fragmented checks | guard/presubmit/workflow blockers/review.json separate; record bypasses blockers | Phase 4 |
| G-11 | Submission approval not snapshot-bound; answer edits don't invalidate `submission.approved` | Synthetic: record succeeded after edit despite `submit_allowed=false`; JD change does invalidate | Phase 1/4 |
| G-12 | No standing authorization, safety-pause state machine, automatic submission, confirmation detection/idempotency, or audit/failure history | Current UI/code manual-only; no auto-submit code | Phase 5 |
| G-13 | Policy/docs conflict: AGENTS rule 9/skill/manual-only UI vs approved standing authorization/single Layer 1 | Approved P28/P29/P31 conflict with current text/tests | Phase 4/5/6 |
| G-14 | Tracker linkage with submission audit/failure history not designed yet | Tracker has fixed 12 columns and summary statuses only | Phase 1/5 (UQ-11) |
| G-15 | Answer-type/widget mapping gap | Catalog typed validation exists, but no field/widget type pipeline and legacy bank is free text | Phase 2/3 |
| G-16 | Privacy risk in future provenance/audit artifacts | Need store provenance/audit without secrets/unnecessary sensitive data | Phase 3/4/5 |

---

## 9. Proposed target architecture

**[PROPOSED]** Extend the existing layered services rather than rewriting them. The target preserves existing storage/locking/privacy/tracker boundaries where required.

### 9.1 Logical components

1. **Unified Answer Repository/Facade**
   - One logical read/write interface over existing profile/preferences sources, global Answer Bank file, legacy/unlinked entries, and per-application workflow answers.
   - Preserves physical storage split initially; no risky migration required (P2). Profile-backed facts remain in existing profile storage and do not need physical migration into the Answer Bank.
   - Returns explicit source kind/provenance, scope, answer type, canonical question identity/meaning, versions/fingerprints, approval status; for profile-backed facts, exposes source identity/value binding and explicit approval state managed through the unified experience without converting facts into ordinary global Answer Bank entries.
   - Reuses existing `answer_bank_service`, `questionnaire_service`, `profile_service`, `preferences_service`; adds compatibility adapters for `scripts/runtime/answers.py`, `workflow.py`, and UI/API paths.
2. **Answer Approval & Reuse Authorization Service**
   - Stores/validates content-bound approvals with question meaning/context/scope/reuse permission; handles edit/revoke/invalidate; read-time validation for every retrieval; separate from submission authorization.
   - Supports sensitive exact-answer approvals per P6 while honoring context/safety pauses.
   - For profile-backed facts (ordinary and sensitive): explicit approval is bound to the exact fact value and its source, is invalidated by fact edits or source changes, is never implied by finding the fact in `my_profile/`, is manageable through the unified Answer Bank experience, and preserves provenance without silently converting facts into ordinary global Answer Bank entries (P12).
3. **Question Resolution/Matcher Service**
   - Deterministic classifier exact / verified semantic equivalent / ambiguous / new-unmatched; context guards; strict relevance; canonical meaning mapping; asks user when uncertain.
   - Feeds review, retrieval, form fill, and Layer 1; no keyword/embedding-only authorization.
4. **Application Fill & Browser Adapter**
   - Controlled visible-browser fill engine using existing allowed browser capability (one visible page); extract form fields/options/structure, resolve questions, retrieve authorized answers, populate widgets, handle dynamic/conditional/multipage flows, detect validation errors, read back actual values.
   - Persists field-level provenance and deterministic form snapshots; pauses/asks on ambiguity/unmapped fields; never submits (Phase 3 only fills/prepares).
5. **Layer 1 Agent Verification Gate**
   - Single deterministic fail-closed pre-submit verification service; consumes live form snapshot, field provenance, answers/approvals, standing authorization, safety pauses, documents, guard/legal/duplicate checks; emits bound PASS/BLOCKED result.
   - Authoritative for both auto-submit permission and submission recording; invalidated by any relevant change.
6. **Standing Submission Authorization & Orchestrator**
   - Separate user-controlled standing authorization record with pause/revoke; automatic submission state machine after Layer 1 PASS; safety-pause enforcement; confirmation detection; idempotent single submit; audit/failure history.
   - No per-application approval for routine eligible applications under enabled standing authorization; mandatory safety pauses always human-in-loop.
7. **Submission Audit/History Store**
   - Profile-local structured audit records (including employer/job/date/status/verification outcome/answer versions+provenance/result) with privacy redaction; queryable by UI/history; separate from tracker to avoid schema changes.
8. **Existing Compatibility Boundaries**
   - Keep v1 Answer Bank read compatibility, legacy/unlinked visibility, current onboarding/UI flows until Phase 6 consolidation, profile path/privacy/locking, workflow state schemas/validators/recovery, guard/presubmit protections (integrated), and tracker 12-column schema/service.

### 9.2 Data/control flow (proposed)

```text
Profile/preferences ──┐
Global Answer Bank ───┼─> Unified Answer Repository ─> Answer Approval/Reuse service
Workflow app answers ─┘             │
                                    v
Employer portal form ──> Fill/extract browser adapter ─> Question Resolver/Matcher
        │                              │                        │
        │                              v                        v
        │                    Field provenance + Form snapshot  Authorized answers
        │                              │                        │
        └──────────────────────────────┴──────────────> Layer 1 deterministic gate
                                                       │
                                  PASS + valid snapshot/approval/standing auth
                                                       v
                        Standing submission orchestrator (safety pauses, idempotent submit)
                                                       │
                          confirmation/audit/failure history + tracker row update
```

### 9.3 Tracker integration without schema change

**[PROPOSED]**

- Keep the `Applications` sheet exactly 12 columns and `Legend` unchanged (P37). Do not add tracker columns for provenance/verification/audit.
- `Applications` remains the canonical tracker/status summary and duplicate identity source; creation/update continues through `tracker_service` / `runtime/tracker.py` using existing 12 columns and existing status values.
- Store full submission audit history, Layer 1 results, and field provenance references in the profile-local structured audit store; link records to tracker rows by existing identity fields (company/job ID/URL/title/workflow key) and a stable `submission_id`/workflow reference. If a human-readable pointer is needed in `Notes`, it must fit existing cells and not replace structured audit.
- Only confirmed submissions sync `Applied` tracker rows (preserve `_sync_tracker_for_submission` idempotency/duplicate checks and missing-tracker recovery). Blocked auto-submissions are failures in audit history, not false `Applied` rows. Whether blocked attempts should use existing tracker statuses (`Failed`/`Skipped`/`Manual Application Submission Needed`) is UQ-11; no schema change is required either way.
- Workflow submission fields remain for backward compatibility; new audit records extend/relate without breaking existing UI/CLI readers.

### 9.4 Implementation constraints for every phase

- **[APPROVED]** No paid services, new dependencies, or external AI providers (P40). Use existing dependencies/browser capability where possible; any browser test fixture tooling must use existing project test infrastructure.
- **[APPROVED]** Keep `my_profile/` private/Git-ignored and never `git add -f`; do not touch the protected backup zip; do not modify `main`/PR #3; no real profile/secrets/portals in tests.
- **[APPROVED]** Incremental compatibility: v1 Answer Bank read compatibility; legacy/unlinked entries preserved; tracker schema unchanged; workflow state migration only backward-compatible; no full rewrite.

---

## 10. Incremental phase plan

Each phase lists required scope, dependencies, components to preserve, likely files/modules, required tests, safety risks, acceptance criteria, and explicit out-of-scope items. Only Phase 0 is executed by this document; later phases are proposals for approval.

### Phase 0 — Product requirements freeze and architecture contract (this document)

- **Scope:** Capture approved product rules, current architecture findings, proposed target architecture, risks/unresolved questions, test strategy, non-goals; no implementation.
- **Dependencies:** None.
- **Existing components to preserve:** Everything; only add `docs/answer-bank-automation-product-contract.md`.
- **Likely files/modules affected:** `docs/answer-bank-automation-product-contract.md` only.
- **Required tests:** Documentation review/traceability against required deliverable sections; repository status confirms no code/test/config changes. No runtime tests required.
- **Safety risks:** Misrepresenting target as existing; silently weakening requirements; touching private files/backups; modifying code/tests.
- **Acceptance criteria:** Document created with all required sections; approved vs proposed vs unresolved clearly labeled; clean scope; no git commit/push; Phase 1 not started.
- **Explicit out-of-scope:** Any code/UI/test/config/dependency modification; data migration; policy implementation; git commit/push; inspecting private data/backups.

### Phase 1 — Unified Answer Bank and exact-answer approval lifecycle

- **Scope:** Implement one logical answer repository/facade over current storage (profile/preferences, global Answer Bank, legacy/unlinked, application workflow answers); answer identity/type/scope/provenance; content-bound approval records/fingerprints; question-meaning/scope/reuse permission; edit invalidates approval; revoke immediate; read-time validation; explicit approval for sensitive exact answers (removing blanket non-approvability while preserving context/safety); preserve legacy visibility/no silent migration; implement explicit approval for profile-backed facts bound to exact fact value and source (including source identity), invalidated by fact edits or source changes, never implied by fact presence in `my_profile/`, manageable through the unified Answer Bank experience, preserving provenance without silently converting facts into ordinary global Answer Bank entries, consistently for ordinary and sensitive facts; application answers stay application-scoped unless explicit global add+approve; unify approval/revocation service semantics behind compatibility adapters; define/implement audit/actor minimal metadata needed for later Layer 1.
- **Dependencies:** Phase 0 contract (including Phase 0.1 approved profile-backed fact policy); decisions on UQ-1/UQ-3/UQ-9/UQ-10/UQ-13/UQ-14/UQ-17; no external services/deps.
- **Existing components to preserve:** v1 Answer Bank read compatibility; `answer_bank_service` storage/locking; `question_catalog_service` validation; `questionnaire_service.validate_answer_value` typed validation; profile/preferences authoritative values; workflow locking/recovery/validation; privacy/redaction; legacy lifecycle.
- **Likely files/modules affected:** `scripts/services/answer_bank_service.py`; `scripts/services/questionnaire_service.py`; `scripts/services/question_catalog_service.py`/`question_catalog.json` (policy/meaning metadata changes only with explicit versioning/review); `scripts/services/workflow_service.py` (application-answer integration/fingerprint hooks); new unified answer/approval service modules if chosen; `scripts/runtime/profile_paths.py`; `scripts/services/storage.py`; `scripts/services/privacy.py`; minimal API adapters `scripts/services/ui_api_service.py` / runtime `answers.py` / `workflow.py`; tests.
- **Required tests:** v1/legacy read compatibility; add/edit/update/delete approval reset; direct tampering/detection; revocation immediate; sensitive exact answer approval allowed and invalidated on edit; question meaning/scope/context change invalidation; profile-backed provenance/no silent copy; profile-backed explicit approval bound to exact value and source; fact edit and source change invalidate prior approval; mere presence in `my_profile/` does not authorize reuse; approval manageable through the unified Answer Bank experience; no silent conversion into ordinary global entries; ordinary and sensitive profile-backed facts follow the same approval rule; application-scoped isolation/no auto-promotion; legacy/unlinked visibility/no deletion/migration; conditional approvals; locking/concurrency; privacy/redaction; existing regression tests (updated only intentionally for P6 conflicts).
- **Safety risks:** accidentally auto-converting profile facts or treating fact presence in profile storage as implicit authorization; auto-approving existing/legacy entries; weakening sensitive/legal safety; stale approvals after edits/source changes/race; breaking v1 data or corrupting files; broad API/UI regressions.
- **Acceptance criteria:** One logical Answer Bank API covers all required categories and existing storage; every reusable answer has valid content/question/scope-bound explicit approval; edits/revocation invalidate immediately; sensitive answers are explicitly approvable per P6 with safety preserved; profile-backed facts retain provenance and require valid explicit source/value-bound approval for automatic filling/reuse, are manageable through the unified Answer Bank experience, invalidate approval on fact edit/source change, never authorize reuse merely by existing in `my_profile/`, and are not converted into ordinary global Answer Bank entries; application/global scopes do not leak; legacy answers visible/manageable; all new + existing tests pass.
- **Explicit out-of-scope:** Verified semantic matching (Phase 2); browser filling (Phase 3); Layer 1 (Phase 4); standing auth/auto-submit (Phase 5); full UI consolidation (Phase 6); physical storage migration; tracker schema change; external AI providers/deps.

### Phase 2 — Safe question matching and answer retrieval

- **Scope:** Implement four-way question classification and strict retrieval contract; verified semantic equivalence mechanism (deterministic/curated/testable, no external AI/new deps); context guards for all material distinctions in P16; strict relevance without score-only authorization; ask-user path for ambiguous/new/unmatched; context-change invalidation/pause for sensitive; update retrieval functions used by review/fill to return only authorized classifications and only approved sources (including explicit source/value-bound approval for profile-backed facts; mere profile presence is never authorization); plan/implement mapping UX/API for unknown/ambiguous questions.
- **Dependencies:** Phase 1 answer/approval model including resolved profile-backed fact approval policy; resolution of UQ-1/UQ-3/UQ-7 (context qualifiers/semantic verification) and UQ-17 implementation representation; catalog meaning/context versioning.
- **Existing components to preserve:** deterministic catalog exact/alias/normalized matching and fail-closed ambiguity; catalog validation (choice/decline/condition/type rules); typed answer validation; workflow suggestion non-overwrite and explicit confirmation behavior; privacy.
- **Likely files/modules affected:** `scripts/services/question_catalog_service.py`, `question_catalog.json`; `scripts/services/answer_bank_service.py` retrieval; new matcher/resolver module; `scripts/services/workflow_service.py` (`review_question`); `scripts/services/ui_api_service.py` (classification/blocker responses, minimal UI if needed); tests.
- **Required tests:** negative/positive polarity, sponsorship now vs future, authorization vs future sponsorship, relocation vs travel, country/jurisdiction, license/cert type, single vs multi, conditional/scope/declaration, degree/salary/date/units; exact/verified semantic/ambiguous/new classifications; no approval -> no reuse; profile-backed fact presence without explicit source/value-bound approval -> no reuse; profile fact edit or source change -> approval invalid/reuse blocked; low-score/ambiguous -> ask/block; catalog ambiguity; sensitive materially changed -> pause; existing matching/catalog regression tests.
- **Safety risks:** false semantic equivalence authorizing wrong reuse; jurisdiction/time/negation misses; over-broad matching regression; over-blocking causing workflow stalls; catalog changes invalidating or mis-binding existing approvals.
- **Acceptance criteria:** Only exact/verified semantic equivalent with valid approval can be reused; all P16 distinctions covered by fail-closed tests; ambiguous/unmatched always route to user; retrieval never returns approved solely on score; profile-backed facts are returned for automatic filling/reuse only with valid explicit approval bound to exact value and source, never merely because they exist in profile storage; no invented answers; catalog/existing tests updated and passing.
- **Explicit out-of-scope:** Browser form filling; Layer 1; standing auth/auto-submit; full UI redesign; external semantic APIs/providers/new deps; physical storage migration.

### Phase 3 — Application filling and field-level provenance

- **Scope:** Implement deterministic browser form-fill capability for scoped/supported forms: extraction of fields/labels/types/options/required/conditional/multipage structure; field identification and question resolution via Phase 2; answer retrieval via Phase 1/standing approvals, using profile-backed facts only with valid explicit approval bound to exact value and source; population for text/numeric/date/dropdown/radio/checkbox/multi-select/range/location and conditionals/dynamic pages; error detection and readback; persistence of field provenance and deterministic form snapshot including profile-backed source path, exact fact value, and source/value-bound approval evidence; pause/ask for ambiguous/unmapped/missing/unapproved answers including unapproved profile facts; preserve safety boundaries. No submission click/layer authority in this phase.
- **Dependencies:** Phases 1–2 (including resolved UQ-2 profile-backed fact policy and UQ-17 approval representation); browser adapter boundary decision (UQ-8); form field/snapshot schema contract; local synthetic fixture forms; no real portals/secrets in tests.
- **Existing components to preserve:** one visible browser page; no Enter-in-field behavior; recommended CAPTCHA/MFA pause semantics; portal guidance from `agent/skills/application-fill/reference/`; existing PDF/document verification in `verify_pdf`/`presubmit.py`; profile paths/privacy/locking; workflow state validators/recovery; keep answer source provenance intact.
- **Likely files/modules affected:** new application-fill/browser-adapter/form-snapshot/field-provenance service modules; `scripts/services/workflow_service.py` (persistence linkage); `scripts/services/ui_api_service.py` / `scripts/ui/app.js` (minimal status/preview where needed); `scripts/runtime/profile_paths.py`, `scripts/services/privacy.py`; tests + synthetic HTML fixtures; documentation updates only as needed for engine contract.
- **Required tests:** synthetic local forms for every widget type; exact option text/readback; required/conditional/multipage; dynamic re-render/step reset; validation-error detection; missing/ambiguous/unmapped/unapproved blocks; profile-backed fact unapproved blocks; profile fact approval evidence captured; fact edit/source change invalidates/blocks; form snapshot determinism; provenance completeness for all populated fields; one-page/reuse safety; no submission click; privacy/redaction; no real portal/credentials.
- **Safety risks:** fragile portal selectors/re-renders causing wrong/missing values; accidental Enter/submission; unsupported/fabricated claims entered; provenance gaps/misattribution; privacy leaks; unsafe handling of uploads/conditional fields; unsafe false confidence on unsupported portals.
- **Acceptance criteria:** Local fixture applications fill deterministically with readback matching intended values; every populated field has complete provenance; profile-backed facts are used only with valid explicit source/value-bound approval and provenance shows source path, exact value/approval evidence and detects fact/source changes; ambiguous/unmapped/missing/unsafe cases block or pause with clear reasons; form snapshot captured/hashable; no auto-submit; existing tests pass and new coverage meets all widget/multipage/conditional requirements.
- **Explicit out-of-scope:** Layer 1 gate; standing authorization; automatic submit click; broad untested portal support; full UI consolidation; tracker schema changes; external services/new deps.

### Phase 4 — Single Layer 1 deterministic verification gate

- **Scope:** Implement Layer 1 as single fail-closed deterministic service per §6; validate live form snapshot/provenance/answers/approvals/source/provenance (including explicit source/value-bound approval for every profile-backed fact used for automatic filling/reuse, ordinary or sensitive)/sensitive authorization/required+conditional completeness/readback/cross-field consistency/unsupported-claim detection/declarations/attachments/legal/guard/standing-auth state/safety pauses; bind PASS to full fingerprint including profile-backed fact value/source/approval fingerprints; invalidate on any change including profile fact edit or source change; integrate with submission review/approve/record and auto-submit precondition; persist structured Layer 1 results and blockers; ensure no record/submit path bypasses gate; reconcile/retire generic two-pass human review gate as authoritative prerequisite (P28).
- **Dependencies:** Phases 1–3; snapshot/provenance/approval contracts including resolved profile-backed approval policy and UQ-17; decisions UQ-5/UQ-6/UQ-7/UQ-9/UQ-10/UQ-15/UQ-16; explicit doc/policy migration planning for conflicting review/approval instructions.
- **Existing components to preserve:** `guard.py` preflight/eligibility/company/title/duplicate/legal checks; existing selected-session/run-lock requirements; `presubmit.py` PDF verification & attachment evidence (integrated, not weakened); workflow state validation/locking/recovery/JD invalidation/post-submit protection; legal-blocker rules; CAPTCHA/MFA no-bypass; privacy/redaction; no invented facts.
- **Likely files/modules affected:** new Layer 1/submission gate service; `scripts/runtime/guard.py`; `scripts/runtime/presubmit.py`; `scripts/services/workflow_service.py` (`submission_review`/`approve_submission`/`record_submission` gate integration); `scripts/services/ui_api_service.py`; `scripts/ui/app.js` (submission/blocker display adjustments); `scripts/runtime/profile_paths.py`, `scripts/services/privacy.py`; audit record storage; tests/docs for review gate reconciliation.
- **Required tests:** every Layer 1 check pass/fail and missing/exception/fail-closed case; answer edit/revocation/form DOM change/attachment change/JD change/policy change invalidates PASS; profile-backed fact without explicit source/value-bound approval blocks; profile fact edit or source change invalidates approval/PASS; mere presence in `my_profile/` does not authorize; ordinary and sensitive profile facts tested equally; `record_submission` cannot bypass blockers/stale verification; low-relevance/ambiguous/unapproved sensitive blocks; readback/cross-field/contradiction/unsupported claim blocks; required/conditional completeness; safety pauses (CAPTCHA/MFA/new legal declaration/materially changed immigration/missing sensitive/fee/payment/terms/ambiguous/form change); PDF/attachment checks; deterministic repeatability; audit/redaction; concurrency/race; migration/regression tests.
- **Safety risks:** gate too permissive (esp. LLM-provided classification/values); race between verification and submit; stale approval/snapshot; removing/reducing existing protections unintentionally; overblocking valid apps; exposing sensitive data in audit; breaking current workflows while reconciling docs/tests.
- **Acceptance criteria:** Single authoritative gate exists; only PASS bound to current snapshot/answers/approvals (including profile-backed value/source-bound approvals)/policy/standing auth permits submission; any relevant change including profile fact edit/source change invalidates result and forces rerun; all mandatory checks/failures block/pause; no bypass path; Layer 1 result persisted and auditable; updated documentation/tests align with approved policy; existing safety tests pass.
- **Explicit out-of-scope:** Implementing automatic submit/standing authorization UX (Phase 5) except gate hooks; new form engine features beyond Phase 3; full UI consolidation; tracker schema changes; external AI/new deps.

### Phase 5 — Standing authorization and safe automatic submission

- **Scope:** Implement separate standing submission authorization state (enable/pause/revoke), user controls, automatic submission orchestrator after Layer 1 PASS, mandatory safety pause handling, CAPTCHA/MFA human handoff, confirmation detection, idempotent single click/no duplicate submit, submission/failure audit history including approved profile-backed facts' source/value/approval provenance, tracker integration on confirmed submissions, recovery/retry-safe behavior, controlled policy/doc/test updates to align with P29/P31/P28 (reconcile AGENTS rule 9, application-fill skill, UI and existing tests). User approval per application is no longer required for routine eligible applications under enabled standing authorization; every profile-backed fact used for automatic filling/reuse still requires explicit source/value-bound approval, and mandatory pauses remain.
- **Dependencies:** Phases 1–4 (including resolved profile-backed fact approval policy and UQ-17 implementation); resolved UQ-4/UQ-5/UQ-6/UQ-8/UQ-9/UQ-11/UQ-12; existing Playwright/browser capability (no new deps/services); tracker compatibility; explicit user controls/audit design.
- **Existing components to preserve:** 12-column Excel tracker schema and existing tracker service/statuses/idempotent sync/duplicate identity; workflow locks/recovery/submission protection; archive behavior; guard/preflight; CAPTCHA/security/legal/eligibility safeguards; privacy/no secrets in logs; existing explicit answer approvals (separate from submission auth); no invented answers/payments/binding terms.
- **Likely files/modules affected:** new standing-authorization service/store and auto-submit orchestrator/confirmation detection; Layer 1 integration; `scripts/services/workflow_service.py` (submission states/record integration); `scripts/services/ui_api_service.py`, `scripts/ui/app.js` (standing controls, history, pause/resume); `scripts/runtime/profile_paths.py`, `scripts/services/privacy.py`; `scripts/runtime/tracker_service`/`tracker` usage (no schema change); `scripts/runtime/workflow.py`/`answers.py` as needed; `AGENTS.md`, `agent/skills/application-fill/SKILL.md` + references, `agent/TOOLS.md` policy/doc updates; tests.
- **Required tests:** standing auth off/paused/revoked prevents auto-submit; enabled + Layer1 PASS submits once; every mandatory safety pause blocks/parks appropriately; CAPTCHA/MFA no bypass; new legal declaration/certification, fee/payment, contractual terms block/pause; materially changed immigration/work auth and missing/unapproved sensitive ask user; unapproved profile-backed fact blocks automatic submission even with standing auth; fact edit or source change invalidates approval/Layer 1; mere presence in `my_profile/` never authorizes; ordinary and sensitive profile facts treated consistently; form/answer/approval/policy change invalidates and reruns Layer 1; confirmation detection success/uncertain/no-retry duplicate; crash/recovery; user pause/revoke/individual revocation/edit answer; audit records include required fields, profile-backed source/value/approval references, and redact passwords/MFA/unnecessary sensitive data; history UI/API; tracker row only for confirmed submission, 12-column schema validation; policy-doc and regression tests updated.
- **Safety risks:** auto-submitting wrong/stale/incomplete application; duplicate submissions or tracker rows; failing to detect CAPTCHA/MFA/payment/binding terms; relying on LLM self-certification; standing auth being confused with answer approval; audit leaking sensitive data; breaking current manual flows; destructive portal actions; unreliable confirmation detection; scope creep beyond eligible applications.
- **Acceptance criteria:** Standing authorization/full auto-submission meets every P29–P36 condition and safety pause; auto-submission uses only profile-backed facts with valid explicit source/value-bound approval and never treats presence in `my_profile/` as approval; no submission without valid Layer 1 PASS and all checks; zero duplicate submit on failure/uncertain outcome; user controls work; full audit/failure history available including required profile-fact provenance references; tracker remains compatible/unchanged; explicit governing docs/skills/UI/tests aligned with approved policy; all tests pass.
- **Explicit out-of-scope:** Tracker schema changes/new columns; new paid services/external AI/deps; bypassing safety/legal/CAPTCHA rules; expanding to unsupported portals beyond tested scope; cosmetic redesign; unrelated features.

### Phase 6 — UI consolidation and legacy cleanup, only where necessary

- **Scope:** Consolidate the three answer/approval UI/API surfaces into a clear unified Answer Bank experience (approval state/fingerprint/source/scope, legacy/unlinked management, profile-backed fact list/provenance and explicit source/value-bound approval management including approve/revoke/edit awareness, standing authorization controls, submission/failure history); make CLI/API compatibility paths delegate to unified service; remove/clarify duplicate approval semantics; update docs/skills to final approved workflow; delete truly obsolete adapters only when compatibility/tests allow; no destructive legacy migration or conversion of profile facts into ordinary global entries.
- **Dependencies:** Phases 1–5; UI/browser contract; existing browser tests; user-facing control design.
- **Existing components to preserve:** v1 Answer Bank read compatibility/legacy entries; onboarding flow; profile/preferences source-of-truth; master resume protections; existing API routes where still used (compat adapters); privacy; tracker UI/schema; workflow/guard/safety behavior.
- **Likely files/modules affected:** `scripts/services/ui_api_service.py`, `scripts/ui/app.js`, `scripts/ui/*`, `scripts/runtime/answers.py`, `onboarding.py`, `workflow.py`, service adapters; `AGENTS.md`/skills/docs for final workflow; tests.
- **Required tests:** UI/browser tests for unified approval/legacy/provenance/standing history; profile-backed fact approval management through unified Answer Bank experience (approve/revoke/view exact value+source-bound state; fact edit/source change surfaces invalidation; fact remains in profile storage, not converted into ordinary global entry); API compatibility and CLI tests; privacy/redaction; full regression suites; migration/legacy tests; manual UX review.
- **Safety risks:** UI regressions in onboarding/workspace; breaking bookmarks/API/CLI; accidental deletion/migration of legacy answers; user confusion between answer approval and standing submission authorization; scope creep/cosmetic redesign.
- **Acceptance criteria:** Unified user experience exposes required controls/state including profile-backed fact approvals with exact value/source binding and invalidation visibility; duplicate contradictory surfaces/paths are resolved via adapters or intentional removal with tests; legacy data preserved/visible; profile facts preserved in profile storage without conversion into ordinary global entries; all documentation matches approved policy; all tests pass; no unnecessary changes.
- **Explicit out-of-scope:** New product capabilities, cosmetic redesign, tracker schema changes, external services/deps, physical migration unless separately approved, unrelated refactoring.

---

## 11. Risks and unresolved technical questions

### 11.1 Approved decisions locked (not open)

The rules in §2 are frozen approved product decisions. In particular: unified logical Answer Bank; explicit content-bound approval for reusable answers; sensitive answers approvable with exact explicit approval; profile-backed facts (ordinary and sensitive) may remain in existing profile storage but every fact used for automatic application filling or reuse requires explicit approval bound to its exact fact value and source, invalidated by fact edits or source changes, never implied by finding it in `my_profile/`, manageable through the unified Answer Bank experience, with provenance preserved and no silent conversion into ordinary global Answer Bank entries (Phase 0.1 approved resolution of UQ-2); legacy/linked visibility; four-class matching with no keyword/embedding-only reuse; field provenance/readback; deterministic Layer 1; user-selected standing authorization for automatic submission without per-application approval subject to safety pauses; tracker 12-column compatibility; incremental phase sequence.

### 11.2 Risk register

| Risk | Impact | Mitigation / phase |
|---|---|---|
| Sensitive approvals increase blast radius of wrong reuse | Wrong legal/immigration/salary answer submitted | Exact/context-bound approvals, semantic safety guards, material-change pauses, Layer 1, tests (Phases 1/2/4) |
| Profile-backed fact presence treated as implicit authorization or stale source approval used | Unapproved/stale personal or sensitive fact auto-filled/submitted | Explicit approval bound to exact fact value+source, read-time validity, fact-edit/source-change invalidation, unified Answer Bank management UI, Layer 1 checks (Phases 1-4) |
| Legacy/approved records have no fingerprints; migration could misequate | False trust or data loss | No auto-approval/backfill; explicit review; preserve v1 read; compatibility facade (Phase 1) |
| Lexical/semantic false positive | Wrong answer mapped to different meaning | Negative corpus, context guards, ambiguity ask-user; never score-only (Phase 2) |
| Browser automation fragility | Wrong field/populated value, missed conditional field | Stable semantic locators, readback, snapshot, fixture tests, fail-closed pause (Phase 3) |
| Layer 1 race/staleness or bypass | Submission of unverified/stale form | Single-use snapshot-bound PASS, rerun immediately before click/record, no bypass paths (Phase 4) |
| Auto-submit duplicate or uncertain confirmation | Duplicate applications/tracker rows | Idempotent submission token, confirmation detection, no blind retries, recovery states (Phase 5) |
| Safety pause detection miss (CAPTCHA/MFA/payment/terms/legal) | Unauthorized/invalid submission | Deterministic detection + fail-closed unknown => pause; never bypass (Phase 4/5) |
| Policy/docs conflict (current manual-only/two-pass/approval rules) | Inconsistent behavior and tests | Explicit approved-policy migration in Phases 4/5/6; update AGENTS/skills/UI/tests intentionally |
| Privacy leak in provenance/audit | Sensitive data exposure | Store only needed fields/hashes, redact, never log passwords/MFA/unnecessary sensitive data (all phases) |
| Tracker coupling/regression | Broken existing tracker or incompatible schema | Keep 12 columns/sheets/service; separate audit store; only confirmed submissions synced (Phases 1/5) |
| Scope creep/cosmetic rewrite | Risk to working functionality | Phase gates, non-goals, incremental adapters; no rewrite unless evidence (all phases) |

### 11.3 Resolved product question (approved in Phase 0.1)

- **UQ-2 — RESOLVED / APPROVED in Phase 0.1: Explicit reuse approval for profile-backed facts.** Profile-backed facts may remain in existing profile storage and do not need to be physically migrated into the Answer Bank. Every profile-backed fact used for automatic application filling or reuse must have explicit user approval bound to its exact fact value and source. Editing the fact invalidates its previous approval. Changing its source invalidates its previous approval. Merely finding a fact in `my_profile/` does not authorize automatic reuse. Approval must be manageable through the unified Answer Bank experience. The approval mechanism must preserve profile provenance and must not silently convert profile facts into ordinary global Answer Bank entries. This policy applies consistently to ordinary and sensitive profile-backed facts. See P3/P12, Sections 3, 5, 6, 7, 9, 10, 12, 13. Technical implementation details remain open in UQ-17 (and related UQ-10/UQ-12).

### 11.4 Unresolved technical/product questions

The other 15 originally unresolved questions (UQ-1 and UQ-3 through UQ-16) are preserved below, plus UQ-17 for technical implementation details of the resolved profile-backed fact policy. Each question must be resolved before the dependent phase is accepted. Until resolved, implementation must default to the stricter fail-closed option and must not weaken [APPROVED] rules.

- **UQ-1 — Verification method for "verified semantic equivalent".** No paid services, new dependencies, or external AI providers are allowed. What deterministic mechanism qualifies as verification of semantic equivalence beyond exact/alias/curated rules? Options: curated catalog equivalence rules/aliases plus context guards; deterministic rule-based normalization/negation/entity guards; or another testable local mechanism. Keyword/embedding similarity alone is explicitly insufficient. *Owner/decision needed before Phase 2.*
- **UQ-3 — Context qualifiers for approval/meaning.** Which context dimensions must be part of the answer/question meaning fingerprint and re-check (country/jurisdiction, now vs future, employer-specific, pay currency/period, license/cert type, date/availability, etc.), and how are they extracted/confirmed from portal wording? Needed for P10/P16/P32 in Phases 1–2.
- **UQ-4 — Eligibility scope of standing authorization.** What exactly makes an application "eligible" for standing automatic submission? Confirm whether existing hard checks (approved company, manager/director title exclusion, freshness, duplicate, legal blockers, match/completeness) are the complete eligibility set or whether the user wants additional bounds (e.g., max applications per day, salary floor, locations, portal/company allowlist). Needed Phase 5 (and UI Phase 5/6).
- **UQ-5 — Safety-pause detection/completion semantics.** How are "new legal declaration or employer certification", "materially changed immigration or work authorization question", "application fee/payment/financial commitment", and "contractual agreement/binding terms" detected reliably? What happens to an in-flight form after a pause (preserve state? resume? discard?); how does user confirmation resume automatic flow? Needed Phase 3/4/5.
- **UQ-6 — Single Layer 1 vs existing two-pass review/approval instructions.** P28/P29 conflict with current `AGENTS.md` rule 9, application-fill skill's two-pass review/human approval gate, UI "automatic submission never" text, and tests. Confirm the intended policy migration: supersede the two-pass human gate with Layer 1 as sole gate, keep review.json only as diagnostic/optional or remove, and update instructions/UI/tests in Phase 4/5/6. Cannot implement auto-submit while current policy text remains contradictory.
- **UQ-7 — Explicit approval semantics for sensitive answer reuse.** Confirm how "explicit approval of that exact answer" applies when a portal question is a verified semantic equivalent vs exact; whether sensitive reuse should require exact canonical match only or verified semantic equivalence with curated rules; how context differences (e.g., different country/jurisdiction) and materially changed wording force ask-user. Must satisfy P6 without weakening P15/P16/P32.
- **UQ-8 — Browser automation boundary/architecture.** Should the fill engine be a new application-code browser adapter using existing Playwright capability (one visible page), or a constrained agent-tool protocol? How to enforce one visible page/session reuse, support iframe/portal quirks, and prevent premature submit/Enter? No new dependencies allowed; existing Playwright usage exists in `render_pdf.py`.
- **UQ-9 — Snapshot/verification token lifecycle and race handling.** Define exact snapshot fields, canonical serialization/hash, expiry/single-use semantics, behavior when DOM re-renders during verification, and whether a verification token can survive navigation? Must ensure any relevant change invalidates result (P26).
- **UQ-10 — Approval/integrity storage and tamper model.** Where should content-bound approval and verification/audit records live (existing Answer Bank metadata vs separate profile-local ledger)? Is cryptographic signing/hash chain required, or is deterministic hashing + read-time validation sufficient for accidental/out-of-band edits? Define migration/no-backfill behavior and corruption recovery. No external deps; stdlib hashing is available.
- **UQ-11 — Tracker representation of blocked/manual outcomes and audit linkage.** Should blocked automatic submissions create tracker rows using existing statuses (`Failed`/`Skipped`/`Manual Application Submission Needed`), or remain only in submission/failure history? How should `submission_id`/audit rows link to tracker rows without adding columns (Notes convention vs side index)? Tracker 12-column schema must not change.
- **UQ-12 — Sensitive data retention/redaction in provenance and audit.** Which answer values/field readbacks may be persisted in provenance/audit vs represented only by hash/reference, retention/export policy, and redaction rules for personal/sensitive data while still meeting P20/P35? Explicitly never log passwords, MFA codes, or unnecessary sensitive data; preserve existing no-SSN/ID/bank/card rule.
- **UQ-13 — Legacy/unlinked answer management and catalog linking.** Define user-visible status/approval flow for legacy/unlinked entries, how duplicates/conflicts with newly catalog-linked entries are surfaced, and confirm no automatic merge/rewrite (P13). Required before Phase 1/6.
- **UQ-14 — Conditional/dynamic question semantics across matching and approvals.** How should conditional prerequisites interact with approval validity and reuse when a conditional question becomes available/unavailable or its prerequisite changes? Existing conditional invalidation is a foundation; target must tie approval meaning/context to conditions.
- **UQ-15 — Answer-type/widget mapping.** Define canonical mapping of catalog answer types (`boolean`, `text`, `numeric`, `date`, `range`, `single_choice`, `multi_choice`, `location`) to supported portal widgets and exact option matching, including multi-select cardinality/order and location/range formatting. Needed Phase 2/3.
- **UQ-16 — Definition/verification of "unsupported or fabricated claims" for free text.** Besides source/provenance matching and readback, what deterministic cross-checks/contradiction rules should Layer 1 apply to free-text answers/cover letters/claims? Must not rely on an LLM asserting correctness.
- **UQ-17 — Technical representation and lifecycle of profile-backed fact approvals.** The product policy is approved (UQ-2/P12), but implementation details remain open: exact source identity/fingerprint fields (e.g., `profile_source` path, preferences key, source storage identity), canonical value serialization/hash, approval record storage location/format without converting facts into ordinary Answer Bank entries, detection of source changes (moved/renamed path, profile vs preferences source change, source/version drift), handling/migration of existing profile facts with no approval, and how the unified Answer Bank UI/API exposes, approves, revokes, and displays profile-backed approval state and invalidation. Must satisfy P7/P8/P9/P10/P12 and coordinate with UQ-10/UQ-12/UQ-13. Needed before Phase 1 acceptance.

---

## 12. Test strategy and acceptance criteria

### 12.1 Test principles

- Tests must use disposable synthetic profile directories, synthetic job data, synthetic PDFs, and local synthetic HTML form fixtures. Never use real `my_profile/`, real portals, real credentials/tokens, or real personal/application data.
- Tests must verify deterministic behavior/fail-closed outcomes and must not rely on an external AI provider, paid service, or newly added dependency.
- Public/observable contracts (v1 Answer Bank schema, tracker 12-column schema, guard/privacy/legal safety rules, existing working APIs) must have regression tests before behavior changes.

### 12.2 Test layers

1. **Unit/service tests:** Answer repository/approval fingerprints, edit/revoke invalidation, source/scope/provenance preservation, conditional validity, typed validation, legacy compatibility, locking/concurrency/recovery; profile-backed fact explicit approval bound to exact value and source, fact edit and source change invalidation, mere presence in profile never authorizes reuse, approval manageable through unified Answer Bank experience without converting facts into ordinary global entries, ordinary/sensitive parity.
2. **Matching contract tests:** State matrix for exact / verified semantic / ambiguous / new-unmatched across all P16 distinctions, negation, now/future, jurisdiction, license type, single/multi, conditions/scope/declarations; no-approval/no-reuse; profile-backed facts without valid source/value-bound approval never retrieved for automatic reuse/fill; low-score rejection; context change pause; catalog validation/ambiguity.
3. **Form-fill/browser integration tests (local fixtures):** all widget types, dropdown/multi-select/radio/checkbox/toggle, numeric/date/range/location, conditional fields, multipage, dynamic re-render, readback mismatch, validation errors, attachment filename verification, no Enter/submission, provenance completeness/comparison, profile-backed source/value/approval evidence and edit/source-change invalidation, one visible page.
4. **Layer 1 contract/gate tests:** Every mandatory check pass/fail/exception/missing input; fail-closed behavior; snapshot/answer/approval/profile-fact value or source/profile-fact approval/policy/form/attachment change invalidation; unapproved profile-backed fact blocks; `record_submission`/submission path bypass attempts; safety pauses; deterministic repeatability; race/concurrency; audit record fields/redaction.
5. **Standing authorization/auto-submit tests:** Disabled/paused/revoked states; enabled + Layer1 PASS submits once; every safety pause stops/parks; CAPTCHA/MFA no bypass; legal/payment/terms pauses; profile-backed facts require valid explicit approval and source/value changes invalidate approval/stop auto-submit; confirmation detection success/ambiguity/no blind retry; crash/recovery; user controls; audit/history/UI/API; tracker sync/idempotency/schema unchanged.
6. **Tracker compatibility tests:** Initialize/validate/read/write existing 12-column workbook; duplicate identity; missing tracker recovery; no column/sheet changes; link/sync confirmed submissions only.
7. **Regression/privacy/security tests:** Existing unit/integration/UI/browser/privacy/recovery/guard/presubmit tests; no sensitive leakage; no forbidden storage; policy-content checks where appropriate.

### 12.3 Overall acceptance criteria

- All [APPROVED] rules in §2 are traceable to passing automated tests before their phase closes.
- No automatic reuse without a valid content/question-meaning/scope/context-bound explicit approval; edits/revocations invalidate immediately; sensitive answers are approvable under exact explicit approval without blanket prohibition. For profile-backed facts (ordinary and sensitive), every fact used for automatic application filling or reuse has explicit approval bound to its exact value and source; fact edits or source changes invalidate prior approval; mere presence in `my_profile/` never authorizes; approval is manageable through the unified Answer Bank experience; provenance is preserved and facts are not silently converted into ordinary global Answer Bank entries.
- No automatic submission unless standing authorization is enabled, all P31 conditions hold, Layer 1 passes on actual current form state, and no mandatory safety pause applies.
- Any relevant change after verification invalidates Layer 1 result; no path can bypass Layer 1; any failed/missing/uncertain mandatory check blocks submission.
- Every populated field has complete provenance and verified actual readback; unsupported/fabricated claims never submit.
- Tracker 12-column schema/sheets unchanged and existing tracker behavior preserved; submission failure/audit history available without schema break.
- Legacy/unlinked answers and v1 Answer Bank data remain visible/manageable/compatible; no silent migration/deletion.
- Test suite runs with synthetic fixtures only, no external AI/payment/new dependencies, and no real profile/secret access.

---

## 13. Explicit non-goals and compatibility constraints

### 13.1 Non-goals

- **[APPROVED]** No full rewrite; incremental extension is required unless repository evidence later proves otherwise.
- **[APPROVED]** No physical Answer Bank/workflow migration merely for logical unification (P2); profile-backed facts may remain in existing profile storage and do not need physical migration into the Answer Bank (P12).
- **[APPROVED]** No changes to the existing 12-column Excel tracker schema, columns, or sheet contract (P37).
- **[APPROVED]** No paid services, new dependencies, or external AI providers (P40).
- **[APPROVED]** No cosmetic or low-priority scope expansion (P39); no unnecessary portal expansion/UI redesign outside required consolidation.
- **[APPROVED]** No invented answers, no security/CAPTCHA/MFA bypass, no accepting binding terms or payments, no weakening legal/eligibility safeguards (existing safety constraints + P19/P32/P33).
- **Phase 0 non-goals:** no code/test/config/dependency/existing-doc changes; no commit/push; no Phase 1 work; no private profile/backups inspection.

### 13.2 Compatibility constraints

- **Answer Bank v1 compatibility:** Existing `answers-bank.json` v1 files must remain readable; existing metadata keys/statuses remain compatible at the facade/view layer; no automatic legacy approval/backfill; legacy/unlinked entries preserved/visible.
- **Profile/preferences source-of-truth:** Profile-backed facts may remain in existing profile storage and keep `profile_source` provenance; never silently convert them into ordinary global reusable Answer Bank entries (P12). Every profile-backed fact used for automatic application filling or reuse must have explicit approval bound to the exact fact value and its source; editing the fact or changing its source invalidates previous approval; merely finding a fact in `my_profile/` does not authorize reuse; approval must be manageable through the unified Answer Bank experience. Applies consistently to ordinary and sensitive profile-backed facts.
- **Workflow state compatibility:** Preserve existing workflow state data/validators/recovery/locking, protected submission state, post-submission snapshots, JD-change invalidation; add new fields compatibly.
- **Tracker compatibility:** Keep `COLUMNS` exactly as in `scripts/runtime/tracker.py` (12 columns), keep `Applications`/`Legend` contract, existing statuses, idempotent sync, duplicate checks, missing-tracker recovery. Store new audit/provenance outside tracker cells/columns; no tracker schema changes.
- **Existing working functionality:** Preserve onboarding, profile/preferences writes, UI/CLI paths via adapters until intentional Phase 6 consolidation; preserve privacy/redaction and existing tests (updating tests only for explicit approved policy changes).
- **Repository/safety constraints:** `my_profile/` private and Git-ignored; never `git add -f` profile data; never inspect/read/expose private profile contents, credentials, tokens, private application contents, or `data/backups/pre-refactor-2026-10-31.zip`; do not modify `main` or merge PR #3.

---

*End of Phase 0 product requirements and architecture contract, as amended by Phase 0.1 (UQ-2 resolved by approved profile-backed fact approval policy). Implementation begins only after explicit approval of this document; Phase 1 has not been started.*
