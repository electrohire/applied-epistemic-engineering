# Spec 010 Implementation Plan: Link Integrity

Companion to `spec.md` in this directory. The spec is the contract;
this plan is the build order. Each phase lands as its own pull request
with its tests, in this repo unless a phase says otherwise, and no
phase starts until the previous phase's tests are green on main.

## Phase 1 — The inventory (R1)

- `src/aee/test_inventory.py`: the managed-inventory model under the
  Spec 002 FR-1 strict-loading rules (unknown field or schema version
  is a loud error), content-hash sealing, and supersede-by-pointer,
  following the Spec 009 execution-record pattern.
- Static discovery over the declared scope: enumerate tests without
  executing or importing them, recording stable ID, location, and
  source content hash per test. Incomplete discovery (unreadable
  root, unparseable file, unloadable scope) produces an explicitly
  incomplete inventory with the failures named.
- Tests: malformed inventory documents (each missing field named), a
  fixture test with an import-time side effect (never triggered), an
  unreadable root, an unparseable test file, a replayed inventory.
- Gate: OD-010-1 (discovery mechanism) must be settled before any
  runner-collection supplement ships; the phase ships static-only,
  with that limit stated, if the decision is still open.

## Phase 2 — Resolution and findings (R2, R3, R4)

- Link resolution of a declared requirement scope against the
  inventory: resolved / missing / ambiguous / broken per link,
  many-to-many sharing modeled as fact.
- Integrity findings: duplicate IDs on both sides (declaration and
  discovery), links to nonexistent files or IDs, and inventory
  diffing — deleted tests, rename candidates with their basis, no
  silent re-linking.
- Separate orphan and uncovered sections; incomplete inventory →
  coverage unknown, with the lower-bound wording in the report.
- Freshness by provenance (R6.2): inventory revision vs checkout
  revision; links on changed paths are unknown.
- Tests over the fixture matrix: shared links, a duplicated matrix
  ID, a duplicated discovered ID, a deleted test, a renamed test
  (same location, new ID), a moved test, an orphan test, an uncovered
  requirement, an incomplete inventory, a cross-revision inventory.

## Phase 3 — Approved non-test verification (R5)

- `src/aee/verification_approval.py`: the approval-record model —
  method, rationale, scope, approver, evidence reference, instant —
  strict loading, content-hash sealing, supersede-by-pointer.
- Self-approval refusal: approver distinct from producer;
  agent-asserted approvals do not cover; an approval attempt that
  fails the rules is reported as an uncovered requirement with the
  attempt noted.
- Gate: OD-010-2 (approver authentication) must be settled before
  any approval can be reported as authenticated; until then every
  approval carries the recorded-but-unauthenticated qualifier and
  coverage resting on it says so. The phase ships with that qualifier
  in force, not as a placeholder.
- Tests: a complete approval, an approval missing each required
  field (each named), a self-approval, an agent-asserted approval, a
  superseded approval, a tampered seal.

## Phase 4 — Surfaces and compatibility (R8, R7, R6)

- `aee links check`, deterministic output, usable without the
  extension; the packaged standalone skill documents the same
  operation in the same words, with a docs-consistency test.
- Gap-register integration: regeneration attaches integrity findings
  without erasing gaps or closures; a closed gap whose test no
  longer resolves is flagged, not reopened and not kept clean.
- Compatibility proof: the existing suite unmodified, plus
  before/after fixtures in the Spec 006 pattern showing historical
  scores byte-stable and inventory-less bundles unchanged. Link
  states and execution outcomes presented side by side, neither
  upgraded by the other (R6.1).
- Gate: OD-010-3 (contract representation) is settled here — in the
  evaluator's own change if link state rides the Spec 009 contract
  envelope as a new contract version; if it stays an engine-side
  report, that is recorded as the decision, not left implicit.

## After this spec

In the umbrella's order: extension preflight (spec-kit-aee #31)
against the Spec 009 Phase 4 contract; context export (engine #60)
last.
