"""LedgerStore decouples ownership records from a JSON file on disk.

apply_changes persists after every individual mutation, so the atomic
temp-file-then-rename save must survive the refactor: a crash mid-save must
never leave a truncated, unparseable ledger.
"""
import json

import pytest

from coach.writer import JsonLedgerStore, Ledger, LedgerError, LedgerStore


def test_round_trips_through_a_file(tmp_path):
    path = tmp_path / "ledger.json"
    store = JsonLedgerStore(path)
    ledger = Ledger()
    ledger.add("123", __import__("datetime").date(2026, 9, 8))
    store.save(ledger)
    assert store.load().owns("123")


def test_missing_file_loads_an_empty_ledger(tmp_path):
    assert not JsonLedgerStore(tmp_path / "absent.json").load().owns("1")


def test_malformed_json_raises_ledger_error(tmp_path):
    path = tmp_path / "ledger.json"
    path.write_text("{not json")
    with pytest.raises(LedgerError):
        JsonLedgerStore(path).load()


def test_save_leaves_no_temp_files_behind(tmp_path):
    path = tmp_path / "ledger.json"
    store = JsonLedgerStore(path)
    store.save(Ledger())
    leftovers = [p.name for p in tmp_path.iterdir() if p.name != "ledger.json"]
    assert leftovers == []


def test_saved_file_is_valid_json_object(tmp_path):
    path = tmp_path / "ledger.json"
    ledger = Ledger()
    ledger.add("456", __import__("datetime").date(2026, 9, 9))
    JsonLedgerStore(path).save(ledger)
    assert json.loads(path.read_text()) == {"456": "2026-09-09"}


def test_a_stub_store_satisfies_the_protocol():
    """Test that a stub in-memory store satisfies the LedgerStore protocol.

    LedgerStore is decorated @runtime_checkable so this test can assert real
    conformance with isinstance(obj, LedgerStore) instead of a bare type
    annotation (which Python never checks) or a hand-rolled hasattr/callable
    loop. Note what isinstance against a @runtime_checkable Protocol actually
    verifies: that the two named methods (load and save) are *present* on the
    object. It does not check their signatures (parameter names, types, or
    arity) or return types — a class with both methods but the wrong signature
    on one of them would still satisfy this check. It is a presence check, not
    a full structural-typing check.
    """
    class InMemoryLedgerStore:
        def __init__(self) -> None:
            self._ledger = Ledger()

        def load(self) -> Ledger:
            return self._ledger

        def save(self, ledger: Ledger) -> None:
            self._ledger = ledger

    store = InMemoryLedgerStore()
    assert isinstance(store, LedgerStore)
    ledger = store.load()
    ledger.add("789", __import__("datetime").date(2026, 9, 10))
    store.save(ledger)
    assert store.load().owns("789")


def test_incomplete_store_does_not_satisfy_the_protocol():
    """Proves the isinstance check has teeth: missing a method fails the check.

    Without this test, a class that dropped one of the two methods (load or
    save) would still pass every other assertion in this file.
    """
    class Incomplete:
        def load(self) -> Ledger:
            return Ledger()

        # save intentionally omitted.

    assert not isinstance(Incomplete(), LedgerStore)


def test_json_ledger_store_satisfies_the_protocol(tmp_path):
    """The real adapter must also satisfy the protocol."""
    path = tmp_path / "ledger.json"
    store = JsonLedgerStore(path)
    assert isinstance(store, LedgerStore)
