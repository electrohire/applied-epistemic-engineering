"""The managed test inventory and static discovery (Spec 010 R1).

Until Spec 010, nothing in the engine discovered the tests a project
actually has: the gap register's links are declared strings, never
resolved against the test tree, and the one current-tree test-ID set
the Spec 009 checker consumes is caller-supplied. This module is
Phase 1 of that spec — the inventory itself and its discovery:

- R1.1: a project declares its managed test scope (roots and
  inclusion rules). Discovery produces the managed inventory: a
  versioned document (schema v1) recording the scope declaration,
  the code revision it was taken at, and one entry per test carrying
  a stable identity — the test's ID, its location (path and line),
  and a content hash of the test's source. Loading is strict under
  the Spec 002 FR-1 rules: an unknown field or an unknown
  ``schema_version`` is a loud error, and every missing required
  field is named. Inventories are sealed by their content hash; a
  later inventory supersedes an earlier one only by pointing at it,
  never by editing it (:class:`TestInventoryBook`).
- R1.2: discovery never executes a test. It reads source and parses
  it; it does not run the suite, import a test module, or invoke a
  runner — this module imports no process-spawning machinery at all.
  Whether a runner-collection mode may supplement static discovery
  is OD-010-1, unsettled; until it settles, discovery is static
  only (see the gate constant below).
- R1.3: discovery that cannot complete — an unreadable root, an
  unparseable file, a scope root that escapes the project — yields
  an **incomplete** inventory with the failures named, never a
  silently partial inventory presented as complete. The inventory
  model enforces the pairing: a complete inventory carries no
  failures, and an incomplete one must name at least one.

Resolution of declared links against the inventory (R2), integrity
findings (R3), and orphan/uncovered reporting (R4) are Phase 2; this
module produces the faithful record those judgments read.

Design points the spec leaves implicit, resolved here the way
Spec 009's implementation resolved its analogues:

- An inventory carries an ``inventory_id``: supersede-by-pointer
  needs a stable target to point at, and replay detection needs an
  identity distinct from the seal (the same bytes re-presented are
  the same inventory; the same id with different bytes is a rewrite
  attempt). This mirrors Spec 009's ``record_id`` resolution.
- An entry's ``content_hash`` covers the test's *own source
  segment* — its decorators through the end of its block — not the
  whole file. An unrelated edit elsewhere in the file does not move
  a test's hash, and R3.2's rename-by-matching-content basis
  compares like with like.
- The scope declaration governs *which files* are managed; what in
  a file counts as a test follows the pytest default convention:
  module-level ``test_*`` functions (sync or async) and ``test_*``
  methods of module-level ``Test*`` classes. Test IDs are the
  pytest nodeid shape: ``<path>::<name>`` or
  ``<path>::<Class>::<name>``, with the path relative to the
  project root in POSIX form — the same shape Spec 009 records
  carry in their ``test_ids``.
- Inclusion patterns apply uniformly to everything enumerated,
  including a declared root that is itself a single file. A pattern
  containing ``/`` matches the path relative to the project root;
  any other pattern matches the file's basename. With no ``include``
  declared, the defaults are ``test_*.py`` and ``*_test.py``.
- Duplicate discovered IDs are *preserved* in the inventory: the
  inventory is a faithful record, and flagging a duplicate is
  Phase 2's R3.1 finding. Dropping one here would be a silent
  partial of another kind.
- Path safety mirrors the evidence-check discipline
  (:mod:`aee.evidence_check`): scope roots must stay inside the
  project root, and any symlinked path component is refused rather
  than followed — named as a failure, so the inventory it limits is
  incomplete, never silently smaller.
"""

from __future__ import annotations

import ast
import fnmatch
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from aee.model import BundleValidationError, suggest_field_name


# Strict-loading helpers, mirroring the Spec 002 FR-1 error shapes in
# aee.execution (same messages: a missing field is named, an unknown
# field is named with a did-you-mean hint). They are local for the
# same reason execution's are: model's copies are internal to the
# claims bundle loader and typed for its enums.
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


TEST_INVENTORY_SCHEMA_VERSION = "1.0"

# Discovery failure categories (R1.3: each names one way discovery
# could not complete; the inventory carrying one is incomplete).
PATH_SAFETY = "path_safety"
MISSING_ROOT = "missing_root"
UNREADABLE_FILE = "unreadable_file"
UNPARSEABLE_FILE = "unparseable_file"

# The file patterns that define a test file when the scope declares
# no inclusion rules of its own.
_DEFAULT_INCLUDE_PATTERNS = ("test_*.py", "*_test.py")

# -- The OD-010-1 gate --------------------------------------------------
#
# OD-010-1 (discovery mechanism: static parse only, or a
# runner-collection supplement under producer trust — collection
# executes import-time code, so the supplement's trust question is
# real) is an open decision gated on a named human. Until it settles,
# discovery is static only: this module reads and parses source, and
# no collection mode exists to enable. This constant is the gate, in
# code, the way OD_009_1_SETTLED is for Spec 009's producer trust.
OD_010_1_SETTLED = False


@dataclass(frozen=True, slots=True)
class ScopeDeclaration:
    """The managed test scope (R1.1): the roots and inclusion rules
    that define which tests the integrity check is responsible for.

    ``include`` patterns replace the defaults when declared;
    ``exclude`` patterns subtract. A pattern containing ``/`` matches
    the path relative to the project root; any other pattern matches
    the file's basename.
    """

    roots: tuple[str, ...]
    include: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()

    _FIELDS = frozenset({"roots", "include", "exclude"})

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"roots": list(self.roots)}
        if self.include:
            out["include"] = list(self.include)
        if self.exclude:
            out["exclude"] = list(self.exclude)
        return out

    @classmethod
    def from_dict(cls, value: Any, *, context: str = "test inventory scope") -> ScopeDeclaration:
        if not isinstance(value, dict):
            raise BundleValidationError(
                f"{context}: scope must be an object, got {type(value).__name__}"
            )
        _check_unknown_fields(value, set(cls._FIELDS), context)
        if "roots" not in value:
            raise BundleValidationError(f"{context}: field 'roots' is required but missing")
        roots = _str_list_field(value, "roots", context=context)
        if not roots:
            raise BundleValidationError(
                f"{context}: field 'roots' must declare at least one root; "
                "an empty list cannot distinguish 'nothing is managed' from "
                "'nobody declared the scope'"
            )
        for root in roots:
            if not root.strip():
                raise BundleValidationError(
                    f"{context}: field 'roots' must list non-empty path strings; found {root!r}"
                )
        return cls(
            roots=tuple(roots),
            include=tuple(_str_list_field(value, "include", context=context)),
            exclude=tuple(_str_list_field(value, "exclude", context=context)),
        )


@dataclass(frozen=True, slots=True)
class InventoryEntry:
    """One discovered test: its stable ID, its location, and the
    content hash of its own source segment."""

    test_id: str
    path: str
    line: int
    content_hash: str

    _REQUIRED = ("test_id", "path", "line", "content_hash")
    _FIELDS = frozenset(_REQUIRED)

    def to_dict(self) -> dict[str, Any]:
        return {
            "test_id": self.test_id,
            "path": self.path,
            "line": self.line,
            "content_hash": self.content_hash,
        }

    @classmethod
    def from_dict(cls, value: Any, *, context: str) -> InventoryEntry:
        if not isinstance(value, dict):
            raise BundleValidationError(
                f"{context}: inventory entry must be an object, got {type(value).__name__}"
            )
        _check_unknown_fields(value, set(cls._FIELDS), context)
        missing = [name for name in cls._REQUIRED if name not in value]
        if missing:
            raise BundleValidationError(
                f"{context}: missing required field(s): {', '.join(missing)}"
            )
        line = value["line"]
        if isinstance(line, bool) or not isinstance(line, int) or line < 1:
            raise BundleValidationError(
                f"{context}: field 'line' must be a positive integer, got {line!r}"
            )
        return cls(
            test_id=_str_field(value, "test_id", context=context, required=True, non_empty=True),
            path=_str_field(value, "path", context=context, required=True, non_empty=True),
            line=line,
            content_hash=_sha256_field(
                value["content_hash"], context=context, field_name="content_hash"
            ),
        )


@dataclass(frozen=True, slots=True)
class DiscoveryFailure:
    """One named way discovery could not complete (R1.3). An
    inventory carrying any failure is incomplete, and every
    downstream judgment inherits that fact."""

    category: str
    message: str
    path: str | None = None

    _REQUIRED = ("category", "message")
    _FIELDS = frozenset(_REQUIRED) | {"path"}

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"category": self.category, "message": self.message}
        if self.path is not None:
            out["path"] = self.path
        return out

    @classmethod
    def from_dict(cls, value: Any, *, context: str) -> DiscoveryFailure:
        if not isinstance(value, dict):
            raise BundleValidationError(
                f"{context}: discovery failure must be an object, got {type(value).__name__}"
            )
        _check_unknown_fields(value, set(cls._FIELDS), context)
        missing = [name for name in cls._REQUIRED if name not in value]
        if missing:
            raise BundleValidationError(
                f"{context}: missing required field(s): {', '.join(missing)}"
            )
        return cls(
            category=_str_field(value, "category", context=context, required=True, non_empty=True),
            message=_str_field(value, "message", context=context, required=True, non_empty=True),
            path=_opt_str_field(value, "path", context=context),
        )


@dataclass(frozen=True, slots=True)
class TestInventory:
    """A sealed managed test inventory (Spec 010 R1, schema v1).

    Frozen: an inventory is never edited after the fact. A fresh
    discovery is a new inventory whose ``supersedes`` points at the
    earlier one's ``inventory_id``. ``complete`` is the R1.3 fact:
    False means discovery named failures, and the entries are a
    lower bound, never a silently partial set presented as whole.
    """

    # Not a pytest test class, despite the name: consumers import
    # this into test modules, where pytest would otherwise try to
    # collect it.
    __test__ = False

    inventory_id: str
    scope: ScopeDeclaration
    code_revision: str
    entries: tuple[InventoryEntry, ...]
    complete: bool
    failures: tuple[DiscoveryFailure, ...]
    supersedes: str | None = None
    seal: str | None = None
    schema_version: str = TEST_INVENTORY_SCHEMA_VERSION

    _REQUIRED = (
        "schema_version",
        "inventory_id",
        "scope",
        "code_revision",
        "entries",
        "complete",
        "failures",
    )
    _FIELDS = frozenset(_REQUIRED) | {"supersedes", "seal"}

    # -- sealing -----------------------------------------------------

    def content_dict(self) -> dict[str, Any]:
        """The inventory's content: everything the seal covers (the
        seal itself is the one field it cannot cover)."""
        out: dict[str, Any] = {
            "schema_version": self.schema_version,
            "inventory_id": self.inventory_id,
            "scope": self.scope.to_dict(),
            "code_revision": self.code_revision,
            "entries": [entry.to_dict() for entry in self.entries],
            "complete": self.complete,
            "failures": [failure.to_dict() for failure in self.failures],
        }
        if self.supersedes is not None:
            out["supersedes"] = self.supersedes
        return out

    def compute_seal(self) -> str:
        """The content hash this inventory seals under."""
        return _seal_of(self.content_dict())

    def verify_seal(self) -> bool | None:
        """True when a carried seal recomputes; False when it does
        not (tampering); None when the inventory carries no seal."""
        if self.seal is None:
            return None
        return self.seal == self.compute_seal()

    def sealed_dict(self) -> dict[str, Any]:
        """The inventory as a document, with its seal attached."""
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
    def from_dict(cls, value: Any, *, context: str = "test inventory") -> TestInventory:
        if not isinstance(value, dict):
            raise BundleValidationError(
                f"{context}: test inventory must be an object, got {type(value).__name__}"
            )
        _check_unknown_fields(value, set(cls._FIELDS), context)
        # A document missing a field is malformed, loudly — every
        # missing required field is named, not just the first found.
        missing = [name for name in cls._REQUIRED if name not in value]
        if missing:
            raise BundleValidationError(
                f"{context}: missing required field(s): {', '.join(missing)}"
            )
        schema_version = value["schema_version"]
        if schema_version != TEST_INVENTORY_SCHEMA_VERSION:
            raise BundleValidationError(
                f"{context}: unknown schema_version {schema_version!r}; "
                f"this loader supports {TEST_INVENTORY_SCHEMA_VERSION!r}"
            )
        inventory_id = _str_field(
            value, "inventory_id", context=context, required=True, non_empty=True
        )
        scope = ScopeDeclaration.from_dict(value["scope"], context=f"{context} scope")
        complete = value["complete"]
        if not isinstance(complete, bool):
            raise BundleValidationError(
                f"{context}: field 'complete' must be a boolean, got {type(complete).__name__}"
            )
        raw_entries = value["entries"]
        if not isinstance(raw_entries, list):
            raise BundleValidationError(
                f"{context}: field 'entries' must be a list, got {type(raw_entries).__name__}"
            )
        entries = tuple(
            InventoryEntry.from_dict(item, context=f"{context} entries[{index}]")
            for index, item in enumerate(raw_entries)
        )
        raw_failures = value["failures"]
        if not isinstance(raw_failures, list):
            raise BundleValidationError(
                f"{context}: field 'failures' must be a list, got {type(raw_failures).__name__}"
            )
        failures = tuple(
            DiscoveryFailure.from_dict(item, context=f"{context} failures[{index}]")
            for index, item in enumerate(raw_failures)
        )
        # R1.3, enforced at load: completeness and the failure list
        # are one fact stated twice, and the two statements must
        # agree — a "complete" inventory hiding failures, or an
        # "incomplete" one naming none, is a silently partial
        # inventory in disguise.
        if complete and failures:
            raise BundleValidationError(
                f"{context}: field 'complete' is true but the inventory carries "
                f"{len(failures)} discovery failure(s); a complete inventory has none"
            )
        if not complete and not failures:
            raise BundleValidationError(
                f"{context}: field 'complete' is false but 'failures' names none; "
                "an incomplete inventory must name the failures that made it "
                "incomplete (R1.3)"
            )
        supersedes = _opt_str_field(value, "supersedes", context=context)
        if supersedes is not None and supersedes == inventory_id:
            raise BundleValidationError(
                f"{context}: field 'supersedes' points at the inventory itself "
                f"({inventory_id!r}); an inventory supersedes an earlier one, "
                "never itself"
            )
        seal = value.get("seal")
        if seal is not None:
            seal = _sha256_field(seal, context=context, field_name="seal")
        return cls(
            inventory_id=inventory_id,
            scope=scope,
            code_revision=_str_field(
                value, "code_revision", context=context, required=True, non_empty=True
            ),
            entries=entries,
            complete=complete,
            failures=failures,
            supersedes=supersedes,
            seal=seal,
            schema_version=schema_version,
        )


class DuplicateInventoryError(ValueError):
    """A replayed or rewritten inventory was offered to the book."""


@dataclass(slots=True)
class TestInventoryBook:
    """The append-only collection of test inventories.

    Inventories enter by seal and are never edited or removed.
    Offering the same sealed bytes twice is a replay: refused, so
    one discovery cannot be counted twice. Offering the same
    ``inventory_id`` under different bytes is a rewrite attempt:
    refused. An inventory may supersede an earlier one only by
    pointing at its id; the earlier inventory is left byte-identical.
    """

    __test__ = False  # not a pytest test class, despite the name

    _by_seal: dict[str, TestInventory] = field(default_factory=dict)
    _by_id: dict[str, TestInventory] = field(default_factory=dict)
    _order: list[str] = field(default_factory=list)

    def add(self, inventory: TestInventory) -> str:
        """Append ``inventory``; returns its seal. Raises
        :class:`DuplicateInventoryError` on a replay or a rewrite,
        and :class:`BundleValidationError` when a carried seal does
        not recompute or a supersedes pointer dangles."""
        seal = inventory.compute_seal()
        if inventory.seal is not None and inventory.seal != seal:
            raise BundleValidationError(
                f"test inventory {inventory.inventory_id!r}: carried seal does not "
                "recompute from the inventory's content; the inventory was "
                "altered after sealing"
            )
        if seal in self._by_seal:
            raise DuplicateInventoryError(
                f"test inventory {inventory.inventory_id!r} is a replay: seal "
                f"{seal} is already in the book; an inventory is counted once"
            )
        existing = self._by_id.get(inventory.inventory_id)
        if existing is not None:
            raise DuplicateInventoryError(
                f"inventory_id {inventory.inventory_id!r} is already in the book "
                "under a different seal; inventories are append-only and cannot "
                "be rewritten — supersede it with a new inventory_id instead"
            )
        if inventory.supersedes is not None and inventory.supersedes not in self._by_id:
            raise BundleValidationError(
                f"test inventory {inventory.inventory_id!r}: supersedes points "
                f"at unknown inventory {inventory.supersedes!r}"
            )
        self._by_seal[seal] = inventory
        self._by_id[inventory.inventory_id] = inventory
        self._order.append(seal)
        return seal

    def __len__(self) -> int:
        return len(self._order)

    def __contains__(self, seal: str) -> bool:
        return seal in self._by_seal

    def get(self, inventory_id: str) -> TestInventory | None:
        return self._by_id.get(inventory_id)

    def inventories(self) -> list[TestInventory]:
        """Every inventory, in the order it was appended."""
        return [self._by_seal[seal] for seal in self._order]

    def superseded_by(self, inventory_id: str) -> TestInventory | None:
        """The later inventory that supersedes ``inventory_id``, if
        one has been appended."""
        for inventory in self._by_id.values():
            if inventory.supersedes == inventory_id:
                return inventory
        return None


# -- Discovery (R1.2: static only; R1.3: incomplete, never silent) -----


def discover_test_inventory(
    project_root: str | Path,
    scope: ScopeDeclaration,
    *,
    code_revision: str,
    inventory_id: str,
) -> TestInventory:
    """Discover the managed test inventory of ``project_root`` under
    ``scope``, statically (R1.2).

    This function — and this module — never runs a test, imports a
    test module, or invokes a runner: it reads source files and
    parses them. ``code_revision`` is carried as data (the revision
    the inventory was taken at); discovery runs no VCS commands to
    learn it, exactly as a Spec 009 record carries its revision.

    Discovery that cannot complete yields an incomplete inventory
    with the failures named (R1.3); the entries it does carry are a
    lower bound, and the returned inventory says so.
    """
    if not inventory_id.strip():
        raise BundleValidationError("discovery: inventory_id must not be empty")
    if not code_revision.strip():
        raise BundleValidationError("discovery: code_revision must not be empty")
    root = Path(project_root).resolve()
    failures: list[DiscoveryFailure] = []
    entries: list[InventoryEntry] = []
    for declared_root in scope.roots:
        resolved = _resolve_scope_root(root, declared_root, failures)
        if resolved is None:
            continue
        for candidate in _candidate_files(root, resolved, scope, failures):
            entries.extend(_discover_file(root, candidate, failures))
    return TestInventory(
        inventory_id=inventory_id,
        scope=scope,
        code_revision=code_revision,
        entries=tuple(entries),
        complete=not failures,
        failures=tuple(failures),
    )


def _resolve_scope_root(root: Path, declared: str, failures: list[DiscoveryFailure]) -> Path | None:
    """Resolve one declared scope root inside ``root`` with
    evidence-check path safety; record a failure and return None
    when it cannot be used."""

    def refuse(category: str, message: str) -> None:
        failures.append(DiscoveryFailure(category=category, message=message, path=declared))

    candidate = Path(declared)
    absolute = candidate if candidate.is_absolute() else root / candidate
    try:
        relative = absolute.relative_to(root)
    except ValueError:
        refuse(PATH_SAFETY, f"scope root escapes the project root: {declared}")
        return None
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            refuse(PATH_SAFETY, f"symlinked path component refused: {current.as_posix()}")
            return None
    resolved = absolute.resolve(strict=False)
    if not resolved.is_relative_to(root):
        refuse(PATH_SAFETY, f"scope root escapes the project root: {declared}")
        return None
    if not resolved.exists():
        refuse(MISSING_ROOT, f"scope root does not exist inside the project root: {declared}")
        return None
    return resolved


def _candidate_files(
    root: Path,
    resolved_root: Path,
    scope: ScopeDeclaration,
    failures: list[DiscoveryFailure],
) -> list[Path]:
    """Every file under one resolved scope root that the scope's
    inclusion rules make a candidate, in deterministic order."""
    if resolved_root.is_file():
        candidates = [resolved_root]
    else:
        candidates = []
        stack = [resolved_root]
        while stack:
            current = stack.pop()
            try:
                children = sorted(current.iterdir(), key=lambda path: path.name)
            except OSError as exc:
                failures.append(
                    DiscoveryFailure(
                        category=UNREADABLE_FILE,
                        message=f"cannot list directory {current.as_posix()}: {exc}",
                        path=current.relative_to(root).as_posix(),
                    )
                )
                continue
            for child in children:
                if child.is_symlink():
                    # Never followed. A symlinked directory could hide
                    # candidate files, so its presence is named rather
                    # than silently skipped; a symlinked file is
                    # refused when it would be a candidate.
                    if child.is_dir() or _is_candidate(root, child, scope):
                        failures.append(
                            DiscoveryFailure(
                                category=PATH_SAFETY,
                                message=(f"symlinked path component refused: {child.as_posix()}"),
                                path=child.relative_to(root).as_posix(),
                            )
                        )
                    continue
                if child.is_dir():
                    stack.append(child)
                elif child.is_file():
                    candidates.append(child)
        candidates.sort(key=lambda path: path.relative_to(root).as_posix())
    return [path for path in candidates if _is_candidate(root, path, scope)]


def _is_candidate(root: Path, path: Path, scope: ScopeDeclaration) -> bool:
    relative = path.relative_to(root).as_posix()
    include = scope.include or _DEFAULT_INCLUDE_PATTERNS
    if not any(_matches(relative, path.name, pattern) for pattern in include):
        return False
    return not any(_matches(relative, path.name, pattern) for pattern in scope.exclude)


def _matches(relative: str, name: str, pattern: str) -> bool:
    """A pattern containing ``/`` matches the project-relative path;
    any other pattern matches the file's basename."""
    target = relative if "/" in pattern else name
    return fnmatch.fnmatchcase(target, pattern)


def _discover_file(
    root: Path, path: Path, failures: list[DiscoveryFailure]
) -> list[InventoryEntry]:
    """Statically discover one candidate file's tests. Any failure
    names the file and contributes no entries from it — a file is
    inventoried whole or not at all."""
    relative = path.relative_to(root).as_posix()

    def fail(category: str, message: str) -> list[InventoryEntry]:
        failures.append(DiscoveryFailure(category=category, message=message, path=relative))
        return []

    try:
        raw = path.read_bytes()
    except OSError as exc:
        return fail(UNREADABLE_FILE, f"cannot read test file {relative}: {exc}")
    try:
        source = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        return fail(UNPARSEABLE_FILE, f"test file {relative} is not valid UTF-8: {exc}")
    try:
        tree = ast.parse(source, filename=relative)
    except SyntaxError as exc:
        return fail(UNPARSEABLE_FILE, f"cannot parse test file {relative}: {exc}")
    lines = source.splitlines(keepends=True)
    entries: list[InventoryEntry] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name.startswith("test_"):
                entry = _entry_for(node, lines, relative)
                if entry is None:
                    return fail(
                        UNPARSEABLE_FILE,
                        f"cannot determine the source span of a test in {relative}",
                    )
                entries.append(entry)
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)) and (
                    sub.name.startswith("test_")
                ):
                    entry = _entry_for(sub, lines, relative, class_name=node.name)
                    if entry is None:
                        return fail(
                            UNPARSEABLE_FILE,
                            f"cannot determine the source span of a test in {relative}",
                        )
                    entries.append(entry)
    return entries


def _entry_for(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    lines: list[str],
    relative: str,
    *,
    class_name: str | None = None,
) -> InventoryEntry | None:
    """Build one entry from a function node: its nodeid-shaped ID,
    its ``def`` line, and the hash of its own source segment
    (decorators through the end of its block). None when the node's
    source span cannot be determined."""
    if node.end_lineno is None:
        return None
    start = min([node.lineno] + [decorator.lineno for decorator in node.decorator_list])
    segment = "".join(lines[start - 1 : node.end_lineno])
    content_hash = hashlib.sha256(segment.encode("utf-8")).hexdigest()
    if class_name is not None:
        test_id = f"{relative}::{class_name}::{node.name}"
    else:
        test_id = f"{relative}::{node.name}"
    return InventoryEntry(
        test_id=test_id, path=relative, line=node.lineno, content_hash=content_hash
    )
