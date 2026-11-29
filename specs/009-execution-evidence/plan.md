# Spec 009 Implementation Plan: Execution Evidence

Companion to `spec.md` in this directory. The spec is the contract;
this plan is the build order. Each phase lands as its own pull request
with its tests, in this repo unless a phase says otherwise, and no
phase starts until the previous phase's tests are green on main.

## Phase 1 — The record (R1, R2)

- `src/aee/execution.py`: the execution-record model under the Spec
  002 FR-1 strict-loading rules (unknown field or schema version is a
  loud error), content-hash sealing, and supersede-by-pointer.
- Ingestion that never executes: artifact refs confined to the project
  root under the evidence-check path-safety rules, hashes recomputed
  on ingest, URL refs reported `unresolvable_offline`.
- Tests: malformed records (each missing field named), a record whose
  command is destructive (never run), an escaping artifact path, a
  hash mismatch, a replayed record.

## Phase 2 — Applicability and outcomes (R3, R4)

- Applicability against a checkout: revision/tree match, declared
  relevance scope, changed relevant input → `stale`, unprovable
  relevance → `unknown`. Date freshness (FR-8.6) untouched and
  reported independently.
- The R4 outcome set with the composition precedence table stated in
  code and tested over the full fixture matrix: clean pass, relevant
  change, renamed test, deleted test, scope-less record, failed
  collection, partial inventory, tampered artifact.
- Gate: OD-009-1 must be settled before any `trusted_ci` outcome can
  be emitted; until then producers cap at `locally_observed`, and
  `agent_asserted` caps at `unknown`. The phase ships with that cap
  in force, not as a placeholder.

## Phase 3 — Surfaces (R8, R7)

- `aee execution ingest` and `aee execution check`, deterministic
  output, usable without the extension; the packaged standalone skill
  documents the same operations in the same words, with a
  docs-consistency test.
- Compatibility proof: the existing suite unmodified, plus
  before/after assessment fixtures in the Spec 006 pattern showing
  historical scores byte-stable and record-less bundles unchanged.

## Phase 4 — The contract, evaluator side (R6)

- The engine publishes the versioned contract envelope (its own
  schema version, independent of the methodology version).
- In spec-kit-evaluator: envelope validation and deterministic
  composition under the existing clarify / gather_evidence / iterate
  / block semantics; unknown contract version is an explicit error
  outcome. Python, Bash, and PowerShell composition over identical
  fixtures produce identical outcomes.
- Gate: OD-009-2 (preflight representation) is settled in the
  evaluator's own change before any adapter ships.

## After this spec

In the umbrella's order: link integrity (engine #59) as Spec 010,
consuming the record's test inventory; extension preflight
(spec-kit-aee #31) against the Phase 4 contract; context export
(engine #60) last.
