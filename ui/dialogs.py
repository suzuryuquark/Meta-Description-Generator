import datetime
from pathlib import Path

import flet as ft


class DialogManager:
    def __init__(self, page: ft.Page):
        self.page = page

    def show_about_dialog(self):
        current_year = datetime.datetime.now().year
        self.page.open(
            ft.AlertDialog(
                title=ft.Text("バージョン情報"),
                content=ft.Text(
                    f"AI Meta Description Generator v1.5.3\n\n© {current_year} suzuryuquark"
                ),
            )
        )

    def show_changelog_dialog(self) -> None:
        changelog_content = "更新履歴が見つかりませんでした。"
        changelog_path = Path(__file__).resolve().parent.parent / "CHANGELOG.md"
        if changelog_path.is_file():
            changelog_content = changelog_path.read_text(encoding="utf-8")

        dialog: ft.AlertDialog
        dialog = ft.AlertDialog(
            title=ft.Text("更新履歴"),
            content=ft.Container(
                content=ft.Column(
                    controls=[ft.Markdown(changelog_content)],
                    scroll=ft.ScrollMode.AUTO,
                ),
                width=600,
                height=400,
                clip_behavior=ft.ClipBehavior.HARD_EDGE,
            ),
            actions=[ft.TextButton("閉じる", on_click=lambda _: self.page.close(dialog))],
        )
        self.page.open(dialog)
