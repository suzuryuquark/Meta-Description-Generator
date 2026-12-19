"""Packaged probe for DPAPI persistence through Flet client storage."""

import flet as ft

from services.api_key_store import WindowsDpapiApiKeyStore

PROBE_SECRET = "mdg-acceptance-dummy-secret"


class _ProbeApiKeyStore(WindowsDpapiApiKeyStore):
    """Use isolated keys so the diagnostic never touches the user's API key."""

    LEGACY_KEY = "mdg_acceptance_probe_api_key_legacy"
    PROTECTED_KEY = "mdg_acceptance_probe_api_key_protected"


async def run_probe(page: ft.Page, phase: str) -> None:
    store = _ProbeApiKeyStore(page.client_storage)
    if phase == "cleanup":
        await store.delete()
        if await store.has_saved_key():
            raise RuntimeError("probe cleanup failed")
        return

    if phase == "write":
        await store.delete()
        await page.client_storage.set_async(store.LEGACY_KEY, PROBE_SECRET)
        restored = await store.get()
        payload = await page.client_storage.get_async(store.PROTECTED_KEY)
        if restored != PROBE_SECRET:
            raise RuntimeError("probe migration mismatch")
        if await page.client_storage.contains_key_async(store.LEGACY_KEY):
            raise RuntimeError("probe legacy value remained")
        if PROBE_SECRET in repr(payload):
            raise RuntimeError("probe plaintext remained in protected payload")
        return

    if phase == "read":
        restored = await store.get()
        payload = await page.client_storage.get_async(store.PROTECTED_KEY)
        if restored != PROBE_SECRET:
            raise RuntimeError("probe restart restore mismatch")
        if PROBE_SECRET in repr(payload):
            raise RuntimeError("probe plaintext remained after restart")
        await store.delete()
        if await store.has_saved_key():
            raise RuntimeError("probe delete failed")
        return

    raise ValueError("unsupported API-key storage probe phase")


def check_api_key_storage(phase: str) -> int:
    result = 1

    async def start(page: ft.Page) -> None:
        nonlocal result
        try:
            await run_probe(page, phase)
            result = 0
        except Exception:
            # Diagnostic output must not include storage values or native errors.
            result = 1
        finally:
            page.window.close()

    ft.app(target=start, view=ft.AppView.FLET_APP_HIDDEN)
    return result
