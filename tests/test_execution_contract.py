"""Spec 009 Phase 4 (engine half) — the R6 contract envelope.

Acceptance coverage, per specs/009-execution-evidence/spec.md R6 and
plan.md Phase 4:

- The engine publishes a versioned contract envelope with its own
  schema version, independent of the methodology version: the
  envelope names contract ``aee.execution-evidence`` version ``1.0``,
  carries no methodology version and no score, and building one does
  not move the methodology version (``2.1``) or any historical score
  (R7.1).
- Per requirement the envelope carries exactly the R6.1 surface: the
  R4 outcome, the record references *and hashes* behind it (each
  record's content hash is its seal, recomputed from its content),
  the producer class (claimed and effective, so the OD-009-1 cap is
  visible rather than hidden), and the applicability facts.
- Loading is strict (FR-1): an unknown field, an unknown contract
  name, a malformed entry, or an unsupported contract version is a
  loud error naming the problem — and the unsupported version is
  named, because on the evaluator side that refusal is the explicit
  error outcome R6.2 requires.
- A released v1.0 envelope (frozen below, byte for byte as the
  builder first emitted it) still loads unchanged, and a fresh build
  of the same flow reproduces it exactly.
- The CLI publishes the envelope: `aee execution check
  --contract-output` writes an envelope the strict loader accepts,
  and the check report and exit code are unchanged by its presence.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

import aee
from aee.cli import main
from aee.engine import Assessment
from aee.execution import ingest_execution_record
from aee.execution_check import CheckoutState, ExecutionOutcome, check_requirement
from aee.execution_contract import (
    EXECUTION_CONTRACT_NAME,
    EXECUTION_CONTRACT_VERSION,
    ExecutionContractError,
    build_contract_envelope,
    load_contract_envelope,
)

LOG_BYTES = b"collected 3 items\n3 passed\n"
TEST_ID = "tests/test_execution.py::test_a"
REVISION = "f4bc0e2"
SCOPE = ["src/aee/", "tests/"]


def _record_dict(requirement_id: str, record_id: str, **overrides: Any) -> dict[str, Any]:
    record: dict[str, Any] = {
        "schema_version": "1.0",
        "record_id": record_id,
        "command": "pytest",
        "args": ["-q", "tests/test_execution.py"],
        "exit_status": 0,
        "started_at": "2026-11-29T14:00:00Z",
        "ended_at": "2026-11-29T14:00:12Z",
        "duration_seconds": 12.0,
        "repository": "electrohire/applied-epistemic-engineering",
        "code_revision": REVISION,
        "dirty_tree": "clean",
        "requirement_ids": [requirement_id],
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
    (tmp_path / "artifacts").mkdir(exist_ok=True)
    (tmp_path / "artifacts" / "run.log").write_bytes(LOG_BYTES)
    return tmp_path


def _same_checkout() -> CheckoutState:
    return CheckoutState(revision=REVISION, test_ids={TEST_ID})


def _complete_envelope(tmp_path: Path) -> dict[str, Any]:
    """The two-requirement verified-passing flow, built for real."""
    root = _project(tmp_path)
    results = []
    records = []
    for requirement_id, record_id in (("R1", "run-complete-r1"), ("R2", "run-complete-r2")):
        ingested = ingest_execution_record(_record_dict(requirement_id, record_id), root)
        assert ingested.record is not None
        records.append(ingested.record)
        results.append(check_requirement(requirement_id, [ingested], _same_checkout()))
    return build_contract_envelope(results, records)


# --- Identity and version independence ---------------------------------


def test_envelope_identity_and_version_independence(tmp_path: Path) -> None:
    envelope = _complete_envelope(tmp_path)
    assert envelope["contract"] == EXECUTION_CONTRACT_NAME == "aee.execution-evidence"
    assert envelope["contract_version"] == EXECUTION_CONTRACT_VERSION == "1.0"
    # R6.1/R7.1: the contract version is its own. The envelope is not
    # an assessment: no methodology version, no score, and building
    # one leaves the methodology version where it stands.
    assert "methodology_version" not in envelope
    methodology_default = next(
        field.default
        for field in dataclasses.fields(Assessment)
        if field.name == "methodology_version"
    )
    assert methodology_default == "2.1"
    assert methodology_default != EXECUTION_CONTRACT_VERSION
    assert set(envelope) == {"contract", "contract_version", "requirements"}


def test_envelope_exports() -> None:
    assert aee.build_contract_envelope is build_contract_envelope
    assert aee.load_contract_envelope is load_contract_envelope
    assert aee.EXECUTION_CONTRACT_VERSION == "1.0"


# --- The R6.1 per-requirement surface ------------------------------------


def test_envelope_carries_outcome_records_hashes_producer_applicability(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path)
    ingested = ingest_execution_record(_record_dict("R1", "run-1"), root)
    assert ingested.record is not None
    result = check_requirement("R1", [ingested], _same_checkout())
    envelope = build_contract_envelope([result], [ingested.record])

    (requirement,) = envelope["requirements"]
    assert requirement["requirement_id"] == "R1"
    assert requirement["outcome"] == "verified_passing"
    (record_entry,) = requirement["records"]
    assert record_entry["record_id"] == "run-1"
    # The hash behind the outcome is the record's seal, recomputed.
    assert record_entry["content_hash"] == ingested.record.compute_seal()
    assert record_entry["outcome"] == "verified_passing"
    assert record_entry["claimed_producer_class"] == "locally_observed"
    assert record_entry["effective_producer_class"] == "locally_observed"
    assert record_entry["applicability"] == {
        "status": "applies",
        "relevant_changes": [],
        "missing_test_ids": [],
        "understated_scope_paths": [],
    }
    assert record_entry["counted"] is True
    assert record_entry["superseded_by"] is None


def test_envelope_applicability_facts_for_a_stale_record(tmp_path: Path) -> None:
    root = _project(tmp_path)
    ingested = ingest_execution_record(_record_dict("R1", "run-1"), root)
    checkout = CheckoutState(
        revision="abc1234",
        changed_paths={REVISION: {"src/aee/execution.py"}},
        test_ids={TEST_ID},
    )
    result = check_requirement("R1", [ingested], checkout)
    assert result.outcome is ExecutionOutcome.STALE
    envelope = build_contract_envelope([result], [ingested.record])  # type: ignore[list-item]
    (record_entry,) = envelope["requirements"][0]["records"]
    assert record_entry["applicability"]["status"] == "stale"
    assert record_entry["applicability"]["relevant_changes"] == ["src/aee/execution.py"]


def test_envelope_requirements_sorted_and_missing_carried(tmp_path: Path) -> None:
    root = _project(tmp_path)
    ingested = ingest_execution_record(_record_dict("R2", "run-2"), root)
    results = [
        check_requirement("R2", [ingested], _same_checkout()),
        check_requirement("R1", [], _same_checkout()),
    ]
    envelope = build_contract_envelope(results, [ingested.record])  # type: ignore[list-item]
    assert [entry["requirement_id"] for entry in envelope["requirements"]] == ["R1", "R2"]
    missing = envelope["requirements"][0]
    assert missing["outcome"] == "missing"
    assert missing["records"] == []


def test_envelope_unparseable_record_reference_carries_no_hash(tmp_path: Path) -> None:
    root = _project(tmp_path)
    ingested = ingest_execution_record({"schema_version": "1.0"}, root)
    assert ingested.record is None
    result = check_requirement("R1", [ingested], _same_checkout())
    envelope = build_contract_envelope([result], [])
    (record_entry,) = envelope["requirements"][0]["records"]
    assert record_entry["record_id"] is None
    assert record_entry["content_hash"] is None
    assert record_entry["outcome"] == "unknown"
    assert record_entry["applicability"] is None


# --- Strict loading -------------------------------------------------------


def test_built_envelopes_round_trip_through_strict_load(tmp_path: Path) -> None:
    envelope = _complete_envelope(tmp_path)
    assert load_contract_envelope(envelope) == envelope
    assert load_contract_envelope(json.loads(json.dumps(envelope))) == envelope


def test_load_rejects_unknown_contract_version_by_name(tmp_path: Path) -> None:
    envelope = _complete_envelope(tmp_path)
    envelope["contract_version"] = "9.9"
    with pytest.raises(ExecutionContractError, match=r"unsupported contract version '9\.9'"):
        load_contract_envelope(envelope)


def test_load_rejects_unknown_contract_name(tmp_path: Path) -> None:
    envelope = _complete_envelope(tmp_path)
    envelope["contract"] = "someone.else"
    with pytest.raises(ExecutionContractError, match="unknown contract"):
        load_contract_envelope(envelope)


def test_load_rejects_unknown_fields(tmp_path: Path) -> None:
    envelope = _complete_envelope(tmp_path)
    envelope["methodology_version"] = "2.1"
    with pytest.raises(ExecutionContractError, match="unknown field"):
        load_contract_envelope(envelope)
    envelope = _complete_envelope(tmp_path)
    envelope["requirements"][0]["records"][0]["score"] = 0.9
    with pytest.raises(ExecutionContractError, match="unknown field"):
        load_contract_envelope(envelope)


def test_load_rejects_malformed_entries(tmp_path: Path) -> None:
    envelope = _complete_envelope(tmp_path)
    envelope["requirements"][0]["outcome"] = "mostly_passing"
    with pytest.raises(ExecutionContractError, match="not an R4 outcome"):
        load_contract_envelope(envelope)
    envelope = _complete_envelope(tmp_path)
    envelope["requirements"][0]["records"][0]["effective_producer_class"] = "ci_trusted"
    with pytest.raises(ExecutionContractError, match="not an R5 producer class"):
        load_contract_envelope(envelope)
    envelope = _complete_envelope(tmp_path)
    del envelope["requirements"][0]["records"]
    with pytest.raises(ExecutionContractError, match="missing field"):
        load_contract_envelope(envelope)


# --- Released envelopes keep working (R6 acceptance) ----------------------

#: A v1.0 envelope frozen byte for byte as the builder emitted it for
#: the two-requirement verified-passing flow. If a later change alters
#: the published shape, this fixture — not the builder — is the
#: contract's memory: it must keep loading, unchanged.
RELEASED_V1_ENVELOPE = {
    "contract": "aee.execution-evidence",
    "contract_version": "1.0",
    "requirements": [
        {
            "requirement_id": "R1",
            "outcome": "verified_passing",
            "records": [
                {
                    "record_id": "run-complete-r1",
                    "content_hash": (
                        "75e0e2eabf43e9c67cc65047bc64bf01dd59404298b2b36de90a8fc690175720"
                    ),
                    "outcome": "verified_passing",
                    "claimed_producer_class": "locally_observed",
                    "effective_producer_class": "locally_observed",
                    "applicability": {
                        "status": "applies",
                        "relevant_changes": [],
                        "missing_test_ids": [],
                        "understated_scope_paths": [],
                    },
                    "date_freshness": None,
                    "counted": True,
                    "superseded_by": None,
                }
            ],
        },
        {
            "requirement_id": "R2",
            "outcome": "verified_passing",
            "records": [
                {
                    "record_id": "run-complete-r2",
                    "content_hash": (
                        "350ddae2bd03bb86649d6f5a19cef4328aef372cb60bba58f1564254baf62950"
                    ),
                    "outcome": "verified_passing",
                    "claimed_producer_class": "locally_observed",
                    "effective_producer_class": "locally_observed",
                    "applicability": {
                        "status": "applies",
                        "relevant_changes": [],
                        "missing_test_ids": [],
                        "understated_scope_paths": [],
                    },
                    "date_freshness": None,
                    "counted": True,
                    "superseded_by": None,
                }
            ],
        },
    ],
}


def test_released_v1_envelope_loads_unchanged() -> None:
    assert load_contract_envelope(RELEASED_V1_ENVELOPE) == RELEASED_V1_ENVELOPE


def test_fresh_build_reproduces_the_released_envelope(tmp_path: Path) -> None:
    # The R2 leg of the released envelope was checked against a
    # checkout differing only outside the declared scope; rebuild
    # that exact flow and compare whole envelopes.
    root = _project(tmp_path)
    results = []
    records = []
    unrelated = CheckoutState(
        revision="abc1234",
        changed_paths={REVISION: {"docs/guide.md"}},
        test_ids={TEST_ID},
    )
    for requirement_id, record_id, checkout in (
        ("R1", "run-complete-r1", _same_checkout()),
        ("R2", "run-complete-r2", unrelated),
    ):
        ingested = ingest_execution_record(_record_dict(requirement_id, record_id), root)
        assert ingested.record is not None
        records.append(ingested.record)
        results.append(check_requirement(requirement_id, [ingested], checkout))
    assert build_contract_envelope(results, records) == RELEASED_V1_ENVELOPE


# --- The CLI publishes the envelope ---------------------------------------


def test_cli_check_contract_output(tmp_path: Path) -> None:
    root = _project(tmp_path)
    records_path = root / "records.json"
    records_path.write_text(json.dumps(_record_dict("R1", "run-1")) + "\n", encoding="utf-8")
    checkout_path = root / "checkout.json"
    checkout_path.write_text(
        json.dumps({"revision": REVISION, "tree_hash": None, "test_ids": [TEST_ID]}) + "\n",
        encoding="utf-8",
    )
    envelope_path = root / "envelope.json"
    exit_code = main(
        [
            "execution",
            "check",
            str(records_path),
            "--checkout",
            str(checkout_path),
            "--project-root",
            str(root),
            "--contract-output",
            str(envelope_path),
        ]
    )
    assert exit_code == 0
    envelope = json.loads(envelope_path.read_text(encoding="utf-8"))
    assert load_contract_envelope(envelope) == envelope
    assert envelope["requirements"][0]["outcome"] == "verified_passing"
    assert envelope["requirements"][0]["records"][0]["content_hash"]
