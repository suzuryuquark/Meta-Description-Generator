import asyncio
from copy import deepcopy
from typing import cast

import flet as ft

from models.generation import DEFAULT_GEMINI_MODEL, GeminiModelInfo
from models.history import HistoryEntry
from services.api_key_store import ApiKeyStoreError, SecretProtector, WindowsDpapiApiKeyStore


class HistoryStorageError(Exception):
    """Safe history error; never expose storage payloads or provider errors."""


class HistoryEntryMissingError(HistoryStorageError):
    """An edited card no longer has a stored record (for example after clearing)."""


class SettingsStorageError(Exception):
    """Safe settings error; never expose client-storage values or provider errors."""


class StorageService:
    SETTINGS_SCHEMA_VERSION = 4
    API_KEY_PERSISTENCE_KEY = "api_key_persistence_enabled"
    MODEL_CACHE_KEY = "gemini_model_cache"
    MODEL_CACHE_SCHEMA_VERSION = 1
    MODEL_CACHE_MAX_ITEMS = 500
    HISTORY_BACKUP_KEY = "generation_history_clear_backup"
    HISTORY_BACKUP_SCHEMA_VERSION = 1

    def __init__(self, page: ft.Page, api_key_protector: SecretProtector | None = None) -> None:
        self.page = page
        self._api_keys = WindowsDpapiApiKeyStore(page.client_storage, api_key_protector)
        # All views share this service on the page's event loop.
        self._history_lock = asyncio.Lock()

    # --- API Key ---
    async def get_api_key(self) -> str | None:
        try:
            return await self._api_keys.get()
        except ApiKeyStoreError as exc:
            raise SettingsStorageError(str(exc)) from None

    async def save_api_key(self, api_key: str) -> None:
        try:
            await self._api_keys.save(api_key)
        except ApiKeyStoreError as exc:
            raise SettingsStorageError(str(exc)) from None

    async def delete_api_key(self) -> None:
        try:
            await self._api_keys.delete()
        except ApiKeyStoreError as exc:
            raise SettingsStorageError(str(exc)) from None

    async def has_api_key(self) -> bool:
        try:
            return await self._api_keys.has_saved_key()
        except ApiKeyStoreError as exc:
            raise SettingsStorageError(str(exc)) from None

    async def get_api_key_persistence_enabled(self) -> bool:
        try:
            value = await self.page.client_storage.get_async(self.API_KEY_PERSISTENCE_KEY)
        except Exception:
            raise SettingsStorageError("APIキーの保存設定を読み込めませんでした") from None
        if value is None:
            return True
        if type(value) is not bool:
            raise SettingsStorageError("APIキーの保存設定の形式を確認できません")
        return value

    async def save_api_key_persistence_enabled(self, enabled: bool) -> None:
        try:
            result = await self.page.client_storage.set_async(self.API_KEY_PERSISTENCE_KEY, enabled)
            if result is False:
                raise SettingsStorageError("APIキーの保存設定を保存できませんでした")
        except SettingsStorageError:
            raise
        except Exception:
            raise SettingsStorageError("APIキーの保存設定を保存できませんでした") from None

    # --- Gemini Model ---
    async def get_gemini_model(self):
        return await self.page.client_storage.get_async("gemini_model") or DEFAULT_GEMINI_MODEL

    async def save_gemini_model(self, model_name: str):
        await self.page.client_storage.set_async("gemini_model", model_name)

    @classmethod
    def _validate_model_cache(cls, value: object) -> list[GeminiModelInfo]:
        if value is None:
            return []
        if (
            not isinstance(value, dict)
            or value.get("schema_version") != cls.MODEL_CACHE_SCHEMA_VERSION
            or not isinstance(value.get("models"), list)
            or len(value["models"]) > cls.MODEL_CACHE_MAX_ITEMS
        ):
            raise SettingsStorageError(
                "保存済みのGeminiモデル一覧を読み込めません。更新ボタンで再取得してください"
            )

        models: list[GeminiModelInfo] = []
        model_ids: set[str] = set()
        for item in value["models"]:
            if not isinstance(item, dict) or set(item) != {"model_id", "display_name", "stage"}:
                raise SettingsStorageError(
                    "保存済みのGeminiモデル一覧を読み込めません。更新ボタンで再取得してください"
                )
            model_id = item["model_id"]
            display_name = item["display_name"]
            stage = item["stage"]
            if (
                not isinstance(model_id, str)
                or not model_id.strip()
                or len(model_id) > 300
                or not isinstance(display_name, str)
                or not display_name.strip()
                or len(display_name) > 300
                or not isinstance(stage, str)
                or not stage.strip()
                or len(stage) > 64
                or model_id in model_ids
            ):
                raise SettingsStorageError(
                    "保存済みのGeminiモデル一覧を読み込めません。更新ボタンで再取得してください"
                )
            model_ids.add(model_id)
            models.append(GeminiModelInfo(model_id, display_name, stage))
        return models

    async def get_cached_gemini_models(self) -> list[GeminiModelInfo]:
        try:
            value = await self.page.client_storage.get_async(self.MODEL_CACHE_KEY)
        except Exception:
            raise SettingsStorageError(
                "保存済みのGeminiモデル一覧を読み込めません。更新ボタンで再取得してください"
            ) from None
        return self._validate_model_cache(value)

    async def save_cached_gemini_models(self, models: list[GeminiModelInfo]) -> None:
        validated = self._validate_model_cache(
            {
                "schema_version": self.MODEL_CACHE_SCHEMA_VERSION,
                "models": [
                    {
                        "model_id": model.model_id,
                        "display_name": model.display_name,
                        "stage": model.stage,
                    }
                    for model in models
                ],
            }
        )
        payload = {
            "schema_version": self.MODEL_CACHE_SCHEMA_VERSION,
            "models": [
                {
                    "model_id": model.model_id,
                    "display_name": model.display_name,
                    "stage": model.stage,
                }
                for model in validated
            ],
        }
        try:
            result = await self.page.client_storage.set_async(self.MODEL_CACHE_KEY, payload)
            if result is False:
                raise SettingsStorageError("Geminiモデル一覧を保存できませんでした")
        except SettingsStorageError:
            raise
        except Exception:
            raise SettingsStorageError(
                "Geminiモデル一覧を保存できませんでした。保存状態を確認してください"
            ) from None

    async def migrate_settings(self):
        # Credential migration is independent of unrelated settings metadata.
        # This also repairs plaintext recreated by running an older release.
        await self.get_api_key()
        try:
            current_version = await self.page.client_storage.get_async("settings_schema_version")
        except Exception:
            raise SettingsStorageError("設定のバージョン情報を読み込めませんでした") from None
        if current_version is None:
            current_version = 1
        elif type(current_version) is not int or current_version < 1:
            # The version marker contains no user content and can be rebuilt.
            current_version = 1
        if current_version < 2:
            if not await self.page.client_storage.get_async("gemini_model"):
                await self.save_gemini_model(DEFAULT_GEMINI_MODEL)
        if current_version < self.SETTINGS_SCHEMA_VERSION:
            await self.page.client_storage.set_async(
                "settings_schema_version", self.SETTINGS_SCHEMA_VERSION
            )

    # --- Instructions & Keywords ---
    async def get_global_instruction(self):
        return await self.page.client_storage.get_async("global_instruction")

    async def save_global_instruction(self, instruction: str):
        await self.page.client_storage.set_async("global_instruction", instruction)

    async def get_target_keywords(self):
        return await self.page.client_storage.get_async("target_keywords")

    async def save_target_keywords(self, keywords: str):
        await self.page.client_storage.set_async("target_keywords", keywords)

    # --- Templates ---
    async def get_templates(self):
        return await self.page.client_storage.get_async("prompt_templates") or {}

    async def save_templates(self, templates: dict):
        await self.page.client_storage.set_async("prompt_templates", templates)

    # --- History ---
    @staticmethod
    def _validate_history(value: object) -> list[HistoryEntry]:
        if not isinstance(value, list):
            raise HistoryStorageError("履歴の形式を確認できません。既存データは変更していません")
        ids: set[str] = set()
        for entry in value:
            if not isinstance(entry, dict) or any(not isinstance(key, str) for key in entry):
                raise HistoryStorageError(
                    "履歴の形式を確認できません。既存データは変更していません"
                )
            for key in HistoryEntry.__annotations__:
                if key in entry and not isinstance(entry[key], str):
                    raise HistoryStorageError(
                        "履歴の形式を確認できません。既存データは変更していません"
                    )
            record_id = entry.get("id")
            if record_id:
                if record_id in ids:
                    raise HistoryStorageError(
                        "履歴IDが重複しています。既存データは変更していません"
                    )
                ids.add(record_id)
        # Retain unknown legacy fields and prevent callers from mutating storage snapshots.
        return cast(list[HistoryEntry], deepcopy(value))

    async def _read_history(self) -> list[HistoryEntry]:
        try:
            value = await self.page.client_storage.get_async("generation_history")
            if value is None and not await self.page.client_storage.contains_key_async(
                "generation_history"
            ):
                return []
        except Exception:
            raise HistoryStorageError(
                "履歴を読み込めませんでした。保存・削除は行っていません"
            ) from None
        return self._validate_history(value)

    async def _write_history(self, history: list[HistoryEntry]) -> None:
        await self._write_value("generation_history", history)

    async def _write_value(self, key: str, value: object) -> None:
        async def write() -> None:
            try:
                result = await self.page.client_storage.set_async(key, value)
                if result is False:
                    raise HistoryStorageError("履歴を保存できませんでした")
            except Exception:
                raise HistoryStorageError(
                    "履歴を保存できませんでした。保存状態を再確認してください"
                ) from None

        task = asyncio.create_task(write())
        cancelled = False
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                # Repeated cancellation must not release an in-flight write's lock.
                cancelled = True
        task.result()
        if cancelled:
            raise asyncio.CancelledError

    async def get_history(self) -> list[HistoryEntry]:
        async with self._history_lock:
            return await self._read_history()

    async def append_history(self, entries: list[HistoryEntry]) -> None:
        additions = self._validate_history(entries)
        async with self._history_lock:
            history = await self._read_history()
            combined = self._validate_history(history + additions)
            await self._write_history(combined)

    async def update_history_entry(self, entry: HistoryEntry) -> None:
        update = self._validate_history([entry])[0]
        record_id = update.get("id")
        if not record_id:
            raise HistoryStorageError("更新対象の履歴IDがありません")
        async with self._history_lock:
            history = await self._read_history()
            for index, existing in enumerate(history):
                if existing.get("id") == record_id:
                    updated = {**existing, **update}
                    if "timestamp" in existing:
                        updated["timestamp"] = existing["timestamp"]
                    history[index] = cast(HistoryEntry, updated)
                    await self._write_history(history)
                    return
            raise HistoryEntryMissingError(
                "対象の履歴は削除済み、または未保存です。画面の結果はコピーできますが、履歴へは反映していません"
            )

    async def _read_history_backup(self) -> list[HistoryEntry]:
        try:
            value = await self.page.client_storage.get_async(self.HISTORY_BACKUP_KEY)
            if value is None and not await self.page.client_storage.contains_key_async(
                self.HISTORY_BACKUP_KEY
            ):
                # Existing installations have no backup; no migration/write is needed.
                return []
        except Exception:
            raise HistoryStorageError("履歴の復元用バックアップを読み込めませんでした") from None
        if (
            not isinstance(value, dict)
            or type(value.get("schema_version")) is not int
            or value.get("schema_version") != self.HISTORY_BACKUP_SCHEMA_VERSION
        ):
            raise HistoryStorageError("履歴の復元用バックアップの形式に対応していません")
        return self._validate_history(value.get("entries"))

    async def clear_history(self, expected_history: list[HistoryEntry] | None = None) -> None:
        expected = (
            self._validate_history(expected_history) if expected_history is not None else None
        )
        async with self._history_lock:
            history = await self._read_history()
            if expected is not None and history != expected:
                raise HistoryStorageError(
                    "確認中に履歴が変更されました。内容を確認して全削除をやり直してください"
                )
            if not history:
                return  # Do not replace the last useful backup with an empty one.
            # Refuse to overwrite an unreadable or future-format backup.
            await self._read_history_backup()
            backup = {"schema_version": self.HISTORY_BACKUP_SCHEMA_VERSION, "entries": history}
            await self._write_value(self.HISTORY_BACKUP_KEY, backup)
            if await self._read_history_backup() != history:
                raise HistoryStorageError("バックアップを確認できないため、履歴は削除していません")
            await self._write_history([])

    async def restore_history(self) -> int:
        """Merge the last clear backup; newer records win and retries add no duplicates."""
        async with self._history_lock:
            history = await self._read_history()
            backup = await self._read_history_backup()
            ids = {entry["id"] for entry in history if entry.get("id")}
            # Match legacy records by value, consuming matches to retain identical
            # legacy records' multiplicity without duplicating them on repeat restore.
            unmatched = [entry for entry in history if not entry.get("id")]
            additions: list[HistoryEntry] = []
            for entry in backup:
                if entry.get("id"):
                    if entry["id"] not in ids:
                        additions.append(entry)
                elif entry in unmatched:
                    unmatched.remove(entry)
                else:
                    additions.append(entry)
            if additions:
                await self._write_history(self._validate_history(additions + history))
            return len(additions)

    # --- Session Context ---
    async def get_last_domain(self):
        return await self.page.client_storage.get_async("last_domain")

    async def save_last_domain(self, domain: str):
        await self.page.client_storage.set_async("last_domain", domain)
