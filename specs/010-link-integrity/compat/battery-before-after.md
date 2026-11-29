# Spec 010 Phase 4 — R7 compatibility battery: before vs after

Run 2026-11-29, as the Phase 4 pull request was prepared. The input
is a frozen bundle carrying no test inventory and no approval
records; the engines only scored it offline — no inventory was
authored for it and no approval record exists in it.

- **Before engine:** main at `51e8f43` (Spec 010 Phases 1–3 merged,
  PRs #121–#123), in a separate clean worktree.
- **After engine:** this phase's branch (the R8 CLI surface, the
  gap-register bridge in `aee.link_check`, and the standalone-skill
  documentation; no scoring or loading code changed).
- **Invocation (identical in both worktrees, repo-relative):**

  ```
  aee assess --input specs/010-link-integrity/compat/claims.json \
      --project spec010-compat --phase after_plan \
      --as-of 2026-11-29T00:00:00Z --no-ledger \
      --output specs/010-link-integrity/compat/assessment-{before,after}.json
  ```

  Both runs exit 1, the `iterate` soft outcome this bundle has
  always produced.

| Measure | Before (51e8f43) | After (Phase 4) |
| --- | --- | --- |
| Headline outcome | iterate | iterate |
| Methodology version | 2.1 | 2.1 |
| COMPAT-1 score | 0.95 | 0.95 |
| COMPAT-2 score | 0.31375 | 0.31375 |
| COMPAT-3 score | 0.125 | 0.125 |

The two frozen assessments are identical apart from `created_at`,
the wall-clock run stamp the ledger's content digest excludes
(FR-5.8); their `assessment_content_digest` values are equal. No
differences were found — none were predicted: Phase 4 adds surfaces
(the `aee links check` CLI and the skill documentation) and a
read-only bridge from the link report to existing gap registers,
and touches no scoring path. Link integrity is a checking surface,
not a scoring term (R7.2).

The automated form of this battery is
`tests/test_link_compat.py`: it compares the frozen pair, re-runs
the assessment live and reproduces the after fixture on the same
terms, and pins R7.2's other half — in the new `aee links check`
surface only, the same bundle's claims, declared as a requirement
scope against an empty inventory, report `missing` links and stand
uncovered. The bundle's own assessment carries no link term, before
or after.

## Release note (engine 1.7.0, 2026-11-29)

The frozen pair above was captured by the 1.6.0 engine, before this
spec's surfaces shipped. At the 1.7.0 release the battery was
re-run live: the assessment reproduces the after fixture byte-for-
byte apart from `created_at` and `metadata.engine_version`, the
FR-4 stamp that names the producing engine and is required to move
with it. Methodology stays 2.1; no score moves. The automated form
normalizes exactly that one stamp field and asserts everything
else unchanged.
