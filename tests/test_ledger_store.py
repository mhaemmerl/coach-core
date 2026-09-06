"""LedgerStore decouples ownership records from a JSON file on disk.

apply_changes persists after every individual mutation, so the atomic
temp-file-then-rename save must survive the refactor: a crash mid-save must
never leave a truncated, unparseable ledger.
"""
import json

import pytest

from coach.writer import JsonLedgerStore, Ledger, LedgerError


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
    class InMemoryLedgerStore:
        def __init__(self) -> None:
            self._ledger = Ledger()

        def load(self) -> Ledger:
            return self._ledger

        def save(self, ledger: Ledger) -> None:
            self._ledger = ledger

    store = InMemoryLedgerStore()
    ledger = store.load()
    ledger.add("789", __import__("datetime").date(2026, 9, 10))
    store.save(ledger)
    assert store.load().owns("789")
