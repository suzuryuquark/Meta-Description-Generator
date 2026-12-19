import asyncio
from copy import deepcopy
from types import SimpleNamespace
from typing import Any, cast

import pytest

from services.export_service import ExportService
from services.storage_service import HistoryStorageError, StorageService
from tests.unit.test_history_transactions import make_storage, record
from ui.history_view import HistoryView


def test_backup_survives_restart_and_restores_without_losing_new_results():
    storage, client = make_storage(
        [record("old"), {"description": "legacy"}, {"description": "legacy"}]
    )

    async def run():
        await storage.clear_history()
        assert await storage.get_history() == []
        restarted = StorageService(cast(Any, SimpleNamespace(client_storage=client)))
        await restarted.append_history([record("new")])
        assert await restarted.restore_history() == 3
        assert await restarted.restore_history() == 0
        assert await restarted.get_history() == [
            record("old"),
            {"description": "legacy"},
            {"description": "legacy"},
            record("new"),
        ]

    asyncio.run(run())


def test_restore_keeps_current_version_of_same_id():
    storage, _ = make_storage([record("old")])

    async def run():
        await storage.clear_history()
        await storage.append_history([{"id": "old", "description": "newer"}])
        assert await storage.restore_history() == 0
        assert (await storage.get_history())[0]["description"] == "newer"

    asyncio.run(run())


def test_empty_clear_keeps_backup_and_missing_backup_is_read_only():
    storage, client = make_storage()

    async def run():
        assert await storage.restore_history() == 0
        await storage.clear_history()
        assert client.writes == []
        await storage.append_history([record("old")])
        await storage.clear_history()
        snapshot = deepcopy(client.values[storage.HISTORY_BACKUP_KEY])
        await storage.clear_history()
        assert client.values[storage.HISTORY_BACKUP_KEY] == snapshot

    asyncio.run(run())


def test_confirmation_stale_history_prevents_any_write():
    storage, client = make_storage([record("old")])

    async def run():
        snapshot = await storage.get_history()
        await storage.append_history([record("new")])
        client.writes.clear()
        with pytest.raises(HistoryStorageError):
            await storage.clear_history(snapshot)
        assert len(await storage.get_history()) == 2
        assert client.writes == []

    asyncio.run(run())


@pytest.mark.parametrize("failure", ["backup_write", "backup_verify", "clear_write"])
def test_backup_failures_never_erase_history(monkeypatch, failure):
    storage, client = make_storage([record("old")])
    original_set = client.set_async

    async def set_value(key, value):
        if (failure == "backup_write" and key == storage.HISTORY_BACKUP_KEY) or (
            failure == "clear_write" and key == "generation_history"
        ):
            return False
        if failure == "backup_verify" and key == storage.HISTORY_BACKUP_KEY:
            value = {"schema_version": 1, "entries": []}
        return await original_set(key, value)

    monkeypatch.setattr(client, "set_async", set_value)
    with pytest.raises(HistoryStorageError):
        asyncio.run(storage.clear_history())
    assert client.values["generation_history"] == [record("old")]


@pytest.mark.parametrize(
    "backup",
    [None, {}, {"schema_version": 2, "entries": []}, {"schema_version": 1, "entries": "bad"}],
)
def test_unknown_or_corrupt_backup_is_not_overwritten(backup):
    storage, client = make_storage([record("old")])
    client.values[storage.HISTORY_BACKUP_KEY] = backup

    async def run():
        for operation in (storage.restore_history, storage.clear_history):
            with pytest.raises(HistoryStorageError):
                await operation()

    asyncio.run(run())
    assert client.writes == []


def test_dialog_cancel_confirm_and_restore():
    storage, client = make_storage([record("old")])
    dialogs: list[Any] = []
    messages = []

    async def message(value):
        messages.append(value)

    page = SimpleNamespace(overlay=[], open=dialogs.append, close=lambda dialog: None)
    view = HistoryView(cast(Any, page), storage, ExportService(), None, message, message)
    view.update = lambda: None

    async def run():
        await view.clear_history_click(cast(Any, None))
        assert client.writes == []
        await view.clear_history_click(cast(Any, None))
        assert len(dialogs) == 1
        dialogs[-1].actions[0].on_click(None)
        assert client.writes == []
        await view.clear_history_click(cast(Any, None))
        await dialogs[-1].actions[1].on_click(None)
        assert await storage.get_history() == []
        await view.restore_history_click(cast(Any, None))
        assert await storage.get_history() == [record("old")]
        await dialogs[-1].actions[1].on_click(None)  # A stale double-click cannot clear again.
        assert await storage.get_history() == [record("old")]
        assert not view._clear_dialog_open

    asyncio.run(run())


def test_cancel_during_backup_waits_for_write_and_does_not_clear():
    storage, client = make_storage([record("old")])

    async def run():
        client.entered, client.release = asyncio.Event(), asyncio.Event()
        task = asyncio.create_task(storage.clear_history())
        await client.entered.wait()
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        client.release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert await storage.get_history() == [record("old")]
        assert client.values[storage.HISTORY_BACKUP_KEY]["entries"] == [record("old")]

    asyncio.run(run())
