"""Execution records: capture without execution (Spec 009 R1, R2).

Until Spec 009, nothing in the engine represented an *execution*: a
command that ran, on a particular code revision, producing a
particular result. This module is Phase 1 of that spec — the record
itself and its ingestion:

- R1: a versioned execution record (schema v1) carrying the command
  and arguments, the exit status, timing, the repository identity and
  code revision, the dirty-tree scope, the requirement and test IDs
  claimed, the collected test inventory (or an explicit collection
  failure), artifact hashes, and the producer block. Loading is
  strict under the Spec 002 FR-1 rules: an unknown field or an
  unknown ``schema_version`` is a loud error, and every missing
  required field is named. Records are sealed by their content hash;
  a later record supersedes an earlier one only by pointing at it,
  never by editing it.
- R2: ingestion NEVER executes anything and never fetches a URL.
  Reading, validating, or checking a record does not run the command
  it names — this module imports no process-spawning machinery at
  all. Artifact references are confined to the project root under the
  evidence-check path-safety rules (reused from
  :mod:`aee.evidence_check`), their hashes are recomputed on ingest,
  and URL refs are reported ``unresolvable_offline``.

Applicability (R3), outcomes (R4), and producer-trust adjudication
(R5) live in :mod:`aee.execution_check` (Phase 2). This module
records the producer class as part of the sealed record and detects
tampering (a seal or artifact hash that does not recompute is a
finding here, an ``untrusted`` outcome there); it does not decide
what a record proves.

Two design points the spec leaves implicit, resolved here:

- A record carries a ``record_id``: supersede-by-pointer (R1.2) needs
  a stable target to point at, and replay detection needs an identity
  distinct from the seal (the same bytes re-presented are the same
  record; the same id with different bytes is a rewrite attempt).
- A replayed record — the same sealed bytes ingested twice — is
  handled by :class:`ExecutionRecordBook`, the append-only collection:
  the second presentation is refused as a duplicate, so one execution
  can never be counted twice. Re-presentation against a *different
  revision* is an applicability question (R3/R5), not an ingestion
  one, and belongs to Phase 2.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from aee.evidence_check import _check_content_hash, _is_url, _resolve_local
from aee.model import BundleValidationError, suggest_field_name


# Strict-loading helpers, mirroring the Spec 002 FR-1 error shapes in
# aee.model (same messages: a missing field is named, an unknown field
# is named with a did-you-mean hint, an invalid enum value lists the
# valid values). They are local because model's copies are internal
# to the claims bundle loader and typed for its enums.
def _check_unknown_fields(value: dict[str, Any], known: set[str], context: str) -> None:
    unknown = sorted(set(value) - known)
    if not unknown:
        return
    parts = []
    for name in unknown:
        suggestion = suggest_field_name(name, known)
        hint = f" (did you mean '{suggestion}'?)" if suggestion else ""
        parts.append(f"unknown field '{name}'{hint}")
    raise BundleValidationError(
        f"{context}: " + "; ".join(parts) + f". Valid fields: {', '.join(sorted(known))}"
    )


def _str_field(
    value: dict[str, Any],
    field_name: str,
    *,
    context: str,
    required: bool = False,
    non_empty: bool = False,
) -> str:
    if field_name not in value:
        if required:
            raise BundleValidationError(f"{context}: field '{field_name}' is required but missing")
        return ""
    raw = value[field_name]
    if not isinstance(raw, str):
        raise BundleValidationError(
            f"{context}: field '{field_name}' must be a string, got {type(raw).__name__}"
        )
    if non_empty and not raw.strip():
        raise BundleValidationError(f"{context}: field '{field_name}' must not be empty")
    return raw


def _opt_str_field(value: dict[str, Any], field_name: str, *, context: str) -> str | None:
    raw = value.get(field_name)
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise BundleValidationError(
            f"{context}: field '{field_name}' must be a string or null, got {type(raw).__name__}"
        )
    return raw


def _str_list_field(value: dict[str, Any], field_name: str, *, context: str) -> list[str]:
    raw = value.get(field_name, [])
    if not isinstance(raw, list):
        raise BundleValidationError(
            f"{context}: field '{field_name}' must be a list of strings, got {type(raw).__name__}"
        )
    for item in raw:
        if not isinstance(item, str):
            raise BundleValidationError(
                f"{context}: field '{field_name}' must be a list of strings; "
                f"found {type(item).__name__} item {item!r}"
            )
    return list(raw)


def _producer_class_field(raw: Any, *, context: str) -> ProducerClass:
    if isinstance(raw, ProducerClass):
        return raw
    try:
        return ProducerClass(raw)
    except ValueError:
        valid = ", ".join(member.value for member in ProducerClass)
        raise BundleValidationError(
            f"{context}: field 'class' has invalid value {raw!r}; valid values: {valid}"
        ) from None


EXECUTION_RECORD_SCHEMA_VERSION = "1.0"

# Ingest finding categories. The artifact categories reuse the
# evidence-check vocabulary verbatim (same strings, same meaning).
MALFORMED_RECORD = "malformed_record"
SEAL_MISMATCH = "seal_mismatch"
PATH_SAFETY = "path_safety"
MISSING_REF = "missing_ref"
CONTENT_HASH_MISMATCH = "content_hash_mismatch"
CONTENT_HASH_UNSUPPORTED = "content_hash_unsupported"


class ProducerClass(StrEnum):
    """R5.1: who produced the record. Part of the sealed record.

    The class is a claim the record makes about itself; what (if
    anything) establishes ``trusted_ci`` is OD-009-1, settled in a
    later phase. A runner name, a URL, or an exit code never does.
    """

    TRUSTED_CI = "trusted_ci"
    LOCALLY_OBSERVED = "locally_observed"
    AGENT_ASSERTED = "agent_asserted"


def _canonical(value: Any) -> str:
    """Canonical JSON for sealing — the ledger's discipline
    (sorted keys, tight separators, no NaN), so a seal recomputes
    identically regardless of the presenting document's formatting."""
    raw = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return raw.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def _seal_of(content: dict[str, Any]) -> str:
    return hashlib.sha256(_canonical(content).encode("utf-8")).hexdigest()


def _parse_instant(raw: str, *, context: str, field_name: str) -> datetime:
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        raise BundleValidationError(
            f"{context}: field '{field_name}' does not parse as an ISO 8601 date/time: {raw!r}"
        ) from None


def _sha256_field(raw: Any, *, context: str, field_name: str) -> str:
    """Validate a declared sha256 digest (bare hex or ``sha256:hex``,
    the evidence-check forms) and return it normalized to bare hex."""
    if not isinstance(raw, str):
        raise BundleValidationError(
            f"{context}: field '{field_name}' must be a string sha256 digest, "
            f"got {type(raw).__name__}"
        )
    digest = raw.strip()
    if ":" in digest:
        algorithm, _, digest = digest.partition(":")
        if algorithm.strip().lower() != "sha256":
            raise BundleValidationError(
                f"{context}: field '{field_name}' uses unsupported algorithm "
                f"'{algorithm.strip()}'; only sha256 is supported"
            )
        digest = digest.strip()
    digest = digest.lower()
    if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
        raise BundleValidationError(
            f"{context}: field '{field_name}' is not a sha256 hex digest: {raw!r}"
        )
    return digest


@dataclass(frozen=True, slots=True)
class Producer:
    """The R5 producer block: a class, and optionally who claims it."""

    producer_class: ProducerClass
    name: str | None = None

    _FIELDS = frozenset({"class", "name"})

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"class": self.producer_class.value}
        if self.name is not None:
            out["name"] = self.name
        return out

    @classmethod
    def from_dict(cls, value: Any, *, context: str = "execution record producer") -> Producer:
        if not isinstance(value, dict):
            raise BundleValidationError(
                f"{context}: producer must be an object, got {type(value).__name__}"
            )
        _check_unknown_fields(value, set(cls._FIELDS), context)
        if "class" not in value:
            raise BundleValidationError(f"{context}: field 'class' is required but missing")
        return cls(
            producer_class=_producer_class_field(value["class"], context=context),
            name=_opt_str_field(value, "name", context=context),
        )


@dataclass(frozen=True, slots=True)
class ArtifactRef:
    """One file the record points at, with the hash it declares."""

    ref: str
    sha256: str

    _FIELDS = frozenset({"ref", "sha256"})

    def to_dict(self) -> dict[str, Any]:
        return {"ref": self.ref, "sha256": self.sha256}

    @classmethod
    def from_dict(cls, value: Any, *, context: str) -> ArtifactRef:
        if not isinstance(value, dict):
            raise BundleValidationError(
                f"{context}: artifact must be an object, got {type(value).__name__}"
            )
        _check_unknown_fields(value, set(cls._FIELDS), context)
        if "sha256" not in value:
            raise BundleValidationError(f"{context}: field 'sha256' is required but missing")
        return cls(
            ref=_str_field(value, "ref", context=context, required=True, non_empty=True),
            sha256=_sha256_field(value["sha256"], context=context, field_name="sha256"),
        )


@dataclass(frozen=True, slots=True)
class ExecutionRecord:
    """A sealed execution record (Spec 009 R1, schema v1).

    Frozen: a record is never edited after the fact. A correction is
    a new record whose ``supersedes`` points at this one's
    ``record_id`` (R1.2). Failed runs and failed collections are
    records too and are retained exactly like passing ones.
    """

    record_id: str
    command: str
    args: tuple[str, ...]
    exit_status: int
    started_at: str
    ended_at: str
    duration_seconds: float
    repository: str
    code_revision: str
    dirty_clean: bool
    dirty_paths: tuple[str, ...]
    requirement_ids: tuple[str, ...]
    test_ids: tuple[str, ...]
    inventory_ids: tuple[str, ...] | None
    collection_error: str | None
    artifacts: tuple[ArtifactRef, ...]
    producer: Producer
    relevance_scope: tuple[str, ...] | None = None
    supersedes: str | None = None
    seal: str | None = None
    schema_version: str = EXECUTION_RECORD_SCHEMA_VERSION

    _REQUIRED = (
        "schema_version",
        "record_id",
        "command",
        "args",
        "exit_status",
        "started_at",
        "ended_at",
        "duration_seconds",
        "repository",
        "code_revision",
        "dirty_tree",
        "requirement_ids",
        "test_ids",
        "test_inventory",
        "artifacts",
        "producer",
    )
    _FIELDS = frozenset(_REQUIRED) | {"relevance_scope", "supersedes", "seal"}

    # -- sealing -----------------------------------------------------

    def content_dict(self) -> dict[str, Any]:
        """The record's content: everything the seal covers (the seal
        itself is the one field it cannot cover)."""
        out: dict[str, Any] = {
            "schema_version": self.schema_version,
            "record_id": self.record_id,
            "command": self.command,
            "args": list(self.args),
            "exit_status": self.exit_status,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "duration_seconds": self.duration_seconds,
            "repository": self.repository,
            "code_revision": self.code_revision,
            "dirty_tree": "clean" if self.dirty_clean else list(self.dirty_paths),
            "requirement_ids": list(self.requirement_ids),
            "test_ids": list(self.test_ids),
            "test_inventory": (
                list(self.inventory_ids)
                if self.inventory_ids is not None
                else {"collection_failed": self.collection_error}
            ),
            "artifacts": [artifact.to_dict() for artifact in self.artifacts],
            "producer": self.producer.to_dict(),
        }
        if self.relevance_scope is not None:
            out["relevance_scope"] = list(self.relevance_scope)
        if self.supersedes is not None:
            out["supersedes"] = self.supersedes
        return out

    def compute_seal(self) -> str:
        """The content hash this record seals under (R1.2)."""
        return _seal_of(self.content_dict())

    def verify_seal(self) -> bool | None:
        """True when a carried seal recomputes; False when it does
        not (tampering, detectable per R5.3); None when the record
        carries no seal to check."""
        if self.seal is None:
            return None
        return self.seal == self.compute_seal()

    def sealed_dict(self) -> dict[str, Any]:
        """The record as a document, with its seal attached."""
        out = self.content_dict()
        out["seal"] = self.compute_seal()
        return out

    def to_dict(self) -> dict[str, Any]:
        out = self.content_dict()
        if self.seal is not None:
            out["seal"] = self.seal
        return out

    # -- strict loading (Spec 002 FR-1) ------------------------------

    @classmethod
    def from_dict(cls, value: Any, *, context: str = "execution record") -> ExecutionRecord:
        if not isinstance(value, dict):
            raise BundleValidationError(
                f"{context}: execution record must be an object, got {type(value).__name__}"
            )
        _check_unknown_fields(value, set(cls._FIELDS), context)
        # R1.1: a record missing a field is malformed, loudly — every
        # missing required field is named, not just the first found.
        missing = [name for name in cls._REQUIRED if name not in value]
        if missing:
            raise BundleValidationError(
                f"{context}: missing required field(s): {', '.join(missing)}"
            )
        schema_version = value["schema_version"]
        if schema_version != EXECUTION_RECORD_SCHEMA_VERSION:
            raise BundleValidationError(
                f"{context}: unknown schema_version {schema_version!r}; "
                f"this loader supports {EXECUTION_RECORD_SCHEMA_VERSION!r}"
            )
        record_id = _str_field(value, "record_id", context=context, required=True, non_empty=True)
        exit_status = value["exit_status"]
        if isinstance(exit_status, bool) or not isinstance(exit_status, int):
            raise BundleValidationError(
                f"{context}: field 'exit_status' must be an integer, "
                f"got {type(exit_status).__name__}"
            )
        duration = value["duration_seconds"]
        if (
            isinstance(duration, bool)
            or not isinstance(duration, (int, float))
            or not math.isfinite(duration)
            or duration < 0
        ):
            raise BundleValidationError(
                f"{context}: field 'duration_seconds' must be a finite number >= 0, "
                f"got {duration!r}"
            )
        started_raw = _str_field(value, "started_at", context=context, required=True)
        ended_raw = _str_field(value, "ended_at", context=context, required=True)
        started = _parse_instant(started_raw, context=context, field_name="started_at")
        ended = _parse_instant(ended_raw, context=context, field_name="ended_at")
        try:
            out_of_order = ended < started
        except TypeError:
            out_of_order = False  # naive and aware instants do not order; both parsed
        if out_of_order:
            raise BundleValidationError(
                f"{context}: field 'ended_at' ({ended_raw!r}) precedes "
                f"'started_at' ({started_raw!r})"
            )
        dirty_clean, dirty_paths = _load_dirty_tree(value["dirty_tree"], context=context)
        inventory_ids, collection_error = _load_inventory(value["test_inventory"], context=context)
        raw_artifacts = value["artifacts"]
        if not isinstance(raw_artifacts, list):
            raise BundleValidationError(
                f"{context}: field 'artifacts' must be a list, got {type(raw_artifacts).__name__}"
            )
        artifacts = tuple(
            ArtifactRef.from_dict(item, context=f"{context} artifacts[{index}]")
            for index, item in enumerate(raw_artifacts)
        )
        supersedes = _opt_str_field(value, "supersedes", context=context)
        if supersedes is not None and supersedes == record_id:
            raise BundleValidationError(
                f"{context}: field 'supersedes' points at the record itself ({record_id!r}); "
                "a record supersedes an earlier record, never itself"
            )
        seal = value.get("seal")
        if seal is not None:
            seal = _sha256_field(seal, context=context, field_name="seal")
        return cls(
            record_id=record_id,
            command=_str_field(value, "command", context=context, required=True, non_empty=True),
            args=tuple(_str_list_field(value, "args", context=context)),
            exit_status=exit_status,
            started_at=started_raw,
            ended_at=ended_raw,
            duration_seconds=float(duration),
            repository=_str_field(
                value, "repository", context=context, required=True, non_empty=True
            ),
            code_revision=_str_field(
                value, "code_revision", context=context, required=True, non_empty=True
            ),
            dirty_clean=dirty_clean,
            dirty_paths=dirty_paths,
            requirement_ids=tuple(_str_list_field(value, "requirement_ids", context=context)),
            test_ids=tuple(_str_list_field(value, "test_ids", context=context)),
            inventory_ids=inventory_ids,
            collection_error=collection_error,
            artifacts=artifacts,
            producer=Producer.from_dict(value["producer"], context=f"{context} producer"),
            relevance_scope=(
                tuple(_str_list_field(value, "relevance_scope", context=context))
                if value.get("relevance_scope") is not None
                else None
            ),
            supersedes=supersedes,
            seal=seal,
            schema_version=schema_version,
        )


def _load_dirty_tree(raw: Any, *, context: str) -> tuple[bool, tuple[str, ...]]:
    """R1.1: the dirty-tree scope is the list of dirty paths, or the
    explicit token ``clean``. An empty list is neither — it cannot
    distinguish "nothing was dirty" from "nobody recorded it" — so it
    is malformed, loudly."""
    if raw == "clean":
        return True, ()
    if isinstance(raw, list):
        if not raw:
            raise BundleValidationError(
                f"{context}: field 'dirty_tree' is an empty list; use the explicit "
                "token 'clean' when the tree was clean"
            )
        for item in raw:
            if not isinstance(item, str) or not item.strip():
                raise BundleValidationError(
                    f"{context}: field 'dirty_tree' must list path strings; found {item!r}"
                )
        return False, tuple(raw)
    raise BundleValidationError(
        f"{context}: field 'dirty_tree' must be 'clean' or a list of dirty paths, "
        f"got {type(raw).__name__}"
    )


def _load_inventory(raw: Any, *, context: str) -> tuple[tuple[str, ...] | None, str | None]:
    """R1.1: the test inventory is the collected test IDs, or an
    explicit ``collection_failed`` object carrying the error. A failed
    collection is a record, never an absent field."""
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, str):
                raise BundleValidationError(
                    f"{context}: field 'test_inventory' must list test ID strings; "
                    f"found {type(item).__name__} item {item!r}"
                )
        return tuple(raw), None
    if isinstance(raw, dict):
        _check_unknown_fields(raw, {"collection_failed"}, f"{context} test_inventory")
        error = _str_field(
            raw,
            "collection_failed",
            context=f"{context} test_inventory",
            required=True,
            non_empty=True,
        )
        return None, error
    raise BundleValidationError(
        f"{context}: field 'test_inventory' must be a list of test IDs or a "
        f"collection_failed object, got {type(raw).__name__}"
    )


class DuplicateRecordError(ValueError):
    """A replayed or rewritten record was offered to the book (R1.2)."""


@dataclass(slots=True)
class ExecutionRecordBook:
    """The append-only collection of execution records (R1.2).

    Records enter by seal and are never edited or removed. Offering
    the same sealed bytes twice is a replay: refused, so one
    execution cannot be counted twice. Offering the same
    ``record_id`` under different bytes is a rewrite attempt: refused.
    A record may supersede an earlier one only by pointing at its id;
    the earlier record is left byte-identical.
    """

    _by_seal: dict[str, ExecutionRecord] = field(default_factory=dict)
    _by_id: dict[str, ExecutionRecord] = field(default_factory=dict)
    _order: list[str] = field(default_factory=list)

    def add(self, record: ExecutionRecord) -> str:
        """Append ``record``; returns its seal. Raises
        :class:`DuplicateRecordError` on a replay or a rewrite, and
        :class:`BundleValidationError` when a carried seal does not
        recompute or a supersedes pointer dangles."""
        seal = record.compute_seal()
        if record.seal is not None and record.seal != seal:
            raise BundleValidationError(
                f"execution record {record.record_id!r}: carried seal does not "
                "recompute from the record's content; the record was altered "
                "after sealing"
            )
        if seal in self._by_seal:
            raise DuplicateRecordError(
                f"execution record {record.record_id!r} is a replay: seal {seal} "
                "is already in the book; a record is counted once"
            )
        existing = self._by_id.get(record.record_id)
        if existing is not None:
            raise DuplicateRecordError(
                f"record_id {record.record_id!r} is already in the book under a "
                "different seal; records are append-only and cannot be rewritten — "
                "supersede it with a new record_id instead"
            )
        if record.supersedes is not None and record.supersedes not in self._by_id:
            raise BundleValidationError(
                f"execution record {record.record_id!r}: supersedes points at "
                f"unknown record {record.supersedes!r}"
            )
        self._by_seal[seal] = record
        self._by_id[record.record_id] = record
        self._order.append(seal)
        return seal

    def __len__(self) -> int:
        return len(self._order)

    def __contains__(self, seal: str) -> bool:
        return seal in self._by_seal

    def get(self, record_id: str) -> ExecutionRecord | None:
        return self._by_id.get(record_id)

    def records(self) -> list[ExecutionRecord]:
        """Every record, in the order it was appended."""
        return [self._by_seal[seal] for seal in self._order]

    def superseded_by(self, record_id: str) -> ExecutionRecord | None:
        """The later record that supersedes ``record_id``, if one has
        been appended."""
        for record in self._by_id.values():
            if record.supersedes == record_id:
                return record
        return None


# -- Ingestion (R2: never executes, never fetches) ---------------------


@dataclass(slots=True)
class ExecutionFinding:
    """One problem found while ingesting one record."""

    category: str
    message: str
    ref: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"category": self.category, "message": self.message, "ref": self.ref}


@dataclass(slots=True)
class ArtifactIngestResult:
    """Ingestion outcome for one artifact ref in a record."""

    ref: str
    declared_sha256: str
    status: str  # "verified" | "unresolvable_offline" | "failed"
    resolved_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ref": self.ref,
            "declared_sha256": self.declared_sha256,
            "status": self.status,
            "resolved_path": self.resolved_path,
        }


@dataclass(slots=True)
class ExecutionIngestResult:
    """Complete, serializable result of ingesting one record document.

    Ingestion reports; it does not raise for a malformed or tampered
    record — the load error or the failed check is carried here as a
    finding, so a bad record is evidence about itself, never a crash
    and never a silent pass.
    """

    record: ExecutionRecord | None
    load_error: str | None
    seal: str | None
    seal_verified: bool | None
    artifacts: list[ArtifactIngestResult] = field(default_factory=list)
    findings: list[ExecutionFinding] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.record is not None and not self.findings

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": EXECUTION_RECORD_SCHEMA_VERSION,
            "record_id": self.record.record_id if self.record is not None else None,
            "load_error": self.load_error,
            "seal": self.seal,
            "seal_verified": self.seal_verified,
            "ok": self.ok,
            "artifacts": [artifact.to_dict() for artifact in self.artifacts],
            "findings": [finding.to_dict() for finding in self.findings],
        }


def ingest_execution_record(value: Any, project_root: str | Path) -> ExecutionIngestResult:
    """Ingest one execution-record document under R2.

    This function — and this module — never runs the command the
    record names and never fetches a URL it names. It validates the
    record strictly, verifies a carried seal by recomputation, and
    resolves each artifact ref inside ``project_root`` under the
    evidence-check path-safety rules, recomputing its hash: a
    mismatch is a finding, not a warning.
    """
    root = Path(project_root).resolve()
    try:
        record = ExecutionRecord.from_dict(value)
    except BundleValidationError as exc:
        return ExecutionIngestResult(
            record=None,
            load_error=str(exc),
            seal=None,
            seal_verified=None,
            findings=[ExecutionFinding(category=MALFORMED_RECORD, message=str(exc))],
        )

    findings: list[ExecutionFinding] = []
    seal_verified = record.verify_seal()
    if seal_verified is False:
        findings.append(
            ExecutionFinding(
                category=SEAL_MISMATCH,
                message=(
                    f"record {record.record_id!r}: carried seal {record.seal} does not "
                    f"recompute (content hashes to {record.compute_seal()}); the record "
                    "was altered after sealing"
                ),
            )
        )

    artifacts: list[ArtifactIngestResult] = []
    for artifact in record.artifacts:
        artifacts.append(_ingest_artifact(record.record_id, artifact, root, findings))
    return ExecutionIngestResult(
        record=record,
        load_error=None,
        seal=record.compute_seal(),
        seal_verified=seal_verified,
        artifacts=artifacts,
        findings=findings,
    )


def _ingest_artifact(
    record_id: str,
    artifact: ArtifactRef,
    root: Path,
    findings: list[ExecutionFinding],
) -> ArtifactIngestResult:
    ref = artifact.ref
    result = ArtifactIngestResult(ref=ref, declared_sha256=artifact.sha256, status="verified")

    def add(category: str, message: str) -> None:
        findings.append(
            ExecutionFinding(
                category=category,
                message=f"record {record_id!r} artifact: {message}",
                ref=ref,
            )
        )

    if _is_url(ref):
        # R2.1: report, never fetch.
        result.status = "unresolvable_offline"
        return result
    resolved = _resolve_local(ref, root, add)
    if resolved is None:
        result.status = "failed"
        return result
    result.resolved_path = resolved.relative_to(root).as_posix()
    before = len(findings)
    _check_content_hash(resolved, artifact.sha256, add)
    if len(findings) > before:
        result.status = "failed"
    return result
