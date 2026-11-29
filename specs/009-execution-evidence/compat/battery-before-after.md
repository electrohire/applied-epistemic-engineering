# Spec 009 Phase 3 — R7 compatibility battery: before vs after

Run 2026-11-29, as the Phase 3 pull request was prepared. The input
is a frozen record-less bundle; the engines only scored it offline —
no execution records exist in it, and none were authored for it.

- **Before engine:** main at `afb74e2` (Spec 009 Phases 1–2 merged,
  PRs #116/#117), in a separate clean worktree.
- **After engine:** this phase's branch (the R8 CLI surfaces and the
  standalone-skill documentation; no scoring, loading, or
  applicability code changed).
- **Invocation (identical in both worktrees, repo-relative):**

  ```
  aee assess --input specs/009-execution-evidence/compat/claims.json \
      --project spec009-compat --phase after_plan \
      --as-of 2026-11-29T00:00:00Z --no-ledger \
      --output specs/009-execution-evidence/compat/assessment-{before,after}.json
  ```

- The baseline engine must reproduce the candidate on every scored
  measure — that is the battery's own setup check. It did.

| Measure | Before (afb74e2) | After (Phase 3) |
| --- | --- | --- |
| Headline outcome | iterate | iterate |
| Methodology version | 2.1 | 2.1 |
| COMPAT-1 score | 0.95 | 0.95 |
| COMPAT-2 score | 0.31375 | 0.31375 |
| COMPAT-3 score | 0.125 | 0.125 |

The two frozen assessments are identical apart from `created_at`,
the wall-clock run stamp the ledger's content digest excludes
(FR-5.8); their `assessment_content_digest` values are equal. No
differences were found — none were predicted: Phase 3 adds surfaces
(CLI commands and skill documentation) and touches no scoring path.

The automated form of this battery is
`tests/test_execution_compat.py`: it compares the frozen pair,
re-runs the assessment live and reproduces the after fixture on the
same terms, and pins R7.2's other half — in the new `aee execution
check` surface only, the record-less bundle's requirements report
`missing` execution outcomes. The bundle's own assessment carries no
execution term, before or after.

## Release note (engine 1.7.0, 2026-11-29)

The frozen pair above was captured by the 1.6.0 engine, before this
spec's surfaces shipped. At the 1.7.0 release the battery was
re-run live: the assessment reproduces the after fixture byte-for-
byte apart from `created_at` and `metadata.engine_version`, the
FR-4 stamp that names the producing engine and is required to move
with it. Methodology stays 2.1; no score moves. The automated form
normalizes exactly that one stamp field and asserts everything
else unchanged.
