"""Spec 009 Phase 3 — R7 compatibility: the new surfaces change nothing.

The Spec 006 pattern, applied to Spec 009: a frozen record-less
bundle is assessed by the pre-Phase-3 engine (main at afb74e2,
Phases 1-2 merged) and by this phase's engine, under an identical
invocation with a pinned scoring clock. The two frozen assessments
live beside the bundle in specs/009-execution-evidence/compat/:

- assessment-before.json — the pre-Phase-3 engine's output;
- assessment-after.json — this phase's engine's output.

They must be identical apart from `created_at`, the wall-clock run
stamp the ledger's own content digest excludes (FR-5.8): the
methodology version does not move (R7.1), no score moves, and the
record-less bundle loads and scores exactly as before (R7.2). A
fresh live assessment in this test must reproduce the after fixture
on the same terms, so the fixtures cannot quietly go stale. In the
new surfaces only, the same bundle's requirements report `missing`
execution outcomes — absence of records is reported there, and only
there.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from aee.cli import main
from aee.ledger import assessment_content_digest

COMPAT_DIR = Path(__file__).resolve().parents[1] / "specs" / "009-execution-evidence" / "compat"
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
    assert after["methodology_version"] == before["methodology_version"]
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
            "spec009-compat",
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


def test_the_fixture_bundle_is_record_less() -> None:
    bundle = _load("claims.json")
    assert bundle["claims"], "the fixture bundle must not be empty"
    for claim in bundle["claims"]:
        for evidence in claim["evidence"]:
            assert "execution" not in evidence["ref"]
            assert evidence["kind"] != "execution"


def test_absence_of_records_is_missing_in_the_new_surface_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    records = tmp_path / "records.json"
    records.write_text("[]\n", encoding="utf-8")
    code = main(
        [
            "execution",
            "check",
            str(records),
            "--requirement",
            "COMPAT-1",
            "--project-root",
            str(tmp_path),
        ]
    )
    captured = capsys.readouterr()
    assert code == 1
    report = json.loads(captured.out)
    assert report["results"][0]["requirement_id"] == "COMPAT-1"
    assert report["results"][0]["outcome"] == "missing"
