# Addendum: OD-010-3 settled — link state stays an engine-side report

**Settled**: 2026-11-29, in Spec 010 Phase 4 (the surfaces and
compatibility phase), the phase the plan names as this gate's
settlement point. Recorded here and in the Phase 4 pull request;
the gate constant in code is `OD_010_3_SETTLED` in
`src/aee/link_check.py`.

## The decision

**Per-requirement link state does not join the Spec 009 evaluator
contract. It remains an engine-side report in this spec.**

No new contract version of `aee.execution-evidence` is published,
no link-state field is added to the v1.0 envelope, and no evaluator
adapter for link state ships. The link report's surface is the
engine's own: the `LinkReport` document and the `aee links check`
CLI (report schema `"1.0"`, mode `"links-check"`), versioned and
deterministic, usable without the extension.

## Rationale

1. **The two vocabularies are kept apart on purpose (R6.1).** The
   Spec 009 contract carries per-requirement *execution* outcomes —
   did the work's tests actually run, on this code, from a credited
   producer — for the evaluator to compose into lifecycle verdicts.
   Link state is a different judgment: whether the test a
   requirement names exists, is uniquely named, and still matches
   the inventory entry it resolved against. R6.1 forbids merging,
   rescaling, or substituting the two vocabularies. A combined
   envelope would place them in one document under one version and
   invite precisely the substitution the rule prohibits: a consumer
   reading one envelope would have to keep the vocabularies apart
   by discipline alone, where today they are apart by construction.
2. **No evaluator consumer gates on link state.** The evaluator's
   phase model evaluates the outputs of lifecycle phases
   (`after_*` hooks, per OD-009-2). Link integrity is a judgment
   about a repository — its declarations against its test tree —
   made when the repository is checked, not a judgment about a
   phase's output. Nothing in the evaluator requests per-requirement
   link state, and the OD-009-2 precedent is to not invent surface
   no hook fires and no consumer reads.
3. **The contract is a released surface, and versioning it is a
   real cost.** The v1.0 envelope is strictly loaded — an unknown
   field or version is a loud error — and the evaluator validates
   it check-for-check in three implementations (Python, Bash,
   PowerShell) plus the engine's own loader. A v2.0 carrying link
   state would reopen that parity work and force a version decision
   in every consumer, to carry data point 2 says none of them
   consumes. R8.2 states the same constraint from this spec's side:
   it does not invent a field the contract does not have.
4. **Least invention, and reversible.** The engine-side report is
   already a versioned, deterministic JSON document, so nothing is
   lost by waiting: if a consumer appears — the extension preflight
   (spec-kit-aee #31) is the plausible one, since it runs against
   the Spec 009 contract and may want link state beside it — a new
   contract version can be published then, with the representation
   settled in the evaluator's own change, as OD-009-2 was. Deciding
   then costs a version bump; deciding now would publish a
   vocabulary every consumer must carry before any of them reads
   it.

## The alternative, rejected

Publishing link state as contract version `2.0` of
`aee.execution-evidence` in this phase, with evaluator-side
validation and adapters as a follow-up. Rejected: it spends the
released surface's stability on a hypothetical consumer, puts the
two R6.1 vocabularies in one envelope, and — because the evaluator
work would land later — would leave a published contract version
with no validating consumer in the interim, the exact state
OD-009-2's settlement avoided by deciding representation and
consumption together.

## Consequences

- Spec 010's surfaces are complete on the engine side: inventory,
  resolution, findings, approval coverage, and the CLI report.
- The evaluator contract remains at version `1.0`, unchanged;
  released v1.0 envelopes load and compose exactly as before (the
  Phase 4 compatibility battery covers the engine side of that
  stability: methodology version unmoved, historical scores
  byte-stable).
- If the preflight or another consumer later needs link state in
  the contract, that need is the input to a new contract version,
  proposed in the evaluator's repo with its representation settled
  there. This addendum is the record such a proposal starts from.
