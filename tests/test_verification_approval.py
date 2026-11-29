"""Spec 010 Phase 3 — approved non-test verification (R5).

Acceptance coverage, per specs/010-link-integrity/plan.md Phase 3:
a complete approval, an approval missing each required field (each
named), a self-approval, an agent-asserted approval, a superseded
approval, a tampered seal — plus the OD-010-2 qualifier in force
and the check_links wiring: coverage is computed from validated
records, never from caller assertion, and never becomes a link
state (R6.1).
"""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from aee.link_check import LinkState, RequirementScope, check_links
from aee.model import BundleValidationError
from aee.test_inventory import InventoryEntry, ScopeDeclaration, TestInventory
from aee.verification_approval import (
    APPROVAL_PROVENANCE_UNAUTHENTICATED,
    OD_010_2_SETTLED,
    DuplicateApprovalError,
    VerificationApproval,
    VerificationApprovalBook,
    approval_coverage,
    approval_provenance,
    evaluate_approval,
)

H1 = "a" * 64
ALPHA_ONE = "tests/test_alpha.py::test_one"
GHOST = "tests/test_ghost.py::test_gone"


def _approval_dict(**overrides: Any) -> dict[str, Any]:
    document: dict[str, Any] = {
        "schema_version": "1.0",
        "approval_id": "appr-1",
        "requirement_id": "REQ-1",
        "method": "design-review-board inspection",
        "rationale": "The requirement is a documentation property no test can assert.",
        "scope": "REQ-1 in full",
        "approver": "Jordan Reviewer",
        "evidence_ref": "reviews/2026-11-29/req-1-minutes.md",
        "approved_at": "2026-11-29T15:00:00Z",
        "producer": {"class": "locally_observed", "name": "Sam Producer"},
    }
    document.update(overrides)
    return document


def _approval(**overrides: Any) -> VerificationApproval:
    return VerificationApproval.from_dict(_approval_dict(**overrides))


def _sealed(approval: VerificationApproval) -> VerificationApproval:
    return dataclasses.replace(approval, seal=approval.compute_seal())


def _entry(test_id: str) -> InventoryEntry:
    return InventoryEntry(test_id=test_id, path=test_id.partition("::")[0], line=1, content_hash=H1)


def _inventory(entries: list[InventoryEntry]) -> TestInventory:
    return TestInventory(
        inventory_id="inv-1",
        scope=ScopeDeclaration(roots=("tests",)),
        code_revision="rev-a",
        entries=tuple(entries),
        complete=True,
        failures=(),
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


# -- The record: strict loading and sealing (R5.1) -------------------------


def test_complete_approval_loads_and_round_trips() -> None:
    approval = _approval()
    assert approval.approver == "Jordan Reviewer"
    assert approval.producer.name == "Sam Producer"
    assert VerificationApproval.from_dict(approval.to_dict()) == approval
    sealed = _sealed(approval)
    assert sealed.verify_seal() is True
    assert approval.verify_seal() is None
    assert VerificationApproval.from_dict(sealed.sealed_dict()) == sealed


@pytest.mark.parametrize(
    "field_name",
    [
        "schema_version",
        "approval_id",
        "requirement_id",
        "method",
        "rationale",
        "scope",
        "approver",
        "evidence_ref",
        "approved_at",
        "producer",
    ],
)
def test_missing_each_required_field_is_named(field_name: str) -> None:
    document = _approval_dict()
    del document[field_name]
    with pytest.raises(BundleValidationError) as excinfo:
        VerificationApproval.from_dict(document)
    assert field_name in str(excinfo.value)


def test_unknown_field_and_unknown_schema_version_are_loud() -> None:
    with pytest.raises(BundleValidationError, match="unknown field 'bogus'"):
        VerificationApproval.from_dict(_approval_dict(bogus=1))
    with pytest.raises(BundleValidationError, match="unknown schema_version"):
        VerificationApproval.from_dict(_approval_dict(schema_version="9.9"))


def test_free_text_manual_is_not_an_identified_method() -> None:
    for method in ("manual", " Manual ", "MANUAL"):
        with pytest.raises(BundleValidationError, match="'manual'"):
            VerificationApproval.from_dict(_approval_dict(method=method))


def test_unparseable_approval_instant_is_refused() -> None:
    with pytest.raises(BundleValidationError, match="approved_at"):
        VerificationApproval.from_dict(_approval_dict(approved_at="last Tuesday"))


def test_producer_must_be_named_so_self_approval_is_decidable() -> None:
    with pytest.raises(BundleValidationError, match="'name'"):
        VerificationApproval.from_dict(_approval_dict(producer={"class": "locally_observed"}))


def test_approval_cannot_supersede_itself() -> None:
    with pytest.raises(BundleValidationError, match="supersedes"):
        VerificationApproval.from_dict(_approval_dict(supersedes="appr-1"))


def test_tampered_seal_does_not_recompute() -> None:
    sealed = _sealed(_approval())
    tampered = dataclasses.replace(sealed, rationale="a different rationale")
    assert tampered.verify_seal() is False


# -- The book: append-only, supersede-by-pointer (R5.1) --------------------


def test_book_refuses_replay_rewrite_dangling_and_tamper() -> None:
    book = VerificationApprovalBook()
    approval = _approval()
    book.add(approval)
    with pytest.raises(DuplicateApprovalError, match="replay"):
        book.add(approval)
    with pytest.raises(DuplicateApprovalError, match="cannot be rewritten"):
        book.add(_approval(rationale="different bytes, same id"))
    with pytest.raises(BundleValidationError, match="unknown approval"):
        book.add(_approval(approval_id="appr-2", supersedes="appr-nope"))
    tampered = dataclasses.replace(_sealed(_approval(approval_id="appr-3")), scope="elsewhere")
    with pytest.raises(BundleValidationError, match="does not recompute"):
        book.add(tampered)


def test_book_supersede_by_pointer_leaves_the_original_byte_identical() -> None:
    book = VerificationApprovalBook()
    original = _approval()
    successor = _approval(approval_id="appr-2", supersedes="appr-1")
    book.add(original)
    book.add(successor)
    assert book.get("appr-1") == original
    assert book.superseded_by("appr-1") == successor
    assert book.approvals() == [original, successor]


# -- Coverage judgment (R5.2, R5.3) -----------------------------------------


def test_valid_approval_covers_with_the_unauthenticated_qualifier() -> None:
    assert OD_010_2_SETTLED is False
    evaluation = evaluate_approval(_approval())
    assert evaluation.covers is True
    assert evaluation.provenance == APPROVAL_PROVENANCE_UNAUTHENTICATED
    assert approval_provenance() == APPROVAL_PROVENANCE_UNAUTHENTICATED


def test_self_approval_does_not_cover() -> None:
    for approver in ("Sam Producer", "sam producer", " Sam Producer "):
        evaluation = evaluate_approval(_approval(approver=approver))
        assert evaluation.covers is False
        assert any("self-approval" in reason for reason in evaluation.reasons)
        assert evaluation.provenance is None


def test_agent_asserted_approval_does_not_cover() -> None:
    evaluation = evaluate_approval(
        _approval(producer={"class": "agent_asserted", "name": "Sam Producer"})
    )
    assert evaluation.covers is False
    assert any("agent-asserted" in reason for reason in evaluation.reasons)


def test_tampered_approval_does_not_cover() -> None:
    tampered = dataclasses.replace(_sealed(_approval()), scope="a different scope")
    evaluation = evaluate_approval(tampered)
    assert evaluation.covers is False
    assert any("seal does not recompute" in reason for reason in evaluation.reasons)


def test_superseded_approval_does_not_cover_but_its_successor_does() -> None:
    original = _approval()
    successor = _approval(approval_id="appr-2", supersedes="appr-1")
    coverage = approval_coverage([original, successor])
    assert coverage.covered_requirement_ids == ("REQ-1",)
    assert coverage.provenance == APPROVAL_PROVENANCE_UNAUTHENTICATED
    assert len(coverage.attempts) == 1
    attempt = coverage.attempts[0]
    assert attempt.approval_id == "appr-1"
    assert any("superseded" in reason for reason in attempt.reasons)


def test_approval_presented_without_its_successor_is_judged_on_its_own_merits() -> None:
    coverage = approval_coverage([_approval()])
    assert coverage.covered_requirement_ids == ("REQ-1",)
    assert coverage.attempts == ()


# -- The check_links wiring (R5 feeding R4, never a link state) -------------


def test_check_links_valid_approval_covers_and_carries_the_qualifier() -> None:
    report = check_links(
        _scope(("REQ-1", []), ("REQ-2", [])),
        _inventory([_entry(ALPHA_ONE)]),
        approvals=[_approval()],
    )
    assert report.covered_by_approval == ("REQ-1",)
    assert report.uncovered_requirements == ("REQ-2",)
    assert report.approval_attempts == ()
    assert report.approval_provenance == APPROVAL_PROVENANCE_UNAUTHENTICATED


def test_check_links_self_approval_leaves_the_requirement_uncovered_attempt_noted() -> None:
    report = check_links(
        _scope(("REQ-1", [])),
        _inventory([_entry(ALPHA_ONE)]),
        approvals=[_approval(approver="Sam Producer")],
    )
    assert report.covered_by_approval == ()
    assert report.uncovered_requirements == ("REQ-1",)
    assert report.approval_provenance is None
    assert len(report.approval_attempts) == 1
    assert any("self-approval" in r for r in report.approval_attempts[0].reasons)


def test_check_links_agent_asserted_approval_leaves_the_requirement_uncovered() -> None:
    report = check_links(
        _scope(("REQ-1", [])),
        _inventory([_entry(ALPHA_ONE)]),
        approvals=[_approval(producer={"class": "agent_asserted", "name": "Sam Producer"})],
    )
    assert report.covered_by_approval == ()
    assert report.uncovered_requirements == ("REQ-1",)
    assert any("agent-asserted" in r for r in report.approval_attempts[0].reasons)


def test_check_links_tampered_approval_does_not_cover() -> None:
    tampered = dataclasses.replace(_sealed(_approval()), scope="a different scope")
    report = check_links(
        _scope(("REQ-1", [])),
        _inventory([_entry(ALPHA_ONE)]),
        approvals=[tampered],
    )
    assert report.covered_by_approval == ()
    assert report.uncovered_requirements == ("REQ-1",)
    assert any("seal does not recompute" in r for r in report.approval_attempts[0].reasons)


def test_check_links_superseded_by_a_failing_successor_covers_nothing() -> None:
    original = _approval()
    failing_successor = _approval(
        approval_id="appr-2", supersedes="appr-1", approver="Sam Producer"
    )
    report = check_links(
        _scope(("REQ-1", [])),
        _inventory([_entry(ALPHA_ONE)]),
        approvals=[original, failing_successor],
    )
    assert report.covered_by_approval == ()
    assert report.uncovered_requirements == ("REQ-1",)
    noted = {attempt.approval_id for attempt in report.approval_attempts}
    assert noted == {"appr-1", "appr-2"}


def test_check_links_out_of_scope_approval_contributes_nothing() -> None:
    report = check_links(
        _scope(("REQ-1", [])),
        _inventory([_entry(ALPHA_ONE)]),
        approvals=[_approval(requirement_id="REQ-ELSEWHERE")],
    )
    assert report.covered_by_approval == ()
    assert report.uncovered_requirements == ("REQ-1",)
    assert report.approval_attempts == ()
    assert report.approval_provenance is None


def test_approval_coverage_never_becomes_a_link_state() -> None:
    # REQ-1's only declared link is missing from the inventory; a
    # valid approval covers the requirement, and the link still
    # resolves missing — coverage is reported beside the states,
    # never as one of them (R6.1).
    report = check_links(
        _scope(("REQ-1", [GHOST])),
        _inventory([_entry(ALPHA_ONE)]),
        approvals=[_approval()],
    )
    states = {(r.requirement_id, r.test_id): r.state for r in report.resolutions}
    assert states[("REQ-1", GHOST)] is LinkState.MISSING
    assert report.covered_by_approval == ("REQ-1",)
    assert report.uncovered_requirements == ()


def test_approval_for_a_link_resolved_requirement_is_not_listed_as_coverage() -> None:
    report = check_links(
        _scope(("REQ-1", [ALPHA_ONE])),
        _inventory([_entry(ALPHA_ONE)]),
        approvals=[_approval()],
    )
    assert report.covered_by_approval == ()
    assert report.uncovered_requirements == ()


def test_check_links_with_approvals_is_deterministic() -> None:
    scope = _scope(("REQ-1", []), ("REQ-2", []))
    inventory = _inventory([_entry(ALPHA_ONE)])
    approvals = [_approval(), _approval(approval_id="appr-2", approver="Sam Producer")]
    first = check_links(scope, inventory, approvals=approvals).to_dict()
    second = check_links(scope, inventory, approvals=list(reversed(approvals))).to_dict()
    assert first == second
