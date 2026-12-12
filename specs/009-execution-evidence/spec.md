# Feature Specification: Execution Evidence — Capture, Applicability, and the Shared Gate Contract

**Feature Branch**: `spec009/execution-evidence`

**Created**: 2026-11-29

**Status**: Draft — claims assessed (after_specify, 2026-11-29; outcome
gather_evidence, the expected posture for a draft bundle; the claims
load with stage defaulted to `created`, recorded in the assessment
metadata, matching the repo's other spec bundles; see
`assessment.json`). This spec is the
first slice of the execution-evidence control loop (engine issue #57,
the umbrella). It specifies the engine's execution record and its
applicability rules, and the versioned outcome contract the evaluator
composes. No implementation is in this spec; implementation follows as
tasks after assessment, in this repo and in spec-kit-evaluator.

**Input**: Engine issues #58 (capture trusted execution evidence and
invalidate stale verification) and #17 in spec-kit-evaluator (version
the gate contracts without duplicating AEE semantics), under umbrella
#57. The umbrella's order governs: define versioned contracts before
adapter dependencies; scoped preflight in the extension (spec-kit-aee
#31) consumes this contract and is a later spec, as are strict
requirement/test link integrity (#59, later engine spec) and
status-preserving context export (#60, later engine spec).

## Why this spec, and why this slice first

The engine can inspect evidence *files* — it resolves a reference,
recomputes its hash, and derives a source quality — but nothing in the
engine represents an *execution*: a command that ran, on a particular
code revision, producing a particular result. Verification claims
therefore rest on prose summaries and on date-based freshness, and the
2026-10 benchmark record showed what that costs: the structured arms'
checkpoints went ungraded because collection failed, and the failure
was indistinguishable in the record from a run that never happened.
This spec gives the engine a versioned execution record, rules for
when a record still applies to the code in front of it, and an outcome
vocabulary in which missing, stale, untrusted, incomplete, failed, and
verified-passing are different answers — none of which silently
becomes a pass.

Every current-state statement below was grounded in a read of the code
on main at `44d1ab8` on 2026-11-29; citations are in the claims bundle.

## Current state (summary)

| Element | State | Basis |
|---|---|---|
| Execution record | **Absent** | No field, type, or module represents a command run: `exit_status`, `tree_hash`, and `code_revision` return zero hits across `src/aee` (TA-009-01). |
| Evidence checking | **Files, not executions** | `evidence_check.py` (Spec 002 FR-3) resolves confined refs and recomputes content hashes; it binds evidence to a file's bytes, never to a run or a revision (TA-009-02). |
| Freshness | **Date-based only** | `scoring.py` classes evidence fresh/recent/stale by `observed_at` against `as_of`; unknown counts as stale (FR-8.6). Nothing asks whether the code or tests changed since the evidence was produced (TA-009-03). |
| Requirement/test links | **Declared, not discovered** | `gaps.py` builds the gap register from verification matrices and stable test IDs; a textual ID does not establish that a runnable test exists (TA-009-04). This is #59's ground and is out of this spec's scope. |
| Evaluator phases | **After-the-fact only** | The evaluator's result phases are `after_*` (after_specify, after_plan, …); no preflight or execution phase exists, so the contract decision in R6 is real, not cosmetic (TA-009-05). |

## R1 — The execution record (schema v1)

**Requirements.**
- R1.1 An execution record is a versioned document (`schema_version`)
  carrying: the exact command and arguments; the exit status; start
  and end instants and duration; the repository identity and the code
  revision (commit or tree hash) the run executed; the dirty-tree
  scope, as the list of paths dirty at run time or an explicit
  `clean`; the requirement and test IDs the run claims to cover; the
  test inventory the runner collected (test IDs, or an explicit
  `collection_failed` with the error); hashes of the log and artifact
  files the record points at; and the producer block of R5.
  *Acceptance: test. This does not establish that any field is true —
  it establishes that a record missing a field is malformed, loudly.*
- R1.2 Records are append-only in the ledger's terms: a record is
  sealed by its content hash, and a later record supersedes an earlier
  one only by pointing at it, never by editing it. Failed runs and
  failed collections are records too and are retained.
  *Acceptance: test. This does not establish that history is complete —
  only that what is in the record cannot be quietly rewritten.*
- R1.3 Strict loading, under the Spec 002 FR-1 rules: an unknown field
  or an unknown `schema_version` is a loud error, never a silent
  default.

## R2 — Ingestion never executes

- R2.1 Reading, validating, or checking an execution record never runs
  the command it names, and never fetches a URL it names (the
  evidence-check discipline: URL refs are `unresolvable_offline`).
  Artifact references are confined to the project root with the
  existing path-safety rules, and their hashes are recomputed on
  ingestion; a mismatch is a finding, not a warning.
  *Acceptance: test, including a record whose command is destructive
  and a record whose artifact path escapes the root. This does not
  establish that a well-formed record is honest — that is R5's
  problem, and it is only partly solvable.*

## R3 — Applicability: when a record still counts

- R3.1 A record *applies* to a checkout only if the checkout's revision
  or tree hash matches the record's, or every path that differs is
  outside the record's declared relevance scope (the code, tests, and
  configuration the run exercised, named in the record).
- R3.2 A change to a relevant code, test, or configuration path makes
  the record **stale** for the changed scope. A record whose relevance
  cannot be established — no scope declared, or the current tree
  cannot be read — is **unknown**, never fresh. The conservative
  default is unknown.
- R3.3 Date-based freshness (FR-8.6) is unchanged and continues to
  apply to evidence generally; applicability is an additional,
  independent judgment about execution records, and the two never
  override each other. A record can be date-fresh and stale, or
  date-stale and applicable; both facts are reported.
  *Acceptance (R3): test — fixtures for a clean match, an
  unrelated-change match under declared scope, a relevant-change
  stale, a renamed test, a deleted test, and a scope-less record.
  This does not establish that the declared scope was honest; an
  understated scope is a producer-trust failure (R5), surfaced as
  untrusted when detected, and otherwise a stated limitation.*

## R4 — The outcome vocabulary

- R4.1 Checking a requirement's execution evidence yields exactly one
  of: `verified_passing`, `failed`, `collection_error`, `incomplete`
  (the run happened but its inventory or artifacts are partial),
  `stale`, `untrusted`, `unknown`, or `missing`. The distinctions in
  issue #58 — a real passing run, a failed collection, an incomplete
  inventory, a mismatched revision — are never folded into one another.
- R4.2 No outcome defaults to `verified_passing`: an absent field, an
  unparseable record, an unsupported schema version, or an
  unresolvable artifact is `unknown` or `missing`, with the reason
  carried in the result.
- R4.3 Outcomes compose deterministically: a requirement covered by
  several records takes the strongest *applicable, trusted* passing
  record if one exists, and otherwise the most severe applicable
  outcome, under a precedence table this spec's plan must state in
  full. Composition never upgrades: a stale pass plus a fresh failure
  is a failure with a stale pass noted, not a pass.
  *Acceptance (R4): test, over the full fixture matrix of R3 and R5.
  This does not establish that a `verified_passing` outcome means the
  requirement is met — it means a trusted, applicable record says the
  tests passed; the tests' own adequacy is #59's and the claims'
  business, not this spec's.*

## R5 — Producer trust

- R5.1 Every record names its producer class: `trusted_ci`,
  `locally_observed`, or `agent_asserted`. The class is part of the
  sealed record.
- R5.2 A claimed runner name, a URL, or an exit code alone never
  establishes `trusted_ci`. What does establish it is an open decision
  (OD-009-1): the candidates are a CI-issued attestation the checker
  can verify offline, or a hash-chained runner log anchored in the
  ledger at run time. Until OD-009-1 is settled, every producer is at
  best `locally_observed`, and `agent_asserted` records can never
  yield `verified_passing` — they cap at `unknown` with the assertion
  noted.
- R5.3 Tampering is detectable, never silently absorbed: a record
  whose artifact hashes, inventory hash, or seal does not recompute is
  `untrusted`, with the failed check named.
  *Acceptance: test — forged-producer, hash-tampered, and replayed
  fixtures (a valid record re-presented against a different revision
  is `stale` or `untrusted`, never `verified_passing`). The OD-009-1
  decision itself is a gate: a named human settles it before any
  `trusted_ci` outcome can be emitted.*

## R6 — The evaluator contract

- R6.1 The engine publishes a versioned contract (its own schema
  version, independent of the methodology version) carrying, per
  requirement: the R4 outcome, the record references and hashes behind
  it, the producer class, and the applicability facts. Rich engine
  data stays in engine-namespaced state; the contract is the minimal
  shared surface issue #17 asks for.
- R6.2 The evaluator validates the envelope and composes outcomes
  deterministically under its existing clarify / gather_evidence /
  iterate / block semantics. It does not rescale claims, interpret
  free text as proof, or invent an outcome the contract does not
  carry. An unknown contract version is an explicit error outcome,
  never a pass.
- R6.3 The preflight representation — a new result phase, or a
  compatible use of an existing phase envelope — is decided in the
  evaluator's own change, against this contract, and recorded as
  OD-009-2 before any adapter ships. This spec does not invent a hook
  the evaluator does not have.
  *Acceptance: test — Python, Bash, and PowerShell composition over
  identical fixtures (complete, stale, malformed, conflicting,
  skipped, multi-evaluator) produce identical outcomes; released
  envelopes keep working unchanged. OD-009-2 is a gate.*

## R7 — Compatibility

- R7.1 The methodology version does not change. Historical assessments
  and scores are byte-stable: execution evidence enters scoring only
  as evidence under the existing semantics (kind, direction, source
  quality), never as a new scoring term.
- R7.2 Bundles and assessments without execution records load and
  score exactly as before; absence of records is reported as
  `missing` outcomes in the new surfaces only.
  *Acceptance: test — the existing suite, unmodified, plus
  before/after assessment fixtures in the Spec 006 pattern.*

## R8 — Surfaces

- R8.1 CLI: `aee execution ingest` (validate and seal a record) and
  `aee execution check` (R3/R4 outcomes for a scope of requirements),
  both deterministic, both usable without the extension. The packaged
  standalone skill documents the same two operations in the same
  words.
- R8.2 The extension's runner and the evaluator consume the R6
  contract; neither re-implements applicability. One semantics, three
  surfaces.
  *Acceptance: test — CLI output fixtures; a docs-consistency check
  that the skill text and the CLI help name the same outcomes.*

## Sequencing and boundaries

- This spec: engine record, applicability, outcomes, contract.
- Next: link integrity (#59) as its own engine spec, consuming R4's
  `incomplete` and the test inventory R1 requires; then the extension
  preflight (spec-kit-aee #31) against the R6 contract and OD-009-2;
  then context export (#60).
- Boundaries carried from the issues, verbatim in effect: extend the
  existing graph, ledger, and deterministic validation; no second
  claim-scoring layer; no LLM confidence as execution proof; missing,
  stale, or untrusted evidence never silently becomes a pass; human
  authorization is an inspectable event, never an agent's invented
  approval. Recording and checking evidence does not certify general
  truth, safety, compliance, or correctness.

## Open decisions

- **OD-009-1** (gate, R5.2): what establishes a `trusted_ci` producer —
  offline-verifiable CI attestation, or a ledger-anchored runner log.
- **OD-009-2** (gate, R6.3): the preflight representation in the
  evaluator — new phase, or compatible existing-phase envelope.

## Claims

TA-009-01 through TA-009-06 in `claims.json` beside this file: the
grounded current-state observations above, each with its falsification
test. The requirements themselves are design commitments of this spec,
assessed when the implementation's evidence exists, not before.

## Decision addendum — 2026-12-12

**OD-009-1 settled by the owner (Decision 8): CI attestation
verified offline.** Trusted CI evidence requires a CI-issued
attestation the checker verifies offline; a hash-chained log alone
does not establish producer trust.

Implementation stop, exact gap: no attestation protocol is defined
in this spec — format (for example DSSE/in-toto versus another
envelope), trust root and its offline distribution/update, accepted
issuer and workflow/repository identity claims, the exact binding to
the sealed record hash, code revision and artifacts, freshness and
revocation handling, and how verification works under the engine's
no-required-runtime-dependencies boundary. Until those are defined
and a verifier ships with forged, replayed, wrong-workflow, and
tampered fixtures, the code cap stays in force:
`trusted_ci` claims are credited at most as `locally_observed`.
Flipping the gate constant on the decision alone would credit
unverified claims, so it is not flipped. No credential or external
service was introduced.
