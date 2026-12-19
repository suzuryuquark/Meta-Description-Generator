"""One event-loop lifecycle gate shared by UI workflows (not individual I/O calls)."""

import asyncio
import inspect
from collections.abc import Awaitable, Callable
from functools import wraps
from typing import Any, TypeVar


class OperationTracker:
    def __init__(self) -> None:
        self.closing = False
        self._tasks: dict[asyncio.Task[Any], int] = {}
        self._idle = asyncio.Event()
        self._idle.set()

    async def run(self, callback: Callable[[], Awaitable[Any]]) -> Any:
        task = asyncio.current_task()
        assert task is not None
        if self.closing and task not in self._tasks:
            return None
        self._tasks[task] = self._tasks.get(task, 0) + 1
        self._idle.clear()
        try:
            return await callback()
        finally:
            self._tasks[task] -= 1
            if not self._tasks[task]:
                del self._tasks[task]
            if not self._tasks:
                self._idle.set()

    async def wait_idle(self) -> None:
        await self._idle.wait()


def tracked_callback(owner: Any) -> Callable:
    """Also cover nested dialog callbacks, which are separate Flet event tasks."""

    def decorate(callback: Callable) -> Callable:
        @wraps(callback)
        async def wrapped(*args: Any, **kwargs: Any) -> Any:
            tracker = owner.operations
            if tracker is None:
                return await callback(*args, **kwargs)
            return await tracker.run(lambda: callback(*args, **kwargs))

        return wrapped

    return decorate


View = TypeVar("View", bound=type)


def tracked_view(cls: View) -> View:
    """Track every async view workflow, preserving coroutine handlers and signatures."""

    def decorate(callback: Callable) -> Callable:
        @wraps(callback)
        async def wrapped(self: Any, *args: Any, **kwargs: Any) -> Any:
            return await tracked_callback(self)(callback)(self, *args, **kwargs)

        return wrapped

    for name, method in list(vars(cls).items()):
        if inspect.iscoroutinefunction(method):
            setattr(cls, name, decorate(method))
    return cls
