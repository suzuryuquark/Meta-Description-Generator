import asyncio
from types import SimpleNamespace
from typing import Any, cast

import pytest

from services.operation_tracker import OperationTracker
from ui.shutdown_controller import ShutdownController, check_unsaved_results


@pytest.mark.parametrize("retry_pending", [False, True])
def test_empty_results_do_not_read_history(retry_pending):
    async def forbidden_read():
        raise AssertionError("No history read is needed")

    storage = cast(Any, SimpleNamespace(get_history=forbidden_read))
    assert asyncio.run(check_unsaved_results(storage, [], retry_pending)) is retry_pending


@pytest.mark.parametrize("saved", [None, "original", "edited"])
def test_existing_results_still_check_latest_saved_values(saved):
    calls = []

    async def read():
        calls.append(True)
        return [] if saved is None else [{"id": "1", "title_tag": "title", "description": saved}]

    card = SimpleNamespace(history_id="1", title_tag="title", description="original")
    storage = cast(Any, SimpleNamespace(get_history=read))
    assert asyncio.run(check_unsaved_results(storage, [cast(Any, card)], False)) is (
        saved != "original"
    )
    assert calls == [True]


def test_fast_exit_still_waits_for_an_active_operation():
    async def run():
        controller, tracker, _, closed, _, errors = make_shutdown()
        cards = []
        reads = []
        entered = asyncio.Event()
        release = asyncio.Event()

        async def read():
            reads.append(True)
            return [{"id": "1", "title_tag": "title", "description": "saved"}]

        async def generate_and_save():
            entered.set()
            await release.wait()
            cards.append(SimpleNamespace(history_id="1", title_tag="title", description="saved"))

        async def check():
            return await check_unsaved_results(
                cast(Any, SimpleNamespace(get_history=read)), cast(Any, cards), False
            )

        controller.unsaved = check
        operation = asyncio.create_task(tracker.run(generate_and_save))
        await entered.wait()
        closing = asyncio.create_task(controller.finish())
        await asyncio.sleep(0)
        assert not closed and not reads
        release.set()
        await asyncio.gather(operation, closing)
        assert closed == [True] and reads == [True] and not errors

    asyncio.run(run())


def make_shutdown(*, unsaved=False, timeout=1):
    dialogs: list[Any] = []
    closed: list[bool] = []
    busy: list[bool] = []
    errors: list[str] = []
    cancelled: list[bool] = []

    def close_window():
        assert page.window.prevent_close is False
        closed.append(True)

    page = SimpleNamespace(
        open=dialogs.append,
        close=lambda _: None,
        window=SimpleNamespace(prevent_close=True, close=close_window),
    )
    tracker = OperationTracker()

    async def check():
        return unsaved

    async def error(message):
        errors.append(message)

    controller = ShutdownController(
        cast(Any, page),
        tracker,
        lambda: cancelled.append(True),
        check,
        busy.append,
        error,
        timeout=timeout,
    )
    return controller, tracker, dialogs, closed, busy, errors


def test_exit_requires_confirmation_and_cancel_does_not_close():
    controller, tracker, dialogs, closed, _, _ = make_shutdown()

    async def run():
        await controller.request_close()
        await controller.request_close()
        assert len(dialogs) == 1 and not closed
        dialogs[-1].actions[0].on_click(None)
        assert not controller.pending and not tracker.closing
        await controller.request_close()
        await dialogs[-1].actions[1].on_click(None)
        assert closed == [True]
        await controller.request_close()
        assert closed == [True]

    asyncio.run(run())


def test_exit_waits_for_operation_and_allows_its_nested_save():
    controller, tracker, dialogs, closed, _, _ = make_shutdown()

    async def run():
        started, release = asyncio.Event(), asyncio.Event()
        saved = []

        async def save():
            saved.append(True)

        async def work():
            started.set()
            await release.wait()
            await tracker.run(save)

        task = asyncio.create_task(tracker.run(work))
        await started.wait()
        await controller.request_close()
        finishing = asyncio.create_task(dialogs[-1].actions[1].on_click(None))
        await asyncio.sleep(0)
        assert not closed and tracker.closing
        assert controller.page.window.prevent_close is True
        assert await tracker.run(save) is None
        assert not saved
        release.set()
        await task
        await finishing
        assert saved == [True] and closed == [True]

    asyncio.run(run())


def test_timeout_never_cancels_save_or_closes_window():
    controller, tracker, dialogs, closed, busy, errors = make_shutdown(timeout=0.01)

    async def run():
        started, release = asyncio.Event(), asyncio.Event()

        async def work():
            started.set()
            await release.wait()

        task = asyncio.create_task(tracker.run(work))
        await started.wait()
        await controller.request_close()
        await dialogs[-1].actions[1].on_click(None)
        assert not closed and not task.done()
        assert errors and busy[-1] is False and not tracker.closing
        release.set()
        await task

    asyncio.run(run())


def test_unsaved_results_need_second_confirmation_and_can_return():
    controller, tracker, dialogs, closed, _, _ = make_shutdown(unsaved=True)

    async def run():
        await controller.request_close()
        await dialogs[-1].actions[1].on_click(None)
        assert not closed and tracker.closing
        dialogs[-1].actions[0].on_click(None)
        assert not tracker.closing
        await controller.request_close()
        await dialogs[-1].actions[1].on_click(None)
        await dialogs[-1].actions[1].on_click(None)
        assert closed == [True]

    asyncio.run(run())


@pytest.mark.parametrize("unsaved", [False, True])
def test_failed_native_close_restores_interception_and_allows_retry(unsaved):
    controller, tracker, dialogs, closed, _, errors = make_shutdown(unsaved=unsaved)
    window = cast(Any, controller.page.window)
    original_close = window.close

    def fail():
        assert window.prevent_close is False
        raise RuntimeError("private native detail")

    window.close = fail

    async def confirm_exit():
        await controller.request_close()
        await dialogs[-1].actions[1].on_click(None)
        if unsaved:
            assert window.prevent_close is True
            await dialogs[-1].actions[1].on_click(None)

    async def run():
        await confirm_exit()
        assert window.prevent_close is True
        assert not controller.closed and not controller.pending and not tracker.closing
        assert not closed and errors and "private" not in errors[-1]
        window.close = original_close
        await confirm_exit()
        assert closed == [True] and controller.closed

    asyncio.run(run())


def test_storage_failure_aborts_exit():
    controller, tracker, dialogs, closed, _, errors = make_shutdown()

    async def fail():
        raise RuntimeError("private details")

    controller.unsaved = fail

    async def run():
        await controller.request_close()
        await dialogs[-1].actions[1].on_click(None)
        assert not closed and not tracker.closing
        assert errors and "private details" not in errors[-1]

    asyncio.run(run())


def test_real_generation_workflow_is_drained_through_history_save(monkeypatch):
    from tests.unit.test_generation_context import setup_view

    view, _, _ = setup_view()
    controller, tracker, dialogs, closed, _, _ = make_shutdown()
    view.operations = tracker

    async def run():
        saving, release = asyncio.Event(), asyncio.Event()
        original = view.storage.append_history

        async def append(entries):
            saving.set()
            await release.wait()
            await original(entries)

        monkeypatch.setattr(view.storage, "append_history", append)
        generating = asyncio.create_task(view.generate_descriptions_click(cast(Any, None)))
        await saving.wait()
        await controller.request_close()
        finishing = asyncio.create_task(dialogs[-1].actions[1].on_click(None))
        await asyncio.sleep(0)
        assert not closed
        release.set()
        await generating
        await finishing
        assert len(await view.storage.get_history()) == 1
        assert closed == [True]

    asyncio.run(run())


def test_disconnect_reconnect_does_not_force_close_or_cancel_existing_work():
    controller, tracker, _, closed, _, _ = make_shutdown()

    async def run():
        await controller.disconnected()
        assert tracker.closing and not closed
        await controller.reconnected()
        assert not tracker.closing and not closed
        controller.pending = True
        tracker.closing = True
        await controller.reconnected()
        assert tracker.closing

    asyncio.run(run())


def test_nested_template_confirmation_is_gated_after_close_starts():
    from tests.unit.test_generate_view_templates import FakeStorage, make_view

    storage = FakeStorage({})
    view = make_view(storage)
    view.operations = OperationTracker()
    dialogs: list[Any] = []
    view.page.open = dialogs.append

    async def run():
        await view.new_template_click(cast(Any, None))
        dialog = dialogs[-1]
        dialog.content.value = "must not save"
        assert view.operations is not None
        view.operations.closing = True
        await dialog.actions[-1].on_click(None)
        assert storage.templates == {}

    asyncio.run(run())
