---
name: applied-epistemic-engineering
description: Assess explicit project claims against their evidence with the standalone AEE Python engine, challenge unsupported conclusions, and report uncertainty and recovery work. Use for evidence audits requested in ordinary language, without requiring Spec Kit.
---

# Standalone AEE assessment

Turn a request such as “check the evidence for these requirements” into a bounded
assessment. Perform the tool operations yourself; the user need not learn CLI
syntax. This is the standalone engine skill, not the Spec Kit extension.

## Choose the route

- If the user asks for Spec Kit lifecycle integration, use that project's installed
  AEE extension skills instead. See the adapter's
  [installation guide](https://github.com/electrohire/spec-kit-aee#installation).
- Otherwise use the Python engine directly. Its PyPI distribution is
  `applied-epistemic-engineering`; its import and executable are `aee`.
  Do not install a distribution named `aee`. Spec Kit, the evaluator extension,
  `jsonschema`, and model API keys are not standalone engine prerequisites.
- Check `aee --version` in the intended Python environment. If the engine is
  absent and setup is within the user's request, install it in a project-local
  environment. Explain an actual dependency or access failure; do not invent results.

## Frame and assess

1. Identify the project root, requested artifacts, decision, and boundary. Ask only
   when missing information changes the assessment. Keep all reads and outputs
   inside that root; refuse symlink escapes and keep source artifacts unchanged.
2. Read the actual artifacts. Reuse valid structured claims, or write an explicit
   claim bundle to `.aee/claims.json`. Record stable IDs, source references,
   boundaries, falsification conditions, and dependencies. Newly extracted claims
   begin with `status: draft`, `stage: created`, and empty evidence unless you have
   inspected supporting artifacts. Never promote the user's prose or your own
   assessment into observed evidence or human acceptance.
3. Run the engine with an argument vector (quote paths in shell examples):

   ```bash
   aee validate .aee/claims.json
   aee assess --input .aee/claims.json --project-root . --phase after_plan --output .aee/assessment.json
   aee verify-ledger --ledger .specify/extensions/aee/ledger/epistemic-ledger.jsonl
   ```

   The default ledger path uses `.specify/` even without Spec Kit; it is a storage
   convention, not a requirement to install Spec Kit. Do not overwrite an input
   with an output. Do not reset or repair a ledger silently. Use `aee --help` and
   the selected subcommand's help for additional operations such as challenge,
   evidence verification, graph, review, or an explicitly requested policy gate.
4. Interpret exit 0 as pass/warn, 1 as recovery/evidence needed, and 2 as block,
   invalid input, or execution failure. A nonzero code must not disappear from
   the report. Check the produced JSON and ledger verdict, not just stdout.
5. For an unsupported claim, propose the smallest real observation, test, or
   clarification that would change the decision. Do not fabricate evidence to
   turn an expected recovery outcome green.

## Execution evidence

An execution record is evidence that a command ran: the exact command and
arguments, its exit status, the code revision it ran against, the tests it
collected, and hashes of the artifacts it produced, sealed by a content hash.
Two operations work with records, with or without Spec Kit:

- `aee execution ingest <record.json>` — Validate and seal one execution record (Spec 009 R8). The record is strict-loaded, its seal is verified or computed, and its artifact hashes are recomputed inside the project root. Ingestion never runs the command the record names and never fetches a URL it names. Exit 0 when the record ingests cleanly; exit 2 when it is malformed, its seal does not recompute, or an artifact finding is reported.
- `aee execution check <records.json>... [--checkout <checkout.json>] [--requirement <id>]` — Check execution evidence for requirements (Spec 009 R8): each requirement gets exactly one outcome — verified_passing, failed, collection_error, incomplete, stale, untrusted, unknown, or missing — with the reasons carried in the report. No outcome defaults to verified_passing. Exit 0 when every checked requirement is verified_passing; exit 1 when any outcome is incomplete, stale, unknown, or missing (evidence is needed); exit 2 when any outcome is failed, collection_error, or untrusted, or the input is in error.

Checking never runs the command a record names either. Judge applicability
against a checkout description (`--checkout`): a record applies only when the
revision matches or every differing path is outside its declared relevance
scope. A requirement with no record is `missing`, an unparseable record is
`unknown`, and a record whose seal or artifact hashes do not recompute is
`untrusted` — none of these is a pass, and no outcome is upgraded by another
record's pass.

## Link integrity

An execution record says a test ran; it does not say the test a requirement
names exists. Link integrity checks the declarations against a discovered
inventory of the tests a project actually has — discovered statically, by
reading and parsing source, never by running or importing a test. One
operation works with inventories, with or without Spec Kit:

- `aee links check --scope <scope.json> --inventory <inventory.json> [--current-inventory <inventory.json>] [--checkout-revision <rev>] [--changed-paths <paths.json>] [--approval <approvals.json>] [--gap-register <GAPS.md>]` — Check requirement-to-test links against a discovered test inventory (Spec 010 R8): each declared link is resolved, missing, ambiguous, broken, or unknown, with the integrity findings, the unlinked managed tests, and the uncovered accepted requirements reported as separate sections, and approval coverage carrying its provenance qualifier. Link states are not execution outcomes: a resolved link never upgrades an execution outcome, and no link defaults to resolved. Exit 0 when every declared link is resolved, coverage is known, and there are no findings and no uncovered requirements; exit 1 when any link is missing or unknown, any requirement is uncovered, or coverage is unknown (evidence is needed); exit 2 when any link is broken or ambiguous, a duplicate or closed-gap finding is reported, or the input is in error.

A requirement may be covered without a test only by an approval record: a
named human approver, distinct from the record's producer, approving a named
method with inspectable provenance. Until approver authentication is settled,
that provenance is recorded-but-unauthenticated and coverage resting on it
carries the qualifier. A closed gap whose test no longer resolves is flagged
in the report — never erased, never reopened, and never silently kept clean.
Present link states and execution outcomes side by side for a requirement;
neither stands in for the other.

## Explain the result

Give the requested user a plain-language account: what was checked, what the
evidence supports, contradictions, uncertainty, verification failures, next
actions, and links to the exact saved artifacts. Preserve the engine's
`reported_statuses`, stage caps, `not_understood`, and separate machine verification
and human acceptance lanes; never infer accepted/digested status from a score.
Scores and policy acceptance are not truth or compliance certificates. A valid
hash chain does not establish that its contents are true. State assumptions and
the inspected boundary; distinguish formal proof under assumptions from evidence
about a real deployment. See [assurance boundaries](https://applied-epistemic-engineering.readthedocs.io/en/latest/names-and-assurance/).
