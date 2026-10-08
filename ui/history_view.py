import asyncio
import datetime

import flet as ft

import ui_components
from services.error_service import user_error_message
from services.export_service import ExportService
from services.operation_tracker import OperationTracker, tracked_callback, tracked_view
from services.storage_service import HistoryStorageError, StorageService


@tracked_view
class HistoryView(ft.Container):
    PAGE_SIZE = 50

    def __init__(
        self,
        page: ft.Page,
        storage: StorageService,
        export_service: ExportService,
        error_service,
        show_status,
        show_error,
    ):
        super().__init__()
        self.page = page
        self.operations: OperationTracker | None = None
        self.storage = storage
        self.export_service = export_service
        self.error_service = error_service
        self.show_status = show_status
        self.show_error = show_error
        self.padding = 10
        self.expand = True
        self.display_limit = self.PAGE_SIZE
        self._clear_dialog_open = False

        self.build_ui()

    def build_ui(self):
        self.history_column = ft.Column(spacing=10, scroll=ft.ScrollMode.AUTO)
        self.history_summary = ft.Text("生成履歴", size=18, weight=ft.FontWeight.BOLD)
        self.more_button = ft.TextButton(
            "さらに50件表示", on_click=self.show_more_history, visible=False
        )

        # FilePicker for Export
        self.csv_picker = ft.FilePicker(on_result=self.on_export_result)
        self.page.overlay.append(self.csv_picker)

        self.content = ft.Column(
            [
                ft.Row(
                    [
                        self.history_summary,
                        ft.Row(
                            [
                                ft.ElevatedButton(
                                    "CSVエクスポート",
                                    icon=ft.Icons.DOWNLOAD,
                                    on_click=lambda e: self.page.run_task(self.export_click, e),
                                ),
                                ft.IconButton(
                                    icon=ft.Icons.DELETE_SWEEP,
                                    tooltip="保存済みの履歴を全件削除",
                                    on_click=lambda e: self.page.run_task(
                                        self.clear_history_click, e
                                    ),
                                ),
                                ft.TextButton(
                                    "直前の全削除を復元", on_click=self.restore_history_click
                                ),
                            ],
                            spacing=10,
                        ),
                    ],
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                ),
                self.history_column,
                self.more_button,
            ],
            spacing=10,
            scroll=ft.ScrollMode.AUTO,
        )

    async def load_history(self) -> None:
        try:
            history = await self.storage.get_history()
        except HistoryStorageError as exc:
            await self.show_error(str(exc))
            return
        self.history_column.controls.clear()
        for entry in reversed(history[-self.display_limit :]):
            card = ui_components.create_history_card(entry, self.copy_to_clipboard)
            self.history_column.controls.append(card)
        self.history_summary.value = (
            f"生成履歴（保存 {len(history)}案 / 表示 {min(len(history), self.display_limit)}案）"
        )
        self.more_button.visible = len(history) > self.display_limit
        self.update()

    async def show_more_history(self, _event: ft.ControlEvent) -> None:
        self.display_limit += self.PAGE_SIZE
        await self.load_history()

    async def clear_history_click(self, e: ft.ControlEvent) -> None:
        if self._clear_dialog_open:
            return
        self._clear_dialog_open = True
        try:
            snapshot = await self.storage.get_history()
        except HistoryStorageError as exc:
            self._clear_dialog_open = False
            await self.show_error(str(exc))
            return
        except asyncio.CancelledError:
            self._clear_dialog_open = False
            raise
        if not snapshot:
            self._clear_dialog_open = False
            await self.show_status("削除する履歴はありません")
            return

        def dismiss(_event: ft.ControlEvent) -> None:
            self._clear_dialog_open = False

        def cancel(_event: ft.ControlEvent) -> None:
            self.page.close(dialog)
            self._clear_dialog_open = False

        executing = False

        @tracked_callback(self)
        async def confirm(_event: ft.ControlEvent) -> None:
            nonlocal executing
            if executing:
                return
            executing = True
            try:
                await self.storage.clear_history(expected_history=snapshot)
                self.page.close(dialog)
                self._clear_dialog_open = False
                self.display_limit = self.PAGE_SIZE
                await self.load_history()
                await self.show_status("履歴を全削除しました。「直前の全削除を復元」で戻せます")
            except HistoryStorageError as exc:
                self.page.close(dialog)
                self._clear_dialog_open = False
                await self.show_error(str(exc))

        dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text("履歴を全件削除しますか？"),
            content=ft.Text(
                f"保存済みの{len(snapshot)}案を削除します。削除前の履歴を1世代保存します。"
                "以前の復元用バックアップは置き換わります。必要な履歴はCSVへ退避してください。"
            ),
            actions=[
                ft.TextButton("キャンセル", on_click=cancel),
                ft.TextButton("全削除", on_click=confirm),
            ],
            on_dismiss=dismiss,
        )
        try:
            self.page.open(dialog)
        except Exception:
            self._clear_dialog_open = False
            raise

    async def restore_history_click(self, _event: ft.ControlEvent) -> None:
        try:
            count = await self.storage.restore_history()
            await self.load_history()
            await self.show_status(
                f"{count}案を復元しました。現在の履歴は保持しています"
                if count
                else "復元する履歴はありません（バックアップなし、または復元済み）"
            )
        except HistoryStorageError as exc:
            await self.show_error(str(exc))

    async def export_click(self, e: ft.ControlEvent) -> None:
        try:
            history = await self.storage.get_history()
        except HistoryStorageError as exc:
            await self.show_error(str(exc))
            return
        if not history:
            await self.show_error("保存する履歴がありません")
            return
        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        self.csv_picker.save_file(
            file_name=f"meta_descriptions_{timestamp}.csv", allowed_extensions=["csv"]
        )

    async def on_export_result(self, e: ft.FilePickerResultEvent) -> None:
        if e.path:
            try:
                history = await self.storage.get_history()
                await asyncio.to_thread(self.export_service.export_history_to_csv, e.path, history)
                await self.show_status(f"CSVを保存しました: {e.path}")
            except Exception as ex:
                if not await self.error_service.handle_exception(ex, "CSVエクスポート"):
                    await self.show_error(user_error_message(ex))

    async def copy_to_clipboard(self, e):
        self.page.set_clipboard(e.control.data)
        self.page.open(ft.SnackBar(content=ft.Text("コピーしました！")))
