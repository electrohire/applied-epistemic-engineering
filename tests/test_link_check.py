"""Spec 010 Phase 2 — link resolution, integrity findings, and
orphan/uncovered reporting (R2, R3, R4, R6).

Acceptance coverage, per specs/010-link-integrity/plan.md Phase 2:
shared links, a duplicated matrix ID, a duplicated discovered ID, a
deleted test, a renamed test (same location, new ID), a moved test,
an orphan test, an uncovered requirement, an incomplete inventory,
a cross-revision inventory — plus one fixture per R2.1 resolution
state and the R6 separations (link states are not execution
outcomes; freshness is carried, not merged).
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

import pytest

from aee.execution_check import ExecutionOutcome
from aee.link_check import (
    COVERAGE_KNOWN,
    COVERAGE_UNKNOWN,
    DUPLICATE_DECLARED_ID,
    DUPLICATE_DISCOVERED_ID,
    DUPLICATE_REQUIREMENT_ID,
    LINK_FILE_NOT_IN_INVENTORY,
    LINK_ID_NOT_IN_INVENTORY,
    MATCHING_CONTENT,
    SAME_LOCATION,
    LinkState,
    RequirementScope,
    check_links,
    diff_collected_inventory,
    diff_inventories,
)
from aee.model import BundleValidationError
from aee.test_inventory import (
    DiscoveryFailure,
    InventoryEntry,
    ScopeDeclaration,
    TestInventory,
    discover_test_inventory,
)
from aee.verification_approval import VerificationApproval

H1 = "a" * 64
H2 = "b" * 64
H3 = "c" * 64
H4 = "d" * 64

ALPHA_ONE = "tests/test_alpha.py::test_one"
ALPHA_TWO = "tests/test_alpha.py::test_two"
BETA_ONE = "tests/test_beta.py::test_beta"


def _entry(test_id: str, *, line: int = 1, content_hash: str = H1) -> InventoryEntry:
    path = test_id.partition("::")[0]
    return InventoryEntry(test_id=test_id, path=path, line=line, content_hash=content_hash)


def _inventory(
    entries: list[InventoryEntry],
    *,
    inventory_id: str = "inv-1",
    code_revision: str = "rev-a",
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


def _scope(*declarations: tuple[str, list[str]]) -> RequirementScope:
    return RequirementScope.from_dict(
        {
            "schema_version": "1.0",
            "requirements": [
                {"requirement_id": requirement_id, "test_ids": test_ids}
                for requirement_id, test_ids in declarations
            ],
        }
    )


def _states(report: Any) -> dict[tuple[str, str], LinkState]:
    return {(r.requirement_id, r.test_id): r.state for r in report.resolutions}


def _finding_kinds(report: Any) -> list[str]:
    return [finding.kind for finding in report.findings]


# -- The declared requirement scope: strict loading -----------------------


def test_scope_loads_and_round_trips() -> None:
    scope = _scope(("REQ-1", [ALPHA_ONE]), ("REQ-2", []))
    assert scope.requirements[0].requirement_id == "REQ-1"
    assert scope.requirements[0].test_ids == (ALPHA_ONE,)
    assert RequirementScope.from_dict(scope.to_dict()) == scope


@pytest.mark.parametrize(
    "document",
    [
        {"requirements": []},  # schema_version missing
        {"schema_version": "1.0"},  # requirements missing
        {"schema_version": "9.9", "requirements": []},  # unknown version
        {"schema_version": "1.0", "requirements": [], "bogus": 1},  # unknown field
        {"schema_version": "1.0", "requirements": [{"test_ids": []}]},  # id missing
        {"schema_version": "1.0", "requirements": [{"requirement_id": "R"}]},  # ids missing
        {"schema_version": "1.0", "requirements": [{"requirement_id": " ", "test_ids": []}]},
        {"schema_version": "1.0", "requirements": [{"requirement_id": "R", "test_ids": [""]}]},
        {"schema_version": "1.0", "requirements": [{"requirement_id": "R", "test_ids": "x"}]},
    ],
)
def test_scope_malformed_documents_are_loud(document: dict[str, Any]) -> None:
    with pytest.raises(BundleValidationError):
        RequirementScope.from_dict(document)


# -- R2: one fixture per resolution state ---------------------------------


def test_resolved_link() -> None:
    report = check_links(_scope(("REQ-1", [ALPHA_ONE])), _inventory([_entry(ALPHA_ONE)]))
    assert _states(report) == {("REQ-1", ALPHA_ONE): LinkState.RESOLVED}
    assert report.uncovered_requirements == ()
    assert report.coverage == COVERAGE_KNOWN


def test_missing_link_names_whether_file_or_id_is_absent() -> None:
    inventory = _inventory([_entry(ALPHA_ONE)])
    report = check_links(
        _scope(("REQ-1", ["tests/test_alpha.py::test_ghost", "tests/test_gone.py::test_x"])),
        inventory,
    )
    assert set(_states(report).values()) == {LinkState.MISSING}
    kinds = {(f.test_id, f.kind) for f in report.findings}
    assert ("tests/test_alpha.py::test_ghost", LINK_ID_NOT_IN_INVENTORY) in kinds
    assert ("tests/test_gone.py::test_x", LINK_FILE_NOT_IN_INVENTORY) in kinds
    assert report.uncovered_requirements == ("REQ-1",)


def test_ambiguous_link_from_duplicated_discovery() -> None:
    inventory = _inventory([_entry(ALPHA_ONE, line=3), _entry(ALPHA_ONE, line=9, content_hash=H2)])
    report = check_links(_scope(("REQ-1", [ALPHA_ONE])), inventory)
    assert _states(report) == {("REQ-1", ALPHA_ONE): LinkState.AMBIGUOUS}
    duplicates = [f for f in report.findings if f.kind == DUPLICATE_DISCOVERED_ID]
    assert len(duplicates) == 1
    assert duplicates[0].locations == ("tests/test_alpha.py:3", "tests/test_alpha.py:9")
    # An ambiguous link is not a resolved link: the requirement is uncovered.
    assert report.uncovered_requirements == ("REQ-1",)


def test_broken_link_when_content_no_longer_matches() -> None:
    inventory = _inventory([_entry(ALPHA_ONE, content_hash=H1)])
    current = _inventory(
        [_entry(ALPHA_ONE, content_hash=H2)], inventory_id="inv-2", code_revision="rev-b"
    )
    report = check_links(_scope(("REQ-1", [ALPHA_ONE])), inventory, current=current)
    assert _states(report) == {("REQ-1", ALPHA_ONE): LinkState.BROKEN}
    assert report.uncovered_requirements == ("REQ-1",)
    assert report.current_inventory_id == "inv-2"


def test_broken_link_when_test_is_gone_from_current() -> None:
    inventory = _inventory([_entry(ALPHA_ONE)])
    current = _inventory([_entry(BETA_ONE)], inventory_id="inv-2", code_revision="rev-b")
    report = check_links(_scope(("REQ-1", [ALPHA_ONE])), inventory, current=current)
    assert _states(report) == {("REQ-1", ALPHA_ONE): LinkState.BROKEN}


def test_broken_link_when_no_longer_unique_in_current() -> None:
    inventory = _inventory([_entry(ALPHA_ONE)])
    current = _inventory(
        [_entry(ALPHA_ONE, line=3), _entry(ALPHA_ONE, line=9)],
        inventory_id="inv-2",
        code_revision="rev-b",
    )
    report = check_links(_scope(("REQ-1", [ALPHA_ONE])), inventory, current=current)
    assert _states(report) == {("REQ-1", ALPHA_ONE): LinkState.BROKEN}


def test_current_inventory_never_upgrades_a_state() -> None:
    # Missing from the managed inventory stays missing even when the
    # current inventory has the test: appearances are the diff's
    # report, not resolution's.
    inventory = _inventory([_entry(BETA_ONE)])
    current = _inventory([_entry(ALPHA_ONE)], inventory_id="inv-2", code_revision="rev-b")
    report = check_links(_scope(("REQ-1", [ALPHA_ONE])), inventory, current=current)
    assert _states(report) == {("REQ-1", ALPHA_ONE): LinkState.MISSING}
    # And a matching current entry leaves a resolved link resolved.
    inventory = _inventory([_entry(ALPHA_ONE)])
    current = _inventory([_entry(ALPHA_ONE)], inventory_id="inv-2", code_revision="rev-b")
    report = check_links(_scope(("REQ-1", [ALPHA_ONE])), inventory, current=current)
    assert _states(report) == {("REQ-1", ALPHA_ONE): LinkState.RESOLVED}


# -- R2.2 / R3.1: sharing is fact; duplication is a finding ---------------


def test_shared_test_is_fact_not_error() -> None:
    inventory = _inventory([_entry(ALPHA_ONE)])
    report = check_links(_scope(("REQ-1", [ALPHA_ONE]), ("REQ-2", [ALPHA_ONE])), inventory)
    assert set(_states(report).values()) == {LinkState.RESOLVED}
    assert report.shared_tests[0].test_id == ALPHA_ONE
    assert report.shared_tests[0].requirement_ids == ("REQ-1", "REQ-2")
    assert DUPLICATE_DECLARED_ID not in _finding_kinds(report)
    # A shared test is in neither R4 section (plan matrix).
    assert report.unlinked_managed_tests == ()
    assert report.uncovered_requirements == ()


def test_duplicated_declaration_within_one_requirement_is_a_finding() -> None:
    inventory = _inventory([_entry(ALPHA_ONE)])
    report = check_links(_scope(("REQ-1", [ALPHA_ONE, ALPHA_ONE])), inventory)
    duplicates = [f for f in report.findings if f.kind == DUPLICATE_DECLARED_ID]
    assert len(duplicates) == 1
    assert len(duplicates[0].locations) == 2
    # The link itself is still resolved exactly once.
    assert _states(report) == {("REQ-1", ALPHA_ONE): LinkState.RESOLVED}


def test_duplicated_requirement_declaration_resolves_the_union() -> None:
    inventory = _inventory([_entry(ALPHA_ONE), _entry(ALPHA_TWO)])
    scope = RequirementScope.from_dict(
        {
            "schema_version": "1.0",
            "requirements": [
                {"requirement_id": "REQ-1", "test_ids": [ALPHA_ONE]},
                {"requirement_id": "REQ-1", "test_ids": [ALPHA_TWO]},
            ],
        }
    )
    report = check_links(scope, inventory)
    assert DUPLICATE_REQUIREMENT_ID in _finding_kinds(report)
    assert set(_states(report).values()) == {LinkState.RESOLVED}
    assert report.uncovered_requirements == ()


def test_many_to_many_links() -> None:
    inventory = _inventory([_entry(ALPHA_ONE), _entry(ALPHA_TWO)])
    report = check_links(_scope(("REQ-1", [ALPHA_ONE, ALPHA_TWO])), inventory)
    assert set(_states(report).values()) == {LinkState.RESOLVED}
    assert report.uncovered_requirements == ()


# -- R4: orphans and uncovered, separately --------------------------------


def test_orphan_and_uncovered_are_distinct_sections() -> None:
    inventory = _inventory([_entry(ALPHA_ONE), _entry(BETA_ONE)])
    report = check_links(_scope(("REQ-1", [ALPHA_ONE]), ("REQ-2", [])), inventory)
    assert report.unlinked_managed_tests == (BETA_ONE,)
    assert report.uncovered_requirements == ("REQ-2",)


def _approval(requirement_id: str, approval_id: str) -> VerificationApproval:
    return VerificationApproval.from_dict(
        {
            "schema_version": "1.0",
            "approval_id": approval_id,
            "requirement_id": requirement_id,
            "method": "design-review-board inspection",
            "rationale": "A property no test can assert.",
            "scope": f"{requirement_id} in full",
            "approver": "Jordan Reviewer",
            "evidence_ref": "reviews/req-minutes.md",
            "approved_at": "2026-11-29T15:00:00Z",
            "producer": {"class": "locally_observed", "name": "Sam Producer"},
        }
    )


def test_approval_covered_requirement_is_not_uncovered() -> None:
    inventory = _inventory([_entry(ALPHA_ONE)])
    report = check_links(
        _scope(("REQ-1", []), ("REQ-2", [])),
        inventory,
        approvals=[_approval("REQ-1", "appr-1"), _approval("REQ-OUTSIDE-SCOPE", "appr-2")],
    )
    assert report.covered_by_approval == ("REQ-1",)
    assert report.uncovered_requirements == ("REQ-2",)


def test_incomplete_inventory_makes_coverage_unknown_lower_bounds() -> None:
    inventory = _inventory(
        [_entry(ALPHA_ONE)],
        complete=False,
        failures=(
            DiscoveryFailure(
                category="unparseable_file",
                message="cannot parse test file tests/test_broken.py",
                path="tests/test_broken.py",
            ),
        ),
    )
    report = check_links(_scope(("REQ-1", [ALPHA_ONE]), ("REQ-2", [])), inventory)
    assert report.coverage == COVERAGE_UNKNOWN
    assert "lower bounds" in report.coverage_note
    # The sections are still reported — as lower bounds, not suppressed.
    assert report.uncovered_requirements == ("REQ-2",)


# -- R6.2: freshness by provenance -----------------------------------------


def test_cross_revision_inventory_unknown_on_changed_paths_only() -> None:
    inventory = _inventory([_entry(ALPHA_ONE), _entry(BETA_ONE)], code_revision="rev-a")
    scope = _scope(("REQ-1", [ALPHA_ONE]), ("REQ-2", [BETA_ONE]))
    report = check_links(
        scope,
        inventory,
        checkout_revision="rev-b",
        changed_paths=["tests/test_alpha.py"],
    )
    states = _states(report)
    assert states[("REQ-1", ALPHA_ONE)] is LinkState.UNKNOWN
    assert states[("REQ-2", BETA_ONE)] is LinkState.RESOLVED
    assert report.inventory_revision == "rev-a"
    assert report.checkout_revision == "rev-b"
    # Unknown is not resolved: REQ-1 is uncovered on this evidence.
    assert report.uncovered_requirements == ("REQ-1",)


def test_cross_revision_without_a_diff_makes_every_link_unknown() -> None:
    inventory = _inventory([_entry(ALPHA_ONE)], code_revision="rev-a")
    report = check_links(
        _scope(("REQ-1", [ALPHA_ONE])),
        inventory,
        checkout_revision="rev-b",
        changed_paths=None,
    )
    assert _states(report) == {("REQ-1", ALPHA_ONE): LinkState.UNKNOWN}


def test_same_revision_checkout_does_not_demote() -> None:
    inventory = _inventory([_entry(ALPHA_ONE)], code_revision="rev-a")
    report = check_links(
        _scope(("REQ-1", [ALPHA_ONE])),
        inventory,
        checkout_revision="rev-a",
        changed_paths=["tests/test_alpha.py"],
    )
    assert _states(report) == {("REQ-1", ALPHA_ONE): LinkState.RESOLVED}


def test_no_checkout_revision_means_no_demotion() -> None:
    inventory = _inventory([_entry(ALPHA_ONE)], code_revision="rev-a")
    report = check_links(_scope(("REQ-1", [ALPHA_ONE])), inventory)
    assert _states(report) == {("REQ-1", ALPHA_ONE): LinkState.RESOLVED}
    assert report.checkout_revision is None


# -- R6.1: the vocabularies stay separate ----------------------------------


def test_link_states_are_not_execution_outcomes() -> None:
    assert LinkState is not ExecutionOutcome
    assert not issubclass(LinkState, ExecutionOutcome)
    # The link vocabulary carries states the outcome vocabulary does
    # not have, and none of its members is an execution outcome.
    assert {state.value for state in LinkState} == {
        "resolved",
        "missing",
        "ambiguous",
        "broken",
        "unknown",
    }
    for state in LinkState:
        assert not isinstance(state, ExecutionOutcome)


# -- Tampered inventories are refused, never judged -------------------------


def test_tampered_inventory_seal_is_refused() -> None:
    inventory = _inventory([_entry(ALPHA_ONE)])
    sealed = dataclasses.replace(inventory, seal=inventory.compute_seal())
    assert check_links(_scope(("REQ-1", [ALPHA_ONE])), sealed)
    document = sealed.sealed_dict()
    document["entries"][0]["line"] = 99
    tampered = TestInventory.from_dict(document)
    assert tampered.verify_seal() is False
    with pytest.raises(BundleValidationError):
        check_links(_scope(("REQ-1", [ALPHA_ONE])), tampered)
    with pytest.raises(BundleValidationError):
        diff_inventories(tampered, inventory)


# -- R3.2: inventory diffing -------------------------------------------------


def test_diff_deleted_test() -> None:
    prior = _inventory([_entry(ALPHA_ONE), _entry(BETA_ONE, content_hash=H3)])
    current = _inventory([_entry(ALPHA_ONE)], inventory_id="inv-2")
    diff = diff_inventories(prior, current)
    assert diff.deleted_test_ids == (BETA_ONE,)
    assert diff.added_test_ids == ()
    assert diff.rename_candidates == ()


def test_diff_renamed_test_same_location() -> None:
    prior = _inventory([_entry(ALPHA_ONE, content_hash=H1)])
    renamed = "tests/test_alpha.py::test_one_renamed"
    current = _inventory([_entry(renamed, content_hash=H2)], inventory_id="inv-2")
    diff = diff_inventories(prior, current)
    assert diff.deleted_test_ids == ()
    assert diff.added_test_ids == ()
    assert len(diff.rename_candidates) == 1
    candidate = diff.rename_candidates[0]
    assert candidate.old_test_id == ALPHA_ONE
    assert candidate.new_test_id == renamed
    assert candidate.bases == (SAME_LOCATION,)


def test_diff_moved_test_matches_by_content() -> None:
    prior = _inventory([_entry(ALPHA_ONE, content_hash=H1)])
    moved = "tests/test_moved.py::test_one"
    current = _inventory([_entry(moved, content_hash=H1)], inventory_id="inv-2")
    diff = diff_inventories(prior, current)
    assert len(diff.rename_candidates) == 1
    candidate = diff.rename_candidates[0]
    assert candidate.old_test_id == ALPHA_ONE
    assert candidate.new_test_id == moved
    assert candidate.bases == (MATCHING_CONTENT,)
    assert diff.deleted_test_ids == ()


def test_diff_renamed_and_rewritten_is_delete_plus_add() -> None:
    # Same name, new file, new content: no basis survives, so the
    # diff honestly reports delete-plus-add (the spec's stated limit).
    prior = _inventory([_entry(ALPHA_ONE, content_hash=H1)])
    other = "tests/test_other.py::test_one"
    current = _inventory([_entry(other, content_hash=H2)], inventory_id="inv-2")
    diff = diff_inventories(prior, current)
    assert diff.deleted_test_ids == (ALPHA_ONE,)
    assert diff.added_test_ids == (other,)
    assert diff.rename_candidates == ()


def test_diff_changed_and_added() -> None:
    prior = _inventory([_entry(ALPHA_ONE, content_hash=H1)])
    current = _inventory(
        [_entry(ALPHA_ONE, content_hash=H2), _entry(BETA_ONE, content_hash=H3)],
        inventory_id="inv-2",
    )
    diff = diff_inventories(prior, current)
    assert diff.changed_test_ids == (ALPHA_ONE,)
    assert diff.added_test_ids == (BETA_ONE,)
    assert diff.prior_id == "inv-1"
    assert diff.current_id == "inv-2"
    assert diff.prior_content_known is True


def test_diff_against_a_records_collected_inventory() -> None:
    current = _inventory(
        [_entry("tests/test_alpha.py::test_one_v2", content_hash=H2), _entry(BETA_ONE)],
        inventory_id="inv-2",
    )
    diff = diff_collected_inventory([ALPHA_ONE, "tests/test_gone.py::test_x"], current)
    assert diff.prior_id is None
    assert diff.prior_content_known is False
    # Same-location candidacy is computable from bare IDs; content
    # candidacy and content changes are not.
    candidates = {(c.old_test_id, c.new_test_id) for c in diff.rename_candidates}
    assert (ALPHA_ONE, "tests/test_alpha.py::test_one_v2") in candidates
    assert diff.deleted_test_ids == ("tests/test_gone.py::test_x",)
    assert diff.changed_test_ids == ()


def test_rename_candidate_is_never_silently_relinked() -> None:
    # The diff names a candidate; the requirement's link to the old
    # ID still resolves as missing against the current inventory.
    renamed = "tests/test_alpha.py::test_one_renamed"
    current = _inventory([_entry(renamed)], inventory_id="inv-2")
    report = check_links(_scope(("REQ-1", [ALPHA_ONE])), current)
    assert _states(report) == {("REQ-1", ALPHA_ONE): LinkState.MISSING}


# -- Determinism and end-to-end composition ---------------------------------


def test_report_is_deterministic_and_order_independent() -> None:
    entries = [_entry(BETA_ONE), _entry(ALPHA_ONE), _entry(ALPHA_TWO)]
    scope = _scope(("REQ-2", [BETA_ONE]), ("REQ-1", [ALPHA_ONE, ALPHA_TWO]))
    first = check_links(scope, _inventory(entries)).to_dict()
    second = check_links(scope, _inventory(list(reversed(entries)))).to_dict()
    assert first == second
    assert json.loads(json.dumps(first)) == first


def test_end_to_end_over_a_discovered_inventory(tmp_path: Path) -> None:
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_alpha.py").write_bytes(
        b"def test_one() -> None:\n    assert True\n\n\ndef test_two() -> None:\n    assert True\n"
    )
    inventory = discover_test_inventory(
        tmp_path,
        ScopeDeclaration(roots=("tests",)),
        code_revision="rev-a",
        inventory_id="inv-e2e",
    )
    assert inventory.complete
    scope = _scope(
        ("REQ-1", ["tests/test_alpha.py::test_one"]),
        ("REQ-2", ["tests/test_alpha.py::test_absent"]),
    )
    report = check_links(scope, inventory)
    states = _states(report)
    assert states[("REQ-1", "tests/test_alpha.py::test_one")] is LinkState.RESOLVED
    assert states[("REQ-2", "tests/test_alpha.py::test_absent")] is LinkState.MISSING
    assert report.unlinked_managed_tests == ("tests/test_alpha.py::test_two",)
    assert report.uncovered_requirements == ("REQ-2",)
