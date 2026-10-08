import flet as ft

from services.error_service import describe_error, record_error


class ErrorPresenter:
    """Keep Flet notification rendering out of the service layer."""

    def __init__(self, page: ft.Page) -> None:
        self.page = page

    async def handle_exception(self, ex: Exception, context: str = "") -> bool:
        # Legacy callers may supply a URL in context: deliberately never render/log it.
        notice = describe_error(ex)
        record_error(notice)
        if not notice.stop_batch:
            return False
        dialog: ft.AlertDialog
        dialog = ft.AlertDialog(
            title=ft.Text(notice.title),
            content=ft.Text(notice.message),
            actions=[ft.TextButton("閉じる", on_click=lambda _: self.page.close(dialog))],
        )
        self.page.open(dialog)
        return True
