"""Spec 009 Phase 1 — execution records (R1) and ingestion (R2).

Acceptance coverage, per specs/009-execution-evidence/plan.md Phase 1:
malformed records with each missing field named; a record whose
command is destructive (never run); an escaping artifact path; a hash
mismatch; a replayed record. Plus the R1 mechanics those rest on:
strict loading (unknown field / schema version), content-hash
sealing, and supersede-by-pointer.
"""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path
from typing import Any

import pytest

from aee.execution import (
    CONTENT_HASH_MISMATCH,
    MALFORMED_RECORD,
    PATH_SAFETY,
    SEAL_MISMATCH,
    DuplicateRecordError,
    ExecutionRecord,
    ExecutionRecordBook,
    ProducerClass,
    ingest_execution_record,
)
from aee.model import BundleValidationError

LOG_BYTES = b"collected 3 items\n3 passed\n"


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
        "code_revision": "f4bc0e2",
        "dirty_tree": "clean",
        "requirement_ids": ["R1", "R2"],
        "test_ids": ["tests/test_execution.py::test_a"],
        "test_inventory": ["tests/test_execution.py::test_a"],
        "artifacts": [
            {"ref": "artifacts/run.log", "sha256": hashlib.sha256(LOG_BYTES).hexdigest()}
        ],
        "producer": {"class": "locally_observed", "name": "coordinator shell"},
    }
    record.update(overrides)
    return record


def _project(tmp_path: Path) -> Path:
    (tmp_path / "artifacts").mkdir()
    (tmp_path / "artifacts" / "run.log").write_bytes(LOG_BYTES)
    return tmp_path


# --- R1: the record loads, round-trips, and seals ----------------------


def test_valid_record_loads_and_round_trips() -> None:
    record = ExecutionRecord.from_dict(_record_dict())
    assert record.command == "pytest"
    assert record.args == ("-q", "tests/test_execution.py")
    assert record.dirty_clean is True
    assert record.producer.producer_class is ProducerClass.LOCALLY_OBSERVED
    assert ExecutionRecord.from_dict(record.to_dict()) == record


def test_seal_recomputes_and_tampering_is_detectable() -> None:
    record = ExecutionRecord.from_dict(_record_dict())
    sealed = record.sealed_dict()
    loaded = ExecutionRecord.from_dict(sealed)
    assert loaded.verify_seal() is True
    tampered = dict(sealed)
    tampered["exit_status"] = 1  # the seal no longer covers the content
    altered = ExecutionRecord.from_dict(tampered)
    assert altered.verify_seal() is False


def test_unsealed_record_reports_no_seal_verdict() -> None:
    record = ExecutionRecord.from_dict(_record_dict())
    assert record.verify_seal() is None


def test_failed_collection_is_a_record() -> None:
    record = ExecutionRecord.from_dict(
        _record_dict(
            exit_status=2,
            test_inventory={"collection_failed": "ImportError: no module named 'nope'"},
        )
    )
    assert record.inventory_ids is None
    assert record.collection_error == "ImportError: no module named 'nope'"


def test_dirty_tree_paths_load_and_empty_list_is_malformed() -> None:
    record = ExecutionRecord.from_dict(_record_dict(dirty_tree=["src/aee/execution.py"]))
    assert record.dirty_clean is False
    assert record.dirty_paths == ("src/aee/execution.py",)
    with pytest.raises(BundleValidationError, match="dirty_tree"):
        ExecutionRecord.from_dict(_record_dict(dirty_tree=[]))


# --- R1.3 / FR-1: strict loading ---------------------------------------


@pytest.mark.parametrize("field_name", list(ExecutionRecord._REQUIRED))
def test_each_missing_required_field_is_named(field_name: str) -> None:
    document = _record_dict()
    del document[field_name]
    with pytest.raises(BundleValidationError) as excinfo:
        ExecutionRecord.from_dict(document)
    assert field_name in str(excinfo.value)


def test_all_missing_fields_are_named_together() -> None:
    with pytest.raises(BundleValidationError) as excinfo:
        ExecutionRecord.from_dict({"schema_version": "1.0"})
    message = str(excinfo.value)
    for field_name in ("record_id", "command", "exit_status", "producer"):
        assert field_name in message


def test_unknown_field_is_a_loud_error() -> None:
    with pytest.raises(BundleValidationError, match="unknown field 'surprise'"):
        ExecutionRecord.from_dict(_record_dict(surprise=True))


def test_unknown_schema_version_is_a_loud_error() -> None:
    with pytest.raises(BundleValidationError, match="unknown schema_version"):
        ExecutionRecord.from_dict(_record_dict(schema_version="9.9"))


def test_unknown_producer_field_and_class_are_loud_errors() -> None:
    with pytest.raises(BundleValidationError, match="unknown field"):
        ExecutionRecord.from_dict(
            _record_dict(producer={"class": "locally_observed", "shell": "bash"})
        )
    with pytest.raises(BundleValidationError, match="trusted"):
        ExecutionRecord.from_dict(_record_dict(producer={"class": "root"}))


def test_record_cannot_supersede_itself() -> None:
    with pytest.raises(BundleValidationError, match="supersedes"):
        ExecutionRecord.from_dict(_record_dict(supersedes="run-2026-11-29-001"))


# --- R1.2: append-only book, supersede-by-pointer, replay --------------


def test_supersede_by_pointer_leaves_the_original_untouched() -> None:
    book = ExecutionRecordBook()
    original = ExecutionRecord.from_dict(_record_dict())
    book.add(original)
    successor = ExecutionRecord.from_dict(
        _record_dict(record_id="run-2026-11-29-002", supersedes=original.record_id)
    )
    book.add(successor)
    assert len(book) == 2
    assert book.get(original.record_id) is original
    assert book.superseded_by(original.record_id) is successor
    # The superseded record's own bytes are unchanged: no supersedes
    # pointer was written into it, and its seal still recomputes.
    assert original.supersedes is None
    assert original.compute_seal() in book


def test_supersede_of_unknown_record_is_refused() -> None:
    book = ExecutionRecordBook()
    orphan = ExecutionRecord.from_dict(_record_dict(record_id="run-x", supersedes="run-never-seen"))
    with pytest.raises(BundleValidationError, match="supersedes"):
        book.add(orphan)


def test_replayed_record_is_refused_and_counted_once() -> None:
    book = ExecutionRecordBook()
    record = ExecutionRecord.from_dict(_record_dict())
    seal = book.add(record)
    replay = ExecutionRecord.from_dict(record.sealed_dict())
    with pytest.raises(DuplicateRecordError, match="replay"):
        book.add(replay)
    assert len(book) == 1
    assert book.records() == [record]
    assert seal in book


def test_rewrite_under_the_same_id_is_refused() -> None:
    book = ExecutionRecordBook()
    book.add(ExecutionRecord.from_dict(_record_dict()))
    rewritten = ExecutionRecord.from_dict(_record_dict(exit_status=1))
    with pytest.raises(DuplicateRecordError, match="append-only"):
        book.add(rewritten)
    assert len(book) == 1


# --- R2: ingestion never executes, never fetches ------------------------


def test_destructive_command_is_never_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _project(tmp_path)
    sentinel = root / "sentinel.txt"
    sentinel.write_text("must survive ingestion", encoding="utf-8")

    def _forbidden(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("ingestion attempted to execute a command")

    monkeypatch.setattr(subprocess, "run", _forbidden)
    monkeypatch.setattr(subprocess, "Popen", _forbidden)

    document = _record_dict(
        command="rm",
        args=["-rf", str(root)],
        artifacts=[{"ref": "artifacts/run.log", "sha256": hashlib.sha256(LOG_BYTES).hexdigest()}],
    )
    result = ingest_execution_record(document, root)
    assert result.ok  # the record itself is well-formed and its artifact verifies
    assert sentinel.read_text(encoding="utf-8") == "must survive ingestion"
    assert root.is_dir()


def test_ingestion_creates_nothing_the_command_names(tmp_path: Path) -> None:
    root = _project(tmp_path)
    marker = root / "pwned.txt"
    document = _record_dict(command="touch", args=[str(marker)], artifacts=[])
    result = ingest_execution_record(document, root)
    assert result.record is not None
    assert not marker.exists()


def test_escaping_artifact_path_is_refused(tmp_path: Path) -> None:
    root = _project(tmp_path)
    outside = tmp_path.parent / "outside.log"
    outside.write_bytes(b"secret")
    document = _record_dict(
        artifacts=[
            {
                "ref": "../outside.log",
                "sha256": hashlib.sha256(b"secret").hexdigest(),
            }
        ]
    )
    result = ingest_execution_record(document, root)
    assert not result.ok
    assert [finding.category for finding in result.findings] == [PATH_SAFETY]
    assert result.artifacts[0].status == "failed"
    assert result.artifacts[0].resolved_path is None


def test_hash_mismatch_is_a_finding_not_a_warning(tmp_path: Path) -> None:
    root = _project(tmp_path)
    document = _record_dict(artifacts=[{"ref": "artifacts/run.log", "sha256": "0" * 64}])
    result = ingest_execution_record(document, root)
    assert not result.ok
    assert [finding.category for finding in result.findings] == [CONTENT_HASH_MISMATCH]
    assert result.artifacts[0].status == "failed"


def test_url_artifact_is_unresolvable_offline_never_fetched(tmp_path: Path) -> None:
    root = _project(tmp_path)
    document = _record_dict(
        artifacts=[{"ref": "https://example.invalid/run.log", "sha256": "a" * 64}]
    )
    result = ingest_execution_record(document, root)
    assert result.artifacts[0].status == "unresolvable_offline"
    assert result.findings == []
    assert result.ok


def test_verified_artifact_and_seal_ingest_cleanly(tmp_path: Path) -> None:
    root = _project(tmp_path)
    sealed = ExecutionRecord.from_dict(_record_dict()).sealed_dict()
    result = ingest_execution_record(sealed, root)
    assert result.ok
    assert result.seal_verified is True
    assert result.artifacts[0].status == "verified"
    assert result.artifacts[0].resolved_path == "artifacts/run.log"
    assert result.to_dict()["record_id"] == "run-2026-11-29-001"


def test_tampered_seal_is_a_finding_on_ingest(tmp_path: Path) -> None:
    root = _project(tmp_path)
    sealed = ExecutionRecord.from_dict(_record_dict()).sealed_dict()
    sealed["args"] = ["-q", "tests/test_something_else.py"]
    result = ingest_execution_record(sealed, root)
    assert not result.ok
    assert result.seal_verified is False
    assert [finding.category for finding in result.findings] == [SEAL_MISMATCH]


def test_malformed_record_is_reported_not_raised(tmp_path: Path) -> None:
    root = _project(tmp_path)
    document = _record_dict()
    del document["exit_status"]
    result = ingest_execution_record(document, root)
    assert result.record is None
    assert result.load_error is not None and "exit_status" in result.load_error
    assert [finding.category for finding in result.findings] == [MALFORMED_RECORD]


def test_missing_artifact_file_is_a_finding(tmp_path: Path) -> None:
    root = _project(tmp_path)
    document = _record_dict(artifacts=[{"ref": "artifacts/absent.log", "sha256": "b" * 64}])
    result = ingest_execution_record(document, root)
    assert not result.ok
    assert result.artifacts[0].status == "failed"
    assert [finding.category for finding in result.findings] == ["missing_ref"]
