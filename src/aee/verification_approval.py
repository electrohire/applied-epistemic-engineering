"""Approved non-test verification: the approval record (Spec 010 R5).

Some accepted requirements cannot be covered by a test. Until Spec
010, the engine had no way to say so honestly: a gap closed by
passing-string match or by a manual close that recorded a timestamp
and nothing else — no method, no rationale, no scope, no approver,
no evidence. This module is Phase 3 of that spec — the approval
record itself, and the judgment of whether an approval covers:

- R5.1: an approval is a versioned, strictly loaded document
  (schema v1) naming the requirement, the verification **method**
  (identified, not the free-text word "manual"), the **rationale**,
  the **scope** the approval covers, the **approver** (a named
  human identity), an **evidence** reference, the **producer** of
  the verification, and the instant of approval. Loading is strict
  under the Spec 002 FR-1 rules: an unknown field or an unknown
  ``schema_version`` is a loud error, and every missing required
  field is named. Approvals are sealed by their content hash like a
  Spec 009 record; a later approval supersedes an earlier one only
  by pointing at it, never by editing it
  (:class:`VerificationApprovalBook`).

- R5.2: no self-approval, and no agent-asserted coverage. The
  approver must be distinct from the record's producer — the record
  names its producer precisely so that is decidable, and a record
  that cannot establish the distinction does not cover. An
  agent-asserted approval (producer class ``agent_asserted``, in
  Spec 009's vocabulary) does not cover: the approver identity in
  such a record is itself only asserted by the producing agent.
  An approval that fails these rules, whose seal does not
  recompute, or that a presented successor supersedes is not an
  approval for coverage purposes: :func:`approval_coverage`
  reports it as an **attempt**, with its reasons, and the
  requirement it named stays uncovered — the link check surfaces
  the attempt in its report beside the uncovered requirement.

- R5.3: what establishes that an approval event is the named
  human's is OD-010-2, unsettled. Until it settles, every covering
  approval's provenance is **recorded-but-unauthenticated**, and
  the coverage resting on it carries that qualifier — in force in
  the evaluation and in the link report, not as a placeholder
  (see the gate constant below).

Coverage is a judgment about records, computed here and consumed
by :mod:`aee.link_check`. It is reported as fact beside the link
states, never as one of them (R6.1): an approval does not resolve,
repair, or rename a link.

Design points the spec leaves implicit, resolved here the way
Spec 009 and Spec 010's earlier phases resolved their analogues:

- An approval carries an ``approval_id``: supersede-by-pointer
  needs a stable target to point at, and replay detection needs an
  identity distinct from the seal (the same bytes re-presented are
  the same approval; the same id with different bytes is a rewrite
  attempt). This mirrors Spec 009's ``record_id`` resolution.

- The producer block reuses Spec 009's :class:`Producer` (class
  and name), with one tightening: the name is required here.
  R5.2's no-self-approval rule is decidable only when the record
  names who produced the verification; a nameless producer cannot
  establish that the approver is someone else.

- The method is an identified string, and the loader refuses the
  bare word "manual" (any case, any surrounding whitespace): the
  spec's parenthetical names exactly that word as not an
  identification. Anything more specific — a named review, an
  inspection procedure, a demonstration — is the project's to
  name; this module does not invent a method taxonomy.

- Supersession is judged against the presented set, mirroring
  Spec 009's outcome composition: an approval is superseded only
  when a presented successor points at it. Presented alone, the
  earlier approval is the latest word anyone has shown and is
  judged on its own merits.

- Tamper detection precedes every other judgment, as it does in
  Spec 009's checker: a record whose seal does not recompute has
  no trustworthy fields, so no other rule is applied to it.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from aee.execution import Producer, ProducerClass
from aee.model import BundleValidationError, suggest_field_name


# Strict-loading helpers, mirroring the Spec 002 FR-1 error shapes in
# aee.execution / aee.test_inventory (same messages: a missing field
# is named, an unknown field is named with a did-you-mean hint). They
# are local for the same reason those modules' are.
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


def _sha256_field(raw: Any, *, context: str, field_name: str) -> str:
    """Validate a declared sha256 digest (bare hex or ``sha256:hex``)
    and return it normalized to bare hex."""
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


def _parse_instant(raw: str, *, context: str, field_name: str) -> datetime:
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        raise BundleValidationError(
            f"{context}: field '{field_name}' does not parse as an ISO 8601 date/time: {raw!r}"
        ) from None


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


VERIFICATION_APPROVAL_SCHEMA_VERSION = "1.0"

# The provenance qualifier every covering approval carries while
# OD-010-2 is unsettled (R5.3): the approval event is on record,
# and nothing yet establishes that it is the named human's.
APPROVAL_PROVENANCE_UNAUTHENTICATED = "recorded-but-unauthenticated"

# -- The OD-010-2 gate --------------------------------------------------
#
# OD-010-2 (approver authentication: an offline-verifiable
# attestation, or a ledger-anchored event against the identity
# registry — what makes an approval event the named human's) is an
# open decision gated on a named human. Until it settles, an
# approval's provenance is reported as recorded-but-unauthenticated
# and any coverage resting on it carries that qualifier. This
# constant is the gate, in code, the way OD_009_1_SETTLED and
# OD_010_1_SETTLED are for their decisions: the authentication
# mechanism, when the decision lands, is what flips it.
OD_010_2_SETTLED = False


def approval_provenance() -> str | None:
    """The provenance a covering approval is *credited* with under
    the OD-010-2 gate: recorded-but-unauthenticated until the
    decision settles; None (no qualifier needed) once approvals can
    be reported as authenticated."""
    if OD_010_2_SETTLED:
        return None
    return APPROVAL_PROVENANCE_UNAUTHENTICATED


@dataclass(frozen=True, slots=True)
class VerificationApproval:
    """A sealed approval record (Spec 010 R5, schema v1).

    Frozen: an approval is never edited after the fact. A later
    approval supersedes an earlier one only by pointing at its
    ``approval_id``; the earlier approval is left byte-identical.
    """

    approval_id: str
    requirement_id: str
    method: str
    rationale: str
    scope: str
    approver: str
    evidence_ref: str
    approved_at: str
    producer: Producer
    supersedes: str | None = None
    seal: str | None = None
    schema_version: str = VERIFICATION_APPROVAL_SCHEMA_VERSION

    _REQUIRED = (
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
    )
    _FIELDS = frozenset(_REQUIRED) | {"supersedes", "seal"}

    # -- sealing -----------------------------------------------------

    def content_dict(self) -> dict[str, Any]:
        """The approval's content: everything the seal covers (the
        seal itself is the one field it cannot cover)."""
        out: dict[str, Any] = {
            "schema_version": self.schema_version,
            "approval_id": self.approval_id,
            "requirement_id": self.requirement_id,
            "method": self.method,
            "rationale": self.rationale,
            "scope": self.scope,
            "approver": self.approver,
            "evidence_ref": self.evidence_ref,
            "approved_at": self.approved_at,
            "producer": self.producer.to_dict(),
        }
        if self.supersedes is not None:
            out["supersedes"] = self.supersedes
        return out

    def compute_seal(self) -> str:
        """The content hash this approval seals under (R5.1)."""
        return _seal_of(self.content_dict())

    def verify_seal(self) -> bool | None:
        """True when a carried seal recomputes; False when it does
        not (tampering); None when the approval carries no seal."""
        if self.seal is None:
            return None
        return self.seal == self.compute_seal()

    def sealed_dict(self) -> dict[str, Any]:
        """The approval as a document, with its seal attached."""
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
    def from_dict(
        cls, value: Any, *, context: str = "verification approval"
    ) -> VerificationApproval:
        if not isinstance(value, dict):
            raise BundleValidationError(
                f"{context}: verification approval must be an object, got {type(value).__name__}"
            )
        _check_unknown_fields(value, set(cls._FIELDS), context)
        # R5.1: an approval missing a field is malformed, loudly —
        # every missing required field is named, not just the first
        # found. A rationale with no approver is not an approval
        # with a gap in it; it is not an approval (R5.2).
        missing = [name for name in cls._REQUIRED if name not in value]
        if missing:
            raise BundleValidationError(
                f"{context}: missing required field(s): {', '.join(missing)}"
            )
        schema_version = value["schema_version"]
        if schema_version != VERIFICATION_APPROVAL_SCHEMA_VERSION:
            raise BundleValidationError(
                f"{context}: unknown schema_version {schema_version!r}; "
                f"this loader supports {VERIFICATION_APPROVAL_SCHEMA_VERSION!r}"
            )
        approval_id = _str_field(
            value, "approval_id", context=context, required=True, non_empty=True
        )
        method = _str_field(value, "method", context=context, required=True, non_empty=True)
        if method.strip().casefold() == "manual":
            raise BundleValidationError(
                f"{context}: field 'method' must identify the verification "
                "method; the free-text word 'manual' does not identify one (R5.1)"
            )
        approved_at = _str_field(value, "approved_at", context=context, required=True)
        _parse_instant(approved_at, context=context, field_name="approved_at")
        producer = Producer.from_dict(value["producer"], context=f"{context} producer")
        if producer.name is None or not producer.name.strip():
            raise BundleValidationError(
                f"{context} producer: field 'name' is required for an approval "
                "record; the no-self-approval rule (R5.2) is decidable only "
                "when the record names who produced the verification"
            )
        supersedes = _opt_str_field(value, "supersedes", context=context)
        if supersedes is not None and supersedes == approval_id:
            raise BundleValidationError(
                f"{context}: field 'supersedes' points at the approval itself "
                f"({approval_id!r}); an approval supersedes an earlier one, "
                "never itself"
            )
        seal = value.get("seal")
        if seal is not None:
            seal = _sha256_field(seal, context=context, field_name="seal")
        return cls(
            approval_id=approval_id,
            requirement_id=_str_field(
                value, "requirement_id", context=context, required=True, non_empty=True
            ),
            method=method,
            rationale=_str_field(
                value, "rationale", context=context, required=True, non_empty=True
            ),
            scope=_str_field(value, "scope", context=context, required=True, non_empty=True),
            approver=_str_field(value, "approver", context=context, required=True, non_empty=True),
            evidence_ref=_str_field(
                value, "evidence_ref", context=context, required=True, non_empty=True
            ),
            approved_at=approved_at,
            producer=producer,
            supersedes=supersedes,
            seal=seal,
            schema_version=schema_version,
        )


class DuplicateApprovalError(ValueError):
    """A replayed or rewritten approval was offered to the book."""


@dataclass(slots=True)
class VerificationApprovalBook:
    """The append-only collection of approval records (R5.1).

    Approvals enter by seal and are never edited or removed.
    Offering the same sealed bytes twice is a replay: refused, so
    one approval cannot be counted twice. Offering the same
    ``approval_id`` under different bytes is a rewrite attempt:
    refused. An approval may supersede an earlier one only by
    pointing at its id; the earlier approval is left byte-identical.
    """

    _by_seal: dict[str, VerificationApproval] = field(default_factory=dict)
    _by_id: dict[str, VerificationApproval] = field(default_factory=dict)
    _order: list[str] = field(default_factory=list)

    def add(self, approval: VerificationApproval) -> str:
        """Append ``approval``; returns its seal. Raises
        :class:`DuplicateApprovalError` on a replay or a rewrite,
        and :class:`BundleValidationError` when a carried seal does
        not recompute or a supersedes pointer dangles."""
        seal = approval.compute_seal()
        if approval.seal is not None and approval.seal != seal:
            raise BundleValidationError(
                f"verification approval {approval.approval_id!r}: carried seal "
                "does not recompute from the approval's content; the approval "
                "was altered after sealing"
            )
        if seal in self._by_seal:
            raise DuplicateApprovalError(
                f"verification approval {approval.approval_id!r} is a replay: "
                f"seal {seal} is already in the book; an approval is counted once"
            )
        existing = self._by_id.get(approval.approval_id)
        if existing is not None:
            raise DuplicateApprovalError(
                f"approval_id {approval.approval_id!r} is already in the book "
                "under a different seal; approvals are append-only and cannot "
                "be rewritten — supersede it with a new approval_id instead"
            )
        if approval.supersedes is not None and approval.supersedes not in self._by_id:
            raise BundleValidationError(
                f"verification approval {approval.approval_id!r}: supersedes "
                f"points at unknown approval {approval.supersedes!r}"
            )
        self._by_seal[seal] = approval
        self._by_id[approval.approval_id] = approval
        self._order.append(seal)
        return seal

    def __len__(self) -> int:
        return len(self._order)

    def __contains__(self, seal: str) -> bool:
        return seal in self._by_seal

    def get(self, approval_id: str) -> VerificationApproval | None:
        return self._by_id.get(approval_id)

    def approvals(self) -> list[VerificationApproval]:
        """Every approval, in the order it was appended."""
        return [self._by_seal[seal] for seal in self._order]

    def superseded_by(self, approval_id: str) -> VerificationApproval | None:
        """The later approval that supersedes ``approval_id``, if
        one has been appended."""
        for approval in self._by_id.values():
            if approval.supersedes == approval_id:
                return approval
        return None


# -- Coverage: whether an approval counts (R5.2, R5.3) -------------------


@dataclass(frozen=True, slots=True)
class ApprovalEvaluation:
    """One approval judged for coverage: whether it covers the
    requirement it names, the reasons, and — when it covers — the
    provenance qualifier the coverage carries (R5.3)."""

    approval_id: str
    requirement_id: str
    covers: bool
    reasons: tuple[str, ...] = ()
    provenance: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "approval_id": self.approval_id,
            "requirement_id": self.requirement_id,
            "covers": self.covers,
            "reasons": list(self.reasons),
        }
        if self.provenance is not None:
            out["provenance"] = self.provenance
        return out


@dataclass(frozen=True, slots=True)
class ApprovalAttempt:
    """An approval that does not cover, noted with its reasons
    (R5.2): the requirement it named stays uncovered, and the
    attempt is part of the report, not a silent drop."""

    requirement_id: str
    approval_id: str
    reasons: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "requirement_id": self.requirement_id,
            "approval_id": self.approval_id,
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True, slots=True)
class ApprovalCoverage:
    """The coverage judgment over a presented set of approvals:
    the requirements a covering approval names, every evaluation,
    the failed attempts, and the provenance qualifier any coverage
    in the set carries (None when nothing covers, or when
    OD-010-2 has settled)."""

    covered_requirement_ids: tuple[str, ...]
    evaluations: tuple[ApprovalEvaluation, ...]
    attempts: tuple[ApprovalAttempt, ...]
    provenance: str | None = None


def evaluate_approval(
    approval: VerificationApproval, *, superseded_by: str | None = None
) -> ApprovalEvaluation:
    """Judge one approval for coverage (R5.2, R5.3).

    ``superseded_by``: the id of a presented successor pointing at
    this approval, when one exists. Tamper detection precedes every
    other judgment: a seal that does not recompute ends the
    evaluation, because no other field of such a record can be
    trusted. The remaining refusals accumulate — a superseded
    self-approval by an agent carries all three reasons.
    """
    if approval.seal is not None and not approval.verify_seal():
        return ApprovalEvaluation(
            approval_id=approval.approval_id,
            requirement_id=approval.requirement_id,
            covers=False,
            reasons=(
                "the approval's seal does not recompute from its content; "
                "the record was altered after sealing, and no coverage "
                "rests on a tampered approval",
            ),
        )
    reasons: list[str] = []
    if superseded_by is not None:
        reasons.append(
            f"superseded by approval {superseded_by!r}; a superseded "
            "approval does not cover — its successor is the latest word"
        )
    producer_name = approval.producer.name
    if producer_name is None or not producer_name.strip():
        reasons.append(
            "the record names no producer, so the approver's distinctness "
            "from the producer cannot be established; an approval that "
            "cannot establish it does not cover (R5.2)"
        )
    elif approval.approver.strip().casefold() == producer_name.strip().casefold():
        reasons.append(
            f"the approver {approval.approver!r} is the record's producer; "
            "self-approval does not cover (R5.2)"
        )
    if approval.producer.producer_class is ProducerClass.AGENT_ASSERTED:
        reasons.append(
            "the approval is agent-asserted: its approver identity is "
            "itself only asserted by the producing agent, and an "
            "agent-asserted approval does not cover (R5.2)"
        )
    if reasons:
        return ApprovalEvaluation(
            approval_id=approval.approval_id,
            requirement_id=approval.requirement_id,
            covers=False,
            reasons=tuple(reasons),
        )
    return ApprovalEvaluation(
        approval_id=approval.approval_id,
        requirement_id=approval.requirement_id,
        covers=True,
        reasons=(
            "covered by an approved non-test verification: the approver "
            "is distinct from the producer and the approval is not "
            "agent-asserted",
        ),
        provenance=approval_provenance(),
    )


def approval_coverage(approvals: Iterable[VerificationApproval]) -> ApprovalCoverage:
    """Judge a presented set of approvals (R5): which requirements
    a covering approval names, and which approvals are attempts
    that do not cover, with their reasons.

    Supersession is judged within the presented set: an approval
    is superseded when another presented approval points at it.
    Presented alone, an earlier approval is judged on its own
    merits — the same presented-set discipline Spec 009's outcome
    composition applies to records.
    """
    presented = list(approvals)
    successor_of: dict[str, str] = {}
    for approval in presented:
        if approval.supersedes is not None:
            successor_of[approval.supersedes] = approval.approval_id
    evaluations = tuple(
        evaluate_approval(approval, superseded_by=successor_of.get(approval.approval_id))
        for approval in presented
    )
    covered = tuple(
        sorted({evaluation.requirement_id for evaluation in evaluations if evaluation.covers})
    )
    attempts = tuple(
        sorted(
            (
                ApprovalAttempt(
                    requirement_id=evaluation.requirement_id,
                    approval_id=evaluation.approval_id,
                    reasons=evaluation.reasons,
                )
                for evaluation in evaluations
                if not evaluation.covers
            ),
            key=lambda attempt: (attempt.requirement_id, attempt.approval_id),
        )
    )
    provenance = approval_provenance() if covered else None
    return ApprovalCoverage(
        covered_requirement_ids=covered,
        evaluations=evaluations,
        attempts=attempts,
        provenance=provenance,
    )
