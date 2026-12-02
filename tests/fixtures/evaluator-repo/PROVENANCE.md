# Vendored evaluator-contract pin (ENG-22)

This directory is a pinned, read-only copy of the schema and fixture
material the evaluator-contract parity tests run against, so the
parity checks execute in CI instead of only on machines with a
sibling checkout.

- Source repo: `electrohire/spec-kit-evaluator`
- Source commit: `1b41ab5704c6e6ad5cbe6a7cc7d5cd83f13ab7ba`
- Copied paths (layout preserved from the source repo root):
  - `schemas/evaluator-result.schema.json`
  - `tests/fixtures/compose/` (the compose fixture corpus)

Do not hand-edit these files. To refresh the pin, copy the same paths
from a newer evaluator commit and update the commit hash above in
the same change.
