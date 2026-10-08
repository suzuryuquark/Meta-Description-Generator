import asyncio

import pytest

from models.generation import DEFAULT_GEMINI_MODEL, GeminiModelInfo
from services.storage_service import SettingsStorageError, StorageService


class FakeClientStorage:
    def __init__(self, values=None):
        self.values = values or {}

    async def get_async(self, key):
        return self.values.get(key)

    async def set_async(self, key, value):
        self.values[key] = value

    async def contains_key_async(self, key):
        return key in self.values

    async def remove_async(self, key):
        self.values.pop(key, None)


class FakeProtector:
    def protect(self, plaintext):
        return f"protected:{plaintext[::-1]}"

    def unprotect(self, ciphertext):
        prefix = "protected:"
        if not ciphertext.startswith(prefix):
            from services.windows_dpapi import SecretProtectionError

            raise SecretProtectionError("invalid")
        return ciphertext.removeprefix(prefix)[::-1]


class FakePage:
    def __init__(self, values=None):
        self.client_storage = FakeClientStorage(values)


def test_migrate_settings_adds_default_model_without_losing_data():
    page = FakePage({"generation_history": [{"url": "https://example.com"}]})
    storage = StorageService(page, FakeProtector())

    asyncio.run(storage.migrate_settings())

    assert page.client_storage.values["gemini_model"] == DEFAULT_GEMINI_MODEL
    assert page.client_storage.values["settings_schema_version"] == 4
    assert page.client_storage.values["generation_history"] == [{"url": "https://example.com"}]


def test_migrate_settings_preserves_selected_model():
    page = FakePage(
        {
            "gemini_model": "gemini-custom",
            "settings_schema_version": 1,
        }
    )
    storage = StorageService(page, FakeProtector())

    asyncio.run(storage.migrate_settings())

    assert asyncio.run(storage.get_gemini_model()) == "gemini-custom"
    assert page.client_storage.values["settings_schema_version"] == 4


def test_model_cache_round_trip_preserves_display_metadata():
    page = FakePage()
    storage = StorageService(page, FakeProtector())
    models = [
        GeminiModelInfo("gemini-stable", "Gemini Stable", "Stable"),
        GeminiModelInfo("gemini-preview", "Gemini Preview", "Preview"),
    ]

    asyncio.run(storage.save_cached_gemini_models(models))

    assert asyncio.run(storage.get_cached_gemini_models()) == models
    assert page.client_storage.values["gemini_model_cache"] == {
        "schema_version": 1,
        "models": [
            {
                "model_id": "gemini-stable",
                "display_name": "Gemini Stable",
                "stage": "Stable",
            },
            {
                "model_id": "gemini-preview",
                "display_name": "Gemini Preview",
                "stage": "Preview",
            },
        ],
    }


@pytest.mark.parametrize(
    "value",
    [
        {"schema_version": 99, "models": []},
        {"schema_version": 1, "models": "invalid"},
        {
            "schema_version": 1,
            "models": [
                {"model_id": "duplicate", "display_name": "One", "stage": "Stable"},
                {"model_id": "duplicate", "display_name": "Two", "stage": "Preview"},
            ],
        },
    ],
)
def test_invalid_model_cache_is_rejected_without_overwriting(value):
    page = FakePage({"gemini_model_cache": value})
    storage = StorageService(page, FakeProtector())

    with pytest.raises(SettingsStorageError, match="再取得"):
        asyncio.run(storage.get_cached_gemini_models())

    assert page.client_storage.values["gemini_model_cache"] == value


def test_api_key_is_saved_only_as_protected_payload_and_round_trips():
    page = FakePage()
    storage = StorageService(page, FakeProtector())

    asyncio.run(storage.save_api_key("dummy-api-key"))

    assert "gemini_api_key" not in page.client_storage.values
    payload = page.client_storage.values["gemini_api_key_protected"]
    assert payload == {
        "schema_version": 1,
        "protection": "windows-dpapi-current-user",
        "ciphertext": "protected:yek-ipa-ymmud",
    }
    assert "dummy-api-key" not in repr(payload)
    assert asyncio.run(storage.get_api_key()) == "dummy-api-key"
    assert asyncio.run(storage.has_api_key())


def test_plaintext_api_key_is_migrated_only_after_verified_protected_write():
    page = FakePage({"gemini_api_key": "legacy-dummy-key"})
    storage = StorageService(page, FakeProtector())

    assert asyncio.run(storage.get_api_key()) == "legacy-dummy-key"
    assert "gemini_api_key" not in page.client_storage.values
    assert asyncio.run(storage.get_api_key()) == "legacy-dummy-key"


def test_settings_migration_protects_legacy_key_before_advancing_schema():
    page = FakePage(
        {
            "gemini_api_key": "legacy-dummy-key",
            "settings_schema_version": 3,
        }
    )
    storage = StorageService(page, FakeProtector())

    asyncio.run(storage.migrate_settings())

    assert page.client_storage.values["settings_schema_version"] == 4
    assert "gemini_api_key" not in page.client_storage.values
    assert asyncio.run(storage.get_api_key()) == "legacy-dummy-key"


def test_settings_migration_failure_preserves_legacy_key_and_schema():
    class FailingWriteStorage(FakeClientStorage):
        async def set_async(self, key, value):
            if key == "gemini_api_key_protected":
                return False
            await super().set_async(key, value)

    page = FakePage()
    page.client_storage = FailingWriteStorage(
        {
            "gemini_api_key": "legacy-dummy-key",
            "settings_schema_version": 3,
        }
    )
    storage = StorageService(page, FakeProtector())

    with pytest.raises(SettingsStorageError, match="保存"):
        asyncio.run(storage.migrate_settings())

    assert page.client_storage.values["settings_schema_version"] == 3
    assert page.client_storage.values["gemini_api_key"] == "legacy-dummy-key"


def test_failed_protected_write_does_not_delete_legacy_plaintext():
    class FailingWriteStorage(FakeClientStorage):
        async def set_async(self, key, value):
            if key == "gemini_api_key_protected":
                return False
            await super().set_async(key, value)

    page = FakePage()
    page.client_storage = FailingWriteStorage({"gemini_api_key": "legacy-dummy-key"})
    storage = StorageService(page, FakeProtector())

    with pytest.raises(SettingsStorageError, match="保存"):
        asyncio.run(storage.get_api_key())

    assert page.client_storage.values["gemini_api_key"] == "legacy-dummy-key"


def test_failed_readback_removes_unverified_payload_and_allows_migration_retry():
    class CorruptFirstReadStorage(FakeClientStorage):
        corrupt_next_protected_read = True

        async def get_async(self, key):
            value = await super().get_async(key)
            if key == "gemini_api_key_protected" and self.corrupt_next_protected_read:
                self.corrupt_next_protected_read = False
                return {**value, "ciphertext": "corrupt"}
            return value

    page = FakePage()
    page.client_storage = CorruptFirstReadStorage({"gemini_api_key": "legacy-dummy-key"})
    storage = StorageService(page, FakeProtector())

    with pytest.raises(SettingsStorageError, match="復号"):
        asyncio.run(storage.get_api_key())

    assert page.client_storage.values == {"gemini_api_key": "legacy-dummy-key"}
    assert asyncio.run(storage.get_api_key()) == "legacy-dummy-key"
    assert "gemini_api_key" not in page.client_storage.values


def test_corrupt_protected_api_key_does_not_fall_back_to_legacy_plaintext():
    payload = {
        "schema_version": 1,
        "protection": "windows-dpapi-current-user",
        "ciphertext": "corrupt",
    }
    page = FakePage(
        {
            "gemini_api_key_protected": payload,
            "gemini_api_key": "legacy-dummy-key",
        }
    )
    storage = StorageService(page, FakeProtector())

    with pytest.raises(SettingsStorageError, match="復号"):
        asyncio.run(storage.get_api_key())

    assert page.client_storage.values["gemini_api_key_protected"] == payload
    assert page.client_storage.values["gemini_api_key"] == "legacy-dummy-key"


def test_different_protected_and_legacy_keys_are_both_retained():
    payload = {
        "schema_version": 1,
        "protection": "windows-dpapi-current-user",
        "ciphertext": "protected:a-yek",
    }
    page = FakePage(
        {
            "gemini_api_key_protected": payload,
            "gemini_api_key": "key-b",
        }
    )
    storage = StorageService(page, FakeProtector())

    with pytest.raises(SettingsStorageError, match="一致しません"):
        asyncio.run(storage.get_api_key())

    assert page.client_storage.values["gemini_api_key_protected"] == payload
    assert page.client_storage.values["gemini_api_key"] == "key-b"


def test_malformed_settings_version_does_not_block_api_key_migration():
    page = FakePage(
        {
            "gemini_api_key": "legacy-dummy-key",
            "settings_schema_version": "corrupt",
        }
    )
    storage = StorageService(page, FakeProtector())

    asyncio.run(storage.migrate_settings())

    assert "gemini_api_key" not in page.client_storage.values
    assert asyncio.run(storage.get_api_key()) == "legacy-dummy-key"
    assert page.client_storage.values["settings_schema_version"] == 4


def test_delete_api_key_removes_protected_and_legacy_values():
    page = FakePage(
        {
            "gemini_api_key_protected": {
                "schema_version": 1,
                "protection": "windows-dpapi-current-user",
                "ciphertext": "protected:wen",
            },
            "gemini_api_key": "legacy-dummy-key",
            "gemini_model": "gemini-test-model",
            "prompt_templates": {"test": {"instruction": "keep"}},
            "generation_history": [{"url": "https://example.com"}],
        }
    )
    storage = StorageService(page, FakeProtector())

    asyncio.run(storage.delete_api_key())

    assert not asyncio.run(storage.has_api_key())
    assert page.client_storage.values["gemini_model"] == "gemini-test-model"
    assert page.client_storage.values["prompt_templates"] == {
        "test": {"instruction": "keep"}
    }
    assert page.client_storage.values["generation_history"] == [
        {"url": "https://example.com"}
    ]


def test_api_key_persistence_preference_defaults_true_and_round_trips():
    page = FakePage()
    storage = StorageService(page, FakeProtector())

    assert asyncio.run(storage.get_api_key_persistence_enabled()) is True

    asyncio.run(storage.save_api_key_persistence_enabled(False))

    assert asyncio.run(storage.get_api_key_persistence_enabled()) is False
