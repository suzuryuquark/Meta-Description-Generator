from types import SimpleNamespace

import flet as ft

from ui.dialogs import DialogManager


def test_changelog_is_independent_of_current_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    dialogs: list[ft.AlertDialog] = []
    manager = DialogManager(SimpleNamespace(open=dialogs.append))
    manager.show_changelog_dialog()
    assert dialogs[0].content.content.controls[0].value.startswith("## v1.5.3 (")


def test_changelog_has_bounded_scroll_area_and_separate_close_button():
    dialogs: list[ft.AlertDialog] = []
    closed: list[ft.AlertDialog] = []
    manager = DialogManager(SimpleNamespace(open=dialogs.append, close=closed.append))
    manager.show_changelog_dialog()
    dialog = dialogs[0]
    viewport = dialog.content
    assert isinstance(viewport, ft.Container)
    assert viewport.height == 400
    assert viewport.clip_behavior == ft.ClipBehavior.HARD_EDGE
    assert isinstance(viewport.content, ft.Column)
    assert viewport.content.scroll == ft.ScrollMode.AUTO
    markdown = viewport.content.controls[0]
    assert isinstance(markdown, ft.Markdown)
    assert "## v1.5.2" in markdown.value  # Older entries remain scroll-accessible.
    assert dialog.actions[0].text == "閉じる"
    dialog.actions[0].on_click(None)
    assert closed == [dialog]


def test_version_dialog_matches_release_target():
    dialogs: list[ft.AlertDialog] = []
    manager = DialogManager(SimpleNamespace(open=dialogs.append))
    manager.show_about_dialog()
    assert dialogs[0].content.value.startswith("AI Meta Description Generator v1.5.3\n")
