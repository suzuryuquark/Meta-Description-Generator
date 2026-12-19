import asyncio
import csv
from types import SimpleNamespace
from typing import Any, cast

import pytest

from models.bulk import BulkItemStatus
from services.export_service import ExportService
from tests.unit.test_bulk_view_retry import (
    FakeErrorService,
    FakeGeminiService,
    FakeWebsiteFetchService,
)
from tests.unit.test_bulk_view_retry import make_view as make_bulk_view
from tests.unit.test_generation_context import change_inputs, setup_view
from tests.unit.test_history_transactions import make_storage

pytestmark = pytest.mark.integration


def dispatch_manual_edit(card, control, value: str) -> None:
    card.preview_title.update = lambda: None
    card.preview_description.update = lambda: None
    card.title_count.update = lambda: None
    card.description_count.update = lambda: None
    control.on_change(SimpleNamespace(control=control, data=value))


def test_manual_edit_history_and_csv_use_latest_flet_event_value(tmp_path):
    view, _, _ = setup_view()
    edited_title = "Manually edited title"
    edited_description = "m" * 120

    async def run() -> tuple[dict[str, str], Any]:
        await view.generate_descriptions_click(cast(Any, None))
        card = view.results_column.controls[0]
        dispatch_manual_edit(card, card.title_field, edited_title)
        dispatch_manual_edit(card, card.description_field, edited_description)
        await view.save_result_history_click(
            cast(Any, SimpleNamespace(control=SimpleNamespace(data=card)))
        )
        history = await view.storage.get_history()
        assert len(history) == 1
        return history[0], card

    history_entry, card = asyncio.run(run())
    assert card.title_tag == history_entry["title_tag"] == edited_title
    assert card.description == history_entry["description"] == edited_description

    output = tmp_path / "manually-edited-result.csv"
    ExportService.export_history_to_csv(str(output), [history_entry])
    with output.open(encoding="utf-8-sig", newline="") as stream:
        exported = list(csv.reader(stream))[1]
    assert exported[5] == edited_title
    assert exported[7] == edited_description


def test_edit_refine_history_and_csv_keep_one_consistent_result(tmp_path, monkeypatch):
    view, calls, _ = setup_view()
    original_save = view.storage.save_global_instruction

    async def save_and_change_screen(instruction: str) -> None:
        await original_save(instruction)
        change_inputs(view)

    monkeypatch.setattr(view.storage, "save_global_instruction", save_and_change_screen)

    async def run() -> tuple[dict[str, str], Any]:
        await view.generate_descriptions_click(cast(Any, None))
        card = view.results_column.controls[0]
        card.update = lambda: None
        card.title_field.value = "Manually edited title"
        card.description_field.value = "m" * 120
        await view.persist_result_card(card)
        await view.refine_result(card, "Rewrite the description")
        history = await view.storage.get_history()
        assert len(history) == 1
        return history[0], card

    history_entry, card = asyncio.run(run())
    assert calls[0][1][1:] == (
        "model-original",
        "body:https://example.com/original",
        "original instruction",
        "original keywords",
    )
    assert calls[0][2] == {"tone": "original tone", "output_language": "英語"}
    assert calls[1][1][1] == "model-original"
    assert calls[1][1][-1] == "英語"
    assert history_entry["title_tag"] == card.title_tag == "Manually edited title"
    assert history_entry["description"] == card.description == "r" * 100
    assert history_entry["model"] == card.model_name == "model-original"
    assert history_entry["output_language"] == card.output_language == "英語"

    output = tmp_path / "edited-result.csv"
    ExportService.export_history_to_csv(str(output), [history_entry])
    with output.open(encoding="utf-8-sig", newline="") as stream:
        exported = list(csv.reader(stream))[1]
    assert exported[2] == history_entry["model"]
    assert exported[5] == history_entry["title_tag"]
    assert exported[7] == history_entry["description"]


def test_bulk_cancel_then_failure_retry_keeps_successes_unique(monkeypatch):
    storage, _ = make_storage()

    async def run() -> None:
        cancel_urls = [f"https://cancel.example/{index}" for index in range(3)]
        cancel_website = FakeWebsiteFetchService()
        cancel_view = make_bulk_view(
            cancel_website,
            FakeGeminiService(),
            FakeErrorService(False),
        )
        cancel_view.storage = storage
        original_fetch = cancel_website.fetch_text

        def cancel_on_second(url: str, *, cancel_event=None) -> str:
            if url == cancel_urls[1]:
                cancel_view.cancel_bulk_click(None)
            return original_fetch(url, cancel_event=cancel_event)

        monkeypatch.setattr(cancel_website, "fetch_text", cancel_on_second)
        await cancel_view._run_urls(cancel_urls, skipped_count=0)
        assert cancel_view.items[cancel_urls[0]].status is BulkItemStatus.SUCCESS
        assert all(
            cancel_view.items[url].status is BulkItemStatus.CANCELLED for url in cancel_urls[1:]
        )
        assert cancel_view.retryable_urls == []

        retry_urls = [f"https://retry.example/{index}" for index in range(5)]
        retry_website = FakeWebsiteFetchService()
        retry_gemini = FakeGeminiService(critical_url=retry_urls[2])
        retry_view = make_bulk_view(
            retry_website,
            retry_gemini,
            FakeErrorService(True),
        )
        retry_view.storage = storage
        await retry_view._run_urls(retry_urls, skipped_count=0)
        assert retry_view.items[retry_urls[2]].status is BulkItemStatus.FAILED
        assert all(retry_view.items[url].status is BulkItemStatus.NOT_RUN for url in retry_urls[3:])
        assert retry_view.retryable_urls == retry_urls[2:]

        retry_gemini.critical_url = None
        await retry_view.retry_failed_click(None)
        assert all(item.status is BulkItemStatus.SUCCESS for item in retry_view.items.values())
        assert retry_view.retryable_urls == []

        history = await storage.get_history()
        stored_urls = [entry["url"] for entry in history]
        assert stored_urls.count(cancel_urls[0]) == 1
        assert all(stored_urls.count(url) == 1 for url in retry_urls)
        assert len(stored_urls) == len(set(stored_urls)) == 6

    asyncio.run(run())
