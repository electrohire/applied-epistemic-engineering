# Feature Specification: Link Integrity — Accepted Requirements Bound to Discovered Tests or Approved Verification

**Feature Branch**: `spec010/link-integrity`

**Created**: 2026-11-29

**Status**: Draft — claims assessed (after_specify, 2026-11-29; outcome
gather_evidence, the expected posture for a draft bundle; the claims
load with stage defaulted to `created`, recorded in the assessment
metadata, matching the repo's other spec bundles; see
`assessment.json`). This spec is the second slice of the
execution-evidence control loop (engine issue #57, the umbrella),
after Spec 009 (execution evidence). It specifies how an accepted
requirement's declared link to a test is checked against the tests
that actually exist, and how a requirement may instead be covered by
an explicitly approved non-test verification. No implementation is in
this spec; implementation follows as tasks after assessment, in this
repo.

**Input**: Engine issue #59 (enforce accepted requirement links to
real tests or approved verification), under umbrella #57. The
umbrella's order governs: Spec 009 defined the execution record and
its outcome contract first; this spec consumes the record's test
inventory. The extension preflight (spec-kit-aee #31) and
status-preserving context export (engine #60) are later slices and
out of this spec's scope.

## Why this spec, and why this slice now

The engine's links between requirements and tests are declarations,
not facts. The gap register is generated from a verification matrix:
a row names a test by a textual ID, and the gap closes when that ID
string shows up in a passing-evidence file. Nothing ever resolves the
ID against the test tree — the file may not exist, the ID may name
nothing, two rows may share one ID, a test may have been renamed or
deleted — and the register cannot tell the difference. Spec 009 gave
executions an inventory, but the inventory is whatever the runner
says it collected, and the one current-tree test-ID set the checker
consumes is supplied by the caller as a hand-authored document.
Nothing in the engine discovers the tests a project actually has.
This spec gives the engine a discovered, managed test inventory;
resolution of every declared link against it; integrity findings for
the ways links rot; and an approval record — inspectable, never
self-granted — for the requirements a test genuinely cannot cover.

Every current-state statement below was grounded in a read of the code
on main at `11bb6b4` on 2026-11-29; citations are in the claims bundle.

## Current state (summary)

| Element | State | Basis |
|---|---|---|
| Gap-register links | **Declared strings, never resolved** | `gaps.py` parses matrix rows by regex (`T-[A-Z]+-\d+` IDs, free-text requirement column) and closes a gap when the ID string appears in the passing set collected from evidence JSON files; no step opens the test tree (TA-010-01). |
| Test discovery | **Absent** | Nothing in `src/aee` enumerates a test tree; the only test-ID set the engine consumes, `CheckoutState.test_ids`, is caller-supplied in a hand-authored JSON document (TA-010-02). |
| Duplicate / ambiguous IDs | **Undetectable** | Matrix rows are enumerated positionally; two rows sharing one test ID yield two entries, and the passing set is a set, so one passing string closes both (TA-010-03). |
| Renames and deletions | **Invisible as such** | Applicability reports a vanished test ID as missing and the record stale; nothing distinguishes deleted from renamed, and the gap register has no corresponding notion at all (TA-010-04). |
| Non-test verification | **No approval model** | A gap closes by passing-string match or by manual `--close`, which records a timestamp and no method, rationale, scope, approver, or evidence; `approv` returns zero hits across `src/aee` (TA-010-05). |
| Orphan tests | **Uncomputable** | With no inventory of the tests a project has, "tests no accepted requirement links to" cannot be reported; the register shows only matrix-declared rows (TA-010-06). |
| Execution records | **Present, self-declared** | Spec 009 records carry `requirement_ids`, `test_ids`, and a collected `test_inventory` as sealed strings; `check_requirement` matches by string membership. The record is the input this spec's inventory checks against, not a substitute for discovery (TA-010-02, TA-010-04). |

## R1 — The managed test inventory (discovery)

**Requirements.**
- R1.1 A project declares its managed test scope: the roots and
  inclusion rules that define which tests the integrity check is
  responsible for. Discovery enumerates the tests in scope and
  produces the managed inventory: a versioned document
  (`schema_version`) recording the scope declaration, the code
  revision it was taken at, and one entry per test carrying a stable
  identity — the test's ID, its location, and a content hash of the
  test's source. Loading is strict under the Spec 002 FR-1 rules: an
  unknown field or an unknown `schema_version` is a loud error.
  *Acceptance: test. This does not establish that the declared scope
  is the right scope — a test outside the declared roots is outside
  the check, by declaration, and the report says what the scope was.*
- R1.2 Discovery never executes a test. It reads source; it does not
  run the suite, import test modules as a side effect of checking, or
  invoke a runner. Whether a runner-collection mode may supplement
  static discovery — and under what producer trust, since collection
  executes import-time code — is an open decision (OD-010-1). Until
  it is settled, discovery is static only.
  *Acceptance: test, including a fixture test whose import or body
  would create a detectable side effect. This does not establish that
  a statically discovered test is runnable — a test can exist and
  still fail to collect; runnability is execution, and execution is
  Spec 009's ground (R6).*
- R1.3 Discovery that cannot complete — an unreadable root, an
  unparseable file, a scope declaration that does not load — yields
  an **incomplete** inventory with the failures named, never a
  silently partial inventory presented as complete. Every downstream
  judgment made against an incomplete inventory inherits that fact
  (R4.2).

## R2 — Link resolution

- R2.1 The accepted-requirement scope is likewise declared: the set
  of requirements whose links this check is responsible for, each
  with the test IDs it declares. Today's declaration form is the
  verification matrix; a claims bundle's accepted claims are the
  other form the engine already carries. Each declared link resolves
  against the managed inventory to exactly one of: **resolved** (the
  ID names exactly one inventoried test), **missing** (the ID names
  no inventoried test), **ambiguous** (the ID names more than one),
  or **broken** (the ID resolves but the test's file or content no
  longer matches the inventory entry it resolved against).
  *Acceptance: test — one fixture per resolution state. This does
  not establish that a resolved link is a good link: the test may
  assert nothing about the requirement. Link integrity is existence
  and identity, not adequacy.*
- R2.2 Links are many-to-many and shared tests are modeled as such:
  one test may serve several requirements and one requirement may
  name several tests, and neither direction is an error. Sharing is
  reported as fact, never folded into a per-requirement pass.

## R3 — Integrity findings: duplicates, renames, deletions

- R3.1 The check detects and reports, deterministically: test IDs
  declared more than once in the requirement scope; test IDs
  discovered more than once in the inventory; links to files that do
  not exist; and links whose IDs exist nowhere in the inventory.
  A duplicate is a finding with both locations named, never a silent
  first-wins or last-wins.
- R3.2 Renames and deletions are judged by diffing inventories: given
  a prior inventory (or a Spec 009 record's collected inventory) and
  the current one, an ID that vanished with no successor is
  **deleted**; an ID that vanished while a new ID appeared at the
  same location or with matching content is a **rename candidate**,
  reported as a candidate with its basis. A rename candidate is never
  silently re-linked: the requirement's link stays broken or missing
  until a human or a fresh declaration re-points it.
  *Acceptance (R3): test — fixtures for a duplicated matrix ID, a
  duplicated discovered ID, a deleted test, a renamed test (same
  location, new ID), and a moved test. This does not establish that
  rename detection is complete: a test that is renamed and rewritten
  in the same edit may present as delete-plus-add, and the report's
  candidate language says so.*

## R4 — Orphans and uncovered requirements, reported separately

- R4.1 The report carries two distinct sections: **unlinked managed
  tests** (inventoried tests no accepted requirement links to) and
  **uncovered accepted requirements** (requirements with no resolved
  link and no approved non-test verification under R5). Neither is
  folded into the other, into the gap register's open count, or into
  a single coverage number.
- R4.2 Incomplete discovery (R1.3) makes coverage **unknown**, not
  clean: a report built on an incomplete inventory states that its
  orphan and uncovered sections are lower bounds, in those words.
  An incomplete inventory never yields a clean-coverage result.
  *Acceptance (R4): test — fixtures for an orphan test, an uncovered
  requirement, a shared test (in neither section), and an incomplete
  inventory. This does not establish that full link coverage means
  the requirements are verified — coverage of links is not coverage
  of behavior; execution outcomes are Spec 009's separate judgment
  (R6).*

## R5 — Approved non-test verification

- R5.1 An accepted requirement may be covered without a test only by
  an approval record: a versioned, strictly loaded document naming
  the requirement, the verification **method** (identified, not
  free-text "manual"), the **rationale**, the **scope** the approval
  covers, the **approver** (a named human identity), an **evidence**
  reference, and the instant of approval. The approval is an
  inspectable event: it is sealed by its content hash like a Spec 009
  record, and a later approval supersedes an earlier one only by
  pointing at it.
- R5.2 No self-approval. The approver must be distinct from the
  record's producer, and an agent-asserted approval — one whose
  approver identity is itself only asserted by the producing agent —
  does not cover a requirement. An agent-written "N/A", a draft
  proposal, or a rationale with no approver is not an approval and is
  reported as an uncovered requirement with the attempt noted.
- R5.3 What establishes that an approval event is the named human's —
  an offline-verifiable attestation, or a ledger-anchored event
  against the identity registry — is an open decision (OD-010-2),
  the same shape as Spec 009's OD-009-1. Until it is settled, an
  approval's provenance is reported as recorded-but-unauthenticated
  and any coverage resting on it carries that qualifier; the phase
  ships with the qualifier in force, not as a placeholder.
  *Acceptance: test — fixtures for a complete approval, an approval
  missing each required field (each named), a self-approval, an
  agent-asserted approval, and a superseded approval. This does not
  establish that an approved method actually verified the requirement
  — it establishes that a named human approved a named method with
  inspectable provenance, which is the strongest statement records
  can carry here.*

## R6 — Link validity is not execution; freshness is carried, not merged

- R6.1 The link check's states (R2.1, R3, R4) are a separate
  vocabulary from Spec 009's R4 execution outcomes, and the two are
  never merged, rescaled, or substituted for one another. A resolved
  link does not upgrade an execution outcome; a `verified_passing`
  outcome does not repair a broken link. Where both exist for a
  requirement, the surfaces present them side by side.
- R6.2 Freshness integrates by carrying provenance, not by merging
  judgments: every link report names the inventory's code revision
  and the checkout's. Where the two differ, links touching changed
  paths are **unknown**, mirroring Spec 009 R3.2's conservative
  default — never resolved on the strength of a stale inventory.
  Date-based freshness (FR-8.6) is unchanged and applies to the
  approval records and evidence as it does elsewhere.
  *Acceptance: test — a requirement whose link is resolved and whose
  execution outcome is `missing` reports both, unchanged; an
  inventory from another revision yields unknown links on changed
  paths and resolved links elsewhere. This does not establish that
  the two vocabularies can never be composed — the evaluator contract
  question is OD-010-3; it establishes that neither silently stands
  in for the other.*

## R7 — Compatibility and migration

- R7.1 Existing verification matrices remain valid declarations of
  requirement scope and links, and existing gap registers keep their
  gaps: regeneration under this spec adds integrity findings without
  erasing an existing gap or closure. A closed gap whose test no
  longer resolves is **flagged** as a finding for a human — never
  silently reopened and never silently kept clean.
- R7.2 The methodology version does not change. Link integrity is a
  checking surface, not a scoring term: historical assessments and
  scores are byte-stable, and bundles without inventories or approval
  records load and score exactly as before.
  *Acceptance: test — the existing suite unmodified, plus
  before/after fixtures in the Spec 006 pattern: a register with a
  closed gap on a since-deleted test regenerates with the gap intact
  and the finding attached.*

## R8 — Surfaces

- R8.1 CLI: `aee links check` — resolve a declared requirement scope
  against a managed inventory and emit the deterministic report
  (resolution states, integrity findings, orphan and uncovered
  sections, approval coverage with its provenance qualifier) — usable
  without the extension. The packaged standalone skill documents the
  same operation in the same words.
- R8.2 Whether per-requirement link state joins the Spec 009
  evaluator contract — as a new contract version the evaluator
  validates — or remains an engine-side report in this spec is an
  open decision (OD-010-3), settled in the evaluator's own change if
  it rides the envelope. This spec does not invent a field the
  contract does not have.
  *Acceptance: test — CLI output fixtures over the R2–R5 fixture
  matrix; a docs-consistency check that the skill text and the CLI
  help name the same states. OD-010-3 is a gate for the contract
  phase, not for the engine surfaces.*

## Sequencing and boundaries

- This spec: inventory and discovery, link resolution, integrity
  findings, orphan/uncovered reporting, approval records, engine
  surfaces.
- Before it: Spec 009 (execution evidence) — merged; this spec
  consumes its records' test inventories and its outcome vocabulary
  by reference, and changes neither.
- After it, in the umbrella's order: the extension preflight
  (spec-kit-aee #31) against the Spec 009 contract; then context
  export (engine #60).
- Boundaries carried from the issues, verbatim in effect: extend the
  existing graph, ledger, and deterministic validation; no second
  claim-scoring layer; no LLM confidence as execution proof; missing,
  stale, or untrusted evidence never silently becomes a pass; human
  authorization is an inspectable event, never an agent's invented
  approval. Recording and checking evidence does not certify general
  truth, safety, compliance, or correctness. The managed inventory is
  the declared scope only — this check makes no statement about tests
  outside it, and says so in every report.

## Open decisions

- **OD-010-1** (gate, R1.2): discovery mechanism — static parse only,
  or a runner-collection supplement under producer trust.
- **OD-010-2** (gate, R5.3): approver authentication — what makes an
  approval event the named human's (offline-verifiable attestation,
  or a ledger-anchored identity-registry event). Until settled,
  approvals are recorded-but-unauthenticated and coverage resting on
  them carries the qualifier.
- **OD-010-3** (gate, R8.2): whether per-requirement link state joins
  the Spec 009 evaluator contract as a new contract version, or stays
  an engine-side report in this spec. **SETTLED 2026-11-29 (Phase 4):
  it stays an engine-side report** — see
  `od-010-3-addendum.md` in this directory for the decision and its
  rationale.

## Claims

TA-010-01 through TA-010-07 in `claims.json` beside this file: the
grounded current-state observations above, each with its falsification
test. The requirements themselves are design commitments of this spec,
assessed when the implementation's evidence exists, not before.

## Decision addendum — 2026-12-12

- **OD-010-1 settled (Decision 9): static local, attested runner
  supplement.** Local discovery remains static and executes nothing;
  runner collection may supplement it only under a verified CI
  attestation. The supplement stops at the same undefined
  attestation protocol named in Spec 009's 2026-12-12 addendum,
  plus the supplement's own undefined merge rule (which inventory
  wins on conflict, and how import-time execution is disclosed).
  Static discovery is unchanged and remains the only mode shipped.
- **OD-010-2 settled (Decision 10): offline-verifiable
  attestation.** Authenticated approvals use the same offline
  attestation trust model as CI evidence; no home-grown identity
  registry. Implementation stops at the Spec 009 protocol gap plus
  human-identity issuance: who issues an approver attestation, what
  identity claim it carries, and its revocation. Until a verifier
  ships, approvals stay recorded-but-unauthenticated; the gate
  constant is not flipped on the decision alone.
