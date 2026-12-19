import asyncio
from collections.abc import Awaitable, Callable

import flet as ft

from services.operation_tracker import OperationTracker
from services.storage_service import StorageService
from ui_components import ResultCard


async def check_unsaved_results(
    storage: StorageService, cards: list[ResultCard], has_retryable_urls: bool
) -> bool:
    """Called after operations settle; avoid storage I/O without results to compare."""
    if has_retryable_urls:
        return True
    if not cards:
        return False
    history = await storage.get_history()
    by_id = {entry.get("id"): entry for entry in history if entry.get("id")}
    return any(
        (saved := by_id.get(card.history_id)) is None
        or (saved.get("title_tag"), saved.get("description")) != (card.title_tag, card.description)
        for card in cards
    )


class ShutdownController:
    def __init__(
        self,
        page: ft.Page,
        operations: OperationTracker,
        stop_bulk: Callable[[], None],
        unsaved: Callable[[], Awaitable[bool]],
        set_busy: Callable[[bool], None],
        show_error: Callable[[str], Awaitable[None]],
        *,
        timeout: float = 60,
    ) -> None:
        self.page = page
        self.operations = operations
        self.stop_bulk = stop_bulk
        self.unsaved = unsaved
        self.set_busy = set_busy
        self.show_error = show_error
        self.timeout = timeout
        self.pending = False
        self.closed = False

    def _resume(self) -> None:
        self.operations.closing = False
        self.pending = False
        self.set_busy(False)

    async def _close_window(self) -> None:
        if self.closed:
            return
        try:
            # Windows window_manager workaround used by Flet PR #6428.
            # Only release interception after work and discard checks have completed.
            self.page.window.prevent_close = False
            self.page.window.close()
            self.closed = True
        except Exception:
            self.page.window.prevent_close = True
            self._resume()
            await self.show_error("終了できませんでした。状態を確認して再度終了してください")

    async def request_close(self, _event: object = None) -> None:
        if self.pending or self.closed:
            return
        self.pending = True
        started = False

        def cancel(_event: object) -> None:
            nonlocal started
            if started:
                return
            started = True
            self.page.close(dialog)
            self.pending = False

        async def confirm(_event: object) -> None:
            nonlocal started
            if started:
                return
            started = True
            self.page.close(dialog)
            await self.finish()

        dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text("アプリを終了しますか？"),
            content=ft.Text(
                "通常生成・修正・保存の完了を待って終了します。一括生成の実行中・未実行分は中止します。"
                "未保存の入力設定は失われます。終了待機が長引く場合は画面に戻ります。"
            ),
            actions=[
                ft.TextButton("戻る", on_click=cancel),
                ft.TextButton("処理を待って終了", on_click=confirm),
            ],
        )
        try:
            self.page.open(dialog)
        except Exception:
            self.pending = False
            raise

    async def finish(self) -> None:
        self.operations.closing = True
        try:
            self.set_busy(True)
            self.stop_bulk()
            async with asyncio.timeout(self.timeout):
                await self.operations.wait_idle()
                unsaved = await self.unsaved()
            if unsaved:
                self._confirm_discard()
            else:
                await self._close_window()
        except asyncio.CancelledError:
            self._resume()
            raise
        except Exception:
            self._resume()
            await self.show_error(
                "終了を中止しました。処理の完了・保存状態を確認して再度終了してください"
            )

    def _confirm_discard(self) -> None:
        resolved = False

        def back(_event: object) -> None:
            nonlocal resolved
            if resolved:
                return
            resolved = True
            self.page.close(dialog)
            self._resume()

        async def discard(_event: object) -> None:
            nonlocal resolved
            if resolved:
                return
            resolved = True
            self.page.close(dialog)
            await self._close_window()

        dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text("未保存の結果・再実行待ちがあります"),
            content=ft.Text(
                "手動編集・未保存の結果、または一括生成の再実行待ちが残っています。これらを破棄して終了しますか？"
            ),
            actions=[
                ft.TextButton("戻って確認", on_click=back),
                ft.TextButton("保存せず終了", on_click=discard),
            ],
        )
        self.page.open(dialog)

    async def disconnected(self, _event: object = None) -> None:
        # An unexpected transport loss cannot guarantee client_storage writes.
        # Never force-kill Python and its already-issued writes on disconnect.
        if not self.closed:
            self.operations.closing = True
            self.stop_bulk()

    async def reconnected(self, _event: object = None) -> None:
        if not self.closed and not self.pending:
            self._resume()
