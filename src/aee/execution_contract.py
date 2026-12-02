"""The execution-evidence contract envelope (Spec 009 R6, Phase 4).

Phases 1-3 gave the engine the execution record (R1), non-executing
ingestion (R2), applicability and outcomes (R3/R4), and CLI surfaces
(R8). This module publishes the *shared* surface: the versioned
contract envelope the evaluator composes (R6.1). Per requirement the
envelope carries exactly what the spec names — the R4 outcome, the
record references and hashes behind it, the producer class, and the
applicability facts — and nothing else. Rich engine data (the
checker's prose reasons, the full record documents) stays in
engine-namespaced state; the contract is the minimal shared surface
evaluator issue #17 asks for.

The contract has its own version, independent of the methodology
version (R6.1, R7.1): ``EXECUTION_CONTRACT_VERSION`` is ``"1.0"``
while the methodology version is ``METHODOLOGY_VERSION``
(``aee._version.METHODOLOGY_VERSION``), and neither moves the
other. The envelope carries no methodology version and no score;
execution evidence enters scoring only as evidence under the
existing semantics, never as a new scoring term (R7.1).

Loading is strict, under the same discipline as the record model
(Spec 002 FR-1): an unknown field, an unknown contract name, or an
unknown contract version is a loud error, never a silent default.
That strictness is what makes "released envelopes keep working
unchanged" (R6 acceptance) a testable statement: a v1.0 envelope
loads under every later reader that still supports 1.0, and a reader
that does not support it says so by name instead of guessing.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from aee.execution import ExecutionRecord, ProducerClass
from aee.execution_check import (
    FRESHNESS_VALUES,
    Applicability,
    ExecutionOutcome,
    RequirementExecutionResult,
)

#: The contract's identity and its own schema version (R6.1),
#: independent of the methodology version and of the execution
#: *record* schema version: the record is what a run produces, the
#: contract is what the engine publishes about requirements.
EXECUTION_CONTRACT_NAME = "aee.execution-evidence"
EXECUTION_CONTRACT_VERSION = "1.0"
SUPPORTED_EXECUTION_CONTRACT_VERSIONS = frozenset({EXECUTION_CONTRACT_VERSION})

_TOP_FIELDS = frozenset({"contract", "contract_version", "requirements"})
_REQUIREMENT_FIELDS = frozenset({"requirement_id", "outcome", "records"})
_RECORD_FIELDS = frozenset(
    {
        "record_id",
        "content_hash",
        "outcome",
        "claimed_producer_class",
        "effective_producer_class",
        "applicability",
        "date_freshness",
        "counted",
        "superseded_by",
    }
)
_APPLICABILITY_FIELDS = frozenset(
    {"status", "relevant_changes", "missing_test_ids", "understated_scope_paths"}
)
_OUTCOME_VALUES = frozenset(outcome.value for outcome in ExecutionOutcome)
_PRODUCER_VALUES = frozenset(producer.value for producer in ProducerClass)
_APPLICABILITY_VALUES = frozenset(status.value for status in Applicability)
_FRESHNESS_VALUES = FRESHNESS_VALUES  # the shared FR-8.6 vocabulary (execution_check)


class ExecutionContractError(ValueError):
    """A contract envelope is malformed, names an unknown contract,
    or carries an unsupported contract version. Loud by design
    (FR-1): the caller learns exactly what was refused."""


def build_contract_envelope(
    results: Iterable[RequirementExecutionResult],
    records: Iterable[ExecutionRecord] = (),
) -> dict[str, Any]:
    """Build the R6 contract envelope from per-requirement check
    results.

    ``records`` are the ingested execution records behind the
    results; each envelope record reference carries the record's
    content hash — its seal, recomputed from its content
    (:meth:`ExecutionRecord.compute_seal`) — so a consumer can pin
    exactly which record bytes an outcome rests on. A presented
    record id with no matching record in ``records`` carries
    ``content_hash: None``: the reference is still named, and the
    absent hash is visible rather than invented.

    Requirements are emitted in sorted requirement-id order and each
    requirement's records in the checker's presented order, so the
    envelope is deterministic for deterministic inputs.
    """
    seals = {record.record_id: record.compute_seal() for record in records}
    requirements: list[dict[str, Any]] = []
    for result in sorted(results, key=lambda item: item.requirement_id):
        record_entries: list[dict[str, Any]] = []
        for record_outcome in result.record_outcomes:
            applicability = record_outcome.applicability
            record_entries.append(
                {
                    "record_id": record_outcome.record_id,
                    "content_hash": (
                        seals.get(record_outcome.record_id)
                        if record_outcome.record_id is not None
                        else None
                    ),
                    "outcome": record_outcome.outcome.value,
                    "claimed_producer_class": record_outcome.claimed_producer_class,
                    "effective_producer_class": record_outcome.effective_producer_class,
                    "applicability": (
                        {
                            "status": applicability.status.value,
                            "relevant_changes": list(applicability.relevant_changes),
                            "missing_test_ids": list(applicability.missing_test_ids),
                            "understated_scope_paths": list(applicability.understated_scope_paths),
                        }
                        if applicability is not None
                        else None
                    ),
                    "date_freshness": record_outcome.date_freshness,
                    "counted": record_outcome.counted,
                    "superseded_by": record_outcome.superseded_by,
                }
            )
        requirements.append(
            {
                "requirement_id": result.requirement_id,
                "outcome": result.outcome.value,
                "records": record_entries,
            }
        )
    return {
        "contract": EXECUTION_CONTRACT_NAME,
        "contract_version": EXECUTION_CONTRACT_VERSION,
        "requirements": requirements,
    }


def _fail(message: str) -> ExecutionContractError:
    return ExecutionContractError(f"execution contract envelope: {message}")


def _check_fields(document: Mapping[str, Any], expected: frozenset[str], where: str) -> None:
    keys = set(document)
    unknown = keys - expected
    if unknown:
        raise _fail(f"{where} carries unknown field(s): {', '.join(sorted(unknown))}")
    missing = expected - keys
    if missing:
        raise _fail(f"{where} is missing field(s): {', '.join(sorted(missing))}")


def _check_string_list(value: Any, where: str) -> None:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise _fail(f"{where} must be a list of strings")


def load_contract_envelope(document: Any) -> dict[str, Any]:
    """Strictly validate a contract envelope document (FR-1 rules)
    and return it unchanged.

    An unknown contract version raises with the version named: a
    consumer that cannot read the envelope must say so explicitly —
    on the evaluator side that refusal is itself the explicit error
    outcome R6.2 requires, never a pass and never a guess.
    """
    if not isinstance(document, Mapping):
        raise _fail(f"the envelope must be a JSON object, got {type(document).__name__}")
    _check_fields(document, _TOP_FIELDS, "the envelope")
    if document["contract"] != EXECUTION_CONTRACT_NAME:
        raise _fail(
            f"unknown contract {document['contract']!r}; "
            f"this reader serves {EXECUTION_CONTRACT_NAME!r}"
        )
    version = document["contract_version"]
    if version not in SUPPORTED_EXECUTION_CONTRACT_VERSIONS:
        raise _fail(
            f"unsupported contract version {version!r}; supported: "
            + ", ".join(sorted(SUPPORTED_EXECUTION_CONTRACT_VERSIONS))
        )
    requirements = document["requirements"]
    if not isinstance(requirements, list):
        raise _fail("'requirements' must be a list")
    for index, requirement in enumerate(requirements):
        where = f"requirements[{index}]"
        if not isinstance(requirement, Mapping):
            raise _fail(f"{where} must be a JSON object")
        _check_fields(requirement, _REQUIREMENT_FIELDS, where)
        if not isinstance(requirement["requirement_id"], str) or not requirement["requirement_id"]:
            raise _fail(f"{where}.requirement_id must be a non-empty string")
        if requirement["outcome"] not in _OUTCOME_VALUES:
            raise _fail(f"{where}.outcome {requirement['outcome']!r} is not an R4 outcome")
        records = requirement["records"]
        if not isinstance(records, list):
            raise _fail(f"{where}.records must be a list")
        for record_index, record in enumerate(records):
            record_where = f"{where}.records[{record_index}]"
            if not isinstance(record, Mapping):
                raise _fail(f"{record_where} must be a JSON object")
            _check_fields(record, _RECORD_FIELDS, record_where)
            if record["record_id"] is not None and not isinstance(record["record_id"], str):
                raise _fail(f"{record_where}.record_id must be a string or null")
            if record["content_hash"] is not None and not isinstance(record["content_hash"], str):
                raise _fail(f"{record_where}.content_hash must be a string or null")
            if record["outcome"] not in _OUTCOME_VALUES:
                raise _fail(f"{record_where}.outcome {record['outcome']!r} is not an R4 outcome")
            for class_field in ("claimed_producer_class", "effective_producer_class"):
                if record[class_field] is not None and record[class_field] not in _PRODUCER_VALUES:
                    raise _fail(
                        f"{record_where}.{class_field} {record[class_field]!r} "
                        "is not an R5 producer class"
                    )
            applicability = record["applicability"]
            if applicability is not None:
                if not isinstance(applicability, Mapping):
                    raise _fail(f"{record_where}.applicability must be an object or null")
                _check_fields(applicability, _APPLICABILITY_FIELDS, f"{record_where}.applicability")
                if applicability["status"] not in _APPLICABILITY_VALUES:
                    raise _fail(
                        f"{record_where}.applicability.status "
                        f"{applicability['status']!r} is not an R3 applicability status"
                    )
                for list_field in (
                    "relevant_changes",
                    "missing_test_ids",
                    "understated_scope_paths",
                ):
                    _check_string_list(
                        applicability[list_field],
                        f"{record_where}.applicability.{list_field}",
                    )
            if (
                record["date_freshness"] is not None
                and record["date_freshness"] not in _FRESHNESS_VALUES
            ):
                raise _fail(
                    f"{record_where}.date_freshness {record['date_freshness']!r} "
                    "is not an FR-8.6 freshness class"
                )
            if not isinstance(record["counted"], bool):
                raise _fail(f"{record_where}.counted must be a boolean")
            if record["superseded_by"] is not None and not isinstance(record["superseded_by"], str):
                raise _fail(f"{record_where}.superseded_by must be a string or null")
    return document  # type: ignore[return-value]
