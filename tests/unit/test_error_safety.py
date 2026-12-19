import asyncio
import traceback
from types import SimpleNamespace
from typing import Any, cast

import pytest
from google.genai import errors, types

from models.bulk import BulkItemStatus
from models.gemini_errors import GeminiAPIError, GeminiBlockedError, GeminiServiceError
from services.error_service import describe_error, user_error_message
from services.export_service import ExportService
from services.gemini_service import GeminiService
from tests.unit.test_bulk_view_retry import FakeGeminiService, FakeWebsiteFetchService
from tests.unit.test_bulk_view_retry import make_view as make_bulk_view
from tests.unit.test_gemini_service import FakeClient, FakeModels, FakeResponse, make_suggestions
from tests.unit.test_generation_context import setup_view
from tests.unit.test_history_transactions import make_storage, record
from ui.error_presenter import ErrorPresenter
from ui.history_view import HistoryView

# Deliberately synthetic markers, not credentials or a user's path.
PRIVATE_DETAIL = "dummy-private-marker https://example.invalid/?key=dummy-only C:/dummy/private"


def invoke(service: GeminiService, operation: str) -> Any:
    if operation == "list":
        return service.list_models("dummy-key")
    if operation == "refine":
        return service.refine_description("dummy-key", "model", "body", "old", "", "", "edit")
    return service.generate_descriptions("dummy-key", "model", "body", "", "")


@pytest.mark.parametrize("operation", ["list", "generate", "refine"])
@pytest.mark.parametrize("status", [400, 401, 403, 404, 408, 429, 500, 503])
def test_sdk_errors_use_codes_and_never_forward_payload(operation, status, caplog, capsys):
    # Misleading numbers/words in the provider message must not control classification.
    def fail(*_args, **_kwargs):
        raise errors.APIError(status, {"error": {"message": PRIVATE_DETAIL + " quota 503"}})

    models = SimpleNamespace(list=fail, generate_content=fail)
    client = FakeClient(cast(Any, models))
    service = GeminiService(lambda _: client)
    with pytest.raises(GeminiAPIError) as caught:
        invoke(service, operation)
    error = caught.value
    assert error.status_code == status
    assert error.retryable == (status in {408, 429, 500, 503})
    assert client.closed
    assert PRIVATE_DETAIL not in str(error)
    assert PRIVATE_DETAIL not in "".join(traceback.format_exception(error))
    dialogs: list[Any] = []
    presenter = ErrorPresenter(cast(Any, SimpleNamespace(open=dialogs.append)))
    assert asyncio.run(presenter.handle_exception(error, PRIVATE_DETAIL))
    assert dialogs[0].content.value == str(error)
    assert PRIVATE_DETAIL not in dialogs[0].content.value
    assert PRIVATE_DETAIL not in caplog.text
    assert capsys.readouterr().out == ""
    assert all(item.exc_info is None for item in caplog.records)
    assert f"http_status={status}" in caplog.text


@pytest.mark.parametrize("bad_code", [None, "503", True, 0, 999, {"secret": "dummy"}])
def test_untrusted_status_codes_are_not_displayed_or_marked_retryable(bad_code):
    error = GeminiService._api_error(cast(Any, SimpleNamespace(code=bad_code)))
    assert error.status_code is None
    assert not error.retryable
    assert "HTTP" not in str(error)


def test_arbitrary_exception_text_does_not_trigger_critical_dialog_or_logging(caplog):
    class UnprintableError(Exception):
        def __str__(self):
            raise AssertionError("untrusted exception must not be converted to text")

    dialogs: list[Any] = []
    presenter = ErrorPresenter(cast(Any, SimpleNamespace(open=dialogs.append)))
    for error in (
        RuntimeError(PRIVATE_DETAIL + " 429 quota 503 finish_reason"),
        UnprintableError(),
    ):
        assert not asyncio.run(presenter.handle_exception(error, PRIVATE_DETAIL))
        assert describe_error(error).diagnostic_code == "UNEXPECTED_FAILURE"
        assert PRIVATE_DETAIL not in user_error_message(error)
    assert not dialogs
    assert PRIVATE_DETAIL not in caplog.text


@pytest.mark.parametrize("operation", ["list", "generate", "refine"])
def test_client_creation_is_inside_safe_boundary(operation):
    def fail(_key):
        raise RuntimeError(PRIVATE_DETAIL)

    with pytest.raises(GeminiServiceError) as caught:
        invoke(GeminiService(fail), operation)
    assert PRIVATE_DETAIL not in "".join(traceback.format_exception(caught.value))


@pytest.mark.parametrize("api_failure", [False, True])
def test_cleanup_failure_cannot_mask_result_or_primary_error(api_failure, caplog, monkeypatch):
    class FailingCloseClient(FakeClient):
        def close(self):
            raise RuntimeError(PRIVATE_DETAIL)

    models = FakeModels(FakeResponse(parsed=make_suggestions()))
    if api_failure:

        def fail(**_kwargs):
            raise errors.APIError(403, {"error": {"message": PRIVATE_DETAIL}})

        monkeypatch.setattr(models, "generate_content", fail)
    service = GeminiService(lambda _: FailingCloseClient(models))
    if api_failure:
        with pytest.raises(GeminiAPIError) as caught:
            invoke(service, "generate")
        assert caught.value.status_code == 403
    else:
        assert len(invoke(service, "generate")) == 3
    assert "GEMINI_CLIENT_CLOSE" in caplog.text
    assert PRIVATE_DETAIL not in caplog.text


@pytest.mark.parametrize("operation", ["generate", "refine"])
@pytest.mark.parametrize("source", ["prompt", "candidate"])
def test_safety_block_uses_structured_reason_and_is_not_retried(operation, source):
    response = SimpleNamespace(
        prompt_feedback=(
            SimpleNamespace(
                block_reason=types.BlockedReason.SAFETY, block_reason_message=PRIVATE_DETAIL
            )
            if source == "prompt"
            else None
        ),
        candidates=(
            [
                SimpleNamespace(
                    finish_reason=types.FinishReason.SAFETY, finish_message=PRIVATE_DETAIL
                )
            ]
            if source == "candidate"
            else []
        ),
        parsed=None,
        text=PRIVATE_DETAIL,
    )
    models = FakeModels(cast(Any, response))
    with pytest.raises(GeminiBlockedError) as caught:
        invoke(GeminiService(lambda _: FakeClient(models)), operation)
    assert len(models.generate_calls) == 1
    assert PRIVATE_DETAIL not in str(caught.value)
    assert not caught.value.retryable


@pytest.mark.parametrize("status", [403, 429, 503])
def test_real_presenter_preserves_failed_and_pending_retry_queue(status, monkeypatch):
    dialogs: list[Any] = []
    gemini = FakeGeminiService()

    def fail(*_args, **_kwargs):
        raise GeminiAPIError(status)

    monkeypatch.setattr(gemini, "generate_descriptions", fail)
    presenter = ErrorPresenter(cast(Any, SimpleNamespace(open=dialogs.append)))
    view = make_bulk_view(FakeWebsiteFetchService(), gemini, cast(Any, presenter))
    urls = ["https://example.com/one", "https://example.com/two"]
    asyncio.run(view._run_urls(urls, skipped_count=0))
    assert view.items[urls[0]].status is BulkItemStatus.FAILED
    assert view.items[urls[1]].status is BulkItemStatus.NOT_RUN
    assert view.retryable_urls == urls
    assert str(status) in view.items[urls[0]].message
    assert len(dialogs) == 1
    assert not view._is_running


@pytest.mark.parametrize("operation", ["generate", "refine", "list"])
def test_view_fallback_does_not_expose_unknown_error_details(operation):
    view, _, shown = setup_view()

    def fail(*_args, **_kwargs):
        raise RuntimeError(PRIVATE_DETAIL)

    async def run():
        if operation == "refine":
            await view.generate_descriptions_click(cast(Any, None))
            view.gemini_service.refine_description = fail
            await view.refine_result(view.results_column.controls[0], "edit")
        elif operation == "list":
            view.gemini_service.list_models = fail
            await view.refresh_models_click(cast(Any, None))
        else:
            view.gemini_service.generate_descriptions = fail
            await view.generate_descriptions_click(cast(Any, None))

    asyncio.run(run())
    assert shown
    assert all(PRIVATE_DETAIL not in message for message in shown)
    assert not view._is_generating


def test_csv_failure_does_not_show_internal_path(monkeypatch):
    storage, _ = make_storage([record("1")])
    shown = []

    async def show(message):
        shown.append(message)

    def fail(*_args):
        raise OSError(PRIVATE_DETAIL)

    exporter = ExportService()
    monkeypatch.setattr(exporter, "export_history_to_csv", fail)
    page = cast(Any, SimpleNamespace(overlay=[]))
    view = HistoryView(page, storage, exporter, ErrorPresenter(page), show, show)
    asyncio.run(view.on_export_result(cast(Any, SimpleNamespace(path="dummy.csv"))))
    assert shown and PRIVATE_DETAIL not in shown[0]
