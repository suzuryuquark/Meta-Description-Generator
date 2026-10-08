from typing import Protocol

from services.windows_dpapi import SecretProtectionError, WindowsDpapiProtector


class ClientStorage(Protocol):
    async def get_async(self, key: str) -> object: ...

    async def set_async(self, key: str, value: object) -> object: ...

    async def contains_key_async(self, key: str) -> bool: ...

    async def remove_async(self, key: str) -> object: ...


class SecretProtector(Protocol):
    def protect(self, plaintext: str) -> str: ...

    def unprotect(self, ciphertext: str) -> str: ...


class ApiKeyStoreError(Exception):
    """Safe API-key storage error that never contains secret material."""


class WindowsDpapiApiKeyStore:
    LEGACY_KEY = "gemini_api_key"
    PROTECTED_KEY = "gemini_api_key_protected"
    SCHEMA_VERSION = 1
    PROTECTION = "windows-dpapi-current-user"
    MAX_API_KEY_LENGTH = 4_096
    MAX_CIPHERTEXT_LENGTH = 16_384

    def __init__(
        self,
        client_storage: ClientStorage,
        protector: SecretProtector | None = None,
    ) -> None:
        self._storage = client_storage
        self._protector = protector or WindowsDpapiProtector()

    @classmethod
    def _ciphertext_from_payload(cls, value: object) -> str:
        if (
            not isinstance(value, dict)
            or set(value) != {"schema_version", "protection", "ciphertext"}
            or value.get("schema_version") != cls.SCHEMA_VERSION
            or value.get("protection") != cls.PROTECTION
        ):
            raise ApiKeyStoreError("保存済みAPIキーの形式を確認できません")
        ciphertext = value.get("ciphertext")
        if (
            not isinstance(ciphertext, str)
            or not ciphertext
            or len(ciphertext) > cls.MAX_CIPHERTEXT_LENGTH
        ):
            raise ApiKeyStoreError("保存済みAPIキーの形式を確認できません")
        return ciphertext

    def _decrypt_payload(self, value: object) -> str:
        ciphertext = self._ciphertext_from_payload(value)
        try:
            plaintext = self._protector.unprotect(ciphertext)
        except SecretProtectionError:
            raise ApiKeyStoreError(
                "保存済みAPIキーを復号できません。入力し直して保存してください"
            ) from None
        if not plaintext:
            raise ApiKeyStoreError("保存済みAPIキーの形式を確認できません")
        return plaintext

    async def _contains(self, key: str) -> bool:
        try:
            return await self._storage.contains_key_async(key)
        except Exception:
            raise ApiKeyStoreError("APIキーの保存状態を確認できませんでした") from None

    async def _remove_and_verify(self, key: str) -> None:
        if not await self._contains(key):
            return
        try:
            await self._storage.remove_async(key)
        except Exception:
            raise ApiKeyStoreError("保存済みAPIキーを削除できませんでした") from None
        if await self._contains(key):
            raise ApiKeyStoreError("保存済みAPIキーを削除できませんでした")

    async def _restore_protected_value(self, existed: bool, previous: object) -> None:
        try:
            if existed:
                result = await self._storage.set_async(self.PROTECTED_KEY, previous)
                if result is False:
                    raise ApiKeyStoreError("以前のAPIキー保存状態を復元できませんでした")
            else:
                await self._remove_and_verify(self.PROTECTED_KEY)
        except ApiKeyStoreError:
            raise
        except Exception:
            raise ApiKeyStoreError("以前のAPIキー保存状態を復元できませんでした") from None

    async def get(self) -> str | None:
        if await self._contains(self.PROTECTED_KEY):
            try:
                payload = await self._storage.get_async(self.PROTECTED_KEY)
            except Exception:
                raise ApiKeyStoreError("保存済みAPIキーを読み込めませんでした") from None
            plaintext = self._decrypt_payload(payload)
            if await self._contains(self.LEGACY_KEY):
                try:
                    legacy = await self._storage.get_async(self.LEGACY_KEY)
                except Exception:
                    raise ApiKeyStoreError("保存済みAPIキーを読み込めませんでした") from None
                if legacy == "":
                    await self._remove_and_verify(self.LEGACY_KEY)
                elif not isinstance(legacy, str) or len(legacy) > self.MAX_API_KEY_LENGTH:
                    raise ApiKeyStoreError("保存済みAPIキーの形式を確認できません")
                elif legacy != plaintext:
                    raise ApiKeyStoreError(
                        "保存済みAPIキーが複数あり一致しません。APIキーを入力し直して保存してください"
                    )
                else:
                    # A previous migration may have failed after verification.
                    await self._remove_and_verify(self.LEGACY_KEY)
            return plaintext

        if not await self._contains(self.LEGACY_KEY):
            return None
        try:
            legacy = await self._storage.get_async(self.LEGACY_KEY)
        except Exception:
            raise ApiKeyStoreError("保存済みAPIキーを読み込めませんでした") from None
        if legacy == "":
            await self._remove_and_verify(self.LEGACY_KEY)
            return None
        if not isinstance(legacy, str) or len(legacy) > self.MAX_API_KEY_LENGTH:
            raise ApiKeyStoreError("保存済みAPIキーの形式を確認できません")

        # Write, read back, decrypt, and compare before removing plaintext.
        await self.save(legacy)
        return legacy

    async def save(self, api_key: str) -> None:
        if not isinstance(api_key, str) or not api_key or len(api_key) > self.MAX_API_KEY_LENGTH:
            raise ApiKeyStoreError("保存するAPIキーを入力してください")
        try:
            ciphertext = self._protector.protect(api_key)
        except SecretProtectionError:
            raise ApiKeyStoreError(
                "APIキーをWindowsで暗号化できませんでした。キーは保存していません"
            ) from None
        payload = {
            "schema_version": self.SCHEMA_VERSION,
            "protection": self.PROTECTION,
            "ciphertext": ciphertext,
        }
        protected_existed = await self._contains(self.PROTECTED_KEY)
        previous_protected: object = None
        if protected_existed:
            try:
                previous_protected = await self._storage.get_async(self.PROTECTED_KEY)
            except Exception:
                raise ApiKeyStoreError("以前のAPIキー保存状態を確認できませんでした") from None
        try:
            result = await self._storage.set_async(self.PROTECTED_KEY, payload)
            if result is False:
                raise ApiKeyStoreError("APIキーを暗号化して保存できませんでした")
            saved = await self._storage.get_async(self.PROTECTED_KEY)
            if self._decrypt_payload(saved) != api_key:
                raise ApiKeyStoreError("保存したAPIキーを確認できませんでした")
        except ApiKeyStoreError:
            await self._restore_protected_value(protected_existed, previous_protected)
            raise
        except Exception:
            await self._restore_protected_value(protected_existed, previous_protected)
            raise ApiKeyStoreError("APIキーを暗号化して保存できませんでした") from None
        await self._remove_and_verify(self.LEGACY_KEY)

    async def delete(self) -> None:
        errors: list[ApiKeyStoreError] = []
        for key in (self.PROTECTED_KEY, self.LEGACY_KEY):
            try:
                await self._remove_and_verify(key)
            except ApiKeyStoreError as exc:
                errors.append(exc)
        if errors:
            raise ApiKeyStoreError("保存済みAPIキーを完全に削除できませんでした")

    async def has_saved_key(self) -> bool:
        return await self._contains(self.PROTECTED_KEY) or await self._contains(self.LEGACY_KEY)
