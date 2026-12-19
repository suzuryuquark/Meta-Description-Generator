import multiprocessing
import sys

if __name__ == "__main__":
    # PyInstaller must dispatch spawned fetch workers before importing the GUI.
    multiprocessing.freeze_support()

import flet as ft

from services.export_service import ExportService
from services.gemini_service import GeminiService
from services.operation_tracker import OperationTracker
from services.storage_service import SettingsStorageError, StorageService
from services.website_fetch_service import WebsiteFetchService
from ui.bulk_view import BulkView
from ui.dialogs import DialogManager
from ui.error_presenter import ErrorPresenter
from ui.generate_view import GenerateView
from ui.history_view import HistoryView
from ui.shutdown_controller import ShutdownController, check_unsaved_results
from ui_components import ResultCard


async def main(
    page: ft.Page, *, shutdown_factory: type[ShutdownController] = ShutdownController
) -> None:
    page.title = "AI Meta Description Generator"
    page.theme_mode = ft.ThemeMode.LIGHT
    page.padding = 20
    page.window.width = 1200
    page.window.height = 1200
    page.window.center()
    page.scroll = None

    # Initialize Services
    storage = StorageService(page)
    export_service = ExportService()
    gemini_service = GeminiService()
    website_fetch_service = WebsiteFetchService()
    error_service = ErrorPresenter(page)
    dialogs = DialogManager(page)

    # Status Bar State
    status_text = ft.Text("")
    status_container = ft.Container(
        content=status_text,
        padding=10,
        bgcolor=ft.Colors.BLUE_GREY_50,
        border=ft.border.only(top=ft.BorderSide(1, ft.Colors.BLUE_GREY_100)),
        width=float("inf"),
        height=50,
    )

    async def show_status(message):
        status_text.value = message
        status_text.color = ft.Colors.BLUE
        status_text.update()

    async def show_error(message):
        status_text.value = f"エラー: {message}"
        status_text.color = ft.Colors.RED
        status_text.update()

    # Views
    history_view = HistoryView(
        page, storage, export_service, error_service, show_status, show_error
    )

    generate_view = GenerateView(
        page,
        storage,
        error_service,
        gemini_service,
        website_fetch_service,
        show_status,
        show_error,
        load_history_cmd=history_view.load_history,
    )

    bulk_view = BulkView(
        page,
        storage,
        error_service,
        gemini_service,
        website_fetch_service,
        show_status,
        show_error,
        load_history_cmd=history_view.load_history,
        get_settings=lambda: {
            "api_key": generate_view.api_key_input.value,
            "model": generate_view.model_dropdown.value,
            "global_instruction": generate_view.global_instruction_input.value,
            "target_keywords": generate_view.target_keywords_input.value,
            "tone": generate_view.tone_dropdown.value,
            "output_language": generate_view.output_language_dropdown.value,
        },
    )

    def toggle_theme(_):
        page.theme_mode = (
            ft.ThemeMode.DARK if page.theme_mode == ft.ThemeMode.LIGHT else ft.ThemeMode.LIGHT
        )
        page.update()

    shutdown: ShutdownController
    page.appbar = ft.AppBar(
        leading=ft.Icon(ft.Icons.AUTO_AWESOME),
        title=ft.Text("AI Meta Description Generator"),
        bgcolor=ft.Colors.BLUE_GREY_50,
        actions=[
            ft.PopupMenuButton(
                items=[
                    ft.PopupMenuItem(
                        text="CSVエクスポート",
                        icon=ft.Icons.DOWNLOAD,
                        on_click=history_view.export_click,
                    ),
                    ft.PopupMenuItem(),
                    ft.PopupMenuItem(
                        text="テーマ切替",
                        on_click=toggle_theme,
                    ),
                    ft.PopupMenuItem(),
                    ft.PopupMenuItem(
                        text="GitHub",
                        on_click=lambda _: page.launch_url(
                            "https://github.com/suzuryuquark/Meta-Description-Generator"
                        ),
                    ),
                    ft.PopupMenuItem(
                        text="更新履歴", on_click=lambda _: dialogs.show_changelog_dialog()
                    ),
                    ft.PopupMenuItem(text="情報", on_click=lambda _: dialogs.show_about_dialog()),
                    ft.PopupMenuItem(),
                    ft.PopupMenuItem(
                        text="終了",
                        icon=ft.Icons.EXIT_TO_APP,
                        on_click=lambda e: page.run_task(shutdown.request_close, e),
                    ),
                ]
            ),
        ],
    )

    tabs = ft.Tabs(
        selected_index=0,
        animation_duration=300,
        tabs=[
            ft.Tab(text="生成", icon=ft.Icons.CREATE, content=generate_view),
            ft.Tab(text="一括生成", icon=ft.Icons.BATCH_PREDICTION, content=bulk_view),
            ft.Tab(text="履歴", icon=ft.Icons.HISTORY, content=history_view),
        ],
        expand=True,
    )

    operations = OperationTracker()
    generate_view.operations = operations
    bulk_view.operations = operations
    history_view.operations = operations

    async def has_unsaved_results() -> bool:
        cards = [
            card for card in generate_view.results_column.controls if isinstance(card, ResultCard)
        ]
        return await check_unsaved_results(storage, cards, bool(bulk_view.retryable_urls))

    def set_closing_busy(busy: bool) -> None:
        tabs.disabled = busy
        page.appbar.disabled = busy
        if busy:
            status_text.value = "終了待機中：生成・保存の完了を待っています..."
        else:
            status_text.value = "操作を再開できます"
        page.update()

    def stop_bulk() -> None:
        bulk_view._cancel_requested = True
        bulk_view._cancel_event.set()

    shutdown = shutdown_factory(
        page, operations, stop_bulk, has_unsaved_results, set_closing_busy, show_error
    )

    async def window_event(event: ft.WindowEvent) -> None:
        if event.data == "close":
            await shutdown.request_close(event)

    page.window.prevent_close = True
    page.window.on_event = window_event
    page.on_disconnect = shutdown.disconnected
    page.on_connect = shutdown.reconnected
    page.add(ft.Column([tabs, status_container], expand=True))

    # Initial Load
    async def initialize() -> None:
        try:
            await storage.migrate_settings()
        except SettingsStorageError as exc:
            await show_error(str(exc))
        # A settings migration warning must not suppress an independent API-key
        # read. GenerateView handles key and persistence errors without turning
        # them into an implicit "do not save" choice.
        await generate_view.initialize()
        await history_view.load_history()

    await operations.run(initialize)
    page.update()
    # Explicit test handshake, only after storage and all initial views are ready.
    import os

    if os.environ.get("MDG_STARTUP_PROBE") == "1":
        print("MDG_STARTUP_READY", flush=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["--check-shutdown"]:
        from scripts.check_shutdown import check_shutdown

        raise SystemExit(check_shutdown())
    if sys.argv[1:] == ["--check-fetch-worker"]:
        from scripts.check_fetch_worker import check_fetch_worker

        raise SystemExit(check_fetch_worker())
    for phase in ("write", "read", "cleanup"):
        if sys.argv[1:] == [f"--check-api-key-storage-{phase}"]:
            from scripts.check_api_key_storage import check_api_key_storage

            raise SystemExit(check_api_key_storage(phase))
    ft.app(target=main)
