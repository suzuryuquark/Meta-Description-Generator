import asyncio
from types import SimpleNamespace
from typing import Any, cast

import pytest

from models.gemini_errors import GeminiAPIError
from models.generation import MetaSuggestion
from tests.unit.test_generate_view_templates import make_view
from tests.unit.test_history_transactions import make_storage


def setup_view():
    storage, _ = make_storage()
    view = make_view(cast(Any, storage))
    calls = []
    errors = []

    def generate(*args, **kwargs):
        calls.append(("generate", args, kwargs))
        return [MetaSuggestion(title="pattern", title_tag="title", description="a" * 100)]

    def refine(*args):
        calls.append(("refine", args, {}))
        return "r" * 100

    async def noop(*_args):
        pass

    async def show_error(message):
        errors.append(message)

    async def handle(*_args):
        return False

    view.gemini_service = cast(
        Any, SimpleNamespace(generate_descriptions=generate, refine_description=refine)
    )
    view.website_fetch_service = cast(Any, SimpleNamespace(fetch_text=lambda url: "body:" + url))
    view.load_history_cmd = noop
    view.show_status = noop
    view.show_error = show_error
    view.error_service = SimpleNamespace(handle_exception=handle)
    view.api_key_input.value = "dummy-original"
    view.domain_input.value = "https://example.com"
    view.path_input.value = "original"
    view.model_dropdown.value = "model-original"
    view.global_instruction_input.value = "original instruction"
    view.target_keywords_input.value = "original keywords"
    view.output_language_dropdown.value = "英語"
    view.tone_dropdown.value = "original tone"
    return view, calls, errors


def change_inputs(view):
    view.api_key_input.value = "dummy-new"
    view.domain_input.value = "https://other.example"
    view.path_input.value = "new"
    view.model_dropdown.value = "model-new"
    view.global_instruction_input.value = "new instruction"
    view.target_keywords_input.value = "new keywords"
    view.output_language_dropdown.value = "日本語"
    view.tone_dropdown.value = "new tone"


def test_snapshot_precedes_first_await_and_duplicate_start_is_ignored(monkeypatch):
    view, calls, _ = setup_view()

    async def mutate_during_save(_instruction):
        change_inputs(view)
        await view.generate_descriptions_click(cast(Any, None))

    monkeypatch.setattr(view.storage, "save_global_instruction", mutate_during_save)
    asyncio.run(view.generate_descriptions_click(cast(Any, None)))
    assert len(calls) == 1
    _, args, kwargs = calls[0]
    assert args == (
        "dummy-original",
        "model-original",
        "body:https://example.com/original",
        "original instruction",
        "original keywords",
    )
    assert kwargs == {"tone": "original tone", "output_language": "英語"}
    card = view.results_column.controls[0]
    assert card.url == "https://example.com/original"
    assert card.generation_context.website_text == args[2]
    assert "dummy" not in repr(card.generation_context)
    assert not view._is_generating and not view.generate_btn.disabled


def test_refinement_restores_guard_when_error_reporting_fails(monkeypatch):
    view, _, _ = setup_view()

    def fail(*_args):
        raise RuntimeError("test")

    async def fail_handler(*_args):
        raise RuntimeError("handler")

    async def run():
        await view.generate_descriptions_click(cast(Any, None))
        card = view.results_column.controls[0]
        monkeypatch.setattr(view.gemini_service, "refine_description", fail)
        view.error_service.handle_exception = fail_handler
        with pytest.raises(RuntimeError, match="handler"):
            await view.refine_result(card, "refine")
        assert not card.is_refining

    asyncio.run(run())


def test_refinement_uses_card_context_and_current_credentials(monkeypatch):
    view, calls, _ = setup_view()

    async def run():
        await view.generate_descriptions_click(cast(Any, None))
        card = view.results_column.controls[0]
        monkeypatch.setattr(card, "update", lambda: None)
        change_inputs(view)
        await view.refine_result(card, "shorter")
        assert card.model_name == "model-original"
        assert card.description == "r" * 100
        assert not card.is_refining

    asyncio.run(run())
    assert calls[1][1] == (
        "dummy-new",
        "model-original",
        "body:https://example.com/original",
        "a" * 100,
        "original instruction",
        "original keywords",
        "shorter",
        "英語",
    )


@pytest.mark.parametrize("change", ["edit", "replace"])
def test_refinement_double_start_and_stale_response_do_not_overwrite(monkeypatch, change):
    view, calls, errors = setup_view()

    async def run():
        await view.generate_descriptions_click(cast(Any, None))
        card = view.results_column.controls[0]

        async def during_status(_message):
            await view.refine_result(card, "duplicate")
            if change == "edit":
                card.description_field.value = "manual"
            else:
                view.results_column.controls.clear()

        view.show_status = during_status
        await view.refine_result(card, "first")
        assert not card.is_refining
        assert card.description != "r" * 100
        assert errors
        assert len([call for call in calls if call[0] == "refine"]) == 1

    asyncio.run(run())


@pytest.mark.parametrize("phase", ["save", "fetch", "generate", "handler", "cancel"])
def test_generation_restores_controls_on_failure(monkeypatch, phase):
    view, _, _ = setup_view()

    def fail(*_args, **_kwargs):
        raise RuntimeError("test failure")

    async def fail_async(*_args):
        if phase == "cancel":
            raise asyncio.CancelledError
        fail()

    if phase in ("save", "cancel"):
        monkeypatch.setattr(view.storage, "save_global_instruction", fail_async)
    elif phase == "fetch":
        monkeypatch.setattr(view.website_fetch_service, "fetch_text", fail)
    else:
        monkeypatch.setattr(view.gemini_service, "generate_descriptions", fail)
    if phase == "handler":
        view.error_service.handle_exception = fail_async
    if phase in ("handler", "cancel"):
        with pytest.raises(asyncio.CancelledError if phase == "cancel" else RuntimeError):
            asyncio.run(view.generate_descriptions_click(cast(Any, None)))
    else:
        asyncio.run(view.generate_descriptions_click(cast(Any, None)))
    assert not view._is_generating and not view.generate_btn.disabled


@pytest.mark.parametrize(
    ("operation", "progress_message", "error_context"),
    [
        ("generate", "AIが説明文を生成中...", "通常生成"),
        ("refine", "修正案を生成中...", "修正生成"),
    ],
)
def test_critical_api_error_replaces_generation_progress_status(
    monkeypatch, operation, progress_message, error_context
):
    view, _, _ = setup_view()
    events: list[tuple[str, str]] = []
    handled: list[tuple[Exception, str]] = []
    error = GeminiAPIError(503)

    def fail(*_args, **_kwargs):
        raise error

    async def show_status(message):
        events.append(("status", message))

    async def show_error(message):
        events.append(("error", message))

    async def handle_exception(exc, context):
        handled.append((exc, context))
        return True

    view.show_status = show_status
    view.show_error = show_error
    view.error_service = SimpleNamespace(handle_exception=handle_exception)

    async def run():
        if operation == "generate":
            monkeypatch.setattr(view.gemini_service, "generate_descriptions", fail)
            await view.generate_descriptions_click(cast(Any, None))
            return

        await view.generate_descriptions_click(cast(Any, None))
        events.clear()
        card = view.results_column.controls[0]
        monkeypatch.setattr(view.gemini_service, "refine_description", fail)
        await view.refine_result(card, "shorter")

    asyncio.run(run())

    assert ("status", progress_message) in events
    assert events[-1] == ("error", str(error))
    assert handled == [(error, error_context)]
