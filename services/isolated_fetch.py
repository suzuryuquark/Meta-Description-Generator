"""Bound blocking DNS, HTTP and parsing together, without abandoned worker threads."""

import multiprocessing
import os
import time
from collections.abc import Callable
from multiprocessing.connection import Connection, wait
from threading import Event, Thread
from typing import Any, TypeVar, cast

from services.fetch_errors import (
    ExtractionLimitError,
    FetchCancelledError,
    FetchDeadlineError,
    ResponseTooLargeError,
    UnsupportedContentTypeError,
    UrlValidationError,
    WebsiteFetchError,
)

Result = TypeVar("Result")
SAFE_ERRORS = {
    kind.__name__: kind
    for kind in (
        WebsiteFetchError,
        UrlValidationError,
        UnsupportedContentTypeError,
        ResponseTooLargeError,
        ExtractionLimitError,
    )
}


def check_fetch_budget(deadline: float, cancel: Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise FetchCancelledError("Webページ取得をキャンセルしました")
    if time.monotonic() >= deadline:
        raise FetchDeadlineError("Webページ取得の全体制限時間を超えました")


def _worker(output: Connection, operation: Callable[[], Any]) -> None:
    parent = multiprocessing.parent_process()
    if parent is not None:

        def exit_with_parent() -> None:
            wait([parent.sentinel])
            # This child owns only disposable fetch work, never settings or history.
            os._exit(1)

        Thread(target=exit_with_parent, daemon=True).start()
    try:
        try:
            value = operation()
        except WebsiteFetchError as exc:
            output.send(("error", type(exc).__name__, str(exc)))
        except Exception:
            # Never transfer provider tracebacks, credentials or arbitrary exception text.
            output.send(("error", "WebsiteFetchError", "Webページの取得・解析に失敗しました"))
        else:
            output.send(("ok", value))
    finally:
        output.close()


def run_isolated_fetch(
    operation: Callable[[], Result], deadline: float, cancel: Event | None
) -> Result:
    """Run one bounded operation; reap its child before releasing the fetch slot."""
    check_fetch_budget(deadline, cancel)
    context = multiprocessing.get_context("spawn")
    incoming, outgoing = context.Pipe(duplex=False)
    process = context.Process(target=_worker, args=(outgoing, operation), daemon=True)
    started = False
    try:
        process.start()
        started = True
        outgoing.close()
        while True:
            check_fetch_budget(deadline, cancel)
            if incoming.poll(min(0.05, max(0.0, deadline - time.monotonic()))):
                try:
                    message = incoming.recv()
                except EOFError:
                    raise WebsiteFetchError("Webページ取得プロセスが終了しました") from None
                check_fetch_budget(deadline, cancel)
                if message[0] == "error":
                    kind = SAFE_ERRORS.get(message[1], WebsiteFetchError)
                    raise kind(message[2])
                return cast(Result, message[1])
            if not process.is_alive():
                raise WebsiteFetchError("Webページ取得プロセスが異常終了しました")
    finally:
        outgoing.close()
        incoming.close()
        if started:
            if process.is_alive():
                process.terminate()
            process.join(timeout=2)
            if process.is_alive():
                process.kill()
                process.join(timeout=2)
            if process.is_alive():
                raise WebsiteFetchError("Webページ取得プロセスを停止できませんでした")
        process.close()
