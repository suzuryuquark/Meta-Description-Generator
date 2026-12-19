import asyncio
from copy import deepcopy
from types import SimpleNamespace
from typing import Any, cast

import pytest

from models.gemini_errors import GeminiAPIError
from models.generation import DEFAULT_GEMINI_MODEL, DEFAULT_OUTPUT_LANGUAGE, GeminiModelInfo
from services.storage_service import SettingsStorageError
from ui.generate_view import GenerateView


class FakeStorage:
    def __init__(self, templates, cached_models=None, saved_model=DEFAULT_GEMINI_MODEL):
        self.templates = templates
        self.cached_models = list(cached_models or [])
        self.saved_model = saved_model
        self.saved_api_key = ""
        self.api_key_persistence_enabled = True
        self.api_key_error = None
        self.deleted_api_key = False

    async def get_api_key(self):
        if self.api_key_error is not None:
            raise self.api_key_error
        return self.saved_api_key

    async def save_api_key(self, api_key):
        self.saved_api_key = api_key
        self.deleted_api_key = False

    async def delete_api_key(self):
        self.saved_api_key = ""
        self.deleted_api_key = True

    async def has_api_key(self):
        return bool(self.saved_api_key)

    async def get_api_key_persistence_enabled(self):
        return self.api_key_persistence_enabled

    async def save_api_key_persistence_enabled(self, enabled):
        self.api_key_persistence_enabled = enabled

    async def get_gemini_model(self):
        return self.saved_model

    async def save_gemini_model(self, model_name):
        self.saved_model = model_name

    async def get_cached_gemini_models(self):
        return list(self.cached_models)

    async def save_cached_gemini_models(self, models):
        self.cached_models = list(models)

    async def get_templates(self):
        return deepcopy(self.templates)

    async def save_templates(self, templates):
        self.templates = templates


async def noop_status(_message):
    return None


def make_view(storage: FakeStorage) -> GenerateView:
    view = GenerateView(
        page=SimpleNamespace(),
        storage=cast(Any, storage),
        error_service=None,
        gemini_service=cast(Any, None),
        website_fetch_service=cast(Any, None),
        show_status=noop_status,
        show_error=noop_status,
        load_history_cmd=None,
    )
    view.update = lambda: None
    return view


def test_description_length_requirements_are_visible():
    view = make_view(FakeStorage({}))

    note = view.description_length_note.value
    assert "日本語 100～150文字" in note
    assert "英語 100～160文字を推奨" in note
    assert "英語は100～220文字を受け入れ" in note
    assert "161～220文字は警告表示" in note


def test_api_key_security_guidance_is_visible():
    view = make_view(FakeStorage({}))

    note = view.api_key_security_note.value
    assert "このアプリ専用" in note
    assert "Gemini APIのみに制限" in note
    assert "利用量・請求アラート" in note
    assert "利用停止を保証しません" in note
    assert "共用PCでは保存をオフ" in note
    assert "保存ボタンで反映" in note


def test_save_api_key_uses_encrypted_persistence_selection():
    storage = FakeStorage({})
    view = make_view(storage)
    messages = []

    async def show_status(message):
        messages.append(message)

    view.show_status = show_status
    view.api_key_input.value = "dummy-api-key"
    view.persist_api_key_checkbox.value = True

    asyncio.run(view.save_api_key_click(None))

    assert storage.saved_api_key == "dummy-api-key"
    assert storage.api_key_persistence_enabled is True
    assert messages == ["APIキーをWindowsで暗号化して保存しました"]


def test_session_only_api_key_removes_persisted_value_but_keeps_input():
    storage = FakeStorage({})
    storage.saved_api_key = "old-dummy-key"
    view = make_view(storage)
    messages = []

    async def show_status(message):
        messages.append(message)

    view.show_status = show_status
    view.api_key_input.value = "session-dummy-key"
    view.persist_api_key_checkbox.value = False

    asyncio.run(view.save_api_key_click(None))

    assert storage.saved_api_key == ""
    assert storage.api_key_persistence_enabled is False
    assert view.api_key_input.value == "session-dummy-key"
    assert messages == ["APIキーは保存せず、このセッションだけで使用します"]


def test_key_read_failure_keeps_default_save_choice_and_reentry_encrypts():
    storage = FakeStorage({})
    storage.api_key_error = SettingsStorageError(
        "保存済みAPIキーを復号できません。入力し直して保存してください"
    )
    view = make_view(storage)
    errors = []

    async def show_error(message):
        errors.append(message)

    view.show_error = show_error

    asyncio.run(view.initialize())

    assert view.api_key_input.value == ""
    assert view.persist_api_key_checkbox.value is True
    assert errors == ["保存済みAPIキーを復号できません。入力し直して保存してください"]

    storage.api_key_error = None
    view.api_key_input.value = "replacement-dummy-key"
    asyncio.run(view.save_api_key_click(None))

    assert storage.saved_api_key == "replacement-dummy-key"
    assert storage.api_key_persistence_enabled is True
    assert storage.deleted_api_key is False


def test_key_read_failure_preserves_explicit_session_only_choice():
    storage = FakeStorage({})
    storage.api_key_persistence_enabled = False
    storage.api_key_error = SettingsStorageError("保存済みAPIキーを復号できません")
    view = make_view(storage)

    asyncio.run(view.initialize())

    assert view.api_key_input.value == ""
    assert view.persist_api_key_checkbox.value is False


def test_initialize_restores_cached_model_options_and_selection():
    cached = [
        GeminiModelInfo("gemini-stable", "Gemini Stable", "Stable"),
        GeminiModelInfo("gemini-preview", "Gemini Preview", "Preview"),
    ]
    view = make_view(FakeStorage({}, cached, saved_model="gemini-preview"))

    asyncio.run(view.initialize())

    assert view.model_dropdown.value == "gemini-preview"
    assert [(option.key, option.text) for option in view.model_dropdown.options] == [
        ("gemini-stable", "Gemini Stable [Stable]"),
        ("gemini-preview", "Gemini Preview [Preview]"),
    ]


def test_initialize_keeps_manually_entered_model_missing_from_cache():
    cached = [GeminiModelInfo("gemini-stable", "Gemini Stable", "Stable")]
    view = make_view(FakeStorage({}, cached, saved_model="gemini-custom"))

    asyncio.run(view.initialize())

    assert view.model_dropdown.value == "gemini-custom"
    assert view.model_dropdown.options[0].key == "gemini-custom"
    assert view.model_dropdown.options[0].text == "gemini-custom [現在の設定]"


def test_refresh_models_persists_successful_result():
    storage = FakeStorage({}, saved_model="gemini-current")
    view = make_view(storage)
    models = [GeminiModelInfo("gemini-new", "Gemini New", "Stable")]
    view.api_key_input.value = "dummy-api-key"
    view.model_dropdown.value = "gemini-current"
    view.gemini_service = cast(Any, SimpleNamespace(list_models=lambda _key: models))
    view.error_service = SimpleNamespace(handle_exception=lambda *_args: False)

    asyncio.run(view.refresh_models_click(None))

    assert storage.cached_models == models
    assert view.model_dropdown.value == "gemini-current"
    assert [option.key for option in view.model_dropdown.options] == [
        "gemini-current",
        "gemini-new",
    ]


def test_refresh_models_replaces_progress_status_after_critical_api_error():
    storage = FakeStorage({}, saved_model="gemini-current")
    view = make_view(storage)
    events: list[tuple[str, str]] = []
    handled: list[tuple[Exception, str]] = []
    error = GeminiAPIError(503)

    def fail(_api_key):
        raise error

    async def show_status(message):
        events.append(("status", message))

    async def show_error(message):
        events.append(("error", message))

    async def handle_exception(exc, context):
        handled.append((exc, context))
        return True

    view.api_key_input.value = "dummy-api-key"
    view.model_dropdown.value = "gemini-current"
    view.gemini_service = cast(Any, SimpleNamespace(list_models=fail))
    view.error_service = SimpleNamespace(handle_exception=handle_exception)
    view.show_status = show_status
    view.show_error = show_error

    asyncio.run(view.refresh_models_click(None))

    assert events == [
        ("status", "利用可能なGeminiモデルを取得中..."),
        ("error", str(error)),
    ]
    assert handled == [(error, "モデル一覧取得")]
    assert not view.refresh_models_btn.disabled


def test_template_saves_and_restores_output_language():
    storage = FakeStorage({"英語サイト": {}})
    view = make_view(storage)
    view.template_dropdown.value = "英語サイト"
    view.output_language_dropdown.value = "英語"

    asyncio.run(view.save_template_click(None))

    assert storage.templates["英語サイト"]["output_language"] == "英語"

    view.output_language_dropdown.value = DEFAULT_OUTPUT_LANGUAGE
    event = SimpleNamespace(control=SimpleNamespace(value="英語サイト"))
    asyncio.run(view.on_template_change(event))

    assert view.output_language_dropdown.value == "英語"


def test_existing_template_without_language_defaults_to_japanese():
    storage = FakeStorage({"既存": {"instruction": "共通指示"}})
    view = make_view(storage)
    view.output_language_dropdown.value = "英語"
    event = SimpleNamespace(control=SimpleNamespace(value="既存"))

    asyncio.run(view.on_template_change(event))

    assert view.output_language_dropdown.value == DEFAULT_OUTPUT_LANGUAGE


def test_legacy_string_template_defaults_to_japanese():
    storage = FakeStorage({"旧形式": "共通指示"})
    view = make_view(storage)
    view.output_language_dropdown.value = "英語"
    event = SimpleNamespace(control=SimpleNamespace(value="旧形式"))

    asyncio.run(view.on_template_change(event))

    assert view.global_instruction_input.value == "共通指示"
    assert view.output_language_dropdown.value == DEFAULT_OUTPUT_LANGUAGE


def fill_fields(view):
    view.global_instruction_input.value = "instruction"
    view.target_keywords_input.value = "keywords"
    view.domain_input.value = "https://example.com"
    view.path_input.value = "page"
    view.tone_dropdown.value = "親しみやすい (カジュアル)"
    view.output_language_dropdown.value = "英語"


def values(view):
    return {
        "instruction": view.global_instruction_input.value,
        "keywords": view.target_keywords_input.value,
        "domain": view.domain_input.value,
        "path": view.path_input.value,
        "tone": view.tone_dropdown.value,
        "output_language": view.output_language_dropdown.value,
    }


def test_new_template_keeps_saved_fields_and_results():
    storage = FakeStorage({})
    view = make_view(storage)
    opened: list[Any] = []
    view.page.open = opened.append
    view.page.close = lambda _dialog: None
    fill_fields(view)
    expected = values(view)
    import flet as ft

    result = ft.Text("existing result")
    view.results_column.controls.append(result)

    async def run():
        await view.new_template_click(None)
        dialog = opened[-1]
        dialog.content.value = "new"
        await dialog.actions[-1].on_click(None)

    asyncio.run(run())
    assert storage.templates["new"] == expected
    assert values(view) == expected
    assert view.template_dropdown.value == "new"
    assert view.results_column.controls == [result]


@pytest.mark.parametrize("saved", ["legacy instruction", {"instruction": "legacy instruction"}])
def test_old_template_resets_all_missing_fields(saved):
    view = make_view(FakeStorage({"old": saved}))
    fill_fields(view)
    asyncio.run(view.on_template_change(SimpleNamespace(control=SimpleNamespace(value="old"))))
    assert values(view) == {
        "instruction": "legacy instruction",
        "keywords": "",
        "domain": "",
        "path": "",
        "tone": "SEO重視 (デフォルト)",
        "output_language": DEFAULT_OUTPUT_LANGUAGE,
    }


def test_overwrite_and_reload_all_fields():
    storage = FakeStorage({"saved": {}})
    view = make_view(storage)
    fill_fields(view)
    expected = values(view)
    view.template_dropdown.value = "saved"
    asyncio.run(view.save_template_click(None))
    view._clear_inputs()
    asyncio.run(view.on_template_change(SimpleNamespace(control=SimpleNamespace(value="saved"))))
    assert values(view) == expected == storage.templates["saved"]


@pytest.mark.parametrize("saved", [None, 123, {"instruction": []}])
def test_invalid_template_preserves_inputs_and_reports_error(saved):
    storage = FakeStorage({"bad": saved})
    view = make_view(storage)
    fill_fields(view)
    expected = values(view)
    errors = []

    async def error(message):
        errors.append(message)

    view.show_error = error
    asyncio.run(view.on_template_change(SimpleNamespace(control=SimpleNamespace(value="bad"))))
    assert values(view) == expected
    assert errors
    assert storage.templates["bad"] == saved


def test_null_legacy_fields_and_unknown_language_use_defaults():
    view = make_view(
        FakeStorage({"old": {"keywords": None, "tone": None, "output_language": "unknown"}})
    )
    fill_fields(view)
    asyncio.run(view.on_template_change(SimpleNamespace(control=SimpleNamespace(value="old"))))
    assert view.target_keywords_input.value == ""
    assert view.tone_dropdown.value == "SEO重視 (デフォルト)"
    assert view.output_language_dropdown.value == DEFAULT_OUTPUT_LANGUAGE


def test_new_template_save_failure_keeps_inputs_and_selection(monkeypatch):
    storage = FakeStorage({})
    view = make_view(storage)
    fill_fields(view)
    expected = values(view)
    opened: list[Any] = []
    view.page.open = opened.append
    view.page.close = lambda _: pytest.fail("must not close failed save")

    async def fail(_templates):
        raise RuntimeError("test failure")

    monkeypatch.setattr(storage, "save_templates", fail)

    async def run():
        await view.new_template_click(None)
        dialog = opened[-1]
        dialog.content.value = "new"
        with pytest.raises(RuntimeError):
            await dialog.actions[-1].on_click(None)

    asyncio.run(run())
    assert not storage.templates
    assert view.template_dropdown.value is None
    assert values(view) == expected


def test_edit_during_save_is_kept_but_not_labeled_as_saved_template(monkeypatch):
    storage = FakeStorage({"saved": {}})
    view = make_view(storage)
    fill_fields(view)
    expected = values(view)
    view.template_dropdown.value = "saved"

    async def save(templates):
        view.target_keywords_input.value = "new edit"
        storage.templates = templates

    monkeypatch.setattr(storage, "save_templates", save)
    asyncio.run(view.save_template_click(None))
    assert storage.templates["saved"] == expected
    assert view.target_keywords_input.value == "new edit"
    assert not view.template_dropdown.value  # Flet represents cleared selection as an empty string.


def test_slow_previous_selection_does_not_replace_new_selection(monkeypatch):
    storage = FakeStorage({"a": "instruction a", "b": "instruction b"})
    view = make_view(storage)

    async def run():
        started, release = asyncio.Event(), asyncio.Event()
        count = 0

        async def get():
            nonlocal count
            count += 1
            if count == 1:
                started.set()
                await release.wait()
            return storage.templates

        monkeypatch.setattr(storage, "get_templates", get)
        first = asyncio.create_task(
            view.on_template_change(SimpleNamespace(control=SimpleNamespace(value="a")))
        )
        await started.wait()
        await view.on_template_change(SimpleNamespace(control=SimpleNamespace(value="b")))
        release.set()
        await first

    asyncio.run(run())
    assert view.global_instruction_input.value == "instruction b"
