"""Spec 009 Phase 3 — the R8 CLI surfaces and their documentation.

Acceptance coverage, per specs/009-execution-evidence/plan.md Phase 3
and spec.md R8:

- `aee execution ingest`: validates and seals a record through the
  CLI, deterministically, with the house exit contract (0 clean, 2 on
  a malformed, tampered, or finding-carrying record). A destructive
  command named by a record is never run.
- `aee execution check`: R3/R4 outcomes for a scope of requirements,
  deterministically — verified_passing exits 0, the evidence-needed
  outcomes (incomplete, stale, unknown, missing) exit 1, and the
  blocking outcomes (failed, collection_error, untrusted) exit 2.
  No outcome defaults to verified_passing: no checkout means unknown
  applicability, an uncovered requirement is missing, and an
  agent-asserted pass caps at unknown.
- Docs consistency (R8.2's acceptance): the packaged standalone
  skill documents the same two operations in the same words as the
  CLI help — the canonical texts are the EXECUTION_*_HELP constants
  the parser is built from, and both they and the skill must name
  every outcome in the R4 vocabulary.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

import aee
from aee.cli import EXECUTION_CHECK_HELP, EXECUTION_INGEST_HELP, build_parser, main
from aee.execution import ExecutionRecord
from aee.execution_check import ExecutionOutcome

LOG_BYTES = b"collected 3 items\n3 passed\n"
REVISION = "f4bc0e2"
TEST_ID = "tests/test_execution.py::test_a"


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
    }
    record.update(overrides)
    return record


def _project(tmp_path: Path) -> Path:
    (tmp_path / "artifacts").mkdir()
    (tmp_path / "artifacts" / "run.log").write_bytes(LOG_BYTES)
    return tmp_path


def _write_json(tmp_path: Path, name: str, value: Any) -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    return path


def _run_cli(capsys: pytest.CaptureFixture[str], argv: list[str]) -> tuple[int, Any]:
    code = main(argv)
    captured = capsys.readouterr()
    return code, json.loads(captured.out)


def _checkout(**overrides: Any) -> dict[str, Any]:
    checkout: dict[str, Any] = {"revision": REVISION, "test_ids": [TEST_ID]}
    checkout.update(overrides)
    return checkout


# --- aee execution ingest ---------------------------------------------------


def test_ingest_clean_record_exit_0_and_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(tmp_path)
    record_path = _write_json(tmp_path, "record.json", _record_dict())
    code, report = _run_cli(
        capsys, ["execution", "ingest", str(record_path), "--project-root", str(tmp_path)]
    )
    assert code == 0
    assert report["ok"] is True
    assert report["record_id"] == "run-2026-11-29-001"
    assert report["seal"] == ExecutionRecord.from_dict(_record_dict()).compute_seal()
    assert report["findings"] == []
    assert report["artifacts"][0]["status"] == "verified"


def test_ingest_sealed_output_round_trips(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(tmp_path)
    record_path = _write_json(tmp_path, "record.json", _record_dict())
    sealed_path = tmp_path / "sealed.json"
    code, _ = _run_cli(
        capsys,
        [
            "execution",
            "ingest",
            str(record_path),
            "--project-root",
            str(tmp_path),
            "--sealed-output",
            str(sealed_path),
        ],
    )
    assert code == 0
    sealed = json.loads(sealed_path.read_text(encoding="utf-8"))
    assert ExecutionRecord.from_dict(sealed).verify_seal() is True
    code, report = _run_cli(
        capsys, ["execution", "ingest", str(sealed_path), "--project-root", str(tmp_path)]
    )
    assert code == 0
    assert report["seal_verified"] is True


def test_ingest_malformed_record_exit_2_names_the_field(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(tmp_path)
    record = _record_dict()
    del record["command"]
    record_path = _write_json(tmp_path, "record.json", record)
    code, report = _run_cli(
        capsys, ["execution", "ingest", str(record_path), "--project-root", str(tmp_path)]
    )
    assert code == 2
    assert report["ok"] is False
    assert "missing required field(s): command" in report["load_error"]
    assert report["findings"][0]["category"] == "malformed_record"


def test_ingest_tampered_seal_exit_2_and_sealing_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(tmp_path)
    sealed = ExecutionRecord.from_dict(_record_dict()).sealed_dict()
    sealed["exit_status"] = 1  # the seal no longer covers the content
    record_path = _write_json(tmp_path, "record.json", sealed)
    sealed_out = tmp_path / "laundered.json"
    code, report = _run_cli(
        capsys,
        [
            "execution",
            "ingest",
            str(record_path),
            "--project-root",
            str(tmp_path),
            "--sealed-output",
            str(sealed_out),
        ],
    )
    assert code == 2
    assert report["seal_verified"] is False
    assert any(f["category"] == "seal_mismatch" for f in report["findings"])
    assert not sealed_out.exists()  # sealing never launders a tampered record


def test_ingest_destructive_command_is_never_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _project(tmp_path)
    sentinel = tmp_path / "sentinel.txt"
    sentinel.write_text("do not delete", encoding="utf-8")

    def _forbidden(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("ingestion spawned a process")

    monkeypatch.setattr(subprocess, "run", _forbidden)
    monkeypatch.setattr(subprocess, "Popen", _forbidden)
    record = _record_dict(command="rm", args=["-rf", str(sentinel)])
    record_path = _write_json(tmp_path, "record.json", record)
    code, report = _run_cli(
        capsys, ["execution", "ingest", str(record_path), "--project-root", str(tmp_path)]
    )
    assert code == 0
    assert report["ok"] is True
    assert sentinel.read_text(encoding="utf-8") == "do not delete"


def test_ingest_output_is_deterministic(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _project(tmp_path)
    record_path = _write_json(tmp_path, "record.json", _record_dict())
    argv = ["execution", "ingest", str(record_path), "--project-root", str(tmp_path)]
    assert main(argv) == 0
    first = capsys.readouterr().out
    assert main(argv) == 0
    second = capsys.readouterr().out
    assert first == second


# --- aee execution check ------------------------------------------------------


def test_check_verified_passing_exit_0(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _project(tmp_path)
    record_path = _write_json(tmp_path, "records.json", _record_dict())
    checkout_path = _write_json(tmp_path, "checkout.json", _checkout())
    code, report = _run_cli(
        capsys,
        [
            "execution",
            "check",
            str(record_path),
            "--checkout",
            str(checkout_path),
            "--project-root",
            str(tmp_path),
        ],
    )
    assert code == 0
    assert report["outcomes"]["verified_passing"] == 1
    assert report["results"][0]["requirement_id"] == "R1"
    assert report["results"][0]["outcome"] == "verified_passing"


def test_check_failed_run_exit_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _project(tmp_path)
    record_path = _write_json(tmp_path, "records.json", _record_dict(exit_status=1))
    checkout_path = _write_json(tmp_path, "checkout.json", _checkout())
    code, report = _run_cli(
        capsys,
        [
            "execution",
            "check",
            str(record_path),
            "--checkout",
            str(checkout_path),
            "--project-root",
            str(tmp_path),
        ],
    )
    assert code == 2
    assert report["results"][0]["outcome"] == "failed"


def test_check_collection_error_exit_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _project(tmp_path)
    record = _record_dict(
        exit_status=2, test_inventory={"collection_failed": "ImportError: no module named 'nope'"}
    )
    record_path = _write_json(tmp_path, "records.json", record)
    checkout_path = _write_json(tmp_path, "checkout.json", _checkout())
    code, report = _run_cli(
        capsys,
        [
            "execution",
            "check",
            str(record_path),
            "--checkout",
            str(checkout_path),
            "--project-root",
            str(tmp_path),
        ],
    )
    assert code == 2
    assert report["results"][0]["outcome"] == "collection_error"


def test_check_uncovered_requirement_is_missing_exit_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(tmp_path)
    # A records file holding an empty list: absence of records is a
    # missing outcome in this surface, never a pass (R7.2).
    record_path = _write_json(tmp_path, "records.json", [])
    code, report = _run_cli(
        capsys,
        [
            "execution",
            "check",
            str(record_path),
            "--requirement",
            "R9",
            "--project-root",
            str(tmp_path),
        ],
    )
    assert code == 1
    assert report["results"][0]["outcome"] == "missing"
    assert report["outcomes"]["missing"] == 1


def test_check_agent_asserted_pass_caps_at_unknown_exit_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(tmp_path)
    record = _record_dict(producer={"class": "agent_asserted"})
    record_path = _write_json(tmp_path, "records.json", record)
    checkout_path = _write_json(tmp_path, "checkout.json", _checkout())
    code, report = _run_cli(
        capsys,
        [
            "execution",
            "check",
            str(record_path),
            "--checkout",
            str(checkout_path),
            "--project-root",
            str(tmp_path),
        ],
    )
    assert code == 1
    assert report["results"][0]["outcome"] == "unknown"


def test_check_without_checkout_is_unknown_exit_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(tmp_path)
    record_path = _write_json(tmp_path, "records.json", _record_dict())
    code, report = _run_cli(
        capsys, ["execution", "check", str(record_path), "--project-root", str(tmp_path)]
    )
    assert code == 1
    result = report["results"][0]
    assert result["outcome"] == "unknown"
    assert result["record_outcomes"][0]["applicability"]["status"] == "unknown"


def test_check_stale_on_relevant_change_exit_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(tmp_path)
    record = _record_dict(relevance_scope=["src/aee"])
    record_path = _write_json(tmp_path, "records.json", record)
    checkout = _checkout(
        revision="deadbeef",
        changed_paths={REVISION: ["src/aee/execution.py", "docs/notes.md"]},
    )
    checkout_path = _write_json(tmp_path, "checkout.json", checkout)
    code, report = _run_cli(
        capsys,
        [
            "execution",
            "check",
            str(record_path),
            "--checkout",
            str(checkout_path),
            "--project-root",
            str(tmp_path),
        ],
    )
    assert code == 1
    result = report["results"][0]
    assert result["outcome"] == "stale"
    assert result["record_outcomes"][0]["applicability"]["relevant_changes"] == [
        "src/aee/execution.py"
    ]


def test_check_list_file_and_multiple_requirements(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(tmp_path)
    records = [
        _record_dict(record_id="run-a", requirement_ids=["R1", "R2"]),
        _record_dict(record_id="run-b", requirement_ids=["R2"], exit_status=1),
    ]
    record_path = _write_json(tmp_path, "records.json", records)
    checkout_path = _write_json(tmp_path, "checkout.json", _checkout())
    code, report = _run_cli(
        capsys,
        [
            "execution",
            "check",
            str(record_path),
            "--checkout",
            str(checkout_path),
            "--project-root",
            str(tmp_path),
        ],
    )
    # R2's strongest applicable record passes (run-a); run-b's failure
    # does not downgrade it, and the stale/failing records stay visible.
    assert code == 0
    by_id = {r["requirement_id"]: r["outcome"] for r in report["results"]}
    assert by_id == {"R1": "verified_passing", "R2": "verified_passing"}


def test_check_no_requirements_in_scope_is_an_input_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(tmp_path)
    record_path = _write_json(tmp_path, "records.json", [])
    code = main(["execution", "check", str(record_path), "--project-root", str(tmp_path)])
    captured = capsys.readouterr()
    assert code == 2
    assert "no requirements in scope" in captured.err


def test_check_unknown_checkout_field_is_an_input_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(tmp_path)
    record_path = _write_json(tmp_path, "records.json", _record_dict())
    checkout_path = _write_json(tmp_path, "checkout.json", {"revision": REVISION, "bogus": 1})
    code = main(
        [
            "execution",
            "check",
            str(record_path),
            "--checkout",
            str(checkout_path),
            "--project-root",
            str(tmp_path),
        ]
    )
    captured = capsys.readouterr()
    assert code == 2
    assert "unknown field(s): bogus" in captured.err


def test_check_output_is_deterministic(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _project(tmp_path)
    record_path = _write_json(tmp_path, "records.json", _record_dict())
    checkout_path = _write_json(tmp_path, "checkout.json", _checkout())
    argv = [
        "execution",
        "check",
        str(record_path),
        "--checkout",
        str(checkout_path),
        "--project-root",
        str(tmp_path),
        "--as-of",
        "2026-11-29T15:00:00Z",
    ]
    assert main(argv) == 0
    first = capsys.readouterr().out
    assert main(argv) == 0
    second = capsys.readouterr().out
    assert first == second


# --- Docs consistency: the skill and the CLI help, in the same words ---------


def _skill_text() -> str:
    path = Path(aee.__file__).parent / "skills" / "applied-epistemic-engineering" / "SKILL.md"
    return path.read_text(encoding="utf-8")


def _subparser(parser: argparse.ArgumentParser, *names: str) -> argparse.ArgumentParser:
    current = parser
    for name in names:
        action = next(a for a in current._actions if isinstance(a, argparse._SubParsersAction))
        current = action.choices[name]
    return current


def test_skill_documents_ingest_in_the_same_words() -> None:
    assert EXECUTION_INGEST_HELP in _skill_text()


def test_skill_documents_check_in_the_same_words() -> None:
    assert EXECUTION_CHECK_HELP in _skill_text()


def test_cli_help_is_built_from_the_canonical_words() -> None:
    parser = build_parser()
    assert _subparser(parser, "execution", "ingest").description == EXECUTION_INGEST_HELP
    assert _subparser(parser, "execution", "check").description == EXECUTION_CHECK_HELP


def test_skill_and_help_name_every_outcome() -> None:
    skill = _skill_text()
    for outcome in ExecutionOutcome:
        assert outcome.value in EXECUTION_CHECK_HELP
        assert outcome.value in skill


def test_skill_names_both_commands() -> None:
    skill = _skill_text()
    assert "aee execution ingest" in skill
    assert "aee execution check" in skill
