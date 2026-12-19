import multiprocessing
import threading
import time
from typing import Any, cast

import pytest

from services.fetch_errors import FetchCancelledError, FetchDeadlineError, UrlValidationError
from services.website_fetch_service import (
    UrlValidator,
    WebsiteContentExtractor,
    WebsiteFetchService,
)


def public_dns(_host, _port):
    return ["93.184.216.34"]


class SlowResolver:
    def __init__(self, ready):
        self.ready = ready

    def __call__(self, host, port):
        self.ready.set()
        time.sleep(30)
        return public_dns(host, port)


class OfflineResponse:
    status_code = 200
    headers = {"Content-Type": "text/html"}
    is_redirect = False
    is_permanent_redirect = False

    def iter_content(self, chunk_size):
        yield b"<main><p>offline content</p></main>"

    def close(self):
        pass


class SlowBody(OfflineResponse):
    def __init__(self, ready):
        self.ready = ready

    def iter_content(self, chunk_size):
        # Simulate a read that keeps receiving bytes but never completes a 64KiB chunk.
        self.ready.set()
        time.sleep(30)
        yield b"never returned"


class OfflineSession:
    def __init__(self, phase="normal", ready=None):
        self.phase = phase
        self.ready = ready

    def mount(self, *_args):
        pass

    def close(self):
        pass

    def get(self, *_args, **_kwargs):
        if self.phase == "headers":
            self.ready.set()
            time.sleep(30)
        if self.phase == "backoff":
            response = OfflineResponse()
            response.status_code = 503
            response.headers = {"Retry-After": "30"}
            return response
        return SlowBody(self.ready) if self.phase == "body" else OfflineResponse()


class SlowBackoff:
    def __init__(self, ready):
        self.ready = ready

    def __call__(self, seconds):
        self.ready.set()
        time.sleep(seconds)


class SlowExtractor(WebsiteContentExtractor):
    def __init__(self, ready):
        super().__init__()
        self.ready = ready

    def extract(self, *args):
        self.ready.set()
        time.sleep(30)
        return super().extract(*args)


def assert_no_new_children(before):
    assert {child.pid for child in multiprocessing.active_children()} <= before


@pytest.mark.parametrize("phase", ["dns", "headers", "body", "extraction", "backoff"])
def test_entire_fetch_is_deadline_bounded_and_child_reaped(phase):
    before = {child.pid for child in multiprocessing.active_children()}
    ready = multiprocessing.get_context("spawn").Event()
    service = WebsiteFetchService(
        validator=UrlValidator(resolver=SlowResolver(ready) if phase == "dns" else public_dns),
        session=cast(Any, OfflineSession(phase, ready)),
        extractor=SlowExtractor(ready) if phase == "extraction" else WebsiteContentExtractor(),
        sleeper=SlowBackoff(ready),
        total_timeout=3,
    )
    started = time.monotonic()
    with pytest.raises(FetchDeadlineError):
        service.fetch_text("http://example.com/")
    assert ready.is_set(), "test must reach the blocking phase, not just time out during spawn"
    assert time.monotonic() - started < 7
    assert_no_new_children(before)


def test_success_and_safe_failure_cross_process_boundary():
    service = WebsiteFetchService(
        validator=UrlValidator(resolver=public_dns), session=cast(Any, OfflineSession())
    )
    assert "offline content" in service.fetch_text("http://example.com/")
    assert service.fetch("http://example.com/").content == "offline content"
    with pytest.raises(UrlValidationError):
        service.fetch("http://127.0.0.1/")


def test_cancel_reaps_process_and_allows_next_fetch():
    before = {child.pid for child in multiprocessing.active_children()}
    ready = multiprocessing.get_context("spawn").Event()
    service = WebsiteFetchService(
        validator=UrlValidator(resolver=public_dns),
        session=cast(Any, OfflineSession("body", ready)),
    )
    cancel = threading.Event()

    def cancel_after_read_starts():
        ready.wait(timeout=5)
        cancel.set()

    timer = threading.Timer(0, cancel_after_read_starts)
    timer.start()
    try:
        with pytest.raises(FetchCancelledError):
            service.fetch("http://example.com/", cancel_event=cancel)
    finally:
        timer.cancel()
    assert_no_new_children(before)
    assert ready.is_set()
    service.session = cast(Any, OfflineSession())
    assert service.fetch("http://example.com/").content == "offline content"


def test_lock_wait_is_part_of_deadline_and_cancellation():
    service = WebsiteFetchService(total_timeout=0.1)
    service._fetch_lock.acquire()
    try:
        with pytest.raises(FetchDeadlineError):
            service.fetch("http://example.com/")
        cancel = threading.Event()
        cancel.set()
        with pytest.raises(FetchCancelledError):
            service.fetch("http://example.com/", cancel_event=cancel)
    finally:
        service._fetch_lock.release()
