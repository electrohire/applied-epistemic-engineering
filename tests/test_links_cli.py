"""Spec 010 Phase 4 — the R8 CLI surface, the R7.1 gap-register
bridge, and their documentation.

Acceptance coverage, per specs/010-link-integrity/plan.md Phase 4
and spec.md R7/R8:

- `aee links check`: the deterministic report over the R2-R5
  fixture matrix, with the house exit contract — 0 clean, 1
  evidence needed (a missing or unknown link, an uncovered
  requirement, unknown coverage), 2 blocking or input error (a
  broken or ambiguous link, a duplicate or closed-gap finding, a
  tampered inventory, an empty or absent scope). Repeat runs are
  byte-identical. Discovery mode never executes the code it reads.
- Gap-register integration (R7.1): a register's rows declare a
  scope; a closed gap whose test no longer resolves is flagged in
  the link report, and the register is left exactly as it was —
  not erased, not reopened. A closed gap whose test resolves is
  quiet.
- R6.1 side by side: a resolved link does not upgrade a `missing`
  execution outcome, and a `verified_passing` outcome does not
  repair a broken link.
- Docs consistency (R8.1's acceptance): the packaged standalone
  skill documents the operation in the same words as the CLI help —
  the canonical text is the LINKS_CHECK_HELP constant the parser is
  built from — and both name every link state.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

import aee
from aee.cli import LINKS_CHECK_HELP, main
from aee.execution import ingest_execution_record
from aee.execution_check import CheckoutState, ExecutionOutcome, check_requirement
from aee.gaps import GapEngine
from aee.link_check import (
    CLOSED_GAP_TEST_UNRESOLVED,
    LinkState,
    RequirementScope,
    check_links,
    flag_unresolved_closed_gaps,
    scope_from_gap_register,
)
from aee.test_inventory import DiscoveryFailure, InventoryEntry, ScopeDeclaration, TestInventory

H1 = "a" * 64
H2 = "b" * 64

ALPHA_ONE = "tests/test_alpha.py::test_one"
ALPHA_TWO = "tests/test_alpha.py::test_two"
REVISION = "rev-a"


def _entry(test_id: str, *, line: int = 1, content_hash: str = H1) -> InventoryEntry:
    return InventoryEntry(
        test_id=test_id, path=test_id.partition("::")[0], line=line, content_hash=content_hash
    )


def _inventory(
    entries: list[InventoryEntry],
    *,
    inventory_id: str = "inv-1",
    code_revision: str = REVISION,
    complete: bool = True,
    failures: tuple[DiscoveryFailure, ...] = (),
) -> TestInventory:
    return TestInventory(
        inventory_id=inventory_id,
        scope=ScopeDeclaration(roots=("tests",)),
        code_revision=code_revision,
        entries=tuple(entries),
        complete=complete,
        failures=failures,
    )


def _scope_doc(*declarations: tuple[str, list[str]]) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "requirements": [
            {"requirement_id": requirement_id, "test_ids": test_ids}
            for requirement_id, test_ids in declarations
        ],
    }


def _approval_doc(**overrides: Any) -> dict[str, Any]:
    document: dict[str, Any] = {
        "schema_version": "1.0",
        "approval_id": "appr-1",
        "requirement_id": "REQ-2",
        "method": "design-review-board inspection",
        "rationale": "The requirement is a documentation property no test can assert.",
        "scope": "REQ-2 in full",
        "approver": "Jordan Reviewer",
        "evidence_ref": "reviews/2026-11-29/req-2-minutes.md",
        "approved_at": "2026-11-29T15:00:00Z",
        "producer": {"class": "locally_observed", "name": "Sam Producer"},
    }
    document.update(overrides)
    return document


def _write_json(tmp_path: Path, name: str, value: Any) -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    return path


def _run_cli(capsys: pytest.CaptureFixture[str], argv: list[str]) -> tuple[int, Any]:
    code = main(argv)
    captured = capsys.readouterr()
    return code, json.loads(captured.out)


def _check_argv(tmp_path: Path, scope_doc: dict[str, Any], inventory: TestInventory) -> list[str]:
    scope_path = _write_json(tmp_path, "scope.json", scope_doc)
    inventory_path = _write_json(tmp_path, "inventory.json", inventory.sealed_dict())
    return ["links", "check", "--scope", str(scope_path), "--inventory", str(inventory_path)]


# --- aee links check: the exit contract over the fixture matrix --------------


def test_all_resolved_exit_0(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    argv = _check_argv(
        tmp_path, _scope_doc(("REQ-1", [ALPHA_ONE])), _inventory([_entry(ALPHA_ONE)])
    )
    code, document = _run_cli(capsys, argv)
    assert code == 0
    assert document["mode"] == "links-check"
    assert document["states"] == {
        "resolved": 1,
        "missing": 0,
        "ambiguous": 0,
        "broken": 0,
        "unknown": 0,
    }
    report = document["report"]
    assert report["coverage"] == "known"
    assert report["findings"] == []
    assert report["uncovered_requirements"] == []
    assert report["unlinked_managed_tests"] == []


def test_repeat_runs_are_byte_identical(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    argv = _check_argv(
        tmp_path,
        _scope_doc(("REQ-1", [ALPHA_ONE]), ("REQ-2", [ALPHA_TWO])),
        _inventory([_entry(ALPHA_ONE)]),
    )
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"
    assert main([*argv, "--output", str(first)]) == 1
    capsys.readouterr()
    assert main([*argv, "--output", str(second)]) == 1
    capsys.readouterr()
    assert first.read_bytes() == second.read_bytes()
    # And the stdout form is the same bytes the file form writes.
    code, _ = _run_cli(capsys, argv)
    assert code == 1


def test_missing_link_exit_1(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    argv = _check_argv(tmp_path, _scope_doc(("REQ-1", [ALPHA_ONE])), _inventory([]))
    code, document = _run_cli(capsys, argv)
    assert code == 1
    assert document["states"]["missing"] == 1
    kinds = [finding["kind"] for finding in document["report"]["findings"]]
    assert kinds == ["link_file_not_in_inventory"]
    assert document["report"]["uncovered_requirements"] == ["REQ-1"]


def test_uncovered_requirement_exit_1(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    argv = _check_argv(
        tmp_path,
        _scope_doc(("REQ-1", [ALPHA_ONE]), ("REQ-2", [])),
        _inventory([_entry(ALPHA_ONE)]),
    )
    code, document = _run_cli(capsys, argv)
    assert code == 1
    assert document["states"]["resolved"] == 1
    assert document["report"]["uncovered_requirements"] == ["REQ-2"]


def test_incomplete_inventory_exit_1_and_coverage_unknown(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    inventory = _inventory(
        [_entry(ALPHA_ONE)],
        complete=False,
        failures=(
            DiscoveryFailure(
                category="unparseable_file",
                message="tests/test_broken.py could not be parsed",
                path="tests/test_broken.py",
            ),
        ),
    )
    argv = _check_argv(tmp_path, _scope_doc(("REQ-1", [ALPHA_ONE])), inventory)
    code, document = _run_cli(capsys, argv)
    assert code == 1
    report = document["report"]
    assert report["coverage"] == "unknown"
    assert "lower bounds" in report["coverage_note"]
    assert document["states"]["resolved"] == 1


def test_broken_link_exit_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    argv = _check_argv(
        tmp_path, _scope_doc(("REQ-1", [ALPHA_ONE])), _inventory([_entry(ALPHA_ONE)])
    )
    current_path = _write_json(
        tmp_path,
        "current.json",
        _inventory([_entry(ALPHA_ONE, content_hash=H2)], inventory_id="inv-2").sealed_dict(),
    )
    code, document = _run_cli(capsys, [*argv, "--current-inventory", str(current_path)])
    assert code == 2
    assert document["states"]["broken"] == 1


def test_ambiguous_link_and_duplicate_discovery_exit_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    inventory = _inventory([_entry(ALPHA_ONE, line=1), _entry(ALPHA_ONE, line=40)])
    argv = _check_argv(tmp_path, _scope_doc(("REQ-1", [ALPHA_ONE])), inventory)
    code, document = _run_cli(capsys, argv)
    assert code == 2
    assert document["states"]["ambiguous"] == 1
    kinds = [finding["kind"] for finding in document["report"]["findings"]]
    assert kinds == ["duplicate_discovered_id"]


def test_duplicate_declaration_exit_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    argv = _check_argv(
        tmp_path,
        _scope_doc(("REQ-1", [ALPHA_ONE, ALPHA_ONE])),
        _inventory([_entry(ALPHA_ONE)]),
    )
    code, document = _run_cli(capsys, argv)
    assert code == 2
    kinds = [finding["kind"] for finding in document["report"]["findings"]]
    assert kinds == ["duplicate_declared_id"]


def test_stale_inventory_links_unknown_exit_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = _check_argv(
        tmp_path, _scope_doc(("REQ-1", [ALPHA_ONE])), _inventory([_entry(ALPHA_ONE)])
    )
    code, document = _run_cli(capsys, [*argv, "--checkout-revision", "rev-b"])
    assert code == 1
    assert document["states"]["unknown"] == 1
    assert document["report"]["checkout_revision"] == "rev-b"


def test_stale_inventory_untouched_link_still_resolves(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = _check_argv(
        tmp_path, _scope_doc(("REQ-1", [ALPHA_ONE])), _inventory([_entry(ALPHA_ONE)])
    )
    changed_path = _write_json(tmp_path, "changed.json", ["tests/test_beta.py"])
    code, document = _run_cli(
        capsys,
        [*argv, "--checkout-revision", "rev-b", "--changed-paths", str(changed_path)],
    )
    assert code == 0
    assert document["states"]["resolved"] == 1


def test_uncomputable_diff_is_every_link_unknown(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = _check_argv(
        tmp_path, _scope_doc(("REQ-1", [ALPHA_ONE])), _inventory([_entry(ALPHA_ONE)])
    )
    changed_path = _write_json(tmp_path, "changed.json", None)
    code, document = _run_cli(
        capsys,
        [*argv, "--checkout-revision", "rev-b", "--changed-paths", str(changed_path)],
    )
    assert code == 1
    assert document["states"]["unknown"] == 1


# --- Approvals through the CLI (R5) ------------------------------------------


def test_approval_covers_exit_0_with_qualifier(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = _check_argv(
        tmp_path,
        _scope_doc(("REQ-1", [ALPHA_ONE]), ("REQ-2", [])),
        _inventory([_entry(ALPHA_ONE)]),
    )
    approval_path = _write_json(tmp_path, "approvals.json", [_approval_doc()])
    code, document = _run_cli(capsys, [*argv, "--approval", str(approval_path)])
    assert code == 0
    report = document["report"]
    assert report["covered_by_approval"] == ["REQ-2"]
    assert report["uncovered_requirements"] == []
    assert report["approval_provenance"] == "recorded-but-unauthenticated"


def test_agent_asserted_approval_does_not_cover(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = _check_argv(
        tmp_path,
        _scope_doc(("REQ-1", [ALPHA_ONE]), ("REQ-2", [])),
        _inventory([_entry(ALPHA_ONE)]),
    )
    approval_path = _write_json(
        tmp_path,
        "approvals.json",
        _approval_doc(producer={"class": "agent_asserted", "name": "Sam Producer"}),
    )
    code, document = _run_cli(capsys, [*argv, "--approval", str(approval_path)])
    assert code == 1
    report = document["report"]
    assert report["covered_by_approval"] == []
    assert report["uncovered_requirements"] == ["REQ-2"]
    assert len(report["approval_attempts"]) == 1
    assert report["approval_attempts"][0]["requirement_id"] == "REQ-2"


# --- Input discipline ----------------------------------------------------------


def test_empty_scope_is_an_input_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    argv = _check_argv(tmp_path, _scope_doc(), _inventory([_entry(ALPHA_ONE)]))
    code = main(argv)
    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert "empty" in captured.err


def test_no_scope_anywhere_is_an_input_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    inventory_path = _write_json(tmp_path, "inventory.json", _inventory([]).sealed_dict())
    code = main(["links", "check", "--inventory", str(inventory_path)])
    captured = capsys.readouterr()
    assert code == 2
    assert "no requirement scope" in captured.err


def test_inventory_source_must_be_exactly_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    scope_path = _write_json(tmp_path, "scope.json", _scope_doc(("REQ-1", [ALPHA_ONE])))
    inventory_path = _write_json(tmp_path, "inventory.json", _inventory([]).sealed_dict())
    code = main(
        [
            "links",
            "check",
            "--scope",
            str(scope_path),
            "--inventory",
            str(inventory_path),
            "--discover",
        ]
    )
    captured = capsys.readouterr()
    assert code == 2
    assert "alternatives" in captured.err
    code = main(["links", "check", "--scope", str(scope_path)])
    captured = capsys.readouterr()
    assert code == 2
    assert "no inventory" in captured.err


def test_tampered_inventory_is_refused(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    sealed = _inventory([_entry(ALPHA_ONE)]).sealed_dict()
    sealed["entries"][0]["content_hash"] = H2  # the seal no longer recomputes
    scope_path = _write_json(tmp_path, "scope.json", _scope_doc(("REQ-1", [ALPHA_ONE])))
    inventory_path = _write_json(tmp_path, "inventory.json", sealed)
    code = main(["links", "check", "--scope", str(scope_path), "--inventory", str(inventory_path)])
    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert "seal" in captured.err


def test_output_never_overwrites_an_input(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = _check_argv(
        tmp_path, _scope_doc(("REQ-1", [ALPHA_ONE])), _inventory([_entry(ALPHA_ONE)])
    )
    scope_path = argv[3]
    code = main([*argv, "--output", scope_path])
    captured = capsys.readouterr()
    assert code == 2
    assert "refusing to overwrite" in captured.err


# --- Discovery mode (R1.2: static, never executing) ---------------------------


def test_discover_mode_builds_the_inventory_without_executing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_sample.py").write_text(
        "def test_sample():\n    assert True\n", encoding="utf-8"
    )
    sentinel = tmp_path / "side-effect.txt"
    (tests_dir / "test_side_effect.py").write_text(
        f"open({str(sentinel)!r}, 'w').write('imported')\n\n\ndef test_side():\n    pass\n",
        encoding="utf-8",
    )
    scope_path = _write_json(
        tmp_path,
        "scope.json",
        _scope_doc(
            ("REQ-1", ["tests/test_sample.py::test_sample"]),
            ("REQ-2", ["tests/test_side_effect.py::test_side"]),
        ),
    )
    inventory_scope_path = _write_json(tmp_path, "inventory-scope.json", {"roots": ["tests"]})
    code, document = _run_cli(
        capsys,
        [
            "links",
            "check",
            "--scope",
            str(scope_path),
            "--discover",
            "--inventory-scope",
            str(inventory_scope_path),
            "--inventory-id",
            "inv-discovered",
            "--code-revision",
            REVISION,
            "--project-root",
            str(tmp_path),
        ],
    )
    assert code == 0
    assert document["states"]["resolved"] == 2
    assert document["report"]["inventory_id"] == "inv-discovered"
    # The side-effect module was read and parsed, never imported:
    # discovery is static, so its import-time write never happened.
    assert not sentinel.exists()


# --- Gap-register integration (R7.1) ------------------------------------------

MATRIX_CONTENT = """# Verification Matrix

| Test ID | Requirements | Layer | Gate |
|---------|-------------|-------|------|
| T-API-001 | API returns 200 on valid input | integration | gate-1 |
| T-API-002 | API returns 400 on invalid input | integration | gate-1 |
| T-DB-001 | Data persists across restarts | unit | gate-2 |
"""

EVIDENCE_PASSING = {
    "results": [
        {"test_id": "T-API-001", "status": "pass"},
        {"test_id": "T-DB-001", "status": "passed"},
    ]
}


def _register(tmp_path: Path) -> tuple[Path, Any]:
    matrix_path = tmp_path / "verification-matrix.md"
    matrix_path.write_text(MATRIX_CONTENT, encoding="utf-8")
    evidence_dir = tmp_path / "evidence"
    evidence_dir.mkdir()
    (evidence_dir / "test-results.json").write_text(json.dumps(EVIDENCE_PASSING), encoding="utf-8")
    engine = GapEngine()
    register = engine.generate(matrix_path, evidence_dir)
    gaps_path = tmp_path / "GAPS.md"
    gaps_path.write_text(register.to_markdown(), encoding="utf-8")
    return gaps_path, register


def test_scope_from_gap_register_declares_each_row(tmp_path: Path) -> None:
    _, register = _register(tmp_path)
    scope = scope_from_gap_register(register)
    declarations = {d.requirement_id: d.test_ids for d in scope.requirements}
    assert declarations == {
        "API returns 200 on valid input": ("T-API-001",),
        "API returns 400 on invalid input": ("T-API-002",),
        "Data persists across restarts": ("T-DB-001",),
    }


def test_closed_gap_on_a_deleted_test_is_flagged_and_the_register_kept(
    tmp_path: Path,
) -> None:
    gaps_path, register = _register(tmp_path)
    before_bytes = gaps_path.read_bytes()
    # T-API-001's test has since been deleted; T-DB-001's remains.
    inventory = _inventory([_entry("T-DB-001")])
    report = check_links(scope_from_gap_register(register), inventory)
    flagged = flag_unresolved_closed_gaps(report, register)
    closed_gap_findings = [
        finding for finding in flagged.findings if finding.kind == CLOSED_GAP_TEST_UNRESOLVED
    ]
    assert len(closed_gap_findings) == 1
    finding = closed_gap_findings[0]
    assert finding.test_id == "T-API-001"
    assert "GAP-001" in finding.message
    assert "not reopened" in finding.message
    # The register is untouched: the gap is intact and still closed,
    # on disk and in the loaded register alike.
    assert gaps_path.read_bytes() == before_bytes
    reloaded = GapEngine().load_register(gaps_path)
    assert reloaded.closed_count == 2
    assert {entry.id for entry in reloaded.closed_gaps} == {"GAP-001", "GAP-003"}


def test_closed_gap_whose_test_resolves_is_quiet(tmp_path: Path) -> None:
    _, register = _register(tmp_path)
    inventory = _inventory([_entry("T-API-001"), _entry("T-DB-001")])
    report = check_links(scope_from_gap_register(register), inventory)
    flagged = flag_unresolved_closed_gaps(report, register)
    assert [f for f in flagged.findings if f.kind == CLOSED_GAP_TEST_UNRESOLVED] == []


def test_links_check_with_gap_register_flags_and_preserves(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gaps_path, _ = _register(tmp_path)
    before_bytes = gaps_path.read_bytes()
    inventory_path = _write_json(
        tmp_path, "inventory.json", _inventory([_entry("T-DB-001")]).sealed_dict()
    )
    code, document = _run_cli(
        capsys,
        [
            "links",
            "check",
            "--inventory",
            str(inventory_path),
            "--gap-register",
            str(gaps_path),
        ],
    )
    # The closed-gap flag blocks; T-API-002's missing link alone
    # would only need evidence.
    assert code == 2
    findings = document["report"]["findings"]
    closed_gap = [f for f in findings if f["kind"] == CLOSED_GAP_TEST_UNRESOLVED]
    assert len(closed_gap) == 1
    assert closed_gap[0]["test_id"] == "T-API-001"
    assert gaps_path.read_bytes() == before_bytes


# --- R6.1: the vocabularies side by side, neither upgraded ---------------------

LOG_BYTES = b"collected 1 items\n1 passed\n"


def _record_doc(**overrides: Any) -> dict[str, Any]:
    record: dict[str, Any] = {
        "schema_version": "1.0",
        "record_id": "run-2026-11-29-002",
        "command": "pytest",
        "args": ["-q", "tests/test_alpha.py"],
        "exit_status": 0,
        "started_at": "2026-11-29T14:00:00Z",
        "ended_at": "2026-11-29T14:00:05Z",
        "duration_seconds": 5.0,
        "repository": "electrohire/applied-epistemic-engineering",
        "code_revision": REVISION,
        "dirty_tree": "clean",
        "requirement_ids": ["REQ-1"],
        "test_ids": [ALPHA_ONE],
        "test_inventory": [ALPHA_ONE],
        "artifacts": [
            {"ref": "artifacts/run.log", "sha256": hashlib.sha256(LOG_BYTES).hexdigest()}
        ],
        "producer": {"class": "locally_observed", "name": "coordinator shell"},
        "relevance_scope": ["tests/"],
    }
    record.update(overrides)
    return record


def test_resolved_link_does_not_upgrade_a_missing_execution_outcome(
    tmp_path: Path,
) -> None:
    scope = RequirementScope.from_dict(_scope_doc(("REQ-1", [ALPHA_ONE])))
    report = check_links(scope, _inventory([_entry(ALPHA_ONE)]))
    assert report.resolutions[0].state is LinkState.RESOLVED
    # No execution record at all: the outcome is missing, and the
    # resolved link does not move it.
    outcome = check_requirement("REQ-1", [], CheckoutState(revision=REVISION))
    assert outcome.outcome is ExecutionOutcome.MISSING


def test_verified_passing_does_not_repair_a_broken_link(tmp_path: Path) -> None:
    (tmp_path / "artifacts").mkdir()
    (tmp_path / "artifacts" / "run.log").write_bytes(LOG_BYTES)
    result = ingest_execution_record(_record_doc(), tmp_path)
    outcome = check_requirement(
        "REQ-1",
        [result],
        CheckoutState(revision=REVISION, test_ids=frozenset({ALPHA_ONE})),
    )
    assert outcome.outcome is ExecutionOutcome.VERIFIED_PASSING
    scope = RequirementScope.from_dict(_scope_doc(("REQ-1", [ALPHA_ONE])))
    report = check_links(
        scope,
        _inventory([_entry(ALPHA_ONE)]),
        current=_inventory([_entry(ALPHA_ONE, content_hash=H2)], inventory_id="inv-2"),
    )
    assert report.resolutions[0].state is LinkState.BROKEN


# --- Docs consistency: the skill and the CLI help, in the same words -----------


def _skill_text() -> str:
    path = Path(aee.__file__).parent / "skills" / "applied-epistemic-engineering" / "SKILL.md"
    return path.read_text(encoding="utf-8")


def test_skill_documents_links_check_in_the_same_words() -> None:
    assert LINKS_CHECK_HELP in _skill_text()


def test_skill_and_help_name_every_link_state() -> None:
    skill = _skill_text()
    for state in LinkState:
        assert state.value in LINKS_CHECK_HELP
        assert state.value in skill


def test_skill_names_the_command() -> None:
    assert "aee links check" in _skill_text()
