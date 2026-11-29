"""Spec 010 Phase 1 — the managed test inventory (R1) and static
discovery (R1.2, R1.3).

Acceptance coverage, per specs/010-link-integrity/plan.md Phase 1:
malformed inventory documents (each missing field named); a fixture
test with an import-time side effect (never triggered); an unreadable
root; an unparseable test file; a replayed inventory. Plus the R1
mechanics those rest on: strict loading (unknown field / schema
version), content-hash sealing, supersede-by-pointer, and the
complete/incomplete invariant — an incomplete inventory names its
failures, never presents as silently partial.
"""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path
from typing import Any

import pytest

from aee.model import BundleValidationError
from aee.test_inventory import (
    MISSING_ROOT,
    PATH_SAFETY,
    UNPARSEABLE_FILE,
    DuplicateInventoryError,
    ScopeDeclaration,
    TestInventory,
    TestInventoryBook,
    discover_test_inventory,
)

ALPHA = (
    "import os\n"
    "\n"
    "\n"
    "def helper() -> int:\n"
    "    return 1\n"
    "\n"
    "\n"
    "def test_alpha_one() -> None:\n"
    "    assert helper() == 1\n"
    "\n"
    "\n"
    "@deco\n"
    "def test_alpha_two() -> None:\n"
    "    assert True\n"
    "\n"
    "\n"
    "async def test_alpha_async() -> None:\n"
    "    assert True\n"
)

BETA = (
    "class TestGamma:\n"
    "    def test_one(self) -> None:\n"
    "        assert True\n"
    "\n"
    "    def test_two(self) -> None:\n"
    "        assert True\n"
    "\n"
    "    def helper_method(self) -> None:\n"
    "        assert True\n"
    "\n"
    "\n"
    "class Helper:\n"
    "    def test_ignored(self) -> None:\n"
    "        assert True\n"
    "\n"
    "\n"
    "def not_a_test() -> None:\n"
    "    assert True\n"
)

SIDE_EFFECT = (
    "from pathlib import Path\n"
    "\n"
    'Path(__file__).with_name("imported.txt").write_text("imported", encoding="utf-8")\n'
    "\n"
    "\n"
    "def test_side_effect_body() -> None:\n"
    '    Path(__file__).with_name("body.txt").write_text("ran", encoding="utf-8")\n'
    "\n"
    "\n"
    'raise RuntimeError("discovery must never import this module")\n'
)

BROKEN = "def test_broken(:\n    pass\n"

DUPLICATES = (
    "def test_dup() -> None:\n    assert True\n\n\ndef test_dup() -> None:\n    assert False\n"
)


def _inventory_dict(**overrides: Any) -> dict[str, Any]:
    document: dict[str, Any] = {
        "schema_version": "1.0",
        "inventory_id": "inv-2026-11-29-001",
        "scope": {"roots": ["tests"]},
        "code_revision": "22904ef",
        "entries": [
            {
                "test_id": "tests/test_alpha.py::test_alpha_one",
                "path": "tests/test_alpha.py",
                "line": 8,
                "content_hash": "a" * 64,
            }
        ],
        "complete": True,
        "failures": [],
    }
    document.update(overrides)
    return document


def _write(path: Path, text: str) -> None:
    # Fixtures are written as bytes, never text: text mode would
    # translate newlines on some platforms, and the segment hashes
    # the tests pin are hashes of the file's exact bytes.
    path.write_bytes(text.encode("utf-8"))


def _project(tmp_path: Path) -> Path:
    tests = tmp_path / "tests"
    tests.mkdir()
    _write(tests / "test_alpha.py", ALPHA)
    _write(tests / "test_beta.py", BETA)
    return tmp_path


def _discover(root: Path, scope: ScopeDeclaration) -> TestInventory:
    return discover_test_inventory(
        root, scope, code_revision="22904ef", inventory_id="inv-2026-11-29-001"
    )


# --- R1.1: the inventory loads, round-trips, and seals -----------------


def test_valid_inventory_loads_and_round_trips() -> None:
    inventory = TestInventory.from_dict(_inventory_dict())
    assert inventory.inventory_id == "inv-2026-11-29-001"
    assert inventory.scope.roots == ("tests",)
    assert inventory.entries[0].test_id == "tests/test_alpha.py::test_alpha_one"
    assert inventory.complete is True
    assert inventory.failures == ()
    assert TestInventory.from_dict(inventory.to_dict()) == inventory


def test_seal_recomputes_and_tampering_is_detectable() -> None:
    inventory = TestInventory.from_dict(_inventory_dict())
    sealed = inventory.sealed_dict()
    loaded = TestInventory.from_dict(sealed)
    assert loaded.verify_seal() is True
    tampered = dict(sealed)
    tampered["code_revision"] = "0000000"  # the seal no longer covers the content
    altered = TestInventory.from_dict(tampered)
    assert altered.verify_seal() is False


def test_unsealed_inventory_reports_no_seal_verdict() -> None:
    inventory = TestInventory.from_dict(_inventory_dict())
    assert inventory.verify_seal() is None


def test_incomplete_inventory_document_loads_with_failures_named() -> None:
    document = _inventory_dict(
        complete=False,
        failures=[
            {
                "category": "unparseable_file",
                "path": "tests/test_broken.py",
                "message": "cannot parse tests/test_broken.py",
            }
        ],
    )
    inventory = TestInventory.from_dict(document)
    assert inventory.complete is False
    assert inventory.failures[0].category == "unparseable_file"
    assert inventory.failures[0].path == "tests/test_broken.py"
    assert TestInventory.from_dict(inventory.to_dict()) == inventory


# --- R1.1 / FR-1: strict loading ---------------------------------------


@pytest.mark.parametrize("field_name", list(TestInventory._REQUIRED))
def test_each_missing_required_field_is_named(field_name: str) -> None:
    document = _inventory_dict()
    del document[field_name]
    with pytest.raises(BundleValidationError) as excinfo:
        TestInventory.from_dict(document)
    assert field_name in str(excinfo.value)


def test_all_missing_fields_are_named_together() -> None:
    with pytest.raises(BundleValidationError) as excinfo:
        TestInventory.from_dict({"schema_version": "1.0"})
    message = str(excinfo.value)
    for field_name in ("inventory_id", "scope", "entries", "complete"):
        assert field_name in message


def test_unknown_field_is_a_loud_error() -> None:
    with pytest.raises(BundleValidationError, match="unknown field 'surprise'"):
        TestInventory.from_dict(_inventory_dict(surprise=True))


def test_unknown_schema_version_is_a_loud_error() -> None:
    with pytest.raises(BundleValidationError, match="unknown schema_version"):
        TestInventory.from_dict(_inventory_dict(schema_version="9.9"))


def test_entry_missing_field_is_named_with_its_context() -> None:
    document = _inventory_dict()
    del document["entries"][0]["line"]
    with pytest.raises(BundleValidationError) as excinfo:
        TestInventory.from_dict(document)
    message = str(excinfo.value)
    assert "entries[0]" in message
    assert "line" in message


def test_entry_unknown_field_and_bad_hash_are_loud_errors() -> None:
    document = _inventory_dict()
    document["entries"][0]["owner"] = "someone"
    with pytest.raises(BundleValidationError, match="unknown field 'owner'"):
        TestInventory.from_dict(document)
    document = _inventory_dict()
    document["entries"][0]["content_hash"] = "not-a-digest"
    with pytest.raises(BundleValidationError, match="content_hash"):
        TestInventory.from_dict(document)


def test_entry_line_must_be_a_positive_integer() -> None:
    document = _inventory_dict()
    document["entries"][0]["line"] = 0
    with pytest.raises(BundleValidationError, match="'line'"):
        TestInventory.from_dict(document)
    document = _inventory_dict()
    document["entries"][0]["line"] = True
    with pytest.raises(BundleValidationError, match="'line'"):
        TestInventory.from_dict(document)


def test_scope_unknown_field_and_empty_roots_are_loud_errors() -> None:
    with pytest.raises(BundleValidationError, match="unknown field 'glob'"):
        TestInventory.from_dict(_inventory_dict(scope={"roots": ["tests"], "glob": "**"}))
    with pytest.raises(BundleValidationError, match="roots"):
        TestInventory.from_dict(_inventory_dict(scope={"roots": []}))
    with pytest.raises(BundleValidationError, match="roots"):
        TestInventory.from_dict(_inventory_dict(scope={"include": ["test_*.py"]}))


def test_failure_object_is_strict() -> None:
    document = _inventory_dict(
        complete=False,
        failures=[{"category": "missing_root", "path": "nope", "message": "gone", "x": 1}],
    )
    with pytest.raises(BundleValidationError, match="unknown field 'x'"):
        TestInventory.from_dict(document)
    document = _inventory_dict(
        complete=False, failures=[{"category": "missing_root", "path": "nope"}]
    )
    with pytest.raises(BundleValidationError, match="message"):
        TestInventory.from_dict(document)


def test_complete_inventory_cannot_carry_failures() -> None:
    document = _inventory_dict(
        complete=True,
        failures=[{"category": "missing_root", "path": "nope", "message": "gone"}],
    )
    with pytest.raises(BundleValidationError, match="complete"):
        TestInventory.from_dict(document)


def test_incomplete_inventory_must_name_a_failure() -> None:
    with pytest.raises(BundleValidationError, match="failure"):
        TestInventory.from_dict(_inventory_dict(complete=False, failures=[]))


def test_inventory_cannot_supersede_itself() -> None:
    with pytest.raises(BundleValidationError, match="supersedes"):
        TestInventory.from_dict(_inventory_dict(supersedes="inv-2026-11-29-001"))


# --- R1: append-only book, supersede-by-pointer, replay ----------------


def test_supersede_by_pointer_leaves_the_original_untouched() -> None:
    book = TestInventoryBook()
    original = TestInventory.from_dict(_inventory_dict())
    book.add(original)
    successor = TestInventory.from_dict(
        _inventory_dict(inventory_id="inv-2026-11-29-002", supersedes=original.inventory_id)
    )
    book.add(successor)
    assert len(book) == 2
    assert book.get(original.inventory_id) is original
    assert book.superseded_by(original.inventory_id) is successor
    assert original.supersedes is None
    assert original.compute_seal() in book


def test_supersede_of_unknown_inventory_is_refused() -> None:
    book = TestInventoryBook()
    orphan = TestInventory.from_dict(
        _inventory_dict(inventory_id="inv-x", supersedes="inv-never-seen")
    )
    with pytest.raises(BundleValidationError, match="supersedes"):
        book.add(orphan)


def test_replayed_inventory_is_refused_and_counted_once() -> None:
    book = TestInventoryBook()
    inventory = TestInventory.from_dict(_inventory_dict())
    seal = book.add(inventory)
    replay = TestInventory.from_dict(inventory.sealed_dict())
    with pytest.raises(DuplicateInventoryError, match="replay"):
        book.add(replay)
    assert len(book) == 1
    assert book.inventories() == [inventory]
    assert seal in book


def test_rewrite_under_the_same_id_is_refused() -> None:
    book = TestInventoryBook()
    book.add(TestInventory.from_dict(_inventory_dict()))
    rewritten = TestInventory.from_dict(_inventory_dict(code_revision="aaaaaaa"))
    with pytest.raises(DuplicateInventoryError, match="append-only"):
        book.add(rewritten)
    assert len(book) == 1


# --- R1.1/R1.2: static discovery ---------------------------------------


def test_discovery_enumerates_tests_statically(tmp_path: Path) -> None:
    root = _project(tmp_path)
    inventory = _discover(root, ScopeDeclaration(roots=("tests",)))
    assert inventory.complete is True
    assert inventory.failures == ()
    assert inventory.code_revision == "22904ef"
    assert inventory.scope.roots == ("tests",)
    by_id = {entry.test_id: entry for entry in inventory.entries}
    assert set(by_id) == {
        "tests/test_alpha.py::test_alpha_one",
        "tests/test_alpha.py::test_alpha_two",
        "tests/test_alpha.py::test_alpha_async",
        "tests/test_beta.py::TestGamma::test_one",
        "tests/test_beta.py::TestGamma::test_two",
    }
    one = by_id["tests/test_alpha.py::test_alpha_one"]
    assert one.path == "tests/test_alpha.py"
    assert one.line == 8
    assert (
        one.content_hash
        == hashlib.sha256(b"def test_alpha_one() -> None:\n    assert helper() == 1\n").hexdigest()
    )
    # The content hash covers the test's own source segment, decorators
    # included — not the whole file.
    two = by_id["tests/test_alpha.py::test_alpha_two"]
    assert two.line == 13
    assert (
        two.content_hash
        == hashlib.sha256(b"@deco\ndef test_alpha_two() -> None:\n    assert True\n").hexdigest()
    )
    method = by_id["tests/test_beta.py::TestGamma::test_one"]
    assert method.line == 2
    assert (
        method.content_hash
        == hashlib.sha256(b"    def test_one(self) -> None:\n        assert True\n").hexdigest()
    )


def test_discovery_is_deterministic(tmp_path: Path) -> None:
    root = _project(tmp_path)
    first = _discover(root, ScopeDeclaration(roots=("tests",)))
    second = _discover(root, ScopeDeclaration(roots=("tests",)))
    assert first.sealed_dict() == second.sealed_dict()


def test_discovered_inventory_round_trips_through_the_loader(tmp_path: Path) -> None:
    root = _project(tmp_path)
    inventory = _discover(root, ScopeDeclaration(roots=("tests",)))
    assert TestInventory.from_dict(inventory.to_dict()) == inventory
    loaded = TestInventory.from_dict(inventory.sealed_dict())
    assert loaded.verify_seal() is True
    assert loaded.entries == inventory.entries


def test_segment_hash_tracks_only_the_tests_own_source(tmp_path: Path) -> None:
    root = _project(tmp_path)
    before = _discover(root, ScopeDeclaration(roots=("tests",)))
    # Edit only test_alpha_two's body; test_alpha_one's segment is
    # byte-identical, so its hash must not move.
    edited = ALPHA.replace(
        "def test_alpha_two() -> None:\n    assert True",
        "def test_alpha_two() -> None:\n    assert 1 == 1",
    )
    assert edited != ALPHA
    _write(root / "tests" / "test_alpha.py", edited)
    after = _discover(root, ScopeDeclaration(roots=("tests",)))
    before_by_id = {entry.test_id: entry for entry in before.entries}
    after_by_id = {entry.test_id: entry for entry in after.entries}
    assert (
        before_by_id["tests/test_alpha.py::test_alpha_one"].content_hash
        == after_by_id["tests/test_alpha.py::test_alpha_one"].content_hash
    )
    assert (
        before_by_id["tests/test_alpha.py::test_alpha_two"].content_hash
        != after_by_id["tests/test_alpha.py::test_alpha_two"].content_hash
    )


def test_discovery_never_executes_or_imports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    _write(root / "tests" / "test_side_effect.py", SIDE_EFFECT)

    def _forbidden(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("discovery attempted to execute a command")

    monkeypatch.setattr(subprocess, "run", _forbidden)
    monkeypatch.setattr(subprocess, "Popen", _forbidden)

    inventory = _discover(root, ScopeDeclaration(roots=("tests",)))
    assert inventory.complete is True
    ids = {entry.test_id for entry in inventory.entries}
    # The module raises at import time and writes files at import and
    # in its test body; discovery read it statically, so it is
    # inventoried and none of its side effects happened.
    assert "tests/test_side_effect.py::test_side_effect_body" in ids
    assert not (root / "tests" / "imported.txt").exists()
    assert not (root / "tests" / "body.txt").exists()


def test_duplicate_definitions_are_preserved_for_phase_2(tmp_path: Path) -> None:
    root = _project(tmp_path)
    _write(root / "tests" / "test_dup.py", DUPLICATES)
    inventory = _discover(root, ScopeDeclaration(roots=("tests",)))
    assert inventory.complete is True
    dup_ids = [entry.test_id for entry in inventory.entries if entry.test_id.endswith("::test_dup")]
    # Discovery is a faithful record: both definitions are carried, so
    # the Phase 2 duplicate finding has something to find. Dropping
    # one here would be a silent partial of another kind.
    assert dup_ids == ["tests/test_dup.py::test_dup", "tests/test_dup.py::test_dup"]


def test_root_may_be_a_single_file(tmp_path: Path) -> None:
    root = _project(tmp_path)
    inventory = _discover(root, ScopeDeclaration(roots=("tests/test_alpha.py",)))
    assert inventory.complete is True
    assert {entry.path for entry in inventory.entries} == {"tests/test_alpha.py"}


def test_include_and_exclude_patterns_define_the_scope(tmp_path: Path) -> None:
    root = _project(tmp_path)
    _write(root / "tests" / "check_extra.py", "def test_extra() -> None:\n    assert True\n")
    default = _discover(root, ScopeDeclaration(roots=("tests",)))
    assert "tests/check_extra.py::test_extra" not in {entry.test_id for entry in default.entries}
    included = _discover(root, ScopeDeclaration(roots=("tests",), include=("check_*.py",)))
    assert {entry.test_id for entry in included.entries} == {"tests/check_extra.py::test_extra"}
    excluded = _discover(root, ScopeDeclaration(roots=("tests",), exclude=("test_beta.py",)))
    assert {entry.path for entry in excluded.entries} == {"tests/test_alpha.py"}


def test_empty_tree_is_a_complete_empty_inventory(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    inventory = _discover(tmp_path, ScopeDeclaration(roots=("tests",)))
    assert inventory.complete is True
    assert inventory.entries == ()
    assert inventory.failures == ()


# --- R1.3: incomplete discovery names its failures ---------------------


def test_missing_root_yields_an_incomplete_inventory(tmp_path: Path) -> None:
    root = _project(tmp_path)
    inventory = _discover(root, ScopeDeclaration(roots=("tests", "no_such_dir")))
    assert inventory.complete is False
    assert [failure.category for failure in inventory.failures] == [MISSING_ROOT]
    assert inventory.failures[0].path == "no_such_dir"
    # The roots that could be read still contribute their tests; the
    # inventory is partial and says so, never silently partial.
    assert {entry.path for entry in inventory.entries} == {
        "tests/test_alpha.py",
        "tests/test_beta.py",
    }


def test_unparseable_file_yields_an_incomplete_inventory(tmp_path: Path) -> None:
    root = _project(tmp_path)
    _write(root / "tests" / "test_broken.py", BROKEN)
    inventory = _discover(root, ScopeDeclaration(roots=("tests",)))
    assert inventory.complete is False
    assert [failure.category for failure in inventory.failures] == [UNPARSEABLE_FILE]
    assert inventory.failures[0].path == "tests/test_broken.py"
    assert {entry.path for entry in inventory.entries} == {
        "tests/test_alpha.py",
        "tests/test_beta.py",
    }


def test_root_escaping_the_project_is_refused(tmp_path: Path) -> None:
    root = _project(tmp_path)
    outside = tmp_path.parent / "outside_tests"
    outside.mkdir(exist_ok=True)
    _write(outside / "test_outside.py", "def test_outside() -> None:\n    assert True\n")
    inventory = _discover(root, ScopeDeclaration(roots=("../outside_tests",)))
    assert inventory.complete is False
    assert [failure.category for failure in inventory.failures] == [PATH_SAFETY]
    assert inventory.entries == ()


def test_symlinked_root_is_refused(tmp_path: Path) -> None:
    root = _project(tmp_path)
    real = tmp_path / "real_tests"
    real.mkdir()
    _write(real / "test_real.py", "def test_real() -> None:\n    assert True\n")
    try:
        (root / "linked").symlink_to(real, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation is not available on this platform")
    inventory = _discover(root, ScopeDeclaration(roots=("linked",)))
    assert inventory.complete is False
    assert [failure.category for failure in inventory.failures] == [PATH_SAFETY]
    assert inventory.entries == ()
