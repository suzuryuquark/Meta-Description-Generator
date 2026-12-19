import asyncio
import csv
from types import SimpleNamespace
from typing import Any, cast

from models.generation import DESCRIPTION_MIN_CHARS, MetaSuggestion
from services.export_service import ExportService
from tests.unit.test_bulk_view_retry import (
    FakeErrorService,
    FakeGeminiService,
    FakeWebsiteFetchService,
)
from tests.unit.test_bulk_view_retry import (
    make_view as make_bulk_view,
)
from tests.unit.test_generate_view_templates import make_view as make_generate_view
from tests.unit.test_history_transactions import make_storage, record
from ui.history_view import HistoryView
from ui_components import create_result_card


def test_fifty_url_bulk_and_normal_cards_share_storage_without_loss(monkeypatch):
    storage, _ = make_storage()
    gemini = FakeGeminiService()
    suggestions = [
        MetaSuggestion(title=str(i), title_tag="title", description="説" * DESCRIPTION_MIN_CHARS)
        for i in range(3)
    ]
    monkeypatch.setattr(gemini, "generate_descriptions", lambda *_args, **_kwargs: suggestions)
    bulk = make_bulk_view(FakeWebsiteFetchService(), gemini, FakeErrorService(False))
    bulk.storage = storage
    normal = make_generate_view(cast(Any, storage))
    cards = [
        create_result_card(item, "https://example.com", "normal", "test", None, None, None)
        for item in suggestions
    ]

    async def run():
        await asyncio.gather(
            bulk._run_urls([f"https://example.com/{i}" for i in range(50)], skipped_count=0),
            normal.save_to_history(cards),
        )
        cards[0].title_field.value = "edited"
        await normal.persist_result_card(cards[0])
        history = await storage.get_history()
        assert len(history) == 153
        assert len({item["id"] for item in history}) == 153
        assert (
            next(item for item in history if item["id"] == cards[0].history_id)["title_tag"]
            == "edited"
        )
        assert not bulk.retryable_urls

    asyncio.run(run())


def test_history_view_paginates_but_exports_all_and_keeps_view_on_read_error(tmp_path):
    storage, client = make_storage([record(str(i)) for i in range(151)])
    errors = []
    statuses = []

    async def show_error(message):
        errors.append(message)

    async def show_status(message):
        statuses.append(message)

    view = HistoryView(
        cast(Any, SimpleNamespace(overlay=[])),
        storage,
        ExportService(),
        FakeErrorService(False),
        show_status,
        show_error,
    )
    view.update = lambda: None

    async def run():
        await view.load_history()
        assert len(view.history_column.controls) == 50
        assert "保存 151案 / 表示 50案" in view.history_summary.value
        assert view.more_button.visible
        output = tmp_path / "all.csv"
        await view.on_export_result(cast(Any, SimpleNamespace(path=str(output))))
        with output.open(encoding="utf-8-sig", newline="") as stream:
            assert len(list(csv.reader(stream))) == 152
        assert statuses
        await view.show_more_history(cast(Any, None))
        assert len(view.history_column.controls) == 100
        await view.show_more_history(cast(Any, None))
        await view.show_more_history(cast(Any, None))
        assert len(view.history_column.controls) == 151
        assert not view.more_button.visible
        client.fail_read = True
        await view.load_history()
        await view.clear_history_click(cast(Any, None))
        assert errors
        assert len(view.history_column.controls) == 151
        assert client.writes == []

    asyncio.run(run())


def test_editing_deleted_card_shows_error_without_success_or_resurrection():
    storage, _ = make_storage()
    view = make_generate_view(cast(Any, storage))
    errors = []
    statuses = []

    async def error(message):
        errors.append(message)

    async def status(message):
        statuses.append(message)

    view.show_error = error
    view.show_status = status
    card = create_result_card(
        MetaSuggestion(
            title="pattern", title_tag="title", description="説" * DESCRIPTION_MIN_CHARS
        ),
        "https://example.com",
        "",
        "test",
        None,
        None,
        None,
    )

    async def run():
        await view.save_to_history([card])
        await storage.clear_history()
        await view.save_result_history_click(
            cast(Any, SimpleNamespace(control=SimpleNamespace(data=card)))
        )
        assert errors and not statuses
        assert await storage.get_history() == []
        assert card.title_tag == "title"

    asyncio.run(run())
