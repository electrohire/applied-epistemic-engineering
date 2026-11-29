"""Spec 009 Phase 2 — applicability (R3), outcomes (R4), and the
producer gate (R5 / OD-009-1).

Acceptance coverage, per specs/009-execution-evidence/plan.md Phase 2
and the spec's R3/R4/R5 acceptance lines, over the full fixture
matrix: clean pass, relevant change, renamed test, deleted test,
scope-less record, failed collection, partial inventory, tampered
artifact — plus an unrelated change under declared scope, the
OD-009-1 cap in force (a trusted_ci claim is credited as
locally_observed; an agent_asserted record caps at unknown), a valid
record replayed against a different revision, FR-8.6 date freshness
reported independently of applicability, and composition under the
precedence table stated in aee.execution_check.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from aee.execution import ExecutionRecord, ProducerClass, ingest_execution_record
from aee.execution_check import (
    OUTCOME_PRECEDENCE,
    Applicability,
    CheckoutState,
    ExecutionOutcome,
    check_requirement,
    compose_outcomes,
    effective_producer_class,
    judge_applicability,
)

LOG_BYTES = b"collected 3 items\n3 passed\n"
TEST_ID = "tests/test_execution.py::test_a"
REVISION = "f4bc0e2"
SCOPE = ["src/aee/", "tests/"]


def _record_dict(**overrides: Any) -> dict[str, Any]:
    record: dict[str, Any] = {
        "schema_version": "1.0",
        "record_id": "run-2026-11-29-001",
        "command": "pytest",
        "args": ["-q", "tests/test_execution.py"],
        "exit_status": 0,
        "started_at": "2026-11-29T14:00:00Z",
        "ended_at": "2026-11-29T14:00:12Z",
        "duration_seconds": 12.0,
        "repository": "electrohire/applied-epistemic-engineering",
        "code_revision": REVISION,
        "dirty_tree": "clean",
        "requirement_ids": ["R1"],
        "test_ids": [TEST_ID],
        "test_inventory": [TEST_ID],
        "artifacts": [
            {"ref": "artifacts/run.log", "sha256": hashlib.sha256(LOG_BYTES).hexdigest()}
        ],
        "producer": {"class": "locally_observed", "name": "coordinator shell"},
        "relevance_scope": list(SCOPE),
    }
    record.update(overrides)
    return record


def _project(tmp_path: Path) -> Path:
    (tmp_path / "artifacts").mkdir()
    (tmp_path / "artifacts" / "run.log").write_bytes(LOG_BYTES)
    return tmp_path


def _check(tmp_path: Path, document: dict[str, Any], checkout: CheckoutState, **kwargs: Any):
    result = ingest_execution_record(document, _project(tmp_path))
    return check_requirement("R1", [result], checkout, **kwargs)


def _same_checkout() -> CheckoutState:
    return CheckoutState(revision=REVISION, test_ids={TEST_ID})


# --- The fixture matrix (plan Phase 2) ---------------------------------


def test_clean_pass_is_verified_passing(tmp_path: Path) -> None:
    result = _check(tmp_path, _record_dict(), _same_checkout())
    assert result.outcome is ExecutionOutcome.VERIFIED_PASSING
    assert result.record_outcomes[0].applicability is not None
    assert result.record_outcomes[0].applicability.status is Applicability.APPLIES


def test_relevant_change_is_stale(tmp_path: Path) -> None:
    checkout = CheckoutState(
        revision="abc1234",
        changed_paths={REVISION: {"src/aee/execution.py"}},
        test_ids={TEST_ID},
    )
    result = _check(tmp_path, _record_dict(), checkout)
    assert result.outcome is ExecutionOutcome.STALE
    record_outcome = result.record_outcomes[0]
    assert record_outcome.applicability is not None
    assert record_outcome.applicability.relevant_changes == ("src/aee/execution.py",)


def test_renamed_test_is_stale(tmp_path: Path) -> None:
    # Same revision, same files; the claimed test ID is gone and a new
    # one stands in its place — a rename inside one file changes no
    # path, so only the test-ID comparison can see it.
    checkout = CheckoutState(
        revision=REVISION, test_ids={"tests/test_execution.py::test_a_renamed"}
    )
    result = _check(tmp_path, _record_dict(), checkout)
    assert result.outcome is ExecutionOutcome.STALE
    record_outcome = result.record_outcomes[0]
    assert record_outcome.applicability is not None
    assert record_outcome.applicability.missing_test_ids == (TEST_ID,)


def test_deleted_test_is_stale(tmp_path: Path) -> None:
    checkout = CheckoutState(
        revision="abc1234",
        changed_paths={REVISION: {"tests/test_execution.py"}},
        test_ids=set(),
    )
    result = _check(tmp_path, _record_dict(), checkout)
    assert result.outcome is ExecutionOutcome.STALE
    record_outcome = result.record_outcomes[0]
    assert record_outcome.applicability is not None
    assert TEST_ID in record_outcome.applicability.missing_test_ids


def test_scope_less_record_with_changes_is_unknown(tmp_path: Path) -> None:
    document = _record_dict()
    del document["relevance_scope"]
    checkout = CheckoutState(
        revision="abc1234",
        changed_paths={REVISION: {"docs/guide.md"}},
        test_ids={TEST_ID},
    )
    result = _check(tmp_path, document, checkout)
    assert result.outcome is ExecutionOutcome.UNKNOWN


def test_failed_collection_is_collection_error(tmp_path: Path) -> None:
    document = _record_dict(
        exit_status=2,
        test_inventory={"collection_failed": "ImportError: no module named 'nope'"},
    )
    result = _check(tmp_path, document, _same_checkout())
    assert result.outcome is ExecutionOutcome.COLLECTION_ERROR
    assert "collection failed" in result.record_outcomes[0].reasons[0]


def test_partial_inventory_is_incomplete(tmp_path: Path) -> None:
    document = _record_dict(test_inventory=[])  # claimed test never collected
    result = _check(tmp_path, document, _same_checkout())
    assert result.outcome is ExecutionOutcome.INCOMPLETE
    assert "partial" in result.record_outcomes[0].reasons[-1]


def test_tampered_artifact_is_untrusted(tmp_path: Path) -> None:
    root = _project(tmp_path)
    ingest = ingest_execution_record(_record_dict(), root)
    assert ingest.ok
    # The artifact's bytes change after the record sealed them.
    (root / "artifacts" / "run.log").write_bytes(b"3 passed, honest\n")
    ingest = ingest_execution_record(_record_dict(), root)
    result = check_requirement("R1", [ingest], _same_checkout())
    assert result.outcome is ExecutionOutcome.UNTRUSTED


# --- R3: applicability edges --------------------------------------------


def test_unrelated_change_under_declared_scope_still_applies(tmp_path: Path) -> None:
    checkout = CheckoutState(
        revision="abc1234",
        changed_paths={REVISION: {"docs/guide.md", "README.md"}},
        test_ids={TEST_ID},
    )
    result = _check(tmp_path, _record_dict(), checkout)
    assert result.outcome is ExecutionOutcome.VERIFIED_PASSING


def test_unreadable_checkout_is_unknown_never_fresh(tmp_path: Path) -> None:
    result = _check(tmp_path, _record_dict(), CheckoutState())
    assert result.outcome is ExecutionOutcome.UNKNOWN


def test_uncomputable_diff_is_unknown(tmp_path: Path) -> None:
    checkout = CheckoutState(revision="abc1234", test_ids={TEST_ID})  # no diff entry
    result = _check(tmp_path, _record_dict(), checkout)
    assert result.outcome is ExecutionOutcome.UNKNOWN


def test_replayed_record_against_a_different_revision_is_never_passing(
    tmp_path: Path,
) -> None:
    # R5 acceptance: a valid record re-presented against a different
    # revision is stale or untrusted, never verified_passing.
    sealed = ExecutionRecord.from_dict(_record_dict()).sealed_dict()
    checkout = CheckoutState(
        revision="abc1234",
        changed_paths={REVISION: {"src/aee/scoring.py"}},
        test_ids={TEST_ID},
    )
    result = _check(tmp_path, sealed, checkout)
    assert result.outcome is ExecutionOutcome.STALE


def test_dirty_path_inside_scope_stales_even_on_revision_match(tmp_path: Path) -> None:
    document = _record_dict(dirty_tree=["src/aee/execution.py"])
    result = _check(tmp_path, document, _same_checkout())
    assert result.outcome is ExecutionOutcome.STALE


def test_dirty_path_outside_declared_scope_still_applies(tmp_path: Path) -> None:
    document = _record_dict(dirty_tree=["notes/scratch.md"])
    result = _check(tmp_path, document, _same_checkout())
    assert result.outcome is ExecutionOutcome.VERIFIED_PASSING


def test_understated_scope_is_untrusted(tmp_path: Path) -> None:
    # The scope names only docs/, but the run's own test file changed:
    # the scope statement was false, which is a trust failure (R3.3).
    document = _record_dict(relevance_scope=["docs/"])
    checkout = CheckoutState(
        revision="abc1234",
        changed_paths={REVISION: {"tests/test_execution.py"}},
        test_ids={TEST_ID},
    )
    result = _check(tmp_path, document, checkout)
    assert result.outcome is ExecutionOutcome.UNTRUSTED
    record_outcome = result.record_outcomes[0]
    assert record_outcome.applicability is not None
    assert record_outcome.applicability.understated_scope_paths == ("tests/test_execution.py",)


def test_judge_applicability_clean_match() -> None:
    record = ExecutionRecord.from_dict(_record_dict())
    judgment = judge_applicability(record, _same_checkout())
    assert judgment.status is Applicability.APPLIES


# --- R5: the OD-009-1 gate, in force -------------------------------------


def test_effective_producer_class_caps_trusted_ci() -> None:
    assert effective_producer_class(ProducerClass.TRUSTED_CI) is (ProducerClass.LOCALLY_OBSERVED)
    assert effective_producer_class(ProducerClass.LOCALLY_OBSERVED) is (
        ProducerClass.LOCALLY_OBSERVED
    )
    assert effective_producer_class(ProducerClass.AGENT_ASSERTED) is (ProducerClass.AGENT_ASSERTED)


def test_trusted_ci_claim_cannot_produce_a_trusted_outcome(tmp_path: Path) -> None:
    # A claimed runner name and a URL establish nothing (R5.2): the
    # record is credited as locally_observed, the claim is noted, and
    # nothing in the result carries trusted_ci as established.
    document = _record_dict(
        producer={"class": "trusted_ci", "name": "https://ci.example.invalid/run/1"}
    )
    result = _check(tmp_path, document, _same_checkout())
    record_outcome = result.record_outcomes[0]
    assert record_outcome.claimed_producer_class == "trusted_ci"
    assert record_outcome.effective_producer_class == "locally_observed"
    assert any("OD-009-1" in reason for reason in record_outcome.reasons)
    assert result.outcome is ExecutionOutcome.VERIFIED_PASSING


def test_agent_asserted_pass_caps_at_unknown(tmp_path: Path) -> None:
    document = _record_dict(producer={"class": "agent_asserted", "name": "the agent"})
    result = _check(tmp_path, document, _same_checkout())
    assert result.outcome is ExecutionOutcome.UNKNOWN
    assert any("agent_asserted" in reason for reason in result.record_outcomes[0].reasons)


def test_agent_asserted_failure_is_also_not_credited(tmp_path: Path) -> None:
    document = _record_dict(
        exit_status=1, producer={"class": "agent_asserted", "name": "the agent"}
    )
    result = _check(tmp_path, document, _same_checkout())
    assert result.outcome is ExecutionOutcome.UNKNOWN


def test_agent_asserted_tampering_is_untrusted(tmp_path: Path) -> None:
    # Tamper detection needs no trust in the producer: a hash that
    # does not recompute is a fact, and it outranks the cap.
    sealed = ExecutionRecord.from_dict(
        _record_dict(producer={"class": "agent_asserted"})
    ).sealed_dict()
    sealed["args"] = ["-q", "tests/test_something_else.py"]
    result = _check(tmp_path, sealed, _same_checkout())
    assert result.outcome is ExecutionOutcome.UNTRUSTED


def test_forged_seal_is_untrusted(tmp_path: Path) -> None:
    sealed = ExecutionRecord.from_dict(_record_dict()).sealed_dict()
    sealed["args"] = ["-q", "tests/test_something_else.py"]
    result = _check(tmp_path, sealed, _same_checkout())
    assert result.outcome is ExecutionOutcome.UNTRUSTED


# --- R4: no default to pass, missing, incomplete artifacts ----------------


def test_no_covering_record_is_missing(tmp_path: Path) -> None:
    root = _project(tmp_path)
    other = ingest_execution_record(_record_dict(requirement_ids=["R9"]), root)
    result = check_requirement("R1", [other], _same_checkout())
    assert result.outcome is ExecutionOutcome.MISSING
    assert result.record_outcomes == ()
    empty = check_requirement("R1", [], _same_checkout())
    assert empty.outcome is ExecutionOutcome.MISSING


def test_malformed_candidate_is_unknown_with_the_reason(tmp_path: Path) -> None:
    root = _project(tmp_path)
    document = _record_dict()
    del document["exit_status"]
    ingest = ingest_execution_record(document, root)
    result = check_requirement("R1", [ingest], _same_checkout())
    assert result.outcome is ExecutionOutcome.UNKNOWN
    assert "exit_status" in result.record_outcomes[0].reasons[0]


def test_missing_artifact_is_incomplete_not_untrusted(tmp_path: Path) -> None:
    document = _record_dict(artifacts=[{"ref": "artifacts/absent.log", "sha256": "b" * 64}])
    result = _check(tmp_path, document, _same_checkout())
    assert result.outcome is ExecutionOutcome.INCOMPLETE


def test_url_artifact_is_incomplete(tmp_path: Path) -> None:
    document = _record_dict(
        artifacts=[{"ref": "https://example.invalid/run.log", "sha256": "a" * 64}]
    )
    result = _check(tmp_path, document, _same_checkout())
    assert result.outcome is ExecutionOutcome.INCOMPLETE


def test_failed_run_is_failed(tmp_path: Path) -> None:
    result = _check(tmp_path, _record_dict(exit_status=1), _same_checkout())
    assert result.outcome is ExecutionOutcome.FAILED


# --- R4.3: composition ------------------------------------------------------


def test_compose_outcomes_table() -> None:
    assert compose_outcomes([]) is ExecutionOutcome.MISSING
    assert compose_outcomes([ExecutionOutcome.STALE]) is ExecutionOutcome.STALE
    # A passing record settles it, whatever else is present.
    assert (
        compose_outcomes([ExecutionOutcome.FAILED, ExecutionOutcome.VERIFIED_PASSING])
        is ExecutionOutcome.VERIFIED_PASSING
    )
    # Every precedence pair: the earlier table entry wins.
    for index, stronger in enumerate(OUTCOME_PRECEDENCE):
        for weaker in OUTCOME_PRECEDENCE[index + 1 :]:
            assert compose_outcomes([weaker, stronger]) is stronger
            assert compose_outcomes([stronger, weaker]) is stronger


def test_stale_pass_plus_fresh_failure_is_a_failure_with_the_pass_noted(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path)
    stale_pass = ingest_execution_record(
        _record_dict(record_id="run-old", code_revision="oldrev"), root
    )
    fresh_failure = ingest_execution_record(_record_dict(record_id="run-new", exit_status=1), root)
    checkout = CheckoutState(
        revision=REVISION,
        changed_paths={"oldrev": {"src/aee/execution.py"}},
        test_ids={TEST_ID},
    )
    result = check_requirement("R1", [stale_pass, fresh_failure], checkout)
    assert result.outcome is ExecutionOutcome.FAILED
    assert any("run-old" in reason and "stale" in reason for reason in result.reasons)


def test_passing_record_settles_despite_a_stale_one(tmp_path: Path) -> None:
    root = _project(tmp_path)
    stale = ingest_execution_record(_record_dict(record_id="run-old", code_revision="oldrev"), root)
    passing = ingest_execution_record(_record_dict(record_id="run-new"), root)
    checkout = CheckoutState(
        revision=REVISION,
        changed_paths={"oldrev": {"src/aee/execution.py"}},
        test_ids={TEST_ID},
    )
    result = check_requirement("R1", [stale, passing], checkout)
    assert result.outcome is ExecutionOutcome.VERIFIED_PASSING


def test_superseded_record_is_listed_but_not_counted(tmp_path: Path) -> None:
    root = _project(tmp_path)
    old_pass = ingest_execution_record(_record_dict(record_id="run-1"), root)
    new_fail = ingest_execution_record(
        _record_dict(record_id="run-2", exit_status=1, supersedes="run-1"), root
    )
    result = check_requirement("R1", [old_pass, new_fail], _same_checkout())
    # The passing record was superseded by the failing rerun: the
    # successor is the current statement, so the outcome is failed —
    # composition did not take the superseded pass as a win.
    assert result.outcome is ExecutionOutcome.FAILED
    by_id = {outcome.record_id: outcome for outcome in result.record_outcomes}
    assert by_id["run-1"].counted is False
    assert by_id["run-1"].superseded_by == "run-2"
    assert by_id["run-2"].counted is True


def test_superseding_pass_replaces_a_failure(tmp_path: Path) -> None:
    root = _project(tmp_path)
    old_fail = ingest_execution_record(_record_dict(record_id="run-1", exit_status=1), root)
    new_pass = ingest_execution_record(_record_dict(record_id="run-2", supersedes="run-1"), root)
    result = check_requirement("R1", [old_fail, new_pass], _same_checkout())
    assert result.outcome is ExecutionOutcome.VERIFIED_PASSING


# --- R3.3: date freshness is independent ------------------------------------


def test_date_stale_but_applicable_record_still_verifies(tmp_path: Path) -> None:
    as_of = datetime(2028, 1, 15, tzinfo=UTC)  # more than a year after the run
    result = _check(tmp_path, _record_dict(), _same_checkout(), as_of=as_of)
    assert result.outcome is ExecutionOutcome.VERIFIED_PASSING
    assert result.record_outcomes[0].date_freshness == "stale"


def test_date_fresh_but_stale_record_is_stale(tmp_path: Path) -> None:
    as_of = datetime(2026, 11, 30, tzinfo=UTC)  # the day after the run
    checkout = CheckoutState(
        revision="abc1234",
        changed_paths={REVISION: {"src/aee/execution.py"}},
        test_ids={TEST_ID},
    )
    result = _check(tmp_path, _record_dict(), checkout, as_of=as_of)
    assert result.outcome is ExecutionOutcome.STALE
    assert result.record_outcomes[0].date_freshness == "fresh"


@pytest.mark.parametrize(
    ("ended_at", "as_of", "expected"),
    [
        ("2026-11-29T14:00:12Z", datetime(2026, 11, 30, tzinfo=UTC), "fresh"),
        ("2026-11-29T14:00:12Z", datetime(2028, 1, 15, tzinfo=UTC), "stale"),
        ("2026-11-29T14:00:12Z", datetime(2026, 11, 28, tzinfo=UTC), "unknown"),
    ],
)
def test_date_freshness_classes(
    tmp_path: Path, ended_at: str, as_of: datetime, expected: str
) -> None:
    result = _check(tmp_path, _record_dict(ended_at=ended_at), _same_checkout(), as_of=as_of)
    assert result.record_outcomes[0].date_freshness == expected
