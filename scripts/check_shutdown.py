"""Exercise the real native close event and graceful exit, without generating content."""

import time

import flet as ft

from ui.shutdown_controller import ShutdownController

MAX_IDLE_SHUTDOWN_SECONDS = 3.0


def check_shutdown() -> int:
    import main as application

    completed = False
    requested_at: float | None = None

    class Probe(ShutdownController):
        async def request_close(self, _event: object = None) -> None:
            nonlocal completed, requested_at
            requested_at = time.perf_counter()
            self.pending = True
            await self.finish()
            completed = self.closed

    async def start(page: ft.Page) -> None:
        await application.main(page, shutdown_factory=Probe)
        page.window.close()

    ft.app(target=start, view=ft.AppView.FLET_APP_HIDDEN)
    if requested_at is None:
        return 1
    elapsed_seconds = time.perf_counter() - requested_at
    print(f"MDG_IDLE_SHUTDOWN_MS={elapsed_seconds * 1000:.0f}", flush=True)
    return 0 if completed and elapsed_seconds <= MAX_IDLE_SHUTDOWN_SECONDS else 1
