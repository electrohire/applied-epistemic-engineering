"""Spec 010 Phase 4 — R7 compatibility: the new surfaces change nothing.

The Spec 006 pattern, applied to Spec 010: a frozen bundle carrying
no test inventory and no approval records is assessed by the
pre-Phase-4 engine (main at 51e8f43, Phases 1-3 merged) and by this
phase's engine, under an identical invocation with a pinned scoring
clock. The two frozen assessments live beside the bundle in
specs/010-link-integrity/compat/:

- assessment-before.json — the pre-Phase-4 engine's output;
- assessment-after.json — this phase's engine's output.

They must be identical apart from `created_at`, the wall-clock run
stamp the ledger's own content digest excludes (FR-5.8): the
methodology version does not move (R7.2), no score moves, and the
inventory-less bundle loads and scores exactly as before. A fresh
live assessment in this test must reproduce the after fixture on
the same terms, so the fixtures cannot quietly go stale. In the new
`aee links check` surface only, the same bundle's claims — declared
as a requirement scope against an empty inventory — report
`missing` links and stand uncovered: link absence is reported
there, and only there.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from aee.cli import main
from aee.ledger import assessment_content_digest
from aee.link_check import LinkState, RequirementScope, check_links
from aee.test_inventory import ScopeDeclaration, TestInventory

COMPAT_DIR = Path(__file__).resolve().parents[1] / "specs" / "010-link-integrity" / "compat"
AS_OF = "2026-11-29T00:00:00Z"


def _load(name: str) -> dict[str, Any]:
    return json.loads((COMPAT_DIR / name).read_text(encoding="utf-8"))


def _content(value: dict[str, Any]) -> dict[str, Any]:
    """An assessment's content: everything except the run stamp."""
    return {key: item for key, item in value.items() if key != "created_at"}


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def test_before_after_fixtures_are_byte_stable_apart_from_the_run_stamp() -> None:
    before = _load("assessment-before.json")
    after = _load("assessment-after.json")
    assert _canonical(_content(before)) == _canonical(_content(after))
    # The ledger's own notion of assessment identity agrees.
    assert assessment_content_digest(before) == assessment_content_digest(after)


def test_methodology_version_and_scores_do_not_move() -> None:
    before = _load("assessment-before.json")
    after = _load("assessment-after.json")
    assert after["methodology_version"] == before["methodology_version"] == "2.1"
    assert after["outcome"] == before["outcome"]
    assert after["scores"] == before["scores"]


def test_live_assessment_reproduces_the_after_fixture(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "assessment.json"
    code = main(
        [
            "assess",
            "--input",
            str(COMPAT_DIR / "claims.json"),
            "--project",
            "spec010-compat",
            "--phase",
            "after_plan",
            "--as-of",
            AS_OF,
            "--no-ledger",
            "--project-root",
            str(COMPAT_DIR),
            "--output",
            str(output),
        ]
    )
    capsys.readouterr()
    assert code == 1  # the fixture bundle's own outcome: iterate
    live = json.loads(output.read_text(encoding="utf-8"))
    after = _load("assessment-after.json")
    # metadata.input records the bundle path as passed; the fixture
    # was captured with the repo-relative path, the live run here
    # passes the absolute one. That is the invocation, not the
    # assessment content — normalize exactly that one field.
    live["metadata"]["input"] = after["metadata"]["input"]
    # metadata.engine_version stamps the producing engine (Spec 002
    # FR-4): the fixture was captured by the 1.6.0 engine and a live
    # run after a release stamps the new version. That is the stamp
    # doing its job, not a scoring change — normalize exactly that
    # one field, as with the input path above. Everything else —
    # methodology, scores, outcome — must reproduce byte-for-byte.
    live["metadata"]["engine_version"] = after["metadata"]["engine_version"]
    assert _canonical(_content(live)) == _canonical(_content(after))


def test_the_fixture_bundle_carries_no_inventory_or_approvals() -> None:
    bundle = _load("claims.json")
    assert bundle["claims"], "the fixture bundle must not be empty"
    for claim in bundle["claims"]:
        for evidence in claim["evidence"]:
            assert "inventory" not in evidence["ref"]
            assert "approval" not in evidence["ref"]


def test_absence_of_inventory_is_missing_in_the_new_surface_only() -> None:
    bundle = _load("claims.json")
    scope = RequirementScope.from_dict(
        {
            "schema_version": "1.0",
            "requirements": [
                {"requirement_id": claim["id"], "test_ids": [f"tests/{claim['id']}.py::test"]}
                for claim in bundle["claims"]
            ],
        }
    )
    empty_inventory = TestInventory(
        inventory_id="compat-empty",
        scope=ScopeDeclaration(roots=("tests",)),
        code_revision="rev-a",
        entries=(),
        complete=True,
        failures=(),
    )
    report = check_links(scope, empty_inventory)
    assert report.resolutions
    assert all(resolution.state is LinkState.MISSING for resolution in report.resolutions)
    assert report.uncovered_requirements == tuple(sorted(claim["id"] for claim in bundle["claims"]))
    # The bundle's own assessment carries no link term, before or after.
    assert "links" not in json.dumps(_content(_load("assessment-after.json")))
