import asyncio
import csv
from copy import deepcopy
from types import SimpleNamespace
from typing import Any, cast

import pytest

from models.history import HistoryEntry
from services.export_service import ExportService
from services.storage_service import (
    HistoryEntryMissingError,
    HistoryStorageError,
    StorageService,
)


class MemoryStorage:
    def __init__(self, values=None):
        self.values = deepcopy(values or {})
        self.writes = []
        self.fail_read = False
        self.fail_write = False
        self.entered: asyncio.Event | None = None
        self.release: asyncio.Event | None = None

    async def get_async(self, key):
        value = deepcopy(self.values.get(key))
        await asyncio.sleep(0)
        if self.fail_read:
            raise RuntimeError("private storage diagnostic")
        return value

    async def contains_key_async(self, key):
        return key in self.values

    async def set_async(self, key, value):
        self.writes.append(deepcopy(value))
        if self.entered is not None:
            self.entered.set()
            assert self.release is not None
            await self.release.wait()
        await asyncio.sleep(0)
        if self.fail_write:
            return False
        self.values[key] = deepcopy(value)
        return True


def make_storage(history=None):
    client = MemoryStorage({"generation_history": history} if history is not None else {})
    return StorageService(cast(Any, SimpleNamespace(client_storage=client))), client


def record(record_id: str) -> HistoryEntry:
    return {"id": record_id, "timestamp": "original", "description": record_id}


def test_concurrent_add_and_edit_preserve_all_results_and_csv(tmp_path):
    storage, _ = make_storage([record("edited")])

    async def run():
        await asyncio.gather(
            *(
                storage.append_history([record(f"{url}-{i}") for i in range(3)])
                for url in range(50)
            ),
            storage.append_history([record(f"normal-{i}") for i in range(3)]),
            storage.update_history_entry(
                {"id": "edited", "description": "new", "timestamp": "changed", "updated_at": "now"}
            ),
        )
        return await storage.get_history()

    history = asyncio.run(run())
    assert len(history) == 154
    assert len({item["id"] for item in history}) == 154
    assert history[0] == {
        "id": "edited",
        "description": "new",
        "timestamp": "original",
        "updated_at": "now",
    }
    output = tmp_path / "all.csv"
    ExportService.export_history_to_csv(str(output), history)
    with output.open(encoding="utf-8-sig", newline="") as stream:
        assert len(list(csv.reader(stream))) == 155


@pytest.mark.parametrize(
    "bad", [None, {}, "", [None], [{"description": None}], [record("x"), record("x")]]
)
def test_invalid_history_never_overwritten_even_by_clear(bad):
    storage, client = make_storage()
    client.values["generation_history"] = bad

    async def run():
        for action in (
            storage.get_history,
            lambda: storage.append_history([record("new")]),
            storage.clear_history,
        ):
            with pytest.raises(HistoryStorageError):
                await action()

    asyncio.run(run())
    assert client.values["generation_history"] == bad
    assert client.writes == []


def test_read_and_write_failure_keep_original_data_and_safe_errors():
    storage, client = make_storage([record("old")])

    async def run():
        client.fail_read = True
        with pytest.raises(HistoryStorageError) as raised:
            await storage.append_history([record("new")])
        assert "private storage diagnostic" not in str(raised.value)
        assert client.writes == []
        client.fail_read = False
        client.fail_write = True
        with pytest.raises(HistoryStorageError):
            await storage.append_history([record("new")])
        client.fail_write = False
        assert await storage.get_history() == [record("old")]
        await storage.append_history([record("new")])

    asyncio.run(run())
    assert len(client.values["generation_history"]) == 2


def test_legacy_fields_and_snapshot_isolation():
    legacy = {"url": "https://example.com", "extension": {"tags": ["keep"]}}
    storage, client = make_storage([legacy])

    async def run():
        snapshot = cast(Any, await storage.get_history())
        snapshot[0]["extension"]["tags"].append("local")
        await storage.append_history([record("new")])
        assert (await storage.get_history())[0] == legacy

    asyncio.run(run())
    assert client.values["generation_history"][0] == legacy


def test_clear_then_edit_does_not_resurrect_record_and_later_add_survives():
    storage, _ = make_storage([record("old")])

    async def run():
        await storage.clear_history()
        with pytest.raises(HistoryEntryMissingError):
            await storage.update_history_entry({"id": "old", "description": "edited"})
        await storage.append_history([record("new")])
        assert await storage.get_history() == [record("new")]

    asyncio.run(run())


def test_cancelled_write_keeps_lock_until_completion_before_clear_and_append():
    storage, client = make_storage([record("old")])

    async def run():
        client.entered = asyncio.Event()
        client.release = asyncio.Event()
        adding = asyncio.create_task(storage.append_history([record("in-flight")]))
        await client.entered.wait()
        adding.cancel()
        await asyncio.sleep(0)
        adding.cancel()
        clearing = asyncio.create_task(storage.clear_history())
        later = asyncio.create_task(storage.append_history([record("later")]))
        await asyncio.sleep(0)
        assert len(client.writes) == 1
        client.release.set()
        with pytest.raises(asyncio.CancelledError):
            await adding
        await asyncio.gather(clearing, later)
        assert await storage.get_history() == [record("later")]

    asyncio.run(run())


def test_duplicate_append_does_not_replace_existing_record():
    storage, client = make_storage([record("same")])
    with pytest.raises(HistoryStorageError):
        asyncio.run(storage.append_history([record("same")]))
    assert client.writes == []
