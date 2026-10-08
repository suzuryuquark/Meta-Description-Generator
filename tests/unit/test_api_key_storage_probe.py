import asyncio
from types import SimpleNamespace
from typing import Any, cast

import pytest

from scripts.check_api_key_storage import PROBE_SECRET, _ProbeApiKeyStore, run_probe


class FakeClientStorage:
    def __init__(self) -> None:
        self.values: dict[str, object] = {}

    async def get_async(self, key: str) -> object:
        return self.values.get(key)

    async def set_async(self, key: str, value: object) -> None:
        self.values[key] = value

    async def contains_key_async(self, key: str) -> bool:
        return key in self.values

    async def remove_async(self, key: str) -> None:
        self.values.pop(key, None)


@pytest.mark.skipif(__import__("sys").platform != "win32", reason="Windows DPAPI only")
def test_probe_migrates_restores_and_cleans_isolated_flet_keys():
    client_storage = FakeClientStorage()
    page = cast(Any, SimpleNamespace(client_storage=client_storage))

    asyncio.run(run_probe(page, "write"))

    assert _ProbeApiKeyStore.LEGACY_KEY not in client_storage.values
    assert PROBE_SECRET not in repr(client_storage.values)

    asyncio.run(run_probe(page, "read"))

    assert _ProbeApiKeyStore.PROTECTED_KEY not in client_storage.values


def test_probe_rejects_unknown_phase_without_touching_storage():
    client_storage = FakeClientStorage()
    page = cast(Any, SimpleNamespace(client_storage=client_storage))

    with pytest.raises(ValueError, match="unsupported"):
        asyncio.run(run_probe(page, "unknown"))

    assert client_storage.values == {}
