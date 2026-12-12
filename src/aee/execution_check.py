"""Execution evidence checking: applicability and outcomes (Spec 009
R3, R4, and the R5 producer gate).

Phase 1 (:mod:`aee.execution`) gave the engine the record and a
non-executing ingestion. This module judges what a record *proves*
about the checkout in front of the checker:

- R3 — applicability. A record applies to a checkout only if the
  checkout's revision or tree hash matches the record's, or every
  path that differs is outside the record's declared relevance
  scope. A change to a relevant path — including a claimed test that
  was renamed or deleted — makes the record **stale**. A record
  whose relevance cannot be established (no scope declared, the
  current tree cannot be read, the diff cannot be computed) is
  **unknown**, never fresh: the conservative default is unknown.
  Date freshness (FR-8.6) is a separate, independent judgment: it is
  computed here with the FR-8.6 classes and reported alongside the
  outcome, and the two never override each other (R3.3) — a record
  can be date-fresh and stale, or date-stale and verified passing,
  and both facts are carried in the result.

- R4 — outcomes. Checking a requirement's execution evidence yields
  exactly one of ``verified_passing``, ``failed``,
  ``collection_error``, ``incomplete``, ``stale``, ``untrusted``,
  ``unknown``, or ``missing``. No outcome defaults to
  ``verified_passing``: an unparseable record is ``unknown``, an
  absent one ``missing``, and every result carries its reasons.

- R5 — the producer gate (OD-009-1). What establishes a
  ``trusted_ci`` producer was settled 2026-12-12 as a CI attestation
  verified offline (Spec 009 addendum), but no attestation protocol
  or verifier is defined yet. Until one ships, the cap stays in
  force, as real behavior: a record
  claiming ``trusted_ci`` is treated as ``locally_observed`` (its
  claim is noted, never credited), and an ``agent_asserted`` record
  caps at ``unknown`` — its assertion is noted, never believed, in
  either direction. Tampering needs no trust to detect: a seal or
  artifact hash that does not recompute is ``untrusted`` (R5.3), and
  a declared relevance scope that omits an exercised path which then
  changed is an understated scope — a producer-trust failure,
  surfaced as ``untrusted`` when detected (R3.3's stated rule).

Design points the spec leaves implicit, resolved here:

- The differing-path set a record is judged against is the diff
  between the record's ``code_revision`` and the checkout, UNION the
  record's dirty paths: the run's actual code included its
  uncommitted changes, and a checkout at the bare revision does not
  contain them. A relevant dirty path therefore stales a record even
  on an exact revision match; dirt outside a declared scope does
  not.
- An artifact whose bytes contradict its declared hash is tampering
  (``untrusted``, R5.3). An artifact that cannot be read at all —
  missing, refused by path safety, or a URL this checker never
  fetches — makes the record ``incomplete`` (R4.1: its artifacts are
  partial), not untrusted: absence is not evidence of alteration.
- A record superseded by a later record *in the presented set* is
  not counted in composition — the successor is the current
  statement — but it is still listed in the result, flagged, so
  nothing is silently dropped. If a presented chain's successor is
  absent, the latest presented record counts.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Set
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from aee.execution import (
    CONTENT_HASH_MISMATCH,
    ExecutionIngestResult,
    ExecutionRecord,
    ProducerClass,
)

# -- The OD-009-1 gate --------------------------------------------------
#
# OD-009-1 was settled 2026-12-12: a CI attestation verified offline;
# a hash-chained log alone does not establish trust. The attestation
# protocol is not yet defined (Spec 009 addendum), so until a verifier
# ships, NO record
# establishes trusted_ci: the effective class of a record claiming it
# is locally_observed. This constant is the gate, in code: the
# establishing mechanism, when the decision lands, is what flips it —
# a claimed runner name, a URL, or an exit code never does (R5.2).
OD_009_1_SETTLED = False


def effective_producer_class(claimed: ProducerClass) -> ProducerClass:
    """The producer class a record is *credited* with under the
    OD-009-1 gate: a ``trusted_ci`` claim caps at ``locally_observed``
    until an offline attestation verifier ships; every other class is its own."""
    if claimed is ProducerClass.TRUSTED_CI and not OD_009_1_SETTLED:
        return ProducerClass.LOCALLY_OBSERVED
    return claimed


# -- R3: applicability ----------------------------------------------------


@dataclass(frozen=True, slots=True)
class CheckoutState:
    """The checkout execution records are judged against.

    ``revision`` / ``tree_hash``: the checkout's identity; a record
    matches exactly when its ``code_revision`` equals either. Both
    ``None`` means the current tree cannot be read.

    ``changed_paths``: the paths that differ between a record's
    ``code_revision`` and this checkout, keyed by that base revision.
    A missing key or a ``None`` value means the diff could not be
    computed — relevance is then unprovable, never assumed.

    ``test_ids``: the test IDs the current tree contains, or ``None``
    when they cannot be enumerated. A claimed test ID absent from
    this set was renamed or deleted.
    """

    revision: str | None = None
    tree_hash: str | None = None
    changed_paths: Mapping[str, Set[str] | None] = field(default_factory=dict)
    test_ids: Set[str] | None = None


class Applicability(StrEnum):
    """R3's three judgments about a record against a checkout."""

    APPLIES = "applies"
    STALE = "stale"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class ApplicabilityJudgment:
    status: Applicability
    reasons: tuple[str, ...] = ()
    relevant_changes: tuple[str, ...] = ()
    missing_test_ids: tuple[str, ...] = ()
    understated_scope_paths: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "reasons": list(self.reasons),
            "relevant_changes": list(self.relevant_changes),
            "missing_test_ids": list(self.missing_test_ids),
            "understated_scope_paths": list(self.understated_scope_paths),
        }


def _normalize_path(path: str) -> str:
    normalized = path.replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized.rstrip("/")


def _in_scope(path: str, scope: Iterable[str]) -> bool:
    """A path is in scope when it equals a scope entry or lies under
    one: scope entries name files or directories."""
    target = _normalize_path(path)
    for entry in scope:
        root = _normalize_path(entry)
        if target == root or target.startswith(root + "/"):
            return True
    return False


def _exercised_paths(record: ExecutionRecord) -> set[str]:
    """The file paths the run exercised, as far as the sealed record
    itself states them: the file part of each claimed test ID
    (``path::test_name``)."""
    paths = set()
    for test_id in record.test_ids:
        file_part, separator, _ = test_id.partition("::")
        if separator:
            paths.add(_normalize_path(file_part))
    return paths


def judge_applicability(record: ExecutionRecord, checkout: CheckoutState) -> ApplicabilityJudgment:
    """Judge whether ``record`` still applies to ``checkout`` (R3).

    Pure and deterministic: the caller supplies the checkout facts
    (identity, per-revision diffs, current test IDs); this function
    executes nothing and reads nothing.
    """
    reasons: list[str] = []

    identities = {value for value in (checkout.revision, checkout.tree_hash) if value}
    revision_match = record.code_revision in identities

    # The differing set: the diff between the record's revision and
    # the checkout, union the record's dirty paths (the run's code
    # included them; a checkout at the bare revision does not).
    differing: set[str] | None
    if revision_match:
        differing = set()
        reasons.append(
            f"checkout identity matches the record's code_revision {record.code_revision!r}"
        )
    else:
        diff = checkout.changed_paths.get(record.code_revision)
        differing = None if diff is None else {_normalize_path(path) for path in diff}
    if differing is not None and not record.dirty_clean:
        differing |= {_normalize_path(path) for path in record.dirty_paths}
        reasons.append(
            "the run's tree was dirty; its dirty paths count as differing "
            "from a checkout at the bare revision"
        )

    # A claimed test that no longer exists was renamed or deleted: a
    # proven relevant change, whatever the path diff can or cannot
    # show (a rename inside one file changes no path).
    missing_test_ids: tuple[str, ...] = ()
    if checkout.test_ids is not None:
        missing_test_ids = tuple(sorted(set(record.test_ids) - set(checkout.test_ids)))

    # Understated scope (R3.3): an exercised path that changed while
    # sitting outside the declared scope means the scope statement
    # was false. Detectable only when the diff is known.
    understated: tuple[str, ...] = ()
    if differing is not None and record.relevance_scope is not None:
        understated = tuple(
            sorted(
                path
                for path in _exercised_paths(record) & differing
                if not _in_scope(path, record.relevance_scope)
            )
        )

    if missing_test_ids:
        reasons.append(
            "claimed test(s) no longer in the tree (renamed or deleted): "
            + ", ".join(missing_test_ids)
        )
        return ApplicabilityJudgment(
            status=Applicability.STALE,
            reasons=tuple(reasons),
            missing_test_ids=missing_test_ids,
            understated_scope_paths=understated,
        )
    if differing is None:
        reasons.append(
            "the diff between the record's revision and the current tree "
            "cannot be computed; relevance is unprovable"
        )
        return ApplicabilityJudgment(
            status=Applicability.UNKNOWN,
            reasons=tuple(reasons),
            understated_scope_paths=understated,
        )
    if not differing:
        reasons.append("no path differs between the run and the checkout")
        return ApplicabilityJudgment(
            status=Applicability.APPLIES,
            reasons=tuple(reasons),
            understated_scope_paths=understated,
        )
    if record.relevance_scope is None:
        reasons.append(
            f"{len(differing)} path(s) differ and the record declares no "
            "relevance scope; relevance is unprovable"
        )
        return ApplicabilityJudgment(
            status=Applicability.UNKNOWN,
            reasons=tuple(reasons),
            understated_scope_paths=understated,
        )
    relevant = tuple(sorted(path for path in differing if _in_scope(path, record.relevance_scope)))
    if relevant:
        reasons.append(
            "changed path(s) inside the declared relevance scope: " + ", ".join(relevant)
        )
        return ApplicabilityJudgment(
            status=Applicability.STALE,
            reasons=tuple(reasons),
            relevant_changes=relevant,
            understated_scope_paths=understated,
        )
    reasons.append(f"{len(differing)} path(s) differ, all outside the declared relevance scope")
    return ApplicabilityJudgment(
        status=Applicability.APPLIES,
        reasons=tuple(reasons),
        understated_scope_paths=understated,
    )


# -- FR-8.6 date freshness, reported independently (R3.3) -----------------

#: The FR-8.6 date-freshness vocabulary — the one shared definition.
#: :func:`date_freshness_class` returns exactly these members, and
#: ``aee.execution_contract`` validates envelope ``date_freshness``
#: values against this same frozenset, so the two surfaces cannot
#: drift apart.
FRESHNESS_VALUES = frozenset({"fresh", "recent", "stale", "unknown"})


def date_freshness_class(ended_at: str, as_of: datetime) -> str:
    """The FR-8.6 date-freshness class of a run's end instant against
    ``as_of``: ``fresh`` (at most 90 days), ``recent`` (91-365),
    ``stale`` (more), or ``unknown`` (unparseable, or in the future —
    a future date can never make evidence fresher, FR-8.6(c)).

    This mirrors scoring's FR-8.6 classification exactly and is
    reported alongside applicability; it never overrides it (R3.3).
    """
    try:
        parsed = datetime.fromisoformat(ended_at.replace("Z", "+00:00"))
    except ValueError:
        return "unknown"
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    moment = as_of if as_of.tzinfo is not None else as_of.replace(tzinfo=UTC)
    age_days = (moment - parsed).days
    if age_days < 0:
        return "unknown"
    if age_days <= 90:
        return "fresh"
    if age_days <= 365:
        return "recent"
    return "stale"


# -- R4: outcomes -----------------------------------------------------------


class ExecutionOutcome(StrEnum):
    """R4.1: the outcome vocabulary. Exactly these, nothing else."""

    VERIFIED_PASSING = "verified_passing"
    FAILED = "failed"
    COLLECTION_ERROR = "collection_error"
    INCOMPLETE = "incomplete"
    STALE = "stale"
    UNTRUSTED = "untrusted"
    UNKNOWN = "unknown"
    MISSING = "missing"


#: R4.3's composition precedence table, stated in full, most severe
#: first. ``verified_passing`` is not in the table: one applicable,
#: trusted passing record settles a requirement (R4.3's first
#: clause). ``missing`` is not in the table either: it is the outcome
#: when no record covers the requirement at all. Composition never
#: upgrades — the composed outcome is the most severe per-record
#: outcome under this table:
#:
#: - ``failed``: an applicable, credible record says the tests ran
#:   on this code and failed — the strongest fact about the code.
#: - ``collection_error``: an applicable, credible record says the
#:   tests could not even be collected on this code.
#: - ``untrusted``: tampering is detected in the evidence itself; it
#:   says nothing about the code, and outranks every judgment that
#:   merely lacks a usable record.
#: - ``incomplete``: an applicable, credible run happened but its
#:   inventory or artifacts are partial.
#: - ``stale``: a credible record about *other* code.
#: - ``unknown``: nothing is established (unprovable relevance, an
#:   uncredited assertion, an unparseable record).
OUTCOME_PRECEDENCE: tuple[ExecutionOutcome, ...] = (
    ExecutionOutcome.FAILED,
    ExecutionOutcome.COLLECTION_ERROR,
    ExecutionOutcome.UNTRUSTED,
    ExecutionOutcome.INCOMPLETE,
    ExecutionOutcome.STALE,
    ExecutionOutcome.UNKNOWN,
)


def compose_outcomes(outcomes: Iterable[ExecutionOutcome]) -> ExecutionOutcome:
    """Compose per-record outcomes into one requirement outcome
    (R4.3): ``verified_passing`` if any record is verified passing,
    otherwise the most severe outcome under OUTCOME_PRECEDENCE, and
    ``missing`` when there are no outcomes to compose."""
    present = list(outcomes)
    if not present:
        return ExecutionOutcome.MISSING
    if ExecutionOutcome.VERIFIED_PASSING in present:
        return ExecutionOutcome.VERIFIED_PASSING
    for candidate in OUTCOME_PRECEDENCE:
        if candidate in present:
            return candidate
    return ExecutionOutcome.UNKNOWN  # unreachable: the table is exhaustive


@dataclass(frozen=True, slots=True)
class RecordOutcome:
    """One presented record's adjudication for one requirement."""

    record_id: str | None
    outcome: ExecutionOutcome
    reasons: tuple[str, ...] = ()
    claimed_producer_class: str | None = None
    effective_producer_class: str | None = None
    applicability: ApplicabilityJudgment | None = None
    date_freshness: str | None = None
    counted: bool = True
    superseded_by: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "outcome": self.outcome.value,
            "reasons": list(self.reasons),
            "claimed_producer_class": self.claimed_producer_class,
            "effective_producer_class": self.effective_producer_class,
            "applicability": (
                self.applicability.to_dict() if self.applicability is not None else None
            ),
            "date_freshness": self.date_freshness,
            "counted": self.counted,
            "superseded_by": self.superseded_by,
        }


@dataclass(frozen=True, slots=True)
class RequirementExecutionResult:
    """The R4 result for one requirement: one outcome, every
    presented covering record's own adjudication, and the reasons —
    including the stale pass behind a composed failure (R4.3)."""

    requirement_id: str
    outcome: ExecutionOutcome
    record_outcomes: tuple[RecordOutcome, ...] = ()
    reasons: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "requirement_id": self.requirement_id,
            "outcome": self.outcome.value,
            "reasons": list(self.reasons),
            "record_outcomes": [outcome.to_dict() for outcome in self.record_outcomes],
        }


def _judge_record(
    result: ExecutionIngestResult,
    checkout: CheckoutState,
    as_of: datetime | None,
) -> RecordOutcome:
    """Adjudicate one ingested record. The order is the trust order:
    detectable falsehood first (a hash that does not recompute, an
    understated scope), then the producer cap, then applicability,
    then completeness, and only then the run's own result — an exit
    status is believed last, and only from a record that survived
    everything before it."""
    record = result.record
    if record is None:
        # R4.2: an unparseable record is unknown, with the reason.
        return RecordOutcome(
            record_id=None,
            outcome=ExecutionOutcome.UNKNOWN,
            reasons=(f"the record could not be parsed: {result.load_error}",),
        )

    claimed = record.producer.producer_class
    effective = effective_producer_class(claimed)
    reasons: list[str] = []
    if claimed is ProducerClass.TRUSTED_CI and effective is not claimed:
        reasons.append(
            "producer class 'trusted_ci' is claimed but not established: "
            "no offline CI attestation was verified (OD-009-1), so the record is credited as "
            "'locally_observed' (R5.2)"
        )
    freshness = date_freshness_class(record.ended_at, as_of) if as_of is not None else None
    judgment = judge_applicability(record, checkout)

    def finish(outcome: ExecutionOutcome) -> RecordOutcome:
        return RecordOutcome(
            record_id=record.record_id,
            outcome=outcome,
            reasons=tuple(reasons),
            claimed_producer_class=claimed.value,
            effective_producer_class=effective.value,
            applicability=judgment,
            date_freshness=freshness,
        )

    # R5.3: tampering is detectable, never silently absorbed.
    if result.seal_verified is False:
        reasons.append(
            "the record's seal does not recompute; the record was altered after sealing (R5.3)"
        )
        return finish(ExecutionOutcome.UNTRUSTED)
    tampered_refs = [
        finding.ref for finding in result.findings if finding.category == CONTENT_HASH_MISMATCH
    ]
    if tampered_refs:
        reasons.append(
            "artifact hash(es) do not recompute for: "
            + ", ".join(ref for ref in tampered_refs if ref)
            + " (R5.3)"
        )
        return finish(ExecutionOutcome.UNTRUSTED)
    if judgment.understated_scope_paths:
        reasons.append(
            "the declared relevance scope omits exercised path(s) that "
            "changed: "
            + ", ".join(judgment.understated_scope_paths)
            + "; an understated scope is a producer-trust failure (R3.3)"
        )
        return finish(ExecutionOutcome.UNTRUSTED)

    # R5.2: an agent's assertion is noted, never credited — in either
    # direction. The record's outcome is unknown whatever it claims.
    if effective is ProducerClass.AGENT_ASSERTED:
        reasons.append(
            f"producer is 'agent_asserted': the assertion (exit status "
            f"{record.exit_status}) is noted, not credited; the outcome "
            "caps at unknown (R5.2)"
        )
        return finish(ExecutionOutcome.UNKNOWN)

    # R3: applicability gates the run's result.
    if judgment.status is Applicability.STALE:
        reasons.extend(judgment.reasons)
        return finish(ExecutionOutcome.STALE)
    if judgment.status is Applicability.UNKNOWN:
        reasons.extend(judgment.reasons)
        return finish(ExecutionOutcome.UNKNOWN)

    # The run itself, on code it applies to.
    if record.collection_error is not None:
        reasons.append(f"collection failed: {record.collection_error}")
        return finish(ExecutionOutcome.COLLECTION_ERROR)
    assert record.inventory_ids is not None  # collection_error is None
    uncollected = sorted(set(record.test_ids) - set(record.inventory_ids))
    if uncollected:
        reasons.append(
            "the run's inventory is partial: claimed test(s) not collected: "
            + ", ".join(uncollected)
        )
        return finish(ExecutionOutcome.INCOMPLETE)
    unverified = [artifact for artifact in result.artifacts if artifact.status != "verified"]
    if unverified:
        reasons.append(
            "artifact(s) could not be verified: "
            + ", ".join(f"{a.ref} ({a.status})" for a in unverified)
        )
        return finish(ExecutionOutcome.INCOMPLETE)
    if record.exit_status != 0:
        reasons.append(f"the run exited with status {record.exit_status}")
        return finish(ExecutionOutcome.FAILED)
    reasons.append(
        "an applicable record from a credited producer reports a passing "
        "run with a complete inventory and verified artifacts"
    )
    return finish(ExecutionOutcome.VERIFIED_PASSING)


def check_requirement(
    requirement_id: str,
    results: Iterable[ExecutionIngestResult],
    checkout: CheckoutState,
    *,
    as_of: datetime | None = None,
) -> RequirementExecutionResult:
    """Check one requirement's execution evidence (R3 + R4).

    ``results`` are the ingested records presented as candidates for
    this requirement (ingestion is :func:`aee.execution.ingest_execution_record`;
    this function executes nothing either). A parsed record that does
    not claim ``requirement_id`` is not evidence for it and is
    skipped; an unparseable candidate is adjudicated ``unknown``
    (R4.2). ``as_of`` pins the instant FR-8.6 date freshness is judged
    at; it is reported per record and never changes an outcome.
    """
    judged: list[RecordOutcome] = []
    presented_ids: set[str] = set()
    raw: list[tuple[ExecutionIngestResult, RecordOutcome]] = []
    for result in results:
        if result.record is not None:
            if requirement_id not in result.record.requirement_ids:
                continue
            presented_ids.add(result.record.record_id)
        outcome = _judge_record(result, checkout, as_of)
        raw.append((result, outcome))
        judged.append(outcome)

    # Supersede-by-pointer (R1.2): a record whose successor is also
    # presented is the old statement, not a second vote. It stays in
    # the result, flagged and uncounted. (If a pathological cycle
    # left nothing counted, everything counts — a cycle cannot form
    # through the append-only book, and composition must not be
    # emptied by presented data alone.)
    successor_of: dict[str, str] = {}
    for result, _ in raw:
        record = result.record
        if (
            record is not None
            and record.supersedes is not None
            and record.supersedes in presented_ids
        ):
            successor_of[record.supersedes] = record.record_id
    if successor_of and len(successor_of) < len(judged):
        judged = [
            RecordOutcome(
                record_id=outcome.record_id,
                outcome=outcome.outcome,
                reasons=(
                    *outcome.reasons,
                    f"superseded by {successor_of[outcome.record_id]!r}, which is "
                    "also presented; not counted in composition",
                ),
                claimed_producer_class=outcome.claimed_producer_class,
                effective_producer_class=outcome.effective_producer_class,
                applicability=outcome.applicability,
                date_freshness=outcome.date_freshness,
                counted=False,
                superseded_by=successor_of[outcome.record_id],
            )
            if outcome.record_id in successor_of
            else outcome
            for outcome in judged
        ]

    counted = [outcome for outcome in judged if outcome.counted]
    composed = compose_outcomes(outcome.outcome for outcome in counted)

    reasons: list[str] = []
    if composed is ExecutionOutcome.MISSING:
        reasons.append(f"no execution record covers requirement {requirement_id!r}")
    elif composed is ExecutionOutcome.VERIFIED_PASSING:
        winners = [
            outcome.record_id
            for outcome in counted
            if outcome.outcome is ExecutionOutcome.VERIFIED_PASSING
        ]
        reasons.append(
            "the strongest applicable, trusted passing record settles the "
            f"requirement: {', '.join(repr(w) for w in winners)} (R4.3)"
        )
    else:
        sources = [outcome.record_id for outcome in counted if outcome.outcome is composed]
        reasons.append(
            f"no applicable, trusted passing record; the composed outcome "
            f"is the most severe under the precedence table: "
            f"{composed.value} (from {', '.join(repr(s) for s in sources)})"
        )
        # R4.3's own example, honored literally: a stale pass behind a
        # composed failure is noted, never hidden and never upgraded.
        exit_status_of = {
            result.record.record_id: result.record.exit_status
            for result, _ in raw
            if result.record is not None
        }
        for outcome in counted:
            if (
                outcome.outcome is ExecutionOutcome.STALE
                and outcome.record_id is not None
                and exit_status_of.get(outcome.record_id) == 0
            ):
                reasons.append(
                    f"note: record {outcome.record_id!r} reports a passing "
                    "run that is stale for this checkout; it does not "
                    "upgrade the outcome"
                )
    return RequirementExecutionResult(
        requirement_id=requirement_id,
        outcome=composed,
        record_outcomes=tuple(judged),
        reasons=tuple(reasons),
    )
