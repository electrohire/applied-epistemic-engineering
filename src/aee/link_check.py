"""Link resolution, integrity findings, and coverage reporting
(Spec 010 R2, R3, R4, and the R6 freshness rule).

Phase 1 (:mod:`aee.test_inventory`) gave the engine a discovered,
managed inventory of the tests a project actually has. This module
judges a declared requirement scope against that inventory:

- R2 — resolution. Every declared requirement-to-test link resolves
  to exactly one state: **resolved** (the ID names exactly one
  inventoried test), **missing** (it names none), **ambiguous** (it
  names more than one), **broken** (it resolved, but the test's file
  or content no longer matches the inventory entry it resolved
  against), or **unknown** (the R6.2 freshness default, below).
  Links are many-to-many: one test may serve several requirements
  and one requirement may name several tests, and neither direction
  is an error — sharing is reported as fact, never folded into a
  per-requirement pass.

- R3 — integrity findings. Duplicate IDs on the declaration side and
  the discovery side, links to files or IDs the inventory does not
  contain, each reported deterministically with both locations
  named — never a silent first-wins or last-wins. Inventory diffing
  (:func:`diff_inventories`) judges renames and deletions between
  two inventories: a vanished ID with no successor is **deleted**;
  a vanished ID with a new ID at the same location or with matching
  content is a **rename candidate**, reported as a candidate with
  its basis. A rename candidate is never silently re-linked: the
  requirement's link stays broken or missing until a human or a
  fresh declaration re-points it.

- R4 — orphans and uncovered, separately. The report carries two
  distinct sections: unlinked managed tests (inventoried tests no
  accepted requirement links to) and uncovered accepted requirements
  (no resolved link and no approved non-test verification). Neither
  is folded into the other, into the gap register's open count, or
  into a single coverage number. An incomplete inventory (R1.3)
  makes coverage **unknown**, never clean: the report states that
  its orphan and uncovered sections are lower bounds, in those
  words.

- R6 — the vocabularies stay separate. :class:`LinkState` is this
  spec's vocabulary, not Spec 009's execution outcomes: a resolved
  link does not upgrade an execution outcome, and a
  ``verified_passing`` outcome does not repair a broken link.
  Freshness integrates by carrying provenance, not by merging
  judgments: the report names the inventory's code revision and the
  checkout's, and where the two differ, links touching changed paths
  are **unknown** — never resolved on the strength of a stale
  inventory. (Two words, ``missing`` and ``unknown``, appear in both
  vocabularies because both specs name them; they are distinct
  types in distinct modules and are never substituted for one
  another.)

Design points the spec leaves implicit, resolved here the way
Spec 009 and Spec 010 Phase 1 resolved their analogues:

- The declared requirement scope is a versioned, strictly loaded
  document (:class:`RequirementScope`), mirroring the inventory's
  loading discipline: the spec names the declaration forms (the
  verification matrix; a claims bundle's accepted claims) but no
  document shape, and the check needs one inspectable input.
  Parsing matrices stays with :mod:`aee.gaps` — gap-register
  integration is Phase 4; this module reads declarations, and
  ``gaps.py`` behavior is unchanged.

- R2.2 and R3.1 are reconciled on duplicates: a test ID declared by
  several *distinct* requirements is sharing (R2.2: fact, reported
  under ``shared_tests``), never a duplicate finding. The R3.1
  duplicate-declared finding covers the cases that are not sharing:
  the same ID declared twice by the *same* requirement, and the
  same requirement ID declared twice in the scope. A duplicated
  requirement is resolved over the union of its declarations —
  nothing is silently dropped, and the finding names both
  declarations; it is never a silent first-wins or last-wins.

- **Broken** is a two-snapshot judgment. Resolution against the
  managed inventory alone yields resolved / missing / ambiguous;
  broken arises only when a *current* inventory is also supplied
  and the entry a link resolved against no longer matches it (the
  test is gone, is no longer unique, or its content hash moved).
  The current inventory never upgrades a state — a link missing
  from the managed inventory stays missing however current reads;
  appearances and disappearances between the two inventories are
  the R3.2 diff's report, not resolution's.

- The R6.2 freshness demotion applies when the report is built
  from the managed inventory against a differing checkout revision
  *without* a current inventory: the changed-path set is then the
  only current-tree evidence, and links touching it are unknown.
  When a current inventory is supplied it is itself the
  current-tree evidence, and drift is measured directly (broken),
  so the demotion does not also fire. Where the revisions differ
  and the changed paths cannot be computed, every link is unknown:
  relevance is unprovable, never assumed — Spec 009 R3.2's
  conservative default, mirrored.

- Approval coverage (R5) is computed from presented approval
  records (:mod:`aee.verification_approval`), never from
  caller-asserted requirement IDs: an approval covers only when
  :func:`aee.verification_approval.approval_coverage` judges it
  covering — seal recomputing, not superseded by a presented
  successor, approver distinct from the producer, producer not
  agent-asserted. A requirement with no resolved link is uncovered
  unless a covering approval names it, in which case the report
  lists it under ``covered_by_approval`` as fact. An approval that
  fails the rules is reported under ``approval_attempts`` with its
  reasons and the requirement stays uncovered (R5.2). Coverage
  resting on approvals carries the recorded-but-unauthenticated
  provenance qualifier while OD-010-2 is unsettled (R5.3), stated
  in ``approval_provenance``. Approval coverage never becomes a
  link state (R6.1): it is reported beside the resolutions, and a
  covered requirement's links resolve exactly as they would
  without it.

- An inventory carrying a seal that does not recompute is refused
  loudly (:class:`BundleValidationError`), the same refusal
  :class:`TestInventoryBook` makes: there is no link state for
  "judged on tampered input", and inventing one would blur R6.1's
  separation.

Phase 4 adds the gap-register bridge (R7.1) and settles OD-010-3:

- :func:`scope_from_gap_register` reads a gap register's rows as a
  declared requirement scope — the register is one of the
  declaration forms R2.1 names (the verification matrix, carried
  into its generated register) — and
  :func:`flag_unresolved_closed_gaps` attaches the R7.1 finding: a
  closed gap whose test no longer resolves is flagged in the link
  report for a human. The register itself is never touched by this
  module: the gap is not erased, not reopened, and — because the
  finding rides in the report — not silently kept clean either.
  ``gaps.py`` behavior is unchanged; the register's own generation
  and closure rules are exactly as they were.

- OD-010-3 is settled in this phase (see the gate constant below
  and ``specs/010-link-integrity/od-010-3-addendum.md``): link
  state stays an engine-side report and does not join the Spec 009
  evaluator contract. No contract field is invented for it (R8.2).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any

from aee.gaps import GapRegister
from aee.model import BundleValidationError, suggest_field_name
from aee.test_inventory import InventoryEntry, TestInventory
from aee.verification_approval import ApprovalAttempt, VerificationApproval, approval_coverage


# Strict-loading helpers, mirroring the Spec 002 FR-1 error shapes in
# aee.test_inventory (same messages: a missing field is named, an
# unknown field is named with a did-you-mean hint). Local for the
# same reason test_inventory's are.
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


def _normalize_path(path: str) -> str:
    """The execution checker's normalization, mirrored: POSIX
    separators, no leading ``./``, no trailing slash."""
    normalized = path.replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized.rstrip("/")


def _id_path(test_id: str) -> str:
    """The file portion of a nodeid-shaped test ID: everything
    before the first ``::`` (the whole string when there is none)."""
    return _normalize_path(test_id.partition("::")[0])


REQUIREMENT_SCOPE_SCHEMA_VERSION = "1.0"

# Finding kinds (R3.1). A finding is a deterministic report entry
# with both locations named, never a silent resolution.
DUPLICATE_DECLARED_ID = "duplicate_declared_id"
DUPLICATE_REQUIREMENT_ID = "duplicate_requirement_id"
DUPLICATE_DISCOVERED_ID = "duplicate_discovered_id"
LINK_FILE_NOT_IN_INVENTORY = "link_file_not_in_inventory"
LINK_ID_NOT_IN_INVENTORY = "link_id_not_in_inventory"

# The R7.1 finding kind (Phase 4): a gap register's closed gap whose
# test no longer resolves against the managed inventory.
CLOSED_GAP_TEST_UNRESOLVED = "closed_gap_test_unresolved"

# -- The OD-010-3 gate --------------------------------------------------
#
# OD-010-3 (whether per-requirement link state joins the Spec 009
# evaluator contract as a new contract version, or stays an
# engine-side report in this spec) is SETTLED in this phase, the way
# OD-009-2 was settled in the evaluator's own change: link state
# stays an engine-side report. It does not join the
# ``aee.execution-evidence`` contract, and this spec invents no
# field the contract does not have (R8.2). The rationale, in brief:
# the contract carries per-requirement *execution* outcomes for
# evaluator composition, and R6.1 forbids merging the two
# vocabularies — a combined envelope would put them in one document
# and invite exactly the substitution R6.1 prohibits; the contract
# is a released, strictly loaded surface the evaluator validates in
# three implementations, and a new version is a cost every consumer
# pays for data no consumer requests (nothing in the evaluator's
# phase model gates on link integrity; the check is a repository
# judgment the engine's own CLI makes); and the decision is
# reversible — a future consumer (the extension preflight is the
# plausible one) can publish a new contract version then, settled
# in the evaluator's own change as OD-009-2 was. The full record is
# specs/010-link-integrity/od-010-3-addendum.md. This constant is
# the gate, in code, the way OD_010_1_SETTLED and OD_010_2_SETTLED
# are for their decisions: a contract change is what flips it.
OD_010_3_SETTLED = True

# Rename-candidate bases (R3.2).
SAME_LOCATION = "same_location"
MATCHING_CONTENT = "matching_content"

# Coverage states (R4.2): an incomplete inventory makes coverage
# unknown, not clean.
COVERAGE_KNOWN = "known"
COVERAGE_UNKNOWN = "unknown"


# -- The declared requirement scope (R2.1) -------------------------------


@dataclass(frozen=True, slots=True)
class RequirementDeclaration:
    """One accepted requirement and the test IDs it declares.

    Duplicates are preserved, here as in the inventory: the same
    test ID declared twice by this requirement, and this requirement
    declared twice in the scope, are Phase 2 findings (R3.1), and
    dropping one at load would be a silent partial of another kind.
    """

    requirement_id: str
    test_ids: tuple[str, ...] = ()

    _REQUIRED = ("requirement_id", "test_ids")
    _FIELDS = frozenset(_REQUIRED)

    def to_dict(self) -> dict[str, Any]:
        return {"requirement_id": self.requirement_id, "test_ids": list(self.test_ids)}

    @classmethod
    def from_dict(cls, value: Any, *, context: str) -> RequirementDeclaration:
        if not isinstance(value, dict):
            raise BundleValidationError(
                f"{context}: requirement declaration must be an object, got {type(value).__name__}"
            )
        _check_unknown_fields(value, set(cls._FIELDS), context)
        missing = [name for name in cls._REQUIRED if name not in value]
        if missing:
            raise BundleValidationError(
                f"{context}: missing required field(s): {', '.join(missing)}"
            )
        test_ids = _str_list_field(value, "test_ids", context=context)
        for test_id in test_ids:
            if not test_id.strip():
                raise BundleValidationError(
                    f"{context}: field 'test_ids' must list non-empty test ID "
                    f"strings; found {test_id!r}"
                )
        return cls(
            requirement_id=_str_field(
                value, "requirement_id", context=context, required=True, non_empty=True
            ),
            test_ids=tuple(test_ids),
        )


@dataclass(frozen=True, slots=True)
class RequirementScope:
    """The declared accepted-requirement scope (R2.1): the set of
    requirements whose links the link check is responsible for, each
    with the test IDs it declares. A versioned document, strictly
    loaded under the Spec 002 FR-1 rules, like the inventory it is
    checked against."""

    requirements: tuple[RequirementDeclaration, ...]
    schema_version: str = REQUIREMENT_SCOPE_SCHEMA_VERSION

    _REQUIRED = ("schema_version", "requirements")
    _FIELDS = frozenset(_REQUIRED)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "requirements": [declaration.to_dict() for declaration in self.requirements],
        }

    @classmethod
    def from_dict(cls, value: Any, *, context: str = "requirement scope") -> RequirementScope:
        if not isinstance(value, dict):
            raise BundleValidationError(
                f"{context}: requirement scope must be an object, got {type(value).__name__}"
            )
        _check_unknown_fields(value, set(cls._FIELDS), context)
        missing = [name for name in cls._REQUIRED if name not in value]
        if missing:
            raise BundleValidationError(
                f"{context}: missing required field(s): {', '.join(missing)}"
            )
        schema_version = value["schema_version"]
        if schema_version != REQUIREMENT_SCOPE_SCHEMA_VERSION:
            raise BundleValidationError(
                f"{context}: unknown schema_version {schema_version!r}; "
                f"this loader supports {REQUIREMENT_SCOPE_SCHEMA_VERSION!r}"
            )
        raw = value["requirements"]
        if not isinstance(raw, list):
            raise BundleValidationError(
                f"{context}: field 'requirements' must be a list, got {type(raw).__name__}"
            )
        return cls(
            requirements=tuple(
                RequirementDeclaration.from_dict(item, context=f"{context} requirements[{index}]")
                for index, item in enumerate(raw)
            ),
            schema_version=schema_version,
        )


# -- Resolution (R2) and the report (R4) ---------------------------------


class LinkState(StrEnum):
    """R2.1's resolution states, plus R6.2's freshness default.

    This is Spec 010's vocabulary, deliberately a different type
    from Spec 009's ``ExecutionOutcome`` (R6.1): the two are never
    merged, rescaled, or substituted for one another.
    """

    RESOLVED = "resolved"
    MISSING = "missing"
    AMBIGUOUS = "ambiguous"
    BROKEN = "broken"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class LinkResolution:
    """One declared link's resolution: the requirement, the test ID
    it declared, the state, the reasons, and the inventory entries
    the ID matched (none for missing, one for resolved or broken,
    several for ambiguous)."""

    requirement_id: str
    test_id: str
    state: LinkState
    reasons: tuple[str, ...] = ()
    matched_entries: tuple[InventoryEntry, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "requirement_id": self.requirement_id,
            "test_id": self.test_id,
            "state": self.state.value,
            "reasons": list(self.reasons),
            "matched_entries": [entry.to_dict() for entry in self.matched_entries],
        }


@dataclass(frozen=True, slots=True)
class LinkFinding:
    """One integrity finding (R3): its kind, a message, and the
    locations it names. Findings are results, reported
    deterministically — never warnings, never silent resolutions."""

    kind: str
    message: str
    requirement_id: str | None = None
    test_id: str | None = None
    locations: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": self.kind, "message": self.message}
        if self.requirement_id is not None:
            out["requirement_id"] = self.requirement_id
        if self.test_id is not None:
            out["test_id"] = self.test_id
        out["locations"] = list(self.locations)
        return out


@dataclass(frozen=True, slots=True)
class SharedTest:
    """A test declared by more than one requirement (R2.2): sharing
    modeled as fact, with the requirements that share it."""

    test_id: str
    requirement_ids: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {"test_id": self.test_id, "requirement_ids": list(self.requirement_ids)}


@dataclass(frozen=True, slots=True)
class LinkReport:
    """The deterministic link report: provenance (the inventory's
    identity and revision, the checkout's), every link's resolution,
    the integrity findings, and the two R4 sections — unlinked
    managed tests and uncovered accepted requirements — kept
    distinct, with the coverage state R4.2 requires. Approval
    coverage (R5) rides beside them as fact: the requirements a
    covering approval names, the failed approval attempts with
    their reasons, and the provenance qualifier the coverage
    carries while OD-010-2 is unsettled."""

    inventory_id: str
    inventory_revision: str
    inventory_complete: bool
    checkout_revision: str | None
    coverage: str
    coverage_note: str
    resolutions: tuple[LinkResolution, ...]
    findings: tuple[LinkFinding, ...]
    unlinked_managed_tests: tuple[str, ...]
    uncovered_requirements: tuple[str, ...]
    covered_by_approval: tuple[str, ...] = ()
    shared_tests: tuple[SharedTest, ...] = ()
    current_inventory_id: str | None = None
    approval_attempts: tuple[ApprovalAttempt, ...] = ()
    approval_provenance: str | None = None

    def resolutions_for(self, requirement_id: str) -> tuple[LinkResolution, ...]:
        """Every resolution for one requirement, in report order."""
        return tuple(r for r in self.resolutions if r.requirement_id == requirement_id)

    def to_dict(self) -> dict[str, Any]:
        return {
            "inventory_id": self.inventory_id,
            "inventory_revision": self.inventory_revision,
            "inventory_complete": self.inventory_complete,
            "checkout_revision": self.checkout_revision,
            "current_inventory_id": self.current_inventory_id,
            "coverage": self.coverage,
            "coverage_note": self.coverage_note,
            "resolutions": [resolution.to_dict() for resolution in self.resolutions],
            "findings": [finding.to_dict() for finding in self.findings],
            "unlinked_managed_tests": list(self.unlinked_managed_tests),
            "uncovered_requirements": list(self.uncovered_requirements),
            "covered_by_approval": list(self.covered_by_approval),
            "approval_attempts": [attempt.to_dict() for attempt in self.approval_attempts],
            "approval_provenance": self.approval_provenance,
            "shared_tests": [shared.to_dict() for shared in self.shared_tests],
        }


def check_links(
    scope: RequirementScope,
    inventory: TestInventory,
    *,
    current: TestInventory | None = None,
    checkout_revision: str | None = None,
    changed_paths: Iterable[str] | None = None,
    approvals: Iterable[VerificationApproval] = (),
) -> LinkReport:
    """Resolve ``scope``'s declared links against ``inventory`` and
    build the link report (R2, R3.1, R4, R6.2).

    ``current``: a later inventory of the same scope, when one is
    supplied, is the current-tree evidence for the broken judgment —
    it can demote a resolved link to broken and never upgrades any
    state. ``checkout_revision`` / ``changed_paths``: the R6.2
    freshness inputs, used only when no current inventory is
    supplied; ``changed_paths=None`` with a differing checkout
    revision means the diff could not be computed, and every link
    is unknown. ``approvals``: approval records for approved
    non-test verification (R5); coverage is computed from the
    records by :func:`aee.verification_approval.approval_coverage`,
    never taken from caller assertion.

    Raises :class:`BundleValidationError` when an inventory carries
    a seal that does not recompute.
    """
    _refuse_unsealed_tampering(inventory, role="managed")
    if current is not None:
        _refuse_unsealed_tampering(current, role="current")

    declarations = _merged_declarations(scope)
    by_id = _entries_by_id(inventory)
    inventory_paths = _paths_of(by_id)
    current_by_id = _entries_by_id(current) if current is not None else {}
    changed = (
        {_normalize_path(path) for path in changed_paths} if changed_paths is not None else None
    )
    stale = (
        current is None
        and checkout_revision is not None
        and checkout_revision != inventory.code_revision
    )

    findings: list[LinkFinding] = []
    findings.extend(_declaration_findings(scope))
    findings.extend(_discovery_findings(inventory))

    resolutions: list[LinkResolution] = []
    for requirement_id in sorted(declarations):
        for test_id in sorted(set(declarations[requirement_id])):
            resolution = _resolve_link(
                requirement_id,
                test_id,
                by_id.get(test_id, ()),
                current_by_id.get(test_id, ()) if current is not None else None,
                inventory=inventory,
                checkout_revision=checkout_revision,
                changed=changed,
                stale=stale,
            )
            resolutions.append(resolution)
            if resolution.state is LinkState.MISSING:
                findings.append(_missing_finding(requirement_id, test_id, inventory_paths))

    declared_ids = {test_id for ids in declarations.values() for test_id in ids}
    resolved_requirements = {
        resolution.requirement_id
        for resolution in resolutions
        if resolution.state is LinkState.RESOLVED
    }
    coverage_result = approval_coverage(approvals)
    approval_set = set(coverage_result.covered_requirement_ids)
    covered_by_approval = tuple(
        sorted(
            requirement_id
            for requirement_id in declarations
            if requirement_id in approval_set and requirement_id not in resolved_requirements
        )
    )
    uncovered = tuple(
        sorted(
            requirement_id
            for requirement_id in declarations
            if requirement_id not in resolved_requirements and requirement_id not in approval_set
        )
    )
    # Failed approvals against requirements in this scope are noted
    # in the report (R5.2); approvals naming requirements outside
    # the declared scope are not this report's business.
    report_attempts = tuple(
        attempt for attempt in coverage_result.attempts if attempt.requirement_id in declarations
    )
    report_provenance = coverage_result.provenance if covered_by_approval else None
    unlinked = tuple(sorted(set(by_id) - declared_ids))
    shared = tuple(
        SharedTest(test_id=test_id, requirement_ids=requirement_ids)
        for test_id, requirement_ids in sorted(_shared_tests(declarations).items())
    )

    if inventory.complete:
        coverage = COVERAGE_KNOWN
        coverage_note = (
            "the inventory is complete; the unlinked managed tests and "
            "uncovered requirements sections are exact against it"
        )
    else:
        coverage = COVERAGE_UNKNOWN
        coverage_note = (
            "coverage is unknown: this report was built on an incomplete "
            "inventory (R1.3), so the unlinked managed tests and uncovered "
            "requirements sections are lower bounds"
        )

    findings.sort(
        key=lambda finding: (
            finding.kind,
            finding.test_id or "",
            finding.requirement_id or "",
            finding.locations,
        )
    )
    return LinkReport(
        inventory_id=inventory.inventory_id,
        inventory_revision=inventory.code_revision,
        inventory_complete=inventory.complete,
        checkout_revision=checkout_revision,
        coverage=coverage,
        coverage_note=coverage_note,
        resolutions=tuple(resolutions),
        findings=tuple(findings),
        unlinked_managed_tests=unlinked,
        uncovered_requirements=uncovered,
        covered_by_approval=covered_by_approval,
        shared_tests=shared,
        current_inventory_id=current.inventory_id if current is not None else None,
        approval_attempts=report_attempts,
        approval_provenance=report_provenance,
    )


def _refuse_unsealed_tampering(inventory: TestInventory, *, role: str) -> None:
    if inventory.seal is not None and not inventory.verify_seal():
        raise BundleValidationError(
            f"link check: the {role} inventory {inventory.inventory_id!r} carries "
            "a seal that does not recompute from its content; the inventory was "
            "altered after sealing, and no link is judged on tampered input"
        )


def _entries_by_id(inventory: TestInventory) -> dict[str, tuple[InventoryEntry, ...]]:
    by_id: dict[str, list[InventoryEntry]] = {}
    for entry in inventory.entries:
        by_id.setdefault(entry.test_id, []).append(entry)
    return {test_id: tuple(entries) for test_id, entries in by_id.items()}


def _merged_declarations(scope: RequirementScope) -> dict[str, tuple[str, ...]]:
    """Requirement ID -> its declared test IDs, in declaration
    order. A requirement declared twice contributes the union of
    its declarations (the duplication is a finding, never a silent
    first-wins or last-wins)."""
    merged: dict[str, list[str]] = {}
    for declaration in scope.requirements:
        merged.setdefault(declaration.requirement_id, []).extend(declaration.test_ids)
    return {requirement_id: tuple(ids) for requirement_id, ids in merged.items()}


def _shared_tests(declarations: dict[str, tuple[str, ...]]) -> dict[str, tuple[str, ...]]:
    """Test IDs declared by more than one distinct requirement."""
    declared_by: dict[str, set[str]] = {}
    for requirement_id, test_ids in declarations.items():
        for test_id in set(test_ids):
            declared_by.setdefault(test_id, set()).add(requirement_id)
    return {
        test_id: tuple(sorted(requirement_ids))
        for test_id, requirement_ids in declared_by.items()
        if len(requirement_ids) > 1
    }


def _declaration_findings(scope: RequirementScope) -> list[LinkFinding]:
    findings: list[LinkFinding] = []
    declaration_indexes: dict[str, list[int]] = {}
    for index, declaration in enumerate(scope.requirements):
        declaration_indexes.setdefault(declaration.requirement_id, []).append(index)
        positions: dict[str, list[int]] = {}
        for position, test_id in enumerate(declaration.test_ids):
            positions.setdefault(test_id, []).append(position)
        for test_id, places in positions.items():
            if len(places) > 1:
                findings.append(
                    LinkFinding(
                        kind=DUPLICATE_DECLARED_ID,
                        message=(
                            f"test ID {test_id!r} is declared {len(places)} times by "
                            f"requirement {declaration.requirement_id!r}; a duplicate "
                            "declaration is a finding, never a silent first-wins or "
                            "last-wins"
                        ),
                        requirement_id=declaration.requirement_id,
                        test_id=test_id,
                        locations=tuple(
                            f"requirement {declaration.requirement_id!r} declaration "
                            f"{index + 1}, link {place + 1}"
                            for place in places
                        ),
                    )
                )
    for requirement_id, indexes in declaration_indexes.items():
        if len(indexes) > 1:
            findings.append(
                LinkFinding(
                    kind=DUPLICATE_REQUIREMENT_ID,
                    message=(
                        f"requirement {requirement_id!r} is declared {len(indexes)} "
                        "times in the scope; its links are resolved over the union "
                        "of its declarations, and the duplication is a finding, "
                        "never a silent first-wins or last-wins"
                    ),
                    requirement_id=requirement_id,
                    locations=tuple(f"declaration {index + 1}" for index in indexes),
                )
            )
    return findings


def _discovery_findings(inventory: TestInventory) -> list[LinkFinding]:
    findings: list[LinkFinding] = []
    for test_id, entries in sorted(_entries_by_id(inventory).items()):
        if len(entries) > 1:
            findings.append(
                LinkFinding(
                    kind=DUPLICATE_DISCOVERED_ID,
                    message=(
                        f"test ID {test_id!r} was discovered {len(entries)} times in "
                        f"inventory {inventory.inventory_id!r}; links to it are "
                        "ambiguous, and the duplication is a finding with both "
                        "locations named"
                    ),
                    test_id=test_id,
                    locations=tuple(f"{entry.path}:{entry.line}" for entry in entries),
                )
            )
    return findings


def _missing_finding(requirement_id: str, test_id: str, inventory_paths: set[str]) -> LinkFinding:
    path = _id_path(test_id)
    if path in inventory_paths:
        return LinkFinding(
            kind=LINK_ID_NOT_IN_INVENTORY,
            message=(
                f"link from requirement {requirement_id!r} names test ID "
                f"{test_id!r}, which exists nowhere in the inventory, though "
                f"its file {path!r} does"
            ),
            requirement_id=requirement_id,
            test_id=test_id,
            locations=(f"declared by requirement {requirement_id!r}",),
        )
    return LinkFinding(
        kind=LINK_FILE_NOT_IN_INVENTORY,
        message=(
            f"link from requirement {requirement_id!r} names test ID {test_id!r} "
            f"in file {path!r}, which does not exist in the inventory"
        ),
        requirement_id=requirement_id,
        test_id=test_id,
        locations=(f"declared by requirement {requirement_id!r}",),
    )


def _paths_of(by_id: dict[str, tuple[InventoryEntry, ...]]) -> set[str]:
    return {_normalize_path(entry.path) for entries in by_id.values() for entry in entries}


def _resolve_link(
    requirement_id: str,
    test_id: str,
    matched: tuple[InventoryEntry, ...],
    current_matched: tuple[InventoryEntry, ...] | None,
    *,
    inventory: TestInventory,
    checkout_revision: str | None,
    changed: set[str] | None,
    stale: bool,
) -> LinkResolution:
    """One link's resolution. ``current_matched`` is None when no
    current inventory was supplied, else the current inventory's
    entries for this ID (possibly empty)."""
    state: LinkState
    reasons: tuple[str, ...]
    if not matched:
        state = LinkState.MISSING
        reasons = (f"test ID {test_id!r} names no test in inventory {inventory.inventory_id!r}",)
    elif len(matched) > 1:
        state = LinkState.AMBIGUOUS
        reasons = (
            f"test ID {test_id!r} names {len(matched)} inventoried tests; "
            "a link must name exactly one",
        )
    else:
        state = LinkState.RESOLVED
        reasons = (f"test ID {test_id!r} names exactly one inventoried test",)

    if state is LinkState.RESOLVED and current_matched is not None:
        state, reasons = _broken_judgment(test_id, matched[0], current_matched)

    if stale:
        demoted = _freshness_demotion(
            test_id,
            matched,
            inventory=inventory,
            checkout_revision=checkout_revision,
            changed=changed,
        )
        if demoted is not None:
            state, reasons = LinkState.UNKNOWN, demoted

    return LinkResolution(
        requirement_id=requirement_id,
        test_id=test_id,
        state=state,
        reasons=reasons,
        matched_entries=matched,
    )


def _broken_judgment(
    test_id: str,
    entry: InventoryEntry,
    current_matched: tuple[InventoryEntry, ...],
) -> tuple[LinkState, tuple[str, ...]]:
    """A resolved link re-judged against the current inventory: the
    entry it resolved against must still match a unique current
    test with the same content, or the link is broken (R2.1)."""
    if not current_matched:
        return LinkState.BROKEN, (
            f"test ID {test_id!r} resolved against {entry.path}:{entry.line}, "
            "but the test no longer appears in the current inventory; its "
            "file or the test itself is gone",
        )
    if len(current_matched) > 1:
        return LinkState.BROKEN, (
            f"test ID {test_id!r} resolved against {entry.path}:{entry.line}, "
            f"but the current inventory carries {len(current_matched)} entries "
            "for it; the entry it resolved against no longer matches a "
            "unique current test",
        )
    current_entry = current_matched[0]
    if current_entry.content_hash != entry.content_hash:
        return LinkState.BROKEN, (
            f"test ID {test_id!r} resolved against {entry.path}:{entry.line}, "
            "but the test's content no longer matches the inventory entry "
            "it resolved against",
        )
    return LinkState.RESOLVED, (
        f"test ID {test_id!r} names exactly one inventoried test, and the "
        "current inventory still matches it",
    )


def _freshness_demotion(
    test_id: str,
    matched: tuple[InventoryEntry, ...],
    *,
    inventory: TestInventory,
    checkout_revision: str | None,
    changed: set[str] | None,
) -> tuple[str, ...] | None:
    """R6.2: the inventory was taken at another revision than the
    checkout's. Returns the unknown reasons when this link touches
    the change (or the change cannot be computed), else None."""
    if changed is None:
        return (
            f"the inventory was taken at revision {inventory.code_revision!r} "
            f"and the checkout is at {checkout_revision!r}, and the changed "
            "paths could not be computed; the link is unknown, never "
            "resolved on the strength of a stale inventory (R6.2)",
        )
    touched = {_normalize_path(entry.path) for entry in matched} or {_id_path(test_id)}
    hits = sorted(touched & changed)
    if not hits:
        return None
    return (
        f"the inventory was taken at revision {inventory.code_revision!r} "
        f"and the checkout is at {checkout_revision!r}; path(s) "
        f"{', '.join(hits)} changed between them, so the link is unknown, "
        "never resolved on the strength of a stale inventory (R6.2)",
    )


# -- Gap-register integration (R7.1) --------------------------------------


def scope_from_gap_register(register: GapRegister) -> RequirementScope:
    """Read a gap register's rows as a declared requirement scope.

    The register is generated from a verification matrix, and the
    matrix is one of the declaration forms R2.1 names: each row
    declares a link from its requirement to its test. The register
    carries that declaration in its entries — the requirement text
    is the identity the register itself keys preservation on beside
    the test ID — so each entry becomes a declaration under its
    requirement text, with rows naming the same requirement merged
    in register order, exactly as a duplicated declaration in a
    scope document is merged by the check (and flagged there).
    Entries naming no test contribute a declaration with no links:
    the requirement is in scope, and uncovered unless an approval
    covers it.
    """
    merged: dict[str, list[str]] = {}
    for entry in register.entries:
        test_ids = merged.setdefault(entry.requirement, [])
        if entry.test_id:
            test_ids.append(entry.test_id)
    return RequirementScope(
        requirements=tuple(
            RequirementDeclaration(requirement_id=requirement, test_ids=tuple(test_ids))
            for requirement, test_ids in merged.items()
        )
    )


def flag_unresolved_closed_gaps(report: LinkReport, register: GapRegister) -> LinkReport:
    """Attach the R7.1 findings to ``report``: one per closed gap in
    ``register`` whose test does not resolve in the report.

    A closed gap is a closure a human (or a passing-string match)
    already recorded. When the test it closed on no longer resolves
    — deleted, renamed, never in the inventory, or not uniquely
    named — the closure's ground is gone, and R7.1 admits exactly
    one treatment: the gap is **flagged** as a finding for a human,
    in the link report. It is never silently reopened (the register
    is not modified; this function reads it) and never silently
    kept clean (the finding is in the report, and the `aee links
    check` exit contract treats it as blocking). A closed gap whose
    test resolves carries no finding; an open gap carries none
    either — it is already open, in the register's own terms.

    Returns a new report; the input report is unchanged.
    """
    resolved_ids = {
        resolution.test_id
        for resolution in report.resolutions
        if resolution.state is LinkState.RESOLVED
    }
    states_by_id: dict[str, list[str]] = {}
    for resolution in report.resolutions:
        states_by_id.setdefault(resolution.test_id, []).append(resolution.state.value)
    findings: list[LinkFinding] = []
    for entry in register.closed_gaps:
        if entry.test_id and entry.test_id in resolved_ids:
            continue
        locations = [f"gap register entry {entry.id}"]
        if entry.closed_at:
            locations.append(f"closed at {entry.closed_at}")
        if not entry.test_id:
            detail = "the entry names no test ID, so no test resolves for it"
        elif entry.test_id in states_by_id:
            states = ", ".join(sorted(set(states_by_id[entry.test_id])))
            detail = (
                f"its link state against inventory {report.inventory_id!r} "
                f"is {states}, not resolved"
            )
        else:
            detail = (
                f"the test is not among the links the checked scope "
                f"declares against inventory {report.inventory_id!r}"
            )
        findings.append(
            LinkFinding(
                kind=CLOSED_GAP_TEST_UNRESOLVED,
                message=(
                    f"gap {entry.id} is closed on test {entry.test_id!r} "
                    f"(requirement: {entry.requirement!r}), but {detail}; "
                    "the closure is flagged for a human — the gap is not "
                    "reopened and the closure is not kept clean (R7.1)"
                ),
                test_id=entry.test_id or None,
                locations=tuple(locations),
            )
        )
    if not findings:
        return report
    merged = tuple(
        sorted(
            (*report.findings, *findings),
            key=lambda finding: (
                finding.kind,
                finding.test_id or "",
                finding.requirement_id or "",
                finding.locations,
            ),
        )
    )
    return replace(report, findings=merged)


# -- Inventory diffing (R3.2) --------------------------------------------


@dataclass(frozen=True, slots=True)
class RenameCandidate:
    """A vanished ID and a new ID that may be its successor, with
    the basis for the candidacy. A candidate is reported, never
    silently re-linked (R3.2)."""

    old_test_id: str
    new_test_id: str
    bases: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "old_test_id": self.old_test_id,
            "new_test_id": self.new_test_id,
            "bases": list(self.bases),
        }


@dataclass(frozen=True, slots=True)
class InventoryDiff:
    """The diff between a prior inventory and the current one
    (R3.2): deletions, additions, content changes, and rename
    candidates. ``prior_id`` is None when the prior side is a
    Spec 009 record's collected inventory (bare test IDs);
    ``prior_content_known`` is then False, and matching-content
    candidates and content changes are not computable from it."""

    prior_id: str | None
    current_id: str
    prior_content_known: bool
    deleted_test_ids: tuple[str, ...]
    added_test_ids: tuple[str, ...]
    changed_test_ids: tuple[str, ...]
    rename_candidates: tuple[RenameCandidate, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "prior_id": self.prior_id,
            "current_id": self.current_id,
            "prior_content_known": self.prior_content_known,
            "deleted_test_ids": list(self.deleted_test_ids),
            "added_test_ids": list(self.added_test_ids),
            "changed_test_ids": list(self.changed_test_ids),
            "rename_candidates": [candidate.to_dict() for candidate in self.rename_candidates],
        }


@dataclass(frozen=True, slots=True)
class _Side:
    """One side of a diff, grouped by test ID: the paths its entries
    sit at, and their content hashes (empty when the side carries
    no content — a collected ID list)."""

    paths: frozenset[str]
    hashes: frozenset[str]


def _side_by_id(entries: Iterable[InventoryEntry]) -> dict[str, _Side]:
    grouped: dict[str, _Side] = {}
    for entry in entries:
        existing = grouped.get(entry.test_id)
        if existing is None:
            grouped[entry.test_id] = _Side(
                paths=frozenset({_normalize_path(entry.path)}),
                hashes=frozenset({entry.content_hash}),
            )
        else:
            grouped[entry.test_id] = _Side(
                paths=existing.paths | {_normalize_path(entry.path)},
                hashes=existing.hashes | {entry.content_hash},
            )
    return grouped


def _diff_sides(
    prior: dict[str, _Side],
    current: dict[str, _Side],
    *,
    prior_id: str | None,
    current_id: str,
    prior_content_known: bool,
) -> InventoryDiff:
    vanished = sorted(set(prior) - set(current))
    appeared = sorted(set(current) - set(prior))
    candidates: list[RenameCandidate] = []
    candidate_old: set[str] = set()
    candidate_new: set[str] = set()
    for old in vanished:
        for new in appeared:
            bases: list[str] = []
            if prior[old].paths & current[new].paths:
                bases.append(SAME_LOCATION)
            if prior_content_known and prior[old].hashes & current[new].hashes:
                bases.append(MATCHING_CONTENT)
            if bases:
                candidates.append(
                    RenameCandidate(old_test_id=old, new_test_id=new, bases=tuple(bases))
                )
                candidate_old.add(old)
                candidate_new.add(new)
    changed: tuple[str, ...] = ()
    if prior_content_known:
        changed = tuple(
            sorted(
                test_id
                for test_id in set(prior) & set(current)
                if prior[test_id].hashes != current[test_id].hashes
            )
        )
    return InventoryDiff(
        prior_id=prior_id,
        current_id=current_id,
        prior_content_known=prior_content_known,
        deleted_test_ids=tuple(test_id for test_id in vanished if test_id not in candidate_old),
        added_test_ids=tuple(test_id for test_id in appeared if test_id not in candidate_new),
        changed_test_ids=changed,
        rename_candidates=tuple(candidates),
    )


def diff_inventories(prior: TestInventory, current: TestInventory) -> InventoryDiff:
    """Diff two managed inventories (R3.2): an ID that vanished
    with no successor is deleted; an ID that vanished while a new
    ID appeared at the same location or with matching content is a
    rename candidate, reported as a candidate with its basis —
    never silently re-linked. A rename candidate does not establish
    that the rename happened: a test renamed and rewritten in the
    same edit may present as delete-plus-add instead."""
    _refuse_unsealed_tampering(prior, role="prior")
    _refuse_unsealed_tampering(current, role="current")
    return _diff_sides(
        _side_by_id(prior.entries),
        _side_by_id(current.entries),
        prior_id=prior.inventory_id,
        current_id=current.inventory_id,
        prior_content_known=True,
    )


def diff_collected_inventory(
    prior_test_ids: Iterable[str], current: TestInventory
) -> InventoryDiff:
    """Diff a Spec 009 record's collected inventory (bare test IDs)
    against the current managed inventory (R3.2). The collected IDs
    carry their location in the ID itself, so same-location rename
    candidates and deletions are computable; they carry no content,
    so matching-content candidates and content changes are not —
    ``prior_content_known`` says so in the result."""
    _refuse_unsealed_tampering(current, role="current")
    prior: dict[str, _Side] = {
        test_id: _Side(paths=frozenset({_id_path(test_id)}), hashes=frozenset())
        for test_id in prior_test_ids
    }
    return _diff_sides(
        prior,
        _side_by_id(current.entries),
        prior_id=None,
        current_id=current.inventory_id,
        prior_content_known=False,
    )
